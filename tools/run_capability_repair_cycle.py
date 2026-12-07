#!/usr/bin/env python3
"""Route Capability findings, execute only explicit AUTO_FIX work, then rerun check/verify."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from capability_adapter import run_check, run_verify
from repair_scheduler import plan as plan_repairs
from validate_json_schemas import load as schema_load, validate as schema_validate
from execution_evidence import EvidenceWriter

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


def cycle_id(check: dict[str, Any], patch_sha: str) -> str:
    return "CRC-" + hashlib.sha256(f"{check.get('rulePackSha256')}:{check.get('workflowId')}:{check.get('revision')}:{patch_sha}".encode()).hexdigest()[:12]


def snapshot(root: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative.startswith(".agents/"):
            continue
        values[relative] = sha256(path)
    return values


def snapshot_hash(values: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def write_result(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_cycle(
    rule_pack: Path,
    check_result: Path,
    artifact_root: Path,
    run_root: Path,
    worker: list[str] | None,
    evidence_bundle: Path | None,
    artifact_profile: str = "PRD_PLUS_PROTOTYPE",
    requirement_types: list[str] | None = None,
    prototype_status: str = "TRIGGERED",
    ui_ownership: str = "LOCAL",
) -> dict[str, Any]:
    rule_pack = rule_pack.resolve()
    check_result = check_result.resolve()
    artifact_root = artifact_root.resolve()
    run_root = run_root.resolve()
    check = load(check_result, {}) or {}
    rule_pack_document = load(rule_pack, {}) or {}
    errors = schema_validate(check, schema_load(SCHEMA_DIR / "capability-check-result.schema.json"), schema_load(SCHEMA_DIR / "capability-check-result.schema.json"))
    if errors:
        raise ValueError("; ".join(errors))
    if check.get("rulePackSha256") != sha256(rule_pack):
        raise ValueError("check result rulePackSha256 does not match current rule pack")
    findings = list(check.get("findings") or [])
    repair_plan = plan_repairs(findings)
    auto_ids = [str(item["findingId"]) for item in repair_plan["routes"] if item["route"] == "AUTO_FIX"]
    base = {
        "schemaVersion": 1,
        "cycleId": cycle_id(check, sha256(check_result)),
        "status": "NO_REPAIR",
        "rulePackSha256": check["rulePackSha256"],
        "rulePackContentSha256": rule_pack_document.get("contentSha256"),
        "checkResult": str(check_result),
        "checkResultSha256": sha256(check_result),
        "repairPlan": repair_plan,
        "findingsBefore": findings,
        "findingsAfter": findings,
        "rounds": [],
        "evidenceEventIds": [],
        "checkedAt": now(),
    }
    if not findings:
        return base
    if repair_plan["summary"]["ASK_HUMAN"]:
        return {**base, "status": "HUMAN_REQUIRED"}
    if not auto_ids:
        return {**base, "status": "ESCALATED"}
    if not worker:
        return {**base, "status": "BLOCKED", "errors": ["AUTO_FIX requires a repair worker"]}

    before = snapshot(artifact_root)
    request_path = artifact_root / ".agents" / "quality" / "capability-repair-request.json"
    worker_result_path = artifact_root / ".agents" / "quality" / "capability-repair-worker-result.json"
    request = {
        "schemaVersion": 1,
        "cycleId": base["cycleId"],
        "rulePackSha256": check["rulePackSha256"],
        "workflowId": check["workflowId"],
        "revision": check["revision"],
        "artifactRoot": str(artifact_root),
        "findings": [item for item in findings if str(item.get("findingId")) in set(auto_ids)],
        "routes": [item for item in repair_plan["routes"] if item.get("findingId") in set(auto_ids)],
        "constraints": ["change only declared writeScope", "preserve frozen inputs", "report changedArtifacts"],
    }
    write_result(request_path, request)
    env = os.environ.copy()
    env.update({
        "AI_NATIVE_REPAIR_REQUEST": str(request_path),
        "AI_NATIVE_REPAIR_RESULT": str(worker_result_path),
        "AI_NATIVE_ARTIFACT_ROOT": str(artifact_root),
        "AI_NATIVE_RUN_ROOT": str(run_root),
        "AI_NATIVE_WORKFLOW_ID": str(check["workflowId"]),
        "AI_NATIVE_TARGET_REVISION": str(check["revision"]),
    })
    try:
        process = subprocess.run(
            [*worker, "--request", str(request_path), "--out", str(worker_result_path)],
            cwd=str(run_root), env=env, text=True, capture_output=True, timeout=600, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {**base, "status": "BLOCKED", "errors": [str(exc)], "rounds": [{"roundId": "round-1", "autoFixFindingIds": auto_ids, "beforeHash": snapshot_hash(before), "afterHash": snapshot_hash(snapshot(artifact_root)), "changedArtifacts": [], "workerStatus": "ERROR", "checkStatus": "NOT_RUN", "verifyStatus": "NOT_RUN", "closedFindingIds": [], "openFindingIds": auto_ids, "errors": [str(exc)]}]}
    worker_result = load(worker_result_path, {}) or {}
    after = snapshot(artifact_root)
    changed = sorted(key for key in set(before) | set(after) if before.get(key) != after.get(key))
    round_errors = []
    if process.returncode != 0:
        round_errors.append(f"worker exit {process.returncode}")
    if worker_result.get("status") != "PASS":
        round_errors.append("worker result is not PASS")
    declared = {str(item) for item in worker_result.get("changedArtifacts") or []}
    if declared and not declared.intersection(changed):
        round_errors.append("worker changedArtifacts do not intersect actual changed files")
    if not changed:
        round_errors.append("worker changed no artifact")
    if round_errors:
        return {**base, "status": "FAILED", "errors": round_errors, "rounds": [{"roundId": "round-1", "autoFixFindingIds": auto_ids, "beforeHash": snapshot_hash(before), "afterHash": snapshot_hash(after), "changedArtifacts": changed, "workerStatus": worker_result.get("status", "UNKNOWN"), "checkStatus": "NOT_RUN", "verifyStatus": "NOT_RUN", "closedFindingIds": [], "openFindingIds": auto_ids, "errors": round_errors}]}

    rerun = run_check(
        rule_pack, artifact_root, run_root, str(check["workflowId"]), str(check["revision"]),
        artifact_profile,
        list(requirement_types or []),
        prototype_status,
        ui_ownership,
        sorted({str(item["ruleId"]) for item in findings}),
    )
    verified = run_verify(
        rule_pack,
        check_result,
        artifact_root,
        run_root,
        artifact_profile=artifact_profile,
        requirement_types=list(requirement_types or []),
        prototype_status=prototype_status,
        ui_ownership=ui_ownership,
    )
    closed_ids = [item["findingId"] for item in verified.get("findingResults", []) if item.get("status") == "CLOSED"]
    open_ids = [item["findingId"] for item in verified.get("findingResults", []) if item.get("status") != "CLOSED"]
    status = "AUTO_REPAIRED" if verified.get("status") == "PASS" and rerun.get("status") in {"PASS", "PARTIAL"} and not open_ids else "FAILED"
    events = []
    bundle = evidence_bundle.resolve() if evidence_bundle else None
    if bundle and bundle.is_dir():
        writer = EvidenceWriter(bundle)
        patch_event = writer.record_patch({
            "patchId": base["cycleId"], "revision": check["revision"],
            "beforeHash": snapshot_hash(before), "afterHash": snapshot_hash(after),
            "changedArtifacts": changed, "findingIds": auto_ids,
        })
        verify_event = writer.record_reverify({
            "status": "CLOSED" if status == "AUTO_REPAIRED" else "FAILED",
            "findingId": auto_ids[0] if len(auto_ids) == 1 else None,
            "closedFindingIds": closed_ids, "newBlockingFindingIds": open_ids,
            "capabilityCheckStatus": rerun.get("status"), "capabilityVerifyStatus": verified.get("status"),
        })
        events = [patch_event["eventId"], verify_event["eventId"]]
    report = {
        **base,
        "status": status,
        "findingsAfter": rerun.get("findings", []),
        "evidenceEventIds": events,
        "rounds": [{
            "roundId": "round-1", "autoFixFindingIds": auto_ids,
            "beforeHash": snapshot_hash(before), "afterHash": snapshot_hash(after),
            "changedArtifacts": changed, "workerStatus": worker_result.get("status", "UNKNOWN"),
            "checkStatus": rerun.get("status", "UNKNOWN"), "verifyStatus": verified.get("status", "UNKNOWN"),
            "closedFindingIds": closed_ids, "openFindingIds": open_ids, "errors": [],
        }],
    }
    if status != "AUTO_REPAIRED":
        report["errors"] = ["capability verify did not close every AUTO_FIX finding"]
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rule-pack", type=Path, required=True)
    parser.add_argument("--check-result", type=Path, required=True)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--worker", nargs=argparse.REMAINDER)
    parser.add_argument("--evidence-bundle", type=Path)
    parser.add_argument("--artifact-profile", default="PRD_PLUS_PROTOTYPE")
    parser.add_argument("--requirement-types", default="")
    parser.add_argument("--prototype-status", choices=["TRIGGERED", "NOT_TRIGGERED", "UNKNOWN"], default="TRIGGERED")
    parser.add_argument("--ui-ownership", choices=["LOCAL", "EXTERNAL", "NONE", "UNKNOWN"], default="LOCAL")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    worker = list(args.worker or [])
    if worker and worker[0] == "--":
        worker = worker[1:]
    try:
        report = run_cycle(
            args.rule_pack,
            args.check_result,
            args.artifact_root,
            args.run_root,
            worker or None,
            args.evidence_bundle,
            artifact_profile=args.artifact_profile,
            requirement_types=[item.strip() for item in args.requirement_types.split(",") if item.strip()],
            prototype_status=args.prototype_status,
            ui_ownership=args.ui_ownership,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "BLOCKED", "errors": [str(exc)]}, ensure_ascii=False))
        return 1
    schema_errors = schema_validate(report, schema_load(SCHEMA_DIR / "capability-repair-cycle.schema.json"), schema_load(SCHEMA_DIR / "capability-repair-cycle.schema.json"))
    if schema_errors:
        print(json.dumps({"status": "BLOCKED", "errors": schema_errors}, ensure_ascii=False))
        return 1
    write_result(args.out, report)
    summary = {"status": report["status"], "routeSummary": report["repairPlan"]["summary"], "rounds": report["rounds"], "out": str(args.out.resolve())}
    print(json.dumps({**summary, "document": report} if args.json else summary, ensure_ascii=False, indent=2 if args.json else None))
    return 0 if report["status"] in {"NO_REPAIR", "AUTO_REPAIRED", "HUMAN_REQUIRED", "ESCALATED"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
