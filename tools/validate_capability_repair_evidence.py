#!/usr/bin/env python3
"""Validate a Capability Repair Cycle report before binding it to package evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"
ELIGIBLE_STATUSES = {"NO_REPAIR", "AUTO_REPAIRED"}
INELIGIBLE_STATUSES = {"HUMAN_REQUIRED", "ESCALATED", "FAILED", "BLOCKED"}


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def schema_errors(value: Any, name: str) -> list[str]:
    schema = schema_load(SCHEMA_DIR / name)
    return schema_validate(value, schema, schema)


def resolve_report_path(report_path: Path, value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = report_path.parent / path
    return path.resolve()


def validate_report(report: dict[str, Any], report_path: Path, rule_pack_path: Path) -> list[str]:
    errors = schema_errors(report, "capability-repair-cycle.schema.json")
    if errors:
        return errors
    if not rule_pack_path.is_file():
        return [f"RULE_PACK_MISSING: {rule_pack_path}"]
    try:
        rule_pack = load(rule_pack_path)
    except (OSError, json.JSONDecodeError) as exc:
        return [f"RULE_PACK_INVALID: {exc}"]
    file_sha = sha256(rule_pack_path)
    content_sha = str(rule_pack.get("contentSha256") or "")
    report_content_sha = report.get("rulePackContentSha256")
    if report_content_sha is None:
        errors.append("RULE_PACK_CONTENT_HASH_REQUIRED")
        if report.get("rulePackSha256") != file_sha:
            errors.append("RULE_PACK_FILE_HASH_MISMATCH")
    elif report_content_sha != content_sha:
        errors.append("RULE_PACK_CONTENT_HASH_MISMATCH")
    check_path = resolve_report_path(report_path, str(report.get("checkResult") or ""))
    if not check_path.is_file():
        errors.append(f"CHECK_RESULT_MISSING: {check_path}")
    elif sha256(check_path) != report.get("checkResultSha256"):
        errors.append("CHECK_RESULT_HASH_MISMATCH")

    status = report.get("status")
    if status not in ELIGIBLE_STATUSES | INELIGIBLE_STATUSES:
        errors.append(f"UNKNOWN_STATUS: {status}")
    elif status not in ELIGIBLE_STATUSES:
        errors.append(f"REPAIR_STATUS_NOT_ELIGIBLE: {status}")

    if status == "NO_REPAIR":
        summary = (report.get("repairPlan") or {}).get("summary") or {}
        if report.get("findingsBefore"):
            errors.append("NO_REPAIR_REQUIRES_NO_FINDINGS")
        if report.get("findingsAfter"):
            errors.append("NO_REPAIR_MUST_NOT_HAVE_FINDINGS_AFTER")
        if report.get("rounds"):
            errors.append("NO_REPAIR_MUST_NOT_HAVE_ROUNDS")
        if any(int(summary.get(key) or 0) != 0 for key in ("AUTO_FIX", "ASK_HUMAN", "ESCALATE")):
            errors.append("NO_REPAIR_ROUTE_SUMMARY_NOT_EMPTY")

    if status == "AUTO_REPAIRED":
        rounds = report.get("rounds") or []
        before_ids = {str(item.get("findingId")) for item in report.get("findingsBefore") or [] if item.get("findingId")}
        closed_ids: set[str] = set()
        if not rounds:
            errors.append("AUTO_REPAIRED_REQUIRES_ROUNDS")
        if report.get("findingsAfter"):
            errors.append("AUTO_REPAIRED_MUST_CLOSE_ALL_FINDINGS")
        for index, round_item in enumerate(rounds, start=1):
            prefix = f"ROUND_{index}"
            if round_item.get("checkStatus") != "PASS":
                errors.append(f"{prefix}_CHECK_NOT_PASS")
            if round_item.get("verifyStatus") != "PASS":
                errors.append(f"{prefix}_VERIFY_NOT_PASS")
            if round_item.get("openFindingIds"):
                errors.append(f"{prefix}_OPEN_FINDINGS")
            if not round_item.get("changedArtifacts"):
                errors.append(f"{prefix}_NO_CHANGED_ARTIFACTS")
            closed_ids.update(str(item) for item in round_item.get("closedFindingIds") or [])
        if not before_ids:
            errors.append("AUTO_REPAIRED_REQUIRES_ORIGINAL_FINDINGS")
        if before_ids - closed_ids:
            errors.append("AUTO_REPAIRED_LEFT_ORIGINAL_FINDINGS_OPEN")
    return errors


def evaluate(report_path: Path | None, rule_pack_path: Path, mode: str) -> dict[str, Any]:
    report_path = report_path.resolve() if report_path else None
    rule_pack_path = rule_pack_path.resolve()
    errors: list[str] = []
    report: dict[str, Any] | None = None
    if mode == "off":
        status = "SKIPPED"
    else:
        if report_path is None:
            errors.append("CAPABILITY_REPAIR_REPORT_MISSING")
        elif not report_path.is_file():
            errors.append(f"CAPABILITY_REPAIR_REPORT_NOT_FOUND: {report_path}")
        else:
            try:
                report = load(report_path)
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"CAPABILITY_REPAIR_REPORT_INVALID: {exc}")
            if report is not None:
                errors.extend(validate_report(report, report_path, rule_pack_path))
        eligible = bool(report) and not errors and report.get("status") in ELIGIBLE_STATUSES
        if eligible:
            status = "PASS"
        elif mode == "gate":
            status = "FAIL"
        else:
            status = "WARN"
    return {
        "schemaVersion": 1,
        "checkId": "DELIVERY.CAPABILITY_REPAIR_BINDING",
        "mode": mode,
        "status": status,
        "productionEligible": status == "PASS",
        "reportPath": str(report_path) if report_path else None,
        "reportSha256": sha256(report_path) if report_path and report_path.is_file() else None,
        "reportStatus": (report or {}).get("status"),
        "rulePackSha256": (report or {}).get("rulePackSha256"),
        "rulePackContentSha256": (report or {}).get("rulePackContentSha256"),
        "currentRulePackSha256": sha256(rule_pack_path) if rule_pack_path.is_file() else None,
        "currentRulePackContentSha256": (load(rule_pack_path).get("contentSha256") if rule_pack_path.is_file() else None),
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--rule-pack", type=Path, required=True)
    parser.add_argument("--mode", choices=["off", "advisory", "gate"], required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = evaluate(args.report, args.rule_pack, args.mode)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        result = {
            "schemaVersion": 1,
            "checkId": "DELIVERY.CAPABILITY_REPAIR_BINDING",
            "mode": args.mode,
            "status": "FAIL",
            "productionEligible": False,
            "reportPath": str(args.report.resolve()) if args.report else None,
            "reportSha256": None,
            "reportStatus": None,
            "rulePackSha256": None,
            "rulePackContentSha256": None,
            "currentRulePackSha256": None,
            "currentRulePackContentSha256": None,
            "errors": [str(exc)],
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] in {"PASS", "WARN", "SKIPPED"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
