#!/usr/bin/env python3
"""Prepare a non-destructive migration work package after a baseline decision."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from spec_baseline_decision import validate_decision
from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def schema_errors(value: Any, schema_name: str) -> list[str]:
    schema = schema_load(SCHEMA_DIR / schema_name)
    return schema_validate(value, schema, schema)


def discover_manifest(delivery: Path, explicit: Path | None) -> Path | None:
    if explicit is not None:
        return explicit.resolve()
    for name in ("PACKAGE_MANIFEST.json", "package-manifest.json", "delivery-manifest.json"):
        candidate = delivery / name
        if candidate.is_file():
            return candidate
    return None


def manifest_entries(manifest: dict[str, Any]) -> list[dict[str, str]]:
    values: list[dict[str, str]] = []
    items = manifest.get("files") or manifest.get("artifacts") or []
    if isinstance(items, dict):
        items = [{"path": key, **value} for key, value in items.items()]
    for item in items:
        if not isinstance(item, dict) or not item.get("path"):
            continue
        path = str(item["path"])
        digest = str(item.get("sha256") or "")
        values.append({"path": path, "sha256": digest})
    return values


def authoritative_relative(path: str, source_revision: str) -> bool:
    normalized = path.replace("\\", "/")
    if normalized in {
        "Jira_Description.md",
        "PRD_DELIVERY.md",
        "Prototype.html",
        "Overview.html",
        "prototype-manifest.json",
        "PACKAGE_MANIFEST.json",
        ".delivery/final-seal.json",
        ".delivery/candidate-seal.json",
        ".delivery/policy-lock.json",
        ".delivery/source-provenance.json",
        ".delivery/ui-pack.lock.json",
        ".delivery/runtime-evidence.json",
        ".delivery/artifact-quality.json",
        ".delivery/artifact-pair.json",
        ".delivery/artifact-consistency.json",
    }:
        return True
    if normalized.startswith(".delivery/gate-results/") and normalized.endswith(".json"):
        return True
    name = normalized.rsplit("/", 1)[-1]
    if name.endswith(("_PRD_DELIVERY.md", "_Prototype.html", "_Overview.html")):
        return True
    return False


def historical_artifacts(delivery: Path, manifest: dict[str, Any] | None) -> list[dict[str, str]]:
    values: list[dict[str, str]] = []
    if manifest:
        for item in manifest_entries(manifest):
            relative = Path(item["path"])
            if relative.is_absolute() or ".." in relative.parts:
                continue
            if not authoritative_relative(item["path"], ""):
                continue
            path = delivery / relative
            if path.is_file():
                values.append({"path": str(path.resolve()), "sha256": sha256(path), "role": "HISTORICAL_ONLY"})
    if not values:
        patterns = ["*_PRD_DELIVERY.md", "*_Prototype.html", "*_Overview.html", "prototype-manifest.json", "Jira_Description.md"]
        for pattern in patterns:
            for path in sorted(delivery.glob(pattern)):
                if path.is_file():
                    values.append({"path": str(path.resolve()), "sha256": sha256(path), "role": "HISTORICAL_ONLY"})
    if not values:
        raise ValueError("no historical artifacts could be resolved from the source delivery")
    return values


def regeneration_items(artifacts: list[str], root: Path, target_revision: str) -> list[dict[str, str]]:
    mapping = {
        "PRD": ("PRD", "PRD may need a version-history header update only if the baseline decision changes product semantics.", "01-delivery/PRD_DELIVERY.md"),
        "OVERVIEW": ("OVERVIEW", "Regenerate from the new PRD/revision; do not reuse the old hash.", "01-delivery/Overview.html"),
        "JIRA_DESCRIPTION": ("JIRA_DESCRIPTION", "Regenerate from the new PRD and review evidence.", "01-delivery/Jira_Description.md"),
        "PROTOTYPE": ("PROTOTYPE", "Regenerate with canonical UI Resource Resolution and resolution binding.", "01-delivery/Prototype.html"),
        "PROTOTYPE_MANIFEST": ("PROTOTYPE_MANIFEST", "Rebuild bindings and hashes from the new Prototype.", "01-delivery/prototype-manifest.json"),
        "RUNTIME_EVIDENCE": ("RUNTIME_EVIDENCE", "Run a fresh real-browser regression against the new Prototype hash.", ".agents/quality/prototype-runtime.json"),
        "UI_RESOURCE_RESOLUTION": ("UI_RESOURCE_RESOLUTION", "Resolve selection against the approved specification and UI registry.", "01-delivery/.delivery/ui-resource-resolution.json"),
    }
    result: list[dict[str, str]] = []
    for artifact in artifacts:
        if artifact in mapping:
            name, reason, relative = mapping[artifact]
        else:
            name, reason, relative = artifact, "Regenerate because the specification baseline changed.", f"01-delivery/.delivery/{artifact.lower()}.json"
        result.append({
            "artifact": name,
            "reason": reason,
            "outputPath": str((root / relative).resolve()),
        })
    if not result:
        result.append({
            "artifact": "ARTIFACT_REVISION",
            "reason": "A new revision is required for the changed specification baseline.",
            "outputPath": str((root / "01-delivery").resolve()),
        })
    return result


def migration_id(source: Path, target_revision: str, decision: dict[str, Any]) -> str:
    material = {
        "source": str(source.resolve()),
        "target": target_revision,
        "decisionId": decision.get("decisionId"),
        "evidenceFingerprint": ((decision.get("source") or {}).get("evidenceFingerprint")),
    }
    return "SMP-" + hashlib.sha256(json.dumps(material, sort_keys=True).encode("utf-8")).hexdigest()[:16].upper()


def build_package(
    delivery_root: Path,
    governance_path: Path,
    decision_path: Path,
    artifact_manifest_path: Path | None,
    target_revision: str,
    artifact_profile: str,
    out_dir: Path,
    force: bool,
) -> tuple[dict[str, Any], Path]:
    delivery_root = delivery_root.resolve()
    governance_path = governance_path.resolve()
    decision_path = decision_path.resolve()
    out_dir = out_dir.resolve()
    package_path = out_dir / "migration-package.json"
    if package_path.exists() and not force:
        raise ValueError(f"migration package already exists: {package_path}")

    governance = load(governance_path, {}) or {}
    governance_errors = schema_errors(governance, "spec-governance-report.schema.json") if governance else ["GOVERNANCE_REPORT_MISSING"]
    decision = load(decision_path, {}) or {}
    decision_errors = validate_decision(decision) if decision else ["DECISION_MISSING"]

    source_revision = str(governance.get("artifactRevision") or "")
    if not source_revision:
        source_revision = str((load(delivery_root / "PACKAGE_MANIFEST.json", {}) or {}).get("revision") or "UNKNOWN")
    if source_revision == target_revision:
        raise ValueError("target revision must differ from the source revision")

    manifest_path = discover_manifest(delivery_root, artifact_manifest_path)
    manifest = load(manifest_path, {}) if manifest_path else None
    historical = historical_artifacts(delivery_root, manifest)
    manifest_digest = sha256(manifest_path) if manifest_path and manifest_path.is_file() else "0" * 64
    manifest_count = len(manifest_entries(manifest)) if manifest else 0

    workspace = out_dir / "workspace"
    delivery_dir = workspace / "01-delivery"
    gate_dir = workspace / "01-delivery" / ".delivery" / "gate-results" / target_revision
    evidence_dir = workspace / ".agents" / "evidence"
    for directory in (delivery_dir, gate_dir, evidence_dir):
        directory.mkdir(parents=True, exist_ok=True)

    decision_status = str(decision.get("status") or "MISSING")
    selected_option = ((decision.get("approval") or {}).get("selectedOption") if decision else None)
    if decision_errors:
        status = "BLOCKED"
        execution_ready = False
    elif decision_status == "APPROVED":
        status = "READY_FOR_EXECUTION"
        execution_ready = True
    elif decision_status == "PENDING":
        status = "WAITING_FOR_DECISION"
        execution_ready = False
    else:
        status = "BLOCKED"
        execution_ready = False

    impact = governance.get("impact") or {}
    affected = list(impact.get("affectedArtifacts") or [])
    gates = list(impact.get("gatesToRerun") or [])
    if not gates:
        gates = ["R0", "G1", "O1", "U1", "U2", "QA", "Q1"] if artifact_profile != "PRD_ONLY" else ["R0", "G1", "O1", "QA", "Q1"]
    regeneration = regeneration_items(affected, workspace, target_revision)
    package = {
        "schemaVersion": 1,
        "migrationId": migration_id(delivery_root, target_revision, decision),
        "status": status,
        "executionReady": execution_ready,
        "releaseEligible": False,
        "sourceDelivery": str(delivery_root),
        "sourceRevision": source_revision,
        "targetRevision": target_revision,
        "artifactProfile": artifact_profile,
        "decision": {
            "path": str(decision_path),
            "sha256": sha256(decision_path) if decision_path.is_file() else "0" * 64,
            "status": decision_status,
            "selectedOption": selected_option,
        },
        "governance": {
            "path": str(governance_path),
            "sha256": sha256(governance_path) if governance_path.is_file() else "0" * 64,
            "status": governance.get("status", "BLOCKED"),
            "validationProfile": governance.get("validationProfile", "SPEC_SOURCE_UNVERIFIED"),
            "productionEligible": bool(governance.get("productionEligible")),
        },
        "artifactManifest": {
            "path": str(manifest_path) if manifest_path else "UNRESOLVED",
            "sha256": manifest_digest,
            "artifactCount": manifest_count,
            "selectionRule": "authoritative artifacts only; full package represented by manifest hash",
        },
        "historicalArtifacts": historical,
        "regeneration": regeneration,
        "gates": [{"gateId": gate, "required": True} for gate in gates],
        "workspace": {
            "root": str(workspace),
            "deliveryDir": str(delivery_dir),
            "gateDir": str(gate_dir),
            "evidenceDir": str(evidence_dir),
        },
        "exclusions": [
            "DO_NOT_COPY_OLD_FINAL_SEAL",
            "DO_NOT_INHERIT_EXTERNAL_G1_OR_QA_PASS",
            "DO_NOT_REUSE_OLD_PROTOTYPE_HASH",
            "DO_NOT_USE_LEGACY_UI_PACK_LOCK_AS_CANONICAL_EVIDENCE",
            "DO_NOT_WRITE_BACK_TO_SOURCE_DELIVERY",
        ],
        "createdAt": now(),
    }
    errors = schema_errors(package, "spec-migration-package.schema.json")
    if errors:
        raise ValueError("; ".join(errors))

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "HISTORICAL_EVIDENCE.json").write_text(json.dumps({
        "schemaVersion": 1,
        "sourceDelivery": str(delivery_root),
        "sourceRevision": source_revision,
        "artifacts": historical,
        "createdAt": now(),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    (workspace / "README.md").write_text(
        "# Migration Workspace\n\n"
        "This directory contains no reusable product artifacts. Regenerate every item listed in MIGRATION_PLAN.md.\n\n"
        "Rules:\n\n"
        "- Do not copy the old Final Seal.\n"
        "- Do not inherit an external G1 or QA PASS.\n"
        "- Do not reuse the old Prototype hash.\n"
        "- Do not use the legacy ui-pack lock as canonical UI evidence.\n"
        "- Do not write back to the source delivery.\n",
        encoding="utf-8",
    )
    lines = [
        f"# Specification Migration Plan — {source_revision} → {target_revision}",
        "",
        f"- Status: `{status}`",
        f"- Execution ready: `{str(execution_ready).lower()}`",
        f"- Release eligible: `false`",
        f"- Selected baseline decision: `{selected_option or 'PENDING'}`",
        f"- Source delivery: `{delivery_root}`",
        f"- Target revision: `{target_revision}`",
        "",
        "## Historical evidence",
        "",
    ]
    lines.extend(f"- `{item['path']}` — `{item['sha256']}`" for item in historical)
    lines.extend(["", "## Regenerate", ""])
    lines.extend(f"- `{item['artifact']}` → `{item['outputPath']}` — {item['reason']}" for item in regeneration)
    lines.extend(["", "## Required gates", ""])
    lines.extend(f"- `{item['gateId']}`" for item in package["gates"])
    lines.extend(["", "## Exclusions", ""])
    lines.extend(f"- `{item}`" for item in package["exclusions"])
    lines.extend(["", "## Entry condition", ""])
    if status == "WAITING_FOR_DECISION":
        lines.append("Approve a specification baseline decision before starting migration.")
    elif status == "READY_FOR_EXECUTION":
        lines.append("The baseline decision is approved. Regenerate artifacts and run every required gate; this package itself is not release evidence.")
    else:
        lines.append("Resolve decision or schema errors before starting migration.")
    (out_dir / "MIGRATION_PLAN.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    package_path.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sums = []
    for path in sorted(out_dir.rglob("*")):
        if path.is_file() and path.name != "SHA256SUMS":
            sums.append(f"{sha256(path)}  {path.relative_to(out_dir).as_posix()}")
    (out_dir / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    return package, package_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delivery-root", type=Path, required=True)
    parser.add_argument("--governance-report", type=Path, required=True)
    parser.add_argument("--decision", type=Path, required=True)
    parser.add_argument("--artifact-manifest", type=Path)
    parser.add_argument("--target-revision", required=True)
    parser.add_argument("--artifact-profile", choices=["PRD_ONLY", "PRD_PLUS_PROTOTYPE", "EXISTING_PROTOTYPE_REVIEW", "EXTERNAL_UI_BOUNDARY"], required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        package, path = build_package(
            args.delivery_root,
            args.governance_report,
            args.decision,
            args.artifact_manifest,
            args.target_revision,
            args.artifact_profile,
            args.out_dir,
            args.force,
        )
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "error": str(exc)}, ensure_ascii=False))
        return 1
    result = {
        "status": package["status"],
        "executionReady": package["executionReady"],
        "releaseEligible": package["releaseEligible"],
        "migrationId": package["migrationId"],
        "outDir": str(args.out_dir.resolve()),
        "package": str(path),
    }
    print(json.dumps({**result, "document": package} if args.json else result, ensure_ascii=False, indent=2 if args.json else None))
    return 0 if package["status"] != "BLOCKED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
