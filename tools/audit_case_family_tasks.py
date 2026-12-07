#!/usr/bin/env python3
"""Audit a Case Family task package and optionally emit a manual approval ledger."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def validate(value: Any, schema_name: str) -> list[str]:
    schema = schema_load(SCHEMA_DIR / schema_name)
    return schema_validate(value, schema, schema)


def stable_id(prefix: str, value: Any) -> str:
    digest = hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16].upper()
    return f"{prefix}-{digest}"


def resolve(base: Path, value: str) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (base / path).resolve()


def read_tasks(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def ledger_template(task_set_path: Path, task_set: dict[str, Any], tasks: list[dict[str, Any]]) -> dict[str, Any]:
    families = []
    for family in task_set["sourceFamilies"]:
        family_tasks = [task["taskId"] for task in tasks if task["familyId"] == family["familyId"]]
        families.append({
            "familyId": family["familyId"],
            "split": family["split"],
            "aliases": family["aliases"],
            "taskIds": family_tasks,
            "sanitizationStatus": "PENDING",
            "reviewStatus": "PENDING",
            "reviewer": None,
            "reviewedAt": None,
            "evidenceRefs": [],
            "notes": "",
        })
    return {
        "schemaVersion": 1,
        "ledgerId": "CF-APPROVAL-" + task_set["taskSetId"].removeprefix("CF-TASKSET-"),
        "taskSetId": task_set["taskSetId"],
        "taskSetSha256": sha(task_set_path),
        "status": "PENDING_MANUAL_APPROVAL",
        "policy": {
            "caseFamilyAtomic": True,
            "sanitizationRequired": True,
            "humanApprovalRequired": True,
            "trainingActivationRequiresAllFamilies": True,
        },
        "families": families,
        "trainingEligible": False,
        "createdAt": now(),
    }


def audit(task_set_path: Path, ledger_path: Path | None, regression_config_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    base = task_set_path.parent
    checks: list[dict[str, Any]] = []

    def add(check_id: str, ok: bool, observed: str, expected: str, refs: list[str]) -> None:
        checks.append({
            "checkId": check_id,
            "status": "passed" if ok else "failed",
            "observed": observed,
            "expected": expected,
            "evidenceRefs": refs or [str(task_set_path)],
        })

    task_set = load_json(task_set_path)
    schema_errors = validate(task_set, "case-family-task-set.schema.json")
    add("TASKSET.SCHEMA", not schema_errors, "; ".join(schema_errors) or "schema valid", "task set matches case-family-task-set schema", [str(task_set_path)])

    tasks: list[dict[str, Any]] = []
    file_errors: list[str] = []
    for item in task_set.get("taskFiles", []):
        path = resolve(base, item["path"])
        if not path.is_file():
            file_errors.append(f"missing {item['path']}")
            continue
        if sha(path) != item["sha256"]:
            file_errors.append(f"hash drift {item['path']}")
            continue
        try:
            rows = read_tasks(path)
        except (OSError, json.JSONDecodeError) as exc:
            file_errors.append(f"cannot read {item['path']}: {exc}")
            continue
        if len(rows) != item["count"]:
            file_errors.append(f"count mismatch {item['path']}")
        for row in rows:
            row_errors = validate(row, "case-family-task.schema.json")
            if row_errors:
                file_errors.append(f"{row.get('taskId', 'unknown')}: {'; '.join(row_errors)}")
            if row.get("taskType") != item["taskType"]:
                file_errors.append(f"{row.get('taskId', 'unknown')}: taskType does not match file")
            tasks.append(row)
    add("TASKFILES.HASH_SCHEMA_COUNT", not file_errors, "; ".join(file_errors) or f"{len(tasks)} tasks valid", "task files exist, hashes and counts match, and every task satisfies its schema", [str(base / item["path"]) for item in task_set.get("taskFiles", [])])

    actual_ids = [task.get("taskId") for task in tasks]
    id_ok = len(actual_ids) == len(set(actual_ids)) and set(actual_ids) == set(task_set.get("taskIds", []))
    add("TASKSET.TASK_IDS", id_ok, f"manifest={len(task_set.get('taskIds', []))}, fileRows={len(actual_ids)}, unique={len(set(actual_ids))}", "manifest taskIds equal unique task IDs in task files", [str(task_set_path)])

    actual_counts = Counter(task.get("taskType") for task in tasks)
    count_ok = (
        task_set.get("counts", {}).get("tasks") == len(tasks)
        and task_set.get("counts", {}).get("review") == actual_counts.get("REVIEW", 0)
        and task_set.get("counts", {}).get("repair") == actual_counts.get("REPAIR", 0)
        and task_set.get("counts", {}).get("evaluation") == actual_counts.get("EVALUATION", 0)
        and task_set.get("counts", {}).get("families") == len(task_set.get("sourceFamilies", []))
    )
    add("TASKSET.COUNTS", count_ok, f"manifest={task_set.get('counts')}, actual={dict(actual_counts)}", "manifest counts equal file contents", [str(task_set_path)])

    source_errors: list[str] = []
    source_family_ids: set[str] = set()
    for family in task_set.get("sourceFamilies", []):
        source_family_ids.add(family["familyId"])
        path = resolve(base, family["path"])
        if not path.is_file():
            source_errors.append(f"missing {family['familyId']}")
        elif sha(path) != family["sha256"]:
            source_errors.append(f"hash drift {family['familyId']}")
    add("SOURCE_FAMILIES.HASH", not source_errors, "; ".join(source_errors) or f"{len(source_family_ids)} families bound", "all source family files exist and match recorded SHA-256", [item["path"] for item in task_set.get("sourceFamilies", [])])

    split_map = {item["familyId"]: item["split"] for item in task_set.get("sourceFamilies", [])}
    assignment_map = {item["familyId"]: item for item in task_set.get("familySplitPolicy", {}).get("assignments", [])}
    split_errors: list[str] = []
    alias_owner: dict[str, str] = {}
    family_tasks: dict[str, list[str]] = {family_id: [] for family_id in source_family_ids}
    for task in tasks:
        family_id = task.get("familyId")
        if family_id not in source_family_ids:
            split_errors.append(f"{task.get('taskId')}: unknown family")
            continue
        family_tasks[family_id].append(task.get("taskId"))
        if task.get("split") != split_map.get(family_id):
            split_errors.append(f"{task.get('taskId')}: split mismatch")
        if assignment_map.get(family_id, {}).get("split") != split_map.get(family_id):
            split_errors.append(f"{family_id}: split assignment mismatch")
        if set(task.get("provenance", {}).get("sourceAliases", [])) != set(assignment_map.get(family_id, {}).get("aliases", [])):
            split_errors.append(f"{task.get('taskId')}: alias set mismatch")
    for item in task_set.get("sourceFamilies", []):
        for alias in item.get("aliases", []):
            if alias in alias_owner and alias_owner[alias] != item["familyId"]:
                split_errors.append(f"alias leakage: {alias}")
            alias_owner[alias] = item["familyId"]
    for family_id, task_ids in family_tasks.items():
        if not task_ids:
            split_errors.append(f"{family_id}: no tasks")
        if {split_map.get(family_id)} & {"validation", "test"} != {split_map.get(family_id)}:
            split_errors.append(f"{family_id}: invalid split")
    add("SPLIT.FAMILY_ATOMIC", not split_errors, "; ".join(split_errors) or "family-level split and alias ownership valid", "each Case Family has exactly one split and aliases are never shared", [str(task_set_path)])

    regression_config = load_json(regression_config_path)
    rule_map = {rule["ruleId"]: rule for rule in regression_config.get("rules", [])}
    rule_errors: list[str] = []
    for task in tasks:
        for rule_id in task.get("regressionRuleIds", []):
            rule = rule_map.get(rule_id)
            if rule is None:
                rule_errors.append(f"{task.get('taskId')}: unknown rule {rule_id}")
            elif task.get("familyId") not in rule.get("familyIds", []) and "*" not in rule.get("familyIds", []):
                rule_errors.append(f"{task.get('taskId')}: rule {rule_id} not applicable")
    add("REGRESSION.RULES", not rule_errors, "; ".join(rule_errors) or f"{len(rule_map)} rules registered", "every referenced regression rule exists and applies to its family", [str(regression_config_path)])

    hold_errors: list[str] = []
    if task_set.get("status") != "READY_FOR_MANUAL_REVIEW":
        hold_errors.append("task set is not READY_FOR_MANUAL_REVIEW")
    if task_set.get("trainingApproval") != "PENDING_MANUAL_APPROVAL":
        hold_errors.append("task set training approval is not pending")
    for task in tasks:
        if task.get("trainingApproved") is not False or task.get("allowedForTraining") is not False:
            hold_errors.append(f"{task.get('taskId')}: training flag is not false")
        if task.get("sourceApprovalStatus") != "PENDING_MANUAL_APPROVAL":
            hold_errors.append(f"{task.get('taskId')}: source approval is not pending")
    add("TRAINING.HOLD", not hold_errors, "; ".join(hold_errors) or "all tasks remain on training hold", "task package cannot activate training without a separate approved ledger", [str(task_set_path)])

    sums_path = base / "SHA256SUMS"
    sums_errors: list[str] = []
    if not sums_path.is_file():
        sums_errors.append("SHA256SUMS missing")
    else:
        listed: dict[str, str] = {}
        for line in sums_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                digest, relative = line.split("  ", 1)
                listed[relative] = digest
        actual = {
            path.relative_to(base).as_posix(): sha(path)
            for path in base.rglob("*")
            if path.is_file() and path.name != "SHA256SUMS"
        }
        for relative, digest in actual.items():
            if relative not in listed:
                sums_errors.append(f"unlisted {relative}")
            elif listed[relative] != digest:
                sums_errors.append(f"hash drift {relative}")
        sums_errors.extend(f"extra {relative}" for relative in sorted(set(listed) - set(actual)))
    add("PACKAGE.SHA256SUMS", not sums_errors, "; ".join(sums_errors) or "all package files are listed and hash-valid", "SHA256SUMS covers every package file exactly once", [str(sums_path)])

    approval_status = "PENDING_MANUAL_APPROVAL"
    approved = rejected = pending = len(task_set.get("sourceFamilies", []))
    ledger_sha = None
    approval_errors: list[str] = []
    if ledger_path is not None:
        ledger = load_json(ledger_path)
        ledger_errors = validate(ledger, "case-family-approval-ledger.schema.json")
        if ledger_errors:
            approval_errors.extend(ledger_errors)
        if ledger.get("taskSetId") != task_set.get("taskSetId"):
            approval_errors.append("ledger taskSetId mismatch")
        if ledger.get("taskSetSha256") != sha(task_set_path):
            approval_errors.append("ledger taskSetSha256 mismatch")
        ledger_families = {item["familyId"]: item for item in ledger.get("families", [])}
        if set(ledger_families) != source_family_ids:
            approval_errors.append("ledger family set mismatch")
        for item in ledger.get("families", []):
            if item.get("taskIds") != family_tasks.get(item["familyId"], []):
                approval_errors.append(f"{item['familyId']}: ledger taskIds mismatch")
            if item.get("reviewStatus") == "APPROVED":
                if item.get("sanitizationStatus") != "APPROVED":
                    approval_errors.append(f"{item['familyId']}: approved without sanitization")
                if not item.get("reviewer") or not item.get("reviewedAt") or not item.get("evidenceRefs"):
                    approval_errors.append(f"{item['familyId']}: approved record lacks reviewer/time/evidence")
        approved = sum(item.get("reviewStatus") == "APPROVED" for item in ledger.get("families", []))
        rejected = sum(item.get("reviewStatus") == "REJECTED" for item in ledger.get("families", []))
        pending = len(ledger.get("families", [])) - approved - rejected
        if rejected:
            approval_status = "REJECTED"
        elif approved == len(ledger.get("families", [])) and approved > 0:
            approval_status = "APPROVED"
        else:
            approval_status = "PENDING_MANUAL_APPROVAL"
        if ledger.get("status") != approval_status and not (rejected and ledger.get("status") == "PENDING_MANUAL_APPROVAL"):
            approval_errors.append("ledger status is inconsistent with family decisions")
        if ledger.get("trainingEligible") is not False:
            approval_errors.append("task approval ledger cannot activate training; dataset release gate is still required")
        ledger_sha = sha(ledger_path)
    add("APPROVAL.LEDGER", not approval_errors, "; ".join(approval_errors) or f"approval={approval_status}", "approval ledger is bound, internally consistent and does not unlock training early", [str(ledger_path)] if ledger_path else [str(task_set_path)])

    blocking = [check for check in checks if check["status"] == "failed"]
    status = "BLOCKED" if blocking else "PASS"
    payload = {
        "schemaVersion": 1,
        "auditId": stable_id("CF-AUDIT", {"taskSet": sha(task_set_path), "checks": checks, "approval": approval_status}),
        "status": status,
        "taskSet": {
            "path": str(task_set_path),
            "sha256": sha(task_set_path),
            "taskSetId": task_set.get("taskSetId", "UNKNOWN"),
            "status": task_set.get("status", "UNKNOWN"),
        },
        "approval": {
            "status": approval_status,
            "ledgerPath": str(ledger_path) if ledger_path else None,
            "ledgerSha256": ledger_sha,
            "approvedFamilies": approved,
            "rejectedFamilies": rejected,
            "pendingFamilies": pending,
        },
        "counts": {
            "families": len(task_set.get("sourceFamilies", [])),
            "tasks": len(tasks),
            "review": actual_counts.get("REVIEW", 0),
            "repair": actual_counts.get("REPAIR", 0),
            "evaluation": actual_counts.get("EVALUATION", 0),
        },
        "familySplit": {
            "unit": "CASE_FAMILY",
            "aliasLeakagePrevented": not any("alias leakage" in error for error in split_errors),
            "assignments": [
                {
                    "familyId": family_id,
                    "split": split_map[family_id],
                    "aliases": assignment_map.get(family_id, {}).get("aliases", []),
                    "taskIds": family_tasks.get(family_id, []),
                }
                for family_id in sorted(source_family_ids)
            ],
        },
        "checks": checks,
        "blockingCount": len(blocking),
        "trainingEligible": False,
        "checkedAt": now(),
    }
    errors = validate(payload, "case-family-task-audit.schema.json")
    if errors:
        raise ValueError("; ".join(errors))
    template = ledger_template(task_set_path, task_set, tasks)
    return payload, template


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task-set", type=Path, required=True)
    parser.add_argument("--approval-ledger", type=Path)
    parser.add_argument("--regression-config", type=Path, default=ROOT / "config" / "case-family-regression-rules.json")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--emit-ledger-template", type=Path)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    try:
        result, template = audit(args.task_set.resolve(), args.approval_ledger.resolve() if args.approval_ledger else None, args.regression_config.resolve())
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if args.emit_ledger_template:
            args.emit_ledger_template.parent.mkdir(parents=True, exist_ok=True)
            args.emit_ledger_template.write_text(json.dumps(template, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({
            "status": result["status"],
            "auditId": result["auditId"],
            "approval": result["approval"]["status"],
            "blockingCount": result["blockingCount"],
            "trainingEligible": result["trainingEligible"],
            "out": str(args.out.resolve()),
        }, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "PASS" or not args.strict else 1
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "BLOCKED", "errors": [str(exc)]}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
