#!/usr/bin/env python3
"""Deterministic Capability Adapter v1: check, verify and explain compiled rules."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"
ADAPTER_ID = "capability-adapter"
ADAPTER_VERSION = "1.0.0"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def schema_errors(value: Any, name: str) -> list[str]:
    schema = schema_load(SCHEMA_DIR / name)
    return schema_validate(value, schema, schema)


def expand(value: str, artifact_root: Path, run_root: Path) -> str:
    return value.replace("{artifactRoot}", str(artifact_root)).replace("{runRoot}", str(run_root))


def resolve_path(value: str, artifact_root: Path, run_root: Path) -> Path:
    expanded = Path(expand(value, artifact_root, run_root))
    return expanded if expanded.is_absolute() else (artifact_root / expanded).resolve()


def find_patterns(artifact_root: Path, patterns: list[str]) -> list[Path]:
    found: list[Path] = []
    for pattern in patterns:
        found.extend(path for path in artifact_root.glob(pattern) if path.is_file())
    return sorted(set(found))


def matches(values: list[str] | None, actual: str) -> bool:
    return not values or "*" in values or actual in values


def applicable(rule: dict[str, Any], artifact_profile: str, requirement_types: list[str], prototype_status: str, ui_ownership: str) -> bool:
    conditions = rule["appliesWhen"]
    if not matches(conditions.get("artifactProfiles"), artifact_profile):
        return False
    if not matches(conditions.get("prototypeStatuses"), prototype_status):
        return False
    if not matches(conditions.get("uiOwnerships"), ui_ownership):
        return False
    allowed_types = conditions.get("requirementTypes") or ["*"]
    return "*" in allowed_types or not requirement_types or bool(set(allowed_types) & set(requirement_types))


def json_field(value: Any, dotted: str) -> Any:
    current = value
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def predicate_file_present(params: dict[str, Any], artifact_root: Path, run_root: Path) -> tuple[bool, Any, list[str]]:
    paths = [resolve_path(item, artifact_root, run_root) for item in params.get("files", [])]
    exists = [path.is_file() for path in paths]
    ok = all(exists) if params.get("match", "all") == "all" else any(exists)
    observed = {str(path): path.is_file() for path in paths}
    return ok, observed, [str(path) for path in paths]


def predicate_json_equals(params: dict[str, Any], artifact_root: Path, run_root: Path) -> tuple[bool, Any, list[str]]:
    paths = [resolve_path(item, artifact_root, run_root) for item in params.get("paths", [])]
    observed: dict[str, Any] = {}
    matches: list[bool] = []
    for path in paths:
        if not path.is_file():
            observed[str(path)] = "MISSING"
            matches.append(False)
            continue
        try:
            value = json_field(load(path), params["field"])
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            observed[str(path)] = f"INVALID: {exc}"
            matches.append(False)
            continue
        observed[str(path)] = value
        matches.append(value in params.get("values", []))
    ok = any(matches) if params.get("match", "all") == "any" else bool(paths) and all(matches)
    return ok, observed, [str(path) for path in paths]


def predicate_html_contains_all(params: dict[str, Any], artifact_root: Path, run_root: Path) -> tuple[bool, Any, list[str]]:
    paths = find_patterns(artifact_root, params.get("patterns", []))
    text_sets = params.get("textSets") or [params.get("texts", [])]
    observations: dict[str, Any] = {}
    matched_any = False
    for path in paths:
        text = path.read_text(encoding="utf-8", errors="replace")
        set_results = []
        for required in text_sets:
            absent = [item for item in required if item not in text]
            set_results.append({"missing": absent})
            if not absent:
                matched_any = True
        observations[str(path)] = set_results
    ok = bool(paths) and matched_any
    return ok, {"files": [str(path) for path in paths], "textSets": observations}, [str(path) for path in paths]


def predicate_html_no_remote(params: dict[str, Any], artifact_root: Path, run_root: Path) -> tuple[bool, Any, list[str]]:
    paths = find_patterns(artifact_root, params.get("patterns", []))
    remote: dict[str, list[str]] = {}
    for path in paths:
        text = path.read_text(encoding="utf-8", errors="replace")
        urls = re.findall(r'(?:src|href)=["\'](https?://[^"\']+)', text, re.I)
        if urls:
            remote[str(path)] = sorted(set(urls))
    ok = bool(paths) and not remote
    return ok, {"files": [str(path) for path in paths], "remoteResources": remote}, [str(path) for path in paths]


def predicate_manifest_binding(params: dict[str, Any], artifact_root: Path, run_root: Path) -> tuple[bool, Any, list[str]]:
    prototypes = find_patterns(artifact_root, params.get("prototypePatterns", []))
    manifests = find_patterns(artifact_root, params.get("manifestPatterns", []))
    if len(prototypes) != 1 or len(manifests) != 1:
        return False, {"prototypeCount": len(prototypes), "manifestCount": len(manifests)}, [str(p) for p in prototypes + manifests]
    manifest = load(manifests[0])
    declared = str(manifest.get("prototypeHash") or "")
    actual = sha256(prototypes[0])
    elements = manifest.get("elements") or []
    ok = declared == actual and bool(elements)
    return ok, {"declaredHash": declared, "actualHash": actual, "elementCount": len(elements)}, [str(prototypes[0]), str(manifests[0])]


def predicate_runtime(params: dict[str, Any], artifact_root: Path, run_root: Path) -> tuple[bool, Any, list[str]]:
    paths = [resolve_path(item, artifact_root, run_root) for item in params.get("paths", [])]
    path = next((item for item in paths if item.is_file()), None)
    if path is None:
        return False, {"paths": [str(item) for item in paths]}, [str(item) for item in paths]
    data = load(path)
    level = data.get("runtimeEvidenceLevel") or data.get("executionMode")
    ok = data.get("status") == "PASS" and level in {"REAL_BROWSER", "real-browser"}
    return ok, {"status": data.get("status"), "level": level}, [str(path)]


def predicate_ui_evidence(params: dict[str, Any], artifact_root: Path, run_root: Path) -> tuple[bool, Any, list[str]]:
    paths = [resolve_path(item, artifact_root, run_root) for item in params.get("paths", [])]
    existing = [path for path in paths if path.is_file()]
    ok = bool(existing) if params.get("match", "any") == "any" else len(existing) == len(paths)
    return ok, {str(path): path.is_file() for path in paths}, [str(path) for path in paths]


def predicate_candidate_hashes(params: dict[str, Any], artifact_root: Path, run_root: Path) -> tuple[bool, Any, list[str]]:
    seal_path = resolve_path(params.get("seal", ".delivery/candidate-seal.json"), artifact_root, run_root)
    if not seal_path.is_file():
        return False, {"seal": str(seal_path), "status": "MISSING"}, [str(seal_path)]
    seal = load(seal_path)
    frozen = seal.get("frozenCopy")
    if not frozen:
        return False, {"seal": str(seal_path), "status": "NO_FROZEN_COPY"}, [str(seal_path)]
    frozen_dir = (artifact_root / frozen).resolve()
    mismatches = []
    for relative, expected in sorted((seal.get("artifactHashes") or {}).items()):
        path = frozen_dir / relative
        if not path.is_file():
            mismatches.append({"path": relative, "status": "MISSING"})
        elif sha256(path) != expected:
            mismatches.append({"path": relative, "status": "HASH_DRIFT"})
    ok = bool(seal.get("artifactHashes")) and not mismatches
    return ok, {"frozenCopy": str(frozen_dir), "artifactCount": len(seal.get("artifactHashes") or {}), "mismatches": mismatches}, [str(seal_path), str(frozen_dir)]


def predicate_upstream(params: dict[str, Any], artifact_root: Path, run_root: Path) -> tuple[bool, Any, list[str]]:
    gate_dir = resolve_path(params.get("gateResults", ".delivery/gate-results"), artifact_root, run_root)
    summaries = sorted(gate_dir.glob("*/summary.json")) if gate_dir.is_dir() else []
    if not summaries:
        return False, {"gateDir": str(gate_dir), "summaryCount": 0}, [str(gate_dir)]
    latest = summaries[-1]
    data = load(latest)
    status = data.get("status") or data.get("result")
    passed = data.get("passedGates") or data.get("passed") or []
    results = data.get("results") if isinstance(data.get("results"), dict) else {}
    if not passed and results:
        passed = [gate for gate, result in results.items() if str(result).upper() in {"PASS", "READY", "NOT_APPLICABLE"}]
    status_ok = status == "PASS" or (bool(results) and len(passed) == len(results))
    ok = status_ok and bool(passed)
    return ok, {"summary": str(latest), "status": status, "passedGates": passed, "results": results}, [str(latest)]


def predicate_no_blocking(params: dict[str, Any], artifact_root: Path, run_root: Path) -> tuple[bool, Any, list[str]]:
    gate_dir = resolve_path(params.get("gateResults", ".delivery/gate-results"), artifact_root, run_root)
    files = sorted(gate_dir.rglob("*.json")) if gate_dir.is_dir() else []
    blockers = []
    for path in files:
        try:
            data = load(path)
        except (OSError, json.JSONDecodeError):
            continue
        if int(data.get("blockingCount") or 0) > 0:
            blockers.append({"path": str(path), "blockingCount": data.get("blockingCount")})
        for finding in data.get("findings") or []:
            if isinstance(finding, dict) and finding.get("severity") == "BLOCKING" and str(finding.get("status") or "OPEN") not in {"CLOSED", "RESOLVED"}:
                blockers.append({"path": str(path), "findingId": finding.get("findingId")})
    ok = bool(files) and not blockers
    return ok, {"gateFileCount": len(files), "blockers": blockers}, [str(path) for path in files]


PREDICATES = {
    "FILE_PRESENT": predicate_file_present,
    "JSON_EQUALS": predicate_json_equals,
    "HTML_CONTAINS_ALL": predicate_html_contains_all,
    "HTML_NO_REMOTE_RESOURCES": predicate_html_no_remote,
    "MANIFEST_BINDING": predicate_manifest_binding,
    "RUNTIME_EVIDENCE": predicate_runtime,
    "UI_EVIDENCE_PRESENT": predicate_ui_evidence,
    "CANDIDATE_HASHES": predicate_candidate_hashes,
    "UPSTREAM_GATES_PASS": predicate_upstream,
    "GATE_RESULTS_NO_BLOCKING": predicate_no_blocking,
}


def finding_id(rule_pack_sha: str, rule_id: str, revision: str) -> str:
    return "CAP-" + hashlib.sha256(f"{rule_pack_sha}:{rule_id}:{revision}".encode("utf-8")).hexdigest()[:12]


def finding_severity(rule: dict[str, Any]) -> str:
    return "BLOCKING" if rule["severity"] == "BLOCKING" else "NON_BLOCKING" if rule["severity"] in {"NON_BLOCKING", "ADVISORY"} else "INFO"


def run_check(
    rule_pack_path: Path,
    artifact_root: Path,
    run_root: Path,
    workflow_id: str,
    revision: str,
    artifact_profile: str,
    requirement_types: list[str],
    prototype_status: str,
    ui_ownership: str,
    selected_ids: list[str],
) -> dict[str, Any]:
    rule_pack_path = rule_pack_path.resolve()
    artifact_root = artifact_root.resolve()
    run_root = run_root.resolve()
    pack = load(rule_pack_path)
    errors = schema_errors(pack, "rule-pack.schema.json")
    expected_sha = sha256(rule_pack_path) if rule_pack_path.is_file() else "0" * 64
    if pack.get("contentSha256") and pack.get("contentSha256") != expected_sha:
        # contentSha256 is semantic content, not file hash. The result binds the file hash.
        pass
    if errors:
        raise ValueError("; ".join(errors))
    selected = [rule for rule in pack["rules"] if not selected_ids or rule["ruleId"] in set(selected_ids)]
    if not selected_ids:
        selected = [rule for rule in selected if rule["productionStatus"] == "ACTIVE" and rule["execution"]["kind"] == "DETERMINISTIC" and applicable(rule, artifact_profile, requirement_types, prototype_status, ui_ownership)]
    checks = []
    findings = []
    for rule in selected:
        if not applicable(rule, artifact_profile, requirement_types, prototype_status, ui_ownership):
            checks.append({"ruleId": rule["ruleId"], "status": "not_applicable", "observed": "filters do not match", "expected": rule["passCondition"], "evidenceRefs": [], "findingId": None})
            continue
        if rule["productionStatus"] != "ACTIVE":
            checks.append({"ruleId": rule["ruleId"], "status": "not_applicable", "observed": "LICENSE_BLOCKED", "expected": rule["passCondition"], "evidenceRefs": [rule["source"]["locator"]], "findingId": None})
            continue
        execution = rule["execution"]
        if execution["kind"] != "DETERMINISTIC" or execution["predicate"] not in PREDICATES:
            checks.append({"ruleId": rule["ruleId"], "status": "not_executable", "observed": execution["kind"], "expected": rule["passCondition"], "evidenceRefs": [rule["source"]["locator"]], "findingId": None})
            continue
        ok, observed, refs = PREDICATES[execution["predicate"]](execution.get("params") or {}, artifact_root, run_root)
        fid = None if ok else finding_id(pack["contentSha256"], rule["ruleId"], revision)
        checks.append({"ruleId": rule["ruleId"], "status": "passed" if ok else "failed", "observed": observed, "expected": rule["passCondition"], "evidenceRefs": refs, "findingId": fid})
        if not ok:
            findings.append({
                "findingId": fid,
                "ruleId": rule["ruleId"],
                "severity": finding_severity(rule),
                "title": rule["title"],
                "evidenceRefs": refs or [rule["source"]["locator"]],
                "impact": rule["blockCondition"],
                "closeCondition": rule["closeCondition"],
                "owner": rule["owner"],
                "status": "OPEN",
                "autoFixable": bool((rule.get("execution") or {}).get("params", {}).get("autoFixable", False)),
                "writeScope": list((rule.get("execution") or {}).get("params", {}).get("writeScope", [])),
            })
    failed = sum(1 for item in checks if item["status"] == "failed")
    not_executable = sum(1 for item in checks if item["status"] == "not_executable")
    passed = sum(1 for item in checks if item["status"] == "passed")
    not_applicable = sum(1 for item in checks if item["status"] == "not_applicable")
    status = "FAIL" if failed else ("PARTIAL" if not_executable else ("PASS" if passed else "PARTIAL"))
    result = {
        "schemaVersion": 1,
        "adapterId": ADAPTER_ID,
        "adapterVersion": ADAPTER_VERSION,
        "rulePackId": pack["packId"],
        "rulePackSha256": sha256(rule_pack_path),
        "workflowId": workflow_id,
        "revision": revision,
        "status": status,
        "checks": checks,
        "findings": findings,
        "metrics": {"selected": len(checks), "passed": passed, "failed": failed, "notExecutable": not_executable, "notApplicable": not_applicable, "findings": len(findings)},
        "artifactRoot": str(artifact_root),
        "checkedAt": now(),
    }
    errors = schema_errors(result, "capability-check-result.schema.json")
    if errors:
        raise ValueError("; ".join(errors))
    return result


def run_verify(
    rule_pack_path: Path,
    check_result_path: Path,
    artifact_root: Path,
    run_root: Path,
    artifact_profile: str = "PRD_PLUS_PROTOTYPE",
    requirement_types: list[str] | None = None,
    prototype_status: str = "TRIGGERED",
    ui_ownership: str = "LOCAL",
) -> dict[str, Any]:
    check_result = load(check_result_path)
    errors = schema_errors(check_result, "capability-check-result.schema.json")
    if errors:
        raise ValueError("; ".join(errors))
    if sha256(rule_pack_path.resolve()) != check_result["rulePackSha256"]:
        raise ValueError("rule pack changed since check")
    finding_results = []
    for finding in check_result.get("findings", []):
        rerun = run_check(
            rule_pack_path,
            artifact_root,
            run_root,
            check_result["workflowId"],
            check_result["revision"],
            artifact_profile=artifact_profile,
            requirement_types=list(requirement_types or []),
            prototype_status=prototype_status,
            ui_ownership=ui_ownership,
            selected_ids=[finding["ruleId"]],
        )
        check = rerun["checks"][0]
        status = "CLOSED" if check["status"] == "passed" else "STILL_OPEN" if check["status"] == "failed" else "NOT_REVERIFIABLE"
        finding_results.append({"findingId": finding["findingId"], "ruleId": finding["ruleId"], "status": status, "rerunStatus": check["status"]})
    overall = "PASS" if finding_results and all(item["status"] == "CLOSED" for item in finding_results) else ("PARTIAL" if not finding_results else "FAIL")
    result = {
        "schemaVersion": 1,
        "adapterId": ADAPTER_ID,
        "adapterVersion": ADAPTER_VERSION,
        "rulePackSha256": check_result["rulePackSha256"],
        "checkResult": str(check_result_path.resolve()),
        "status": overall,
        "findingResults": finding_results,
        "checkedAt": now(),
    }
    errors = schema_errors(result, "capability-verify-result.schema.json")
    if errors:
        raise ValueError("; ".join(errors))
    return result


def explain(rule_pack_path: Path, rule_id: str) -> dict[str, Any]:
    pack = load(rule_pack_path)
    errors = schema_errors(pack, "rule-pack.schema.json")
    if errors:
        raise ValueError("; ".join(errors))
    rule = next((item for item in pack["rules"] if item["ruleId"] == rule_id), None)
    if rule is None:
        raise ValueError(f"unknown ruleId: {rule_id}")
    return {"status": "FOUND", "rulePackId": pack["packId"], "rulePackSha256": sha256(rule_pack_path), "rule": rule}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check")
    check.add_argument("--rule-pack", type=Path, required=True)
    check.add_argument("--artifact-root", type=Path, required=True)
    check.add_argument("--run-root", type=Path, required=True)
    check.add_argument("--workflow-id", required=True)
    check.add_argument("--revision", required=True)
    check.add_argument("--artifact-profile", default="PRD_PLUS_PROTOTYPE")
    check.add_argument("--requirement-types", default="")
    check.add_argument("--prototype-status", default="TRIGGERED")
    check.add_argument("--ui-ownership", default="LOCAL")
    check.add_argument("--rule-id", action="append", default=[])
    check.add_argument("--out", type=Path, required=True)
    check.add_argument("--json", action="store_true")

    verify = sub.add_parser("verify")
    verify.add_argument("--rule-pack", type=Path, required=True)
    verify.add_argument("--check-result", type=Path, required=True)
    verify.add_argument("--artifact-root", type=Path, required=True)
    verify.add_argument("--run-root", type=Path, required=True)
    verify.add_argument("--out", type=Path, required=True)
    verify.add_argument("--json", action="store_true")

    explain_parser = sub.add_parser("explain")
    explain_parser.add_argument("--rule-pack", type=Path, required=True)
    explain_parser.add_argument("--rule-id", required=True)
    explain_parser.add_argument("--json", action="store_true")

    args = parser.parse_args()
    try:
        if args.command == "check":
            result = run_check(
                args.rule_pack, args.artifact_root, args.run_root, args.workflow_id, args.revision,
                args.artifact_profile,
                [item.strip() for item in args.requirement_types.split(",") if item.strip()],
                args.prototype_status, args.ui_ownership, args.rule_id,
            )
            save(args.out, result)
            summary = {"status": result["status"], "metrics": result["metrics"], "out": str(args.out.resolve())}
            print(json.dumps({**summary, "document": result} if args.json else summary, ensure_ascii=False, indent=2 if args.json else None))
            return 0 if result["status"] == "PASS" else 1
        if args.command == "verify":
            result = run_verify(args.rule_pack, args.check_result, args.artifact_root, args.run_root)
            save(args.out, result)
            summary = {"status": result["status"], "findings": result["findingResults"], "out": str(args.out.resolve())}
            print(json.dumps({**summary, "document": result} if args.json else summary, ensure_ascii=False, indent=2 if args.json else None))
            return 0 if result["status"] == "PASS" else 1
        result = explain(args.rule_pack, args.rule_id)
        print(json.dumps(result, ensure_ascii=False, indent=2 if args.json else None))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "BLOCKED", "errors": [str(exc)]}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
