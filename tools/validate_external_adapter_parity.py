#!/usr/bin/env python3
"""Verify that an external adapter has real gate semantics, not merely a PASS label."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def schema_errors(value: Any, schema_name: str) -> list[str]:
    schema = schema_load(SCHEMA_DIR / schema_name)
    return schema_validate(value, schema, schema)


def resolve_relative(value: str, base: Path) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (base / path).resolve()


def resolve_contract_path(value: str) -> Path:
    path = resolve_relative(value, ROOT)
    if path.is_file():
        return path
    if value.startswith("schemas/"):
        fallback = (ROOT / "references" / value[len("schemas/"):]).resolve()
        if fallback.is_file():
            return fallback
    return path


def find_adapter(registry: dict[str, Any], adapter_id: str) -> dict[str, Any] | None:
    return next((item for item in registry.get("adapters", []) if item.get("adapterId") == adapter_id), None)


def base_report(adapter_id: str, execution_class: str = "UNCONFIGURED") -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "adapterId": adapter_id,
        "profileId": "UNKNOWN",
        "executionClass": execution_class,
        "status": "UNCONFIGURED",
        "productionEligible": False,
        "tool": {"toolId": adapter_id, "version": "UNKNOWN", "sourceCommit": None},
        "contracts": {"input": {}, "output": {}, "readOnlyBoundary": {}},
        "corpus": {"corpusId": "UNKNOWN", "version": "UNKNOWN", "caseCount": 0},
        "metrics": {"knownBadCount": 0, "knownBadDetected": 0, "knownBadRecall": 0.0, "falsePositiveRate": 0.0, "coverageGapCount": 0},
        "caseResults": [],
        "coverageGap": [],
        "checks": [{"checkId": "ADAPTER.CONFIGURED", "status": "failed", "observed": "UNCONFIGURED", "expected": "enabled adapter with command"}],
        "failures": ["ADAPTER_UNCONFIGURED"],
        "rawOutputDir": "",
        "checkedAt": now(),
    }


def parse_observed(parsed: Any) -> tuple[str | None, set[str], set[str], set[str], set[str], list[str]]:
    errors: list[str] = []
    if not isinstance(parsed, dict):
        return None, set(), set(), set(), set(), ["OUTPUT_NOT_JSON_OBJECT"]
    raw_verdict = parsed.get("verdict") or parsed.get("status")
    mapping = {
        "PASS": "PASS",
        "READY": "PASS",
        "SUCCESS": "PASS",
        "NEEDS_FIX": "NEEDS_FIX",
        "NEED_FIX": "NEEDS_FIX",
        "REJECTED": "REJECTED",
        "FAILED": "REJECTED",
        "ENVIRONMENT_BLOCKED": "ENVIRONMENT_BLOCKED",
        "BLOCKED": "ENVIRONMENT_BLOCKED",
    }
    verdict = mapping.get(str(raw_verdict or "").upper())
    if verdict is None:
        errors.append(f"UNKNOWN_OBSERVED_VERDICT: {raw_verdict!r}")
    finding_ids: set[str] = set()
    observed_rule_ids: set[str] = set()
    blocking_ids: set[str] = set()
    not_applicable: set[str] = set()
    for item in parsed.get("findings") or []:
        if not isinstance(item, dict):
            continue
        finding_id = str(item.get("findingId") or item.get("id") or "")
        if finding_id:
            finding_ids.add(finding_id)
            if str(item.get("severity") or "").upper() == "BLOCKING":
                blocking_ids.add(finding_id)
        rule_id = item.get("ruleId")
        if rule_id:
            observed_rule_ids.add(str(rule_id))
    for item in parsed.get("ruleResults") or []:
        if not isinstance(item, dict) or not item.get("ruleId"):
            continue
        rule_id = str(item["ruleId"])
        status = str(item.get("status") or "").upper()
        if status == "NOT_APPLICABLE":
            not_applicable.add(rule_id)
        else:
            observed_rule_ids.add(rule_id)
    rules = parsed.get("rules")
    if isinstance(rules, list):
        for item in rules:
            if isinstance(item, dict) and item.get("ruleId"):
                status = str(item.get("status") or "").upper()
                rule_id = str(item["ruleId"])
                if status == "NOT_APPLICABLE":
                    not_applicable.add(rule_id)
                else:
                    observed_rule_ids.add(rule_id)
    for rule_id in parsed.get("notApplicableRuleIds") or []:
        not_applicable.add(str(rule_id))
    return verdict, finding_ids, observed_rule_ids, blocking_ids, not_applicable, errors


def run_case(
    case: dict[str, Any],
    corpus_dir: Path,
    adapter: dict[str, Any],
    profile: dict[str, Any],
    raw_dir: Path,
    timeout: float,
) -> dict[str, Any]:
    case_id = case["caseId"]
    case_path = resolve_relative(case["inputPath"], corpus_dir)
    case_raw = raw_dir / case_id
    case_raw.mkdir(parents=True, exist_ok=True)
    stdout_path = case_raw / "stdout.raw"
    stderr_path = case_raw / "stderr.raw"
    errors: list[str] = []
    if not case_path.is_file():
        return {
            "caseId": case_id, "category": case["category"], "status": "ERROR",
            "expectedVerdict": case["expected"]["verdict"], "observedVerdict": None,
            "missingFindingIds": list(case["expected"]["findingIds"]),
            "missingRuleIds": list(case["expected"]["ruleIds"]),
            "falsePositiveFindingIds": [], "errors": [f"INPUT_MISSING: {case_path}"],
            "stdoutPath": str(stdout_path), "stderrPath": str(stderr_path),
        }
    replacements = {
        "{case}": str(case_path),
        "{casePath}": str(case_path),
        "{caseId}": case_id,
        "{gateType}": str(case["gateType"]),
        "{rawOutputDir}": str(case_raw),
        "{repoRoot}": str(ROOT),
    }
    command = []
    for part in adapter.get("command") or []:
        value = str(part)
        for token, replacement in replacements.items():
            value = value.replace(token, replacement)
        command.append(value)
    env = dict(os.environ)
    env.update({
        "EXTERNAL_PARITY_CASE_ID": case_id,
        "EXTERNAL_PARITY_CASE_PATH": str(case_path),
        "EXTERNAL_PARITY_GATE_TYPE": str(case["gateType"]),
        "EXTERNAL_PARITY_RAW_DIR": str(case_raw),
    })
    try:
        process = subprocess.run(command, text=True, capture_output=True, timeout=timeout, env=env, check=False)
        stdout_path.write_text(process.stdout, encoding="utf-8")
        stderr_path.write_text(process.stderr, encoding="utf-8")
        try:
            parsed = json.loads(process.stdout) if process.stdout.strip() else None
        except json.JSONDecodeError:
            parsed = None
        verdict, finding_ids, observed_rules, blocking_ids, not_applicable, parse_errors = parse_observed(parsed)
        errors.extend(parse_errors)
        if process.returncode != 0:
            errors.append(f"EXIT_CODE: {process.returncode}")
        expected = case["expected"]
        expected_findings = set(expected["findingIds"])
        expected_rules = set(expected["ruleIds"])
        missing_findings = sorted(expected_findings - finding_ids)
        missing_rules = sorted(expected_rules - observed_rules)
        if verdict != expected["verdict"]:
            errors.append(f"VERDICT_MISMATCH: expected {expected['verdict']}, observed {verdict}")
        if missing_findings:
            errors.append("MISSING_FINDINGS: " + ",".join(missing_findings))
        if missing_rules:
            errors.append("MISSING_RULES: " + ",".join(missing_rules))
        if case["category"] == "CONTROL_PASS":
            unexpected = sorted(f for f in finding_ids if f not in expected_findings)
            if blocking_ids:
                unexpected = sorted(set(unexpected) | blocking_ids)
            if verdict != "PASS" or blocking_ids:
                errors.append("CONTROL_PASS_FALSE_POSITIVE")
            if unexpected:
                errors.append("CONTROL_PASS_UNEXPECTED_FINDINGS: " + ",".join(unexpected))
        else:
            unexpected = []
            if verdict == "PASS":
                errors.append("KNOWN_BAD_MISSED_AS_PASS")
        if isinstance(parsed, dict) and isinstance(parsed.get("tool"), dict):
            actual_tool = parsed["tool"]
            expected_tool = profile["tool"]
            for key in ("toolId", "version", "sourceCommit"):
                if expected_tool.get(key) and actual_tool.get(key) and str(actual_tool.get(key)) != str(expected_tool.get(key)):
                    errors.append(f"TOOL_IDENTITY_MISMATCH: {key}")
        coverage = []
        for rule_id in sorted(expected_rules):
            if rule_id not in observed_rules:
                coverage.append({
                    "caseId": case_id,
                    "ruleId": rule_id,
                    "reason": "INCORRECTLY_NOT_APPLICABLE" if rule_id in not_applicable else "NOT_OBSERVED",
                })
        return {
            "caseId": case_id,
            "category": case["category"],
            "status": "PASS" if not errors else "FAIL",
            "expectedVerdict": expected["verdict"],
            "observedVerdict": verdict,
            "missingFindingIds": missing_findings,
            "missingRuleIds": missing_rules,
            "falsePositiveFindingIds": unexpected,
            "errors": errors,
            "stdoutPath": str(stdout_path),
            "stderrPath": str(stderr_path),
            "_coverage": coverage,
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        stdout_path.write_text("", encoding="utf-8")
        stderr_path.write_text(str(exc), encoding="utf-8")
        return {
            "caseId": case_id, "category": case["category"], "status": "ERROR",
            "expectedVerdict": case["expected"]["verdict"], "observedVerdict": None,
            "missingFindingIds": list(case["expected"]["findingIds"]),
            "missingRuleIds": list(case["expected"]["ruleIds"]),
            "falsePositiveFindingIds": [], "errors": [str(exc)],
            "stdoutPath": str(stdout_path), "stderrPath": str(stderr_path), "_coverage": [],
        }


def validate(adapter_id: str, adapter_config: Path, output_dir: Path, timeout_override: float | None = None) -> dict[str, Any]:
    registry = load(adapter_config.resolve(), {}) or {}
    adapter = find_adapter(registry, adapter_id)
    report = base_report(adapter_id)
    raw_dir = (output_dir.resolve() / "raw")
    raw_dir.mkdir(parents=True, exist_ok=True)
    report["rawOutputDir"] = str(raw_dir)
    if adapter is None:
        report["failures"] = ["ADAPTER_NOT_FOUND"]
        return report
    if not adapter.get("enabled") or adapter.get("status") != "CONFIGURED" or not adapter.get("command"):
        report["tool"] = {
            "toolId": str(adapter.get("adapterId") or adapter_id),
            "version": str(adapter.get("toolVersion") or "UNKNOWN"),
            "sourceCommit": adapter.get("toolCommit"),
        }
        report["failures"] = ["ADAPTER_UNCONFIGURED"]
        return report
    profile_path = Path(str(adapter.get("profilePath") or ""))
    if not profile_path.is_absolute():
        profile_path = (adapter_config.resolve().parent / profile_path).resolve()
    profile = load(profile_path, None)
    if profile is None:
        report["status"] = "FAILED"
        report["failures"] = ["PROFILE_MISSING"]
        return report
    profile_schema_errors = schema_errors(profile, "external-adapter-profile.schema.json")
    if profile_schema_errors:
        report["profileId"] = str(profile.get("profileId") or "UNKNOWN")
        report["status"] = "FAILED"
        report["failures"] = [f"PROFILE_SCHEMA: {item}" for item in profile_schema_errors]
        return report
    if profile.get("adapterId") != adapter_id:
        report["status"] = "FAILED"
        report["failures"] = ["PROFILE_ADAPTER_MISMATCH"]
        return report
    execution_class = profile["executionClass"]
    report["executionClass"] = execution_class
    report["profileId"] = profile["profileId"]
    report["tool"] = dict(profile["tool"])
    checks: list[dict[str, Any]] = []
    failures: list[str] = []

    def add(check_id: str, ok: bool, observed: Any, expected: str, skipped: bool = False) -> None:
        checks.append({"checkId": check_id, "status": "skipped" if skipped else ("passed" if ok else "failed"), "observed": observed, "expected": expected})
        if not ok and not skipped:
            failures.append(check_id)

    if execution_class == "UNCONFIGURED":
        report["status"] = "UNCONFIGURED"
        report["checks"] = [{"checkId": "ADAPTER.EXECUTION_CLASS", "status": "failed", "observed": "UNCONFIGURED", "expected": "EXTERNAL_REAL or LOCAL_FIXTURE"}]
        report["failures"] = ["ADAPTER_UNCONFIGURED"]
        return report

    tool_ok = bool(profile["tool"].get("toolId") and profile["tool"].get("version") and profile["tool"].get("sourceCommit"))
    add("ADAPTER.TOOL_IDENTITY", tool_ok, profile["tool"], "toolId, version and sourceCommit are pinned")
    registry_version_ok = str(adapter.get("toolVersion") or "") == str(profile["tool"].get("version") or "")
    add("ADAPTER.REGISTRY_VERSION_MATCH", registry_version_ok, {"registry": adapter.get("toolVersion"), "profile": profile["tool"].get("version")}, "registry and profile versions match")

    contract_reports = {}
    for profile_key, report_key in (("inputContract", "input"), ("outputContract", "output")):
        contract = profile[profile_key]
        path = resolve_contract_path(str(contract["schemaPath"]))
        exists = path.is_file()
        digest_ok = exists and sha256(path) == contract["schemaSha256"]
        add(f"CONTRACT.{profile_key.upper()}", digest_ok, {"path": str(path), "exists": exists}, "contract schema exists and hash matches")
        contract_reports[report_key] = {"schemaId": contract["schemaId"], "path": str(path), "sha256": sha256(path) if exists else None, "verified": digest_ok}

    boundary = profile["readOnlyBoundary"]
    if execution_class == "EXTERNAL_REAL":
        boundary_path = resolve_relative(str(boundary.get("evidencePath") or ""), profile_path.parent) if boundary.get("evidencePath") else None
        boundary_ok = (
            boundary.get("declared") is True
            and boundary.get("enforcement") in {"HARNESS_WRAPPER", "CONTAINER"}
            and boundary_path is not None
            and boundary_path.is_file()
            and sha256(boundary_path) == boundary.get("evidenceSha256")
        )
        add("BOUNDARY.READ_ONLY_ENFORCED", boundary_ok, {"enforcement": boundary.get("enforcement"), "evidencePath": str(boundary_path) if boundary_path else None}, "enforced read-only boundary with hash-bound evidence")
    else:
        add("BOUNDARY.READ_ONLY_ENFORCED", False, boundary, "fixture cannot prove production read-only isolation", skipped=True)
    contract_reports["readOnlyBoundary"] = {"declared": boundary.get("declared"), "enforcement": boundary.get("enforcement"), "verified": execution_class == "EXTERNAL_REAL" and "BOUNDARY.READ_ONLY_ENFORCED" not in failures}

    corpus_path = resolve_relative(str(profile["parity"]["corpusPath"]), profile_path.parent)
    corpus = load(corpus_path, None)
    corpus_schema_errors = schema_errors(corpus, "external-parity-corpus.schema.json") if corpus else ["CORPUS_MISSING"]
    add("CORPUS.SCHEMA", not corpus_schema_errors, corpus_schema_errors or {"corpusId": corpus.get("corpusId"), "caseCount": len(corpus.get("cases", []))}, "parity corpus is schema-valid")
    if corpus_schema_errors:
        report.update({"contracts": contract_reports, "checks": checks, "failures": failures, "status": "FAILED"})
        return report

    gate_coverage = set(case["gateType"] for case in corpus["cases"])
    expected_gates = set(profile["gateTypes"])
    add("CORPUS.GATE_COVERAGE", expected_gates.issubset(gate_coverage), {"expected": sorted(expected_gates), "observed": sorted(gate_coverage)}, "every declared gate type has at least one corpus case")

    timeout = float(timeout_override if timeout_override is not None else adapter.get("timeoutSeconds") or 300)
    results = []
    coverage_gap = []
    for case in corpus["cases"]:
        result = run_case(case, corpus_path.parent, adapter, profile, raw_dir, timeout)
        coverage_gap.extend(result.pop("_coverage", []))
        results.append(result)

    known_bad = [item for item in results if item["category"] == "KNOWN_BAD"]
    controls = [item for item in results if item["category"] == "CONTROL_PASS"]
    detected = sum(1 for item in known_bad if item["status"] == "PASS" and item["observedVerdict"] in {"NEEDS_FIX", "REJECTED"} and not item["missingFindingIds"] and not item["missingRuleIds"])
    recall = 1.0 if not known_bad else detected / len(known_bad)
    false_positives = sum(1 for item in controls if item["status"] != "PASS")
    false_positive_rate = 0.0 if not controls else false_positives / len(controls)
    minimum_recall = float(profile["parity"]["minimumKnownBadRecall"])
    maximum_fp = float(profile["parity"]["maximumFalsePositiveRate"])
    add("PARITY.KNOWN_BAD_RECALL", recall >= minimum_recall, {"recall": recall, "detected": detected, "total": len(known_bad)}, f">={minimum_recall}")
    add("PARITY.FALSE_POSITIVE_RATE", false_positive_rate <= maximum_fp, {"rate": false_positive_rate, "falsePositives": false_positives, "controls": len(controls)}, f"<={maximum_fp}")
    if profile["parity"].get("requireRuleLevelComparison"):
        add("PARITY.RULE_COVERAGE", not coverage_gap, coverage_gap, "coverage gap = 0")
    else:
        add("PARITY.RULE_COVERAGE", True, coverage_gap, "rule-level comparison not required", skipped=True)
    add("PARITY.CASE_EXECUTION", all(item["status"] == "PASS" for item in results), {item["caseId"]: item["status"] for item in results}, "all parity cases pass")

    configured = execution_class == "EXTERNAL_REAL"
    status = "CONFIGURED_AND_VERIFIED" if configured and not failures else ("FIXTURE_VERIFIED" if execution_class == "LOCAL_FIXTURE" and not failures else "FAILED")
    report.update({
        "status": status,
        "productionEligible": status == "CONFIGURED_AND_VERIFIED",
        "contracts": contract_reports,
        "corpus": {"corpusId": corpus["corpusId"], "version": corpus["version"], "caseCount": len(corpus["cases"])},
        "metrics": {"knownBadCount": len(known_bad), "knownBadDetected": detected, "knownBadRecall": recall, "falsePositiveRate": false_positive_rate, "coverageGapCount": len(coverage_gap)},
        "caseResults": results,
        "coverageGap": coverage_gap,
        "checks": checks,
        "failures": failures,
    })
    schema_report_errors = schema_errors(report, "external-adapter-parity-report.schema.json")
    if schema_report_errors:
        report["status"] = "FAILED"
        report["productionEligible"] = False
        report["failures"] = list(dict.fromkeys(report["failures"] + [f"REPORT_SCHEMA: {item}" for item in schema_report_errors]))
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter-config", type=Path, required=True)
    parser.add_argument("--adapter-id", required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--timeout", type=float)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = validate(args.adapter_id, args.adapter_config, args.out_dir, args.timeout)
    report_path = args.out_dir.resolve() / "external-adapter-parity-report.json"
    save(report_path, report)
    result = {
        "status": report["status"],
        "productionEligible": report["productionEligible"],
        "adapterId": report["adapterId"],
        "executionClass": report["executionClass"],
        "metrics": report["metrics"],
        "failures": report["failures"],
        "report": str(report_path),
    }
    print(json.dumps({**result, "document": report} if args.json else result, ensure_ascii=False, indent=2 if args.json else None))
    return 0 if report["status"] in {"CONFIGURED_AND_VERIFIED", "FIXTURE_VERIFIED"} else 2 if report["status"] == "UNCONFIGURED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
