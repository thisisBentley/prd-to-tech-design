#!/usr/bin/env python3
"""Validate product-prototype purity, behavioral bindings and semantic decisions.

This validator is intentionally independent of the legacy prototype binding
checker. It prevents a product artifact from proving its own requirements via
hidden placeholder markers.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from validate_json_schemas import load as load_schema, validate as validate_schema

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def add_check(checks: list[dict[str, Any]], check_id: str, passed: bool, observed: Any, expected: str, refs: list[str]) -> None:
    checks.append({
        "checkId": check_id,
        "status": "passed" if passed else "failed",
        "observed": observed,
        "expected": expected,
        "evidenceRefs": refs or ["prototype-quality-policy"],
    })


def validate_manifest_schema(manifest: dict[str, Any], policy: dict[str, Any]) -> list[str]:
    if policy.get("requireArtifactRole") or manifest.get("artifactRole"):
        schema_path = SCHEMA_DIR / "product-prototype-manifest.schema.json"
    else:
        schema_path = SCHEMA_DIR / "prototype-manifest.schema.json"
    if not schema_path.exists():
        return [f"missing schema: {schema_path}"]
    schema = load_schema(schema_path)
    return validate_schema(manifest, schema, schema)


def selector_matches(selector: str, html: str) -> bool:
    selector = selector.strip()
    if not selector:
        return False
    data_id = re.fullmatch(r"\[data-ai-id=['\"]?([^'\"\]]+)['\"]?\]", selector)
    if data_id:
        element_id = data_id.group(1)
        return bool(re.search(r"\bdata-ai-id\s*=\s*[\"']" + re.escape(element_id) + r"[\"']", html, re.I))
    if selector.startswith("#"):
        return bool(re.search(r"\bid\s*=\s*[\"']" + re.escape(selector[1:]) + r"[\"']", html, re.I))
    if selector.startswith("."):
        return bool(re.search(r"\bclass\s*=\s*[\"'][^\"']*\b" + re.escape(selector[1:]) + r"\b", html, re.I))
    return selector in html


def remote_runtime_resources(html: str) -> list[str]:
    resources: list[str] = []
    for pattern in (
        r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"'][^>]*>",
        r"<link\b[^>]*\bhref\s*=\s*[\"']([^\"']+)[\"'][^>]*>",
        r"url\(\s*[\"']?(https?://[^)\"']+)",
    ):
        resources.extend(re.findall(pattern, html, re.I))
    return sorted({item for item in resources if re.match(r"^https?://", item, re.I)})


def validate_semantic_ledger(path: Path | None, required_ids: list[str], policy: dict[str, Any]) -> tuple[list[str], dict[str, Any] | None]:
    errors: list[str] = []
    if path is None:
        if policy.get("requireSemanticDecisionLedger"):
            errors.append("semantic decision ledger is required")
        return errors, None
    try:
        ledger = read_json(path)
    except Exception as exc:
        return [f"invalid semantic decision ledger: {exc}"], None
    schema_path = SCHEMA_DIR / "semantic-decision-ledger.schema.json"
    schema = load_schema(schema_path)
    errors.extend(validate_schema(ledger, schema, schema))
    decisions = ledger.get("decisions") or []
    ids = {str(item.get("semanticDecisionId")) for item in decisions if isinstance(item, dict)}
    missing = sorted(set(required_ids) - ids)
    if missing:
        errors.append(f"manifest semanticDecisionIds missing from ledger: {missing}")
    for index, decision in enumerate(decisions):
        if not isinstance(decision, dict):
            continue
        for field in policy.get("requiredDecisionFields") or []:
            if not decision.get(field):
                errors.append(f"decision[{index}] missing {field}")
    return errors, ledger


def validate(prototype: Path, manifest_path: Path, policy_path: Path | None = None, semantic_decisions: Path | None = None, runtime_evidence: Path | None = None, allow_legacy: bool = False) -> dict[str, Any]:
    policy = read_json(policy_path) if policy_path and policy_path.is_file() else read_json(ROOT / "config" / "prototype-quality-policy.json")
    checks: list[dict[str, Any]] = []
    findings: list[str] = []
    warnings: list[str] = []
    refs = [str(prototype), str(manifest_path)]
    manifest: dict[str, Any] = {}
    html = ""
    if not prototype.is_file():
        findings.append(f"prototype missing: {prototype}")
        add_check(checks, "PROTOTYPE.PRESENT", False, str(prototype), "Prototype exists", refs)
        return report(policy, prototype, manifest_path, checks, findings, warnings, {})
    html = prototype.read_text(encoding="utf-8", errors="replace")
    add_check(checks, "PROTOTYPE.PRESENT", True, {"bytes": prototype.stat().st_size}, "Prototype exists", refs)
    try:
        manifest = read_json(manifest_path)
    except Exception as exc:
        findings.append(f"invalid manifest: {exc}")
        add_check(checks, "PROTOTYPE.MANIFEST", False, str(exc), "Manifest is valid JSON", refs)
        return report(policy, prototype, manifest_path, checks, findings, warnings, {})
    schema_errors = validate_manifest_schema(manifest, policy)
    add_check(checks, "PROTOTYPE.MANIFEST_SCHEMA", not schema_errors, schema_errors[:20], "Manifest satisfies the product or legacy schema", refs)
    if schema_errors:
        findings.extend(f"manifest schema: {item}" for item in schema_errors[:20])

    artifact_role = manifest.get("artifactRole")
    role_required = bool(policy.get("requireArtifactRole")) and not allow_legacy
    role_ok = artifact_role == policy.get("productRole")
    add_check(checks, "PROTOTYPE.ARTIFACT_ROLE", role_ok or not role_required, {"artifactRole": artifact_role, "required": role_required}, f"artifactRole={policy.get('productRole')}", refs)
    if role_required and not role_ok:
        findings.append(f"product prototype requires artifactRole={policy.get('productRole')}")

    forbidden_hits = []
    for rule in policy.get("forbiddenHtmlPatterns") or []:
        if re.search(str(rule.get("pattern")), html, re.I):
            forbidden_hits.append(rule.get("id"))
    add_check(checks, "PROTOTYPE.NO_FORBIDDEN_MARKERS", not forbidden_hits, forbidden_hits, "No hidden AC placeholders or machine-local paths", refs)
    findings.extend(f"forbidden prototype marker/pattern: {item}" for item in forbidden_hits)

    test_labels = [label for label in policy.get("testOnlyLabels") or [] if label in html]
    test_markers = [marker for marker in policy.get("testOnlySessionMarkers") or [] if marker in html]
    add_check(checks, "PROTOTYPE.TEST_FIXTURE_SEPARATION", not test_labels and not test_markers, {"labels": test_labels, "markers": test_markers}, "Test-only labels and sessions are not in the product prototype", refs)
    findings.extend(f"test-only prototype content: {item}" for item in test_labels + test_markers)

    session_ids = re.findall(r"\bid:\s*['\"](S-[^'\"]+)['\"]", html)
    max_sessions = int(policy.get("maxProductSessions") or 5)
    add_check(checks, "PROTOTYPE.SESSION_BUDGET", len(session_ids) <= max_sessions, {"sessionCount": len(session_ids), "sessionIds": session_ids[:20]}, f"<= {max_sessions} representative product sessions", refs)
    if len(session_ids) > max_sessions:
        findings.append(f"product prototype has {len(session_ids)} sessions; test fixtures must be externalized")

    active_match = re.search(r"\bactiveSessionId:\s*['\"]([^'\"]+)['\"]", html)
    active_session = active_match.group(1) if active_match else manifest.get("defaultSessionId")
    default_session = manifest.get("defaultSessionId")
    default_ok = bool(default_session) and default_session == active_session and default_session not in (policy.get("testOnlySessionMarkers") or [])
    add_check(checks, "PROTOTYPE.DEFAULT_VIEW", default_ok, {"manifest": default_session, "active": active_session}, "Default view is an explicit non-fixture product session", refs)
    if not default_ok:
        findings.append("default product session is missing or points to a fixture")

    runtime_mode = manifest.get("runtimeMode")
    mode_ok = runtime_mode in (policy.get("allowedRuntimeModes") or [])
    add_check(checks, "PROTOTYPE.RUNTIME_MODE", mode_ok, runtime_mode, "runtimeMode is explicitly declared", refs)
    if not mode_ok:
        findings.append("prototype runtimeMode is missing or invalid")
    remote = remote_runtime_resources(html)
    remote_ok = not remote or runtime_mode == "INTRANET_REMOTE"
    add_check(checks, "PROTOTYPE.RUNTIME_PORTABILITY", remote_ok, {"runtimeMode": runtime_mode, "remoteResources": remote}, "Remote runtime dependencies require INTRANET_REMOTE; SELF_CONTAINED/RELATIVE_ASSETS must not load remote resources", refs)
    if not remote_ok:
        findings.append("remote runtime dependencies are not declared as INTRANET_REMOTE")

    elements = manifest.get("elements") or []
    binding_errors: list[str] = []
    allowed_types = set(policy.get("allowedBindingTypes") or [])
    for element in elements:
        if not isinstance(element, dict):
            binding_errors.append("non-object manifest element")
            continue
        ui_id = str(element.get("uiElementId") or "")
        label = str(element.get("visibleLabel") or "")
        binding_type = element.get("bindingType")
        selector = str(element.get("selector") or "")
        if role_required and not re.match(r"^UI-[A-Za-z0-9_-]+$", ui_id):
            binding_errors.append(f"{ui_id}: product binding must use UI-*")
        if binding_type not in allowed_types:
            binding_errors.append(f"{ui_id}: invalid or missing bindingType")
        if binding_type in {"UI_VISIBLE", "UI_INTERACTION"} and not selector_matches(selector, html):
            binding_errors.append(f"{ui_id}: selector does not resolve to a visible DOM element")
        if binding_type == "UI_INTERACTION":
            for field in ("action", "expectedResult", "evidenceRef"):
                if not element.get(field):
                    binding_errors.append(f"{ui_id}: UI_INTERACTION missing {field}")
        if binding_type in {"DATA_EVIDENCE", "RUNTIME_EVIDENCE", "NON_APPLICABLE"} and not element.get("evidenceRef"):
            binding_errors.append(f"{ui_id}: {binding_type} missing evidenceRef")
        evidence_ref = str(element.get("evidenceRef") or "")
        if evidence_ref and not re.match(r"^(https?://|file://)", evidence_ref):
            if not (manifest_path.parent / evidence_ref).exists():
                binding_errors.append(f"{ui_id}: evidenceRef does not resolve: {evidence_ref}")
        if label.startswith("binding-ac-") or (label and label == ui_id):
            binding_errors.append(f"{ui_id}: visibleLabel is a placeholder, not a user-facing label")
    add_check(checks, "PROTOTYPE.BEHAVIORAL_BINDINGS", not binding_errors, binding_errors[:30], "Every binding resolves to visible/interactive/evidence-backed behavior", refs)
    findings.extend(f"binding: {item}" for item in binding_errors[:30])

    semantic_required_ids = [str(item) for item in manifest.get("semanticDecisionIds") or []]
    semantic_errors, ledger = validate_semantic_ledger(semantic_decisions, semantic_required_ids, policy)
    add_check(checks, "PROTOTYPE.SEMANTIC_DECISION_REGRESSION", not semantic_errors, semantic_errors[:30], "User-confirmed semantic decisions have permanent regression cases", [str(semantic_decisions)] if semantic_decisions else refs)
    findings.extend(f"semantic decision: {item}" for item in semantic_errors[:30])

    if runtime_evidence:
        if not runtime_evidence.is_file():
            add_check(checks, "PROTOTYPE.RUNTIME_EVIDENCE", False, f"missing {runtime_evidence}", "Runtime evidence exists and passes", [str(runtime_evidence)])
            findings.append(f"runtime evidence missing: {runtime_evidence}")
        else:
            try:
                runtime = read_json(runtime_evidence)
                runtime_schema_path = SCHEMA_DIR / "runtime-evidence.schema.json"
                runtime_schema = load_schema(runtime_schema_path)
                runtime_schema_errors = validate_schema(runtime, runtime_schema, runtime_schema)
                hash_ok = runtime.get("prototypeHash") == sha256(prototype)
                clean = not runtime.get("consoleErrors") and not runtime.get("pageErrors") and not runtime.get("requestFailures")
                passed = runtime.get("status") == "PASS" and runtime.get("runtimeEvidenceLevel") == "REAL_BROWSER"
                runtime_ok = not runtime_schema_errors and hash_ok and clean and passed
                add_check(checks, "PROTOTYPE.RUNTIME_EVIDENCE", runtime_ok, {"schemaErrors": runtime_schema_errors[:10], "status": runtime.get("status"), "level": runtime.get("runtimeEvidenceLevel"), "hashMatches": hash_ok, "clean": clean}, "REAL_BROWSER runtime PASS bound to the current prototype hash", [str(runtime_evidence)])
                if not runtime_ok:
                    findings.append("runtime evidence is invalid, stale or not REAL_BROWSER PASS")
                executed = {str(item.get("checkId")) for item in runtime.get("checks") or [] if item.get("status") == "passed"}
                regression_ids = sorted({str(case) for decision in (ledger or {}).get("decisions", []) for case in decision.get("regressionCases") or []})
                missing_runtime = sorted(set(regression_ids) - executed)
                coverage_ok = not missing_runtime
                checks.append({
                    "checkId": "PROTOTYPE.SEMANTIC_RUNTIME_COVERAGE",
                    "status": "passed" if coverage_ok else "warning",
                    "observed": {"executed": sorted(set(regression_ids) & executed), "missing": missing_runtime},
                    "expected": "Every semantic regression case is executed in runtime evidence",
                    "evidenceRefs": [str(runtime_evidence), str(semantic_decisions)] if semantic_decisions else [str(runtime_evidence)],
                })
                if missing_runtime:
                    warnings.append("semantic regression cases pending fixture/runtime execution: " + ", ".join(missing_runtime))
            except Exception as exc:
                add_check(checks, "PROTOTYPE.RUNTIME_EVIDENCE", False, str(exc), "Runtime evidence is valid JSON and passes", [str(runtime_evidence)])
                findings.append(f"runtime evidence invalid: {exc}")

    metrics = {
        "depth": len(html),
        "sessionCount": len(session_ids),
        "dataAiIds": len(re.findall(r"\bdata-ai-id\s*=", html, re.I)),
        "hiddenBindingMarkers": sum(1 for rule in policy.get("forbiddenHtmlPatterns") or [] if rule.get("id") == "HIDDEN_BINDING_MARKER" and re.search(str(rule.get("pattern")), html, re.I)),
        "remoteResourceCount": len(remote),
        "manifestElementCount": len(elements),
        "semanticDecisionCount": len(ledger.get("decisions") or []) if ledger else 0,
        "runtimeEvidence": str(runtime_evidence) if runtime_evidence else None,
    }
    return report(policy, prototype, manifest_path, checks, findings, warnings, metrics, manifest.get("artifactRole"), manifest.get("runtimeMode"))


def report(policy: dict[str, Any], prototype: Path, manifest: Path, checks: list[dict[str, Any]], findings: list[str], warnings: list[str], metrics: dict[str, Any], artifact_role: str | None = None, runtime_mode: str | None = None) -> dict[str, Any]:
    failed = [item for item in checks if item.get("status") == "failed"]
    return {
        "schemaVersion": 1,
        "status": "FAIL" if failed or findings else "PASS",
        "policyId": policy.get("policyId", "PROTOTYPE-QUALITY-V1"),
        "prototype": str(prototype),
        "manifest": str(manifest),
        "artifactRole": artifact_role,
        "runtimeMode": runtime_mode,
        "checks": checks,
        "findings": findings,
        "warnings": warnings,
        "metrics": metrics,
        "checkedAt": now(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prototype", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--semantic-decisions", type=Path)
    parser.add_argument("--runtime-evidence", type=Path)
    parser.add_argument("--allow-legacy", action="store_true", help="Compatibility mode; marks missing product role as non-blocking.")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = validate(args.prototype.resolve(), args.manifest.resolve(), args.policy.resolve() if args.policy else None, args.semantic_decisions.resolve() if args.semantic_decisions else None, args.runtime_evidence.resolve() if args.runtime_evidence else None, args.allow_legacy)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
