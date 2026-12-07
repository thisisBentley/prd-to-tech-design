#!/usr/bin/env python3
"""Classify a delivery's specification provenance and enforce production eligibility."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from spec_source_lock import verify_lock
from ui_resources import verify_prototype_binding, verify_resolution
from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"
DEFAULT_POLICY = ROOT / "config" / "spec-governance-policy.json"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_schema_value(value: Any, schema_name: str) -> list[str]:
    schema = schema_load(SCHEMA_DIR / schema_name)
    return schema_validate(value, schema, schema)


def check(check_id: str, passed: bool, observed: Any, expected: str, refs: list[str], skipped: bool = False) -> dict[str, Any]:
    return {
        "checkId": check_id,
        "status": "skipped" if skipped else ("passed" if passed else "failed"),
        "observed": observed,
        "expected": expected,
        "evidenceRefs": refs,
    }


def find_one(root: Path, pattern: str) -> Path | None:
    matches = sorted(root.glob(pattern))
    return matches[0] if matches else None


def resolve_revision(delivery: Path, explicit: str | None) -> str | None:
    if explicit:
        return explicit
    for name in ("final-seal.json", "candidate-seal.json"):
        data = load(delivery / ".delivery" / name, {}) or {}
        if data.get("revision"):
            return str(data["revision"])
    state = load(delivery / ".delivery" / "state.json", {}) or {}
    phase2 = state.get("phase2") or state
    return str(phase2.get("revision") or phase2.get("candidateRevision") or "") or None


def detect_legacy_evidence(delivery: Path) -> list[str]:
    evidence: list[str] = []
    lock = delivery / ".delivery" / "ui-pack.lock.json"
    if lock.is_file():
        evidence.append(str(lock.resolve()))
    prototype = find_one(delivery, "*_Prototype.html")
    if prototype and prototype.is_file():
        text = prototype.read_text(encoding="utf-8", errors="replace")
        if "zy-prototype" in text or "LEGACY_EXPLICIT_BINDING" in text:
            evidence.append(str(prototype.resolve()))
    return evidence


def impact_for(profile: str, policy: dict[str, Any], canonical: bool) -> dict[str, Any]:
    if canonical:
        return {
            "affectedArtifacts": [],
            "requiredRevision": "NONE",
            "gatesToRerun": [],
            "oldRevisionRole": "CURRENT",
            "externalGateInherited": False,
        }
    impact = policy["impact"]
    if profile in policy["production"]["canonicalUiProfiles"]:
        artifacts = list(impact["prototypeArtifacts"])
        gates = list(impact["prototypeGates"])
    else:
        artifacts = list(impact["nonPrototypeArtifacts"])
        gates = list(impact["nonPrototypeGates"])
    return {
        "affectedArtifacts": artifacts,
        "requiredRevision": "NEW_REVISION_REQUIRED",
        "gatesToRerun": gates,
        "oldRevisionRole": "HISTORICAL_ONLY",
        "externalGateInherited": False,
    }


def assess(
    delivery_root: Path,
    artifact_profile: str,
    source_lock_path: Path | None,
    selection_path: Path | None,
    resolution_path: Path | None,
    prototype_path: Path | None,
    policy_lock_path: Path | None,
    policy_path: Path,
    workflow_id: str | None,
    artifact_revision: str | None,
    historical_only: bool,
    mode: str,
) -> dict[str, Any]:
    delivery_root = delivery_root.resolve()
    policy_path = policy_path.resolve()
    policy = load(policy_path, {}) or {}
    policy_errors = validate_schema_value(policy, "spec-governance-policy.schema.json")
    errors: list[str] = [f"POLICY_SCHEMA: {item}" for item in policy_errors]
    warnings: list[str] = []
    checks: list[dict[str, Any]] = []

    policy_lock_path = policy_lock_path.resolve() if policy_lock_path else delivery_root / ".delivery" / "policy-lock.json"
    policy_lock = load(policy_lock_path, {}) if policy_lock_path.is_file() else {}
    policy_lock_errors = validate_schema_value(policy_lock, "policy-lock.schema.json") if policy_lock else ["POLICY_LOCK_MISSING"]
    policy_ok = bool(policy_lock) and not policy_lock_errors

    source_lock_path = source_lock_path.resolve() if source_lock_path else delivery_root / ".delivery" / "spec-source-lock.json"
    source_verification: dict[str, Any] = {}
    source_ok = False
    source_state: str | None = None
    verification_status: str | None = None
    commit: str | None = None
    scope_dirty: bool | None = None
    dirty_files: list[str] = []
    required_files_intact = False
    if source_lock_path.is_file():
        source_verification = verify_lock(source_lock_path)
        source_ok = source_verification.get("status") == "PASS"
        lock_data = load(source_lock_path, {}) or {}
        source_state = lock_data.get("sourceState")
        verification_status = lock_data.get("verificationStatus")
        commit = (lock_data.get("repository") or {}).get("head")
        scope = lock_data.get("scope") or {}
        scope_dirty = scope.get("dirty")
        dirty_files = list(scope.get("dirtyFiles") or [])
        required_files_intact = not source_verification.get("fileDrift", True)
        allowed_states = set(policy.get("production", {}).get("allowedSourceStates") or [])
        allowed_verifications = set(policy.get("production", {}).get("allowedVerificationStatuses") or [])
        source_ok = source_ok and source_state in allowed_states and verification_status in allowed_verifications
        if source_ok and verification_status == "VERIFIED_PINNED":
            warnings.append("SPEC_SOURCE_REMOTE_NOT_CHECKED: commit is pinned but remote freshness is not proven")
        if dirty_files:
            warnings.extend(f"SPEC_SOURCE_DIRTY: {item}" for item in dirty_files)
        if source_verification.get("errors"):
            warnings.extend(f"SPEC_SOURCE_CHECK: {item}" for item in source_verification["errors"])

    ui_required = artifact_profile in set(policy.get("production", {}).get("canonicalUiProfiles") or [])
    selection_path = selection_path.resolve() if selection_path else delivery_root / ".delivery" / "ui-resource-selection.json"
    resolution_path = resolution_path.resolve() if resolution_path else delivery_root / ".delivery" / "ui-resource-resolution.json"
    legacy_evidence = detect_legacy_evidence(delivery_root)
    prototype_path = prototype_path.resolve() if prototype_path else find_one(delivery_root, "*_Prototype.html")
    prototype_binding_errors: list[str] = []
    ui_check: dict[str, Any] = {"status": "FAIL", "errors": [], "mode": "MISSING", "canonicalEvidence": False}
    if not ui_required:
        ui_check = {"status": "PASS", "errors": [], "mode": "NOT_APPLICABLE", "canonicalEvidence": True}
    elif resolution_path.is_file():
        ui_check = verify_resolution(resolution_path, selection_path if selection_path.is_file() else None, None)
        if prototype_path is None:
            prototype_binding_errors.append("PROTOTYPE_MISSING")
        else:
            binding = verify_prototype_binding(prototype_path, resolution_path)
            prototype_binding_errors.extend(binding.get("errors", []))
            ui_check["prototypeResolutionBound"] = binding.get("bound") is True
        if prototype_binding_errors:
            ui_check["canonicalEvidence"] = False
            ui_check["errors"] = list(dict.fromkeys(list(ui_check.get("errors", [])) + prototype_binding_errors))
    elif legacy_evidence:
        ui_check = {"status": "FAIL", "errors": ["LEGACY_UI_BINDING_ONLY"], "mode": "LEGACY", "canonicalEvidence": False}
    else:
        ui_check = {"status": "FAIL", "errors": ["UI_RESOURCE_EVIDENCE_MISSING"], "mode": "MISSING", "canonicalEvidence": False}
    canonical_ui = not ui_required or ui_check.get("canonicalEvidence") is True

    checks.append(check(
        "SPEC.POLICY_LOCK",
        policy_ok,
        policy_lock_errors if policy_lock_errors else {"path": str(policy_lock_path), "sha256": sha256(policy_lock_path)},
        "schema-valid policy lock bound to the delivery",
        [str(policy_lock_path)],
        skipped=historical_only and not policy_lock_path.is_file(),
    ))
    checks.append(check(
        "SPEC.SOURCE_LOCK",
        source_ok,
        {
            "sourceState": source_state,
            "verificationStatus": verification_status,
            "errors": source_verification.get("errors", []),
        },
        "clean committed source at an allowed pinned/remote-verified baseline with intact required files",
        [str(source_lock_path)],
        skipped=historical_only and not source_lock_path.is_file(),
    ))
    checks.append(check(
        "SPEC.UI_RESOURCE_EVIDENCE",
        canonical_ui,
        {
            "mode": ui_check.get("mode"),
            "errors": ui_check.get("errors", []),
            "legacyEvidence": legacy_evidence,
        },
        "canonical hash-bound UI selection and resolution, or not applicable",
        [str(path) for path in [selection_path, resolution_path, *map(Path, legacy_evidence)] if path.exists()],
        skipped=not ui_required or (historical_only and bool(legacy_evidence)),
    ))

    canonical = source_ok and canonical_ui and policy_ok
    historical_usable = bool(legacy_evidence or canonical_ui) and (historical_only or canonical)
    if historical_only and legacy_evidence:
        validation_profile = "LEGACY_VALID"
        status = "PASS" if historical_usable else "BLOCKED"
        production_eligible = False
    elif canonical:
        validation_profile = "CANONICAL_VALID"
        status = "PASS"
        production_eligible = True
    elif source_ok and not canonical_ui:
        validation_profile = "MIGRATION_CANDIDATE"
        status = "WARN" if mode == "advisory" else "BLOCKED"
        production_eligible = False
        errors.extend(str(item) for item in ui_check.get("errors", []))
    else:
        validation_profile = "SPEC_SOURCE_UNVERIFIED"
        status = "WARN" if mode == "advisory" else "BLOCKED"
        production_eligible = False
        if not policy_ok:
            errors.append("POLICY_LOCK_NOT_READY")
        if not source_lock_path.is_file():
            errors.append("SPEC_SOURCE_LOCK_MISSING")
        elif not source_ok:
            errors.append("SPEC_SOURCE_NOT_PRODUCTION_ELIGIBLE")
        if ui_required and not canonical_ui:
            errors.extend(str(item) for item in ui_check.get("errors", []))

    if historical_only and status == "PASS" and not canonical:
        warnings.append("LEGACY_VALID is historical-only and cannot be used as production evidence")
    if validation_profile == "MIGRATION_CANDIDATE":
        warnings.append("A new artifact revision and fresh affected gates are required; old revision remains historical evidence")
    if not source_ok and not historical_only:
        warnings.append("No production claim may inherit an old G1/QA PASS after a specification or resource-standard change")

    impact = impact_for(artifact_profile, policy, canonical or (historical_only and status == "PASS" and legacy_evidence))
    result = {
        "schemaVersion": 1,
        "workflowId": workflow_id,
        "artifactRevision": resolve_revision(delivery_root, artifact_revision),
        "artifactProfile": artifact_profile,
        "evaluationMode": "HISTORICAL" if historical_only else "PRODUCTION",
        "validationProfile": validation_profile,
        "status": status,
        "productionEligible": production_eligible,
        "historicalUsable": historical_usable,
        "policy": {
            "policyId": policy.get("policyId", "UNKNOWN"),
            "version": policy.get("version", "UNKNOWN"),
            "path": str(policy_path),
            "sha256": sha256(policy_path) if policy_path.is_file() else "0" * 64,
        },
        "source": {
            "lockPath": str(source_lock_path) if source_lock_path.is_file() else None,
            "lockSha256": sha256(source_lock_path) if source_lock_path.is_file() else None,
            "sourceId": load(source_lock_path, {}).get("sourceId") if source_lock_path.is_file() else None,
            "sourceState": source_state,
            "verificationStatus": verification_status,
            "commit": commit,
            "scopeDirty": scope_dirty,
            "dirtyFiles": dirty_files,
            "requiredFilesIntact": required_files_intact,
        },
        "uiResources": {
            "required": ui_required,
            "mode": ui_check.get("mode", "MISSING"),
            "selectionPath": str(selection_path) if selection_path.is_file() else None,
            "selectionSha256": sha256(selection_path) if selection_path.is_file() else None,
            "resolutionPath": str(resolution_path) if resolution_path.is_file() else None,
            "resolutionSha256": sha256(resolution_path) if resolution_path.is_file() else None,
            "canonicalEvidence": canonical_ui,
            "legacyEvidence": legacy_evidence,
            "prototypePath": str(prototype_path) if prototype_path else None,
            "prototypeResolutionBound": bool(ui_check.get("prototypeResolutionBound", not ui_required)),
            "prototypeBindingErrors": prototype_binding_errors,
        },
        "impact": impact,
        "checks": checks,
        "warnings": list(dict.fromkeys(warnings)),
        "errors": list(dict.fromkeys(errors)),
        "checkedAt": now(),
    }
    if policy_lock_path.is_file():
        result["policyLock"] = {"path": str(policy_lock_path), "sha256": sha256(policy_lock_path)}
    schema_errors = validate_schema_value(result, "spec-governance-report.schema.json")
    if schema_errors:
        result["status"] = "BLOCKED"
        result["productionEligible"] = False
        result["errors"] = list(dict.fromkeys(result["errors"] + [f"REPORT_SCHEMA: {item}" for item in schema_errors]))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delivery-root", type=Path, required=True)
    parser.add_argument("--artifact-profile", required=True, choices=["PRD_ONLY", "PRD_PLUS_PROTOTYPE", "EXISTING_PROTOTYPE_REVIEW", "EXTERNAL_UI_BOUNDARY"])
    parser.add_argument("--spec-source-lock", type=Path)
    parser.add_argument("--ui-resource-selection", type=Path)
    parser.add_argument("--ui-resource-resolution", type=Path)
    parser.add_argument("--prototype", type=Path)
    parser.add_argument("--policy-lock", type=Path)
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    parser.add_argument("--workflow-id")
    parser.add_argument("--artifact-revision")
    parser.add_argument("--historical-only", action="store_true")
    parser.add_argument("--mode", choices=["advisory", "gate"], default="gate")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = assess(
        args.delivery_root,
        args.artifact_profile,
        args.spec_source_lock,
        args.ui_resource_selection,
        args.ui_resource_resolution,
        args.prototype,
        args.policy_lock,
        args.policy,
        args.workflow_id,
        args.artifact_revision,
        args.historical_only,
        args.mode,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"status": result["status"], "validationProfile": result["validationProfile"], "productionEligible": result["productionEligible"], "historicalUsable": result["historicalUsable"], "out": str(args.out.resolve())}, ensure_ascii=False))
    if result["status"] == "PASS":
        return 0
    return 2 if args.mode == "advisory" else 1


if __name__ == "__main__":
    raise SystemExit(main())
