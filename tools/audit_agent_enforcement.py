#!/usr/bin/env python3
"""Audit Agent Task/Runtime/Result authority and sandbox enforcement as one report."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent_runtime import validate_task
from validate_json_schemas import load as schema_load, validate as schema_validate
from validate_agent_contracts import validate_file

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def finding_id(task_id: str, code: str) -> str:
    return "ENF-" + hashlib.sha256(f"{task_id}:{code}".encode()).hexdigest()[:12]


def audit(run_root: Path, workflow_id: str | None, revision: str | None, charter_path: Path) -> dict[str, Any]:
    root = run_root.resolve()
    charter_path = charter_path.resolve()
    charter = load(charter_path, {})
    charter_errors = schema_validate(charter, schema_load(SCHEMA_DIR / "agent-authority-charter.schema.json"), schema_load(SCHEMA_DIR / "agent-authority-charter.schema.json"))
    task_dir = root / ".agents" / "tasks"
    runtime_dir = root / ".agents" / "runtime"
    tasks = []
    findings = []
    for task_path in sorted(task_dir.glob("*.task.json")):
        task = load(task_path, {})
        task_id = str(task.get("taskId") or task_path.name.removesuffix(".task.json"))
        errors = list(charter_errors) + validate_file(task_path) + validate_task(task, root)
        if workflow_id and task.get("workflowId") != workflow_id:
            errors.append("task workflowId mismatch")
        runtime_path = runtime_dir / f"{task_id}.json"
        runtime = load(runtime_path) if runtime_path.is_file() else None
        result_path = None
        authority_bound = False
        if runtime:
            result_value = str(runtime.get("structuredResultPath") or "")
            if result_value:
                result = Path(result_value)
                if not result.is_absolute():
                    result = root / result
                result_path = result.resolve()
            if runtime.get("status") != "SUCCEEDED":
                errors.append(f"runtime status is {runtime.get('status')}")
            sandbox = runtime.get("processSandbox") or {}
            sandbox_status = sandbox.get("status")
            sandbox_provider = sandbox.get("provider")
            sandbox_enforced = bool(sandbox.get("enforced"))
            if not sandbox:
                errors.append("runtime has no processSandbox report")
            elif sandbox_status != "READY" or not sandbox_enforced:
                if task.get("processSandbox", {}).get("requireEnforcement", False):
                    errors.append("processSandbox enforcement is not READY")
            result = load(result_path) if result_path and result_path.is_file() else {}
            boundary = result.get("authorityBoundary") if isinstance(result, dict) else None
            authority_bound = isinstance(boundary, dict) and boundary.get("charterSha256") == task.get("authorityCharterSha256") and boundary.get("outputsOnly") is True and boundary.get("sharedStateWritten") is False and boundary.get("handoffAuthored") is False and boundary.get("selfApproved") is False
            if not authority_bound:
                errors.append("result authorityBoundary is missing or invalid")
        else:
            sandbox_status = None
            sandbox_provider = None
            sandbox_enforced = False
            errors.append("runtime record missing")
        status = "PASS" if not errors else ("PARTIAL" if sandbox_status in {"UNAVAILABLE", "UNSUPPORTED"} and all("processSandbox" in item for item in errors) else "FAIL")
        if status == "PASS":
            pass
        else:
            severity = "BLOCKING"
            findings.append({
                "findingId": finding_id(task_id, "AGENT_ENFORCEMENT"),
                "taskId": task_id,
                "severity": severity,
                "title": "; ".join(errors) or "agent enforcement failed",
                "evidenceRefs": [str(task_path), str(runtime_path) if runtime_path.is_file() else str(result_path)],
            })
        tasks.append({
            "taskId": task_id,
            "role": str(task.get("role") or "UNKNOWN"),
            "status": status,
            "taskPath": str(task_path.resolve()),
            "taskSha256": sha256(task_path),
            "runtimePath": str(runtime_path.resolve()) if runtime_path.is_file() else None,
            "resultPath": str(result_path) if result_path else None,
            "sandboxStatus": sandbox_status,
            "sandboxProvider": sandbox_provider,
            "sandboxEnforced": sandbox_enforced,
            "authorityBound": authority_bound,
            "errors": list(dict.fromkeys(errors)),
        })
    counts = {key: sum(1 for item in tasks if item["status"] == key) for key in ("PASS", "PARTIAL", "FAIL")}
    production = bool(tasks) and counts["FAIL"] == 0 and counts["PARTIAL"] == 0 and not charter_errors
    result = {
        "schemaVersion": 1,
        "workflowId": workflow_id or str((load(root / ".agents" / "orchestration.json", {}) or {}).get("workflowId") or "UNKNOWN"),
        "revision": revision or "UNKNOWN",
        "status": "PASS" if production else ("FAIL" if counts["FAIL"] else "PARTIAL"),
        "productionEligible": production,
        "charterSha256": sha256(charter_path),
        "taskCount": len(tasks),
        "statusCounts": counts,
        "findings": findings,
        "tasks": tasks,
        "checkedAt": now(),
    }
    errors = schema_validate(result, schema_load(SCHEMA_DIR / "agent-enforcement-report.schema.json"), schema_load(SCHEMA_DIR / "agent-enforcement-report.schema.json"))
    if errors:
        raise ValueError("; ".join(errors))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--workflow-id")
    parser.add_argument("--revision")
    parser.add_argument("--charter", type=Path, default=ROOT / "config" / "agent-authority-charter.json")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = audit(args.run_root, args.workflow_id, args.revision, args.charter)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "BLOCKED", "errors": [str(exc)]}, ensure_ascii=False))
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    result = {"status": report["status"], "productionEligible": report["productionEligible"], "taskCount": report["taskCount"], "statusCounts": report["statusCounts"], "out": str(args.out.resolve())}
    print(json.dumps({**result, "document": report} if args.json else result, ensure_ascii=False, indent=2 if args.json else None))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
