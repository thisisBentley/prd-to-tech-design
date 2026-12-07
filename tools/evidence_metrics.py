#!/usr/bin/env python3
"""Compute deterministic iteration metrics from sealed evidence bundles."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from execution_evidence import EvidenceError, read_json, read_jsonl, verify_bundle


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def collect(bundle: Path) -> dict[str, Any]:
    verification = verify_bundle(bundle)
    if verification.get("status") != "PASS":
        raise EvidenceError(f"metrics require a verified sealed bundle: {verification.get('errors')}")
    manifest = read_json(bundle / "run-manifest.json")
    findings = read_json(bundle / "findings.json")
    findings = findings if isinstance(findings, list) else []
    decisions = read_jsonl(bundle / "decisions.jsonl")
    actions = read_jsonl(bundle / "actions.jsonl")
    patches = read_jsonl(bundle / "patches.jsonl")
    reverify = read_jsonl(bundle / "reverify.jsonl")
    reentry = read_jsonl(bundle / "reentry.jsonl")
    external = read_jsonl(bundle / "external-check.jsonl")
    closed_ids = set()
    for record in reverify:
        status = str(record.get("status") or "").upper()
        if status in {"CLOSED", "PASS", "RESOLVED"} and record.get("findingId"):
            closed_ids.add(str(record["findingId"]))
        for key in ("closedFindingIds", "closedFindings", "verifiedFindingIds"):
            closed_ids.update(str(item) for item in record.get(key) or [])
    blocking_ids = {str(item.get("findingId") or item.get("id")) for item in findings if str(item.get("severity") or "").upper() == "BLOCKING"}
    closed_blocking_ids = closed_ids & blocking_ids
    decision_required = sum(1 for item in findings if bool(item.get("decisionRequired")))
    confirmed_decisions = [item for item in decisions if str(item.get("status") or "").lower() in {"confirmed", "closed"}]
    reentry_success = 0
    for item in reentry:
        status = str(item.get("status") or "ACCEPTED").upper()
        if status in {"ACCEPTED", "PASS", "READY", "MAINLINE_REENTRY"} and (item.get("acceptedRevision") or item.get("targetRevision")):
            reentry_success += 1
    external_pass = sum(1 for item in external if str(item.get("status") or "").upper() == "PASS")
    specialist_takeover = sum(1 for item in actions if str(item.get("action") or "").lower() in {"specialist_takeover", "repair_routing_planned"})
    repair_rounds = len({str(item.get("revision") or item.get("afterRevision") or "") for item in patches if item.get("revision") or item.get("afterRevision")})
    metrics = {
        "findingCount": len(findings),
        "blockingFindingCount": len(blocking_ids),
        "closedFindingCount": len(closed_ids),
        "closedBlockingFindingCount": len(closed_blocking_ids),
        "findingClosureRate": ratio(len(closed_blocking_ids), len(blocking_ids)),
        "decisionRequiredCount": decision_required,
        "humanDecisionCount": len(confirmed_decisions),
        "humanInterventionRate": ratio(len(confirmed_decisions), decision_required),
        "patchCount": len(patches),
        "repairRounds": repair_rounds,
        "specialistTakeoverCount": specialist_takeover,
        "reentryCount": len(reentry),
        "reentrySuccessCount": reentry_success,
        "reentrySuccessRate": ratio(reentry_success, len(reentry)),
        "externalCheckCount": len(external),
        "externalCheckPassCount": external_pass,
        "externalPassRate": ratio(external_pass, len(external)),
        "externalZeroBlocking": bool(external) and external_pass == len(external),
        "runDurationSeconds": None,
        "falsePositiveRate": None,
        "falseNegativeRate": None,
    }
    events = read_jsonl(bundle / "events.jsonl")
    if len(events) >= 2:
        try:
            start = datetime.fromisoformat(str(events[0]["timestamp"]).replace("Z", "+00:00"))
            end = datetime.fromisoformat(str(events[-1]["timestamp"]).replace("Z", "+00:00"))
            metrics["runDurationSeconds"] = round((end - start).total_seconds(), 3)
        except (KeyError, ValueError):
            pass
    return {
        "schemaVersion": 1,
        "status": "PASS",
        "runId": manifest.get("runId"),
        "workflowId": manifest.get("workflowId"),
        "caseId": manifest.get("caseId"),
        "classification": manifest.get("classification"),
        "finalRevision": (read_json(bundle / "artifacts.json") or {}).get("finalRevision"),
        "bundlePath": str(bundle),
        "chainRoot": verification.get("chainRoot"),
        "metrics": metrics,
        "unverifiedMetrics": ["falsePositiveRate", "falseNegativeRate"],
        "notes": [
            "falsePositiveRate and falseNegativeRate require adjudicated labels and are intentionally left unverified",
            "metrics are derived only from a sealed evidence bundle",
        ],
        "computedAt": now(),
    }


def compare(candidate: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    deltas: dict[str, Any] = {}
    c_metrics = candidate.get("metrics") or {}
    b_metrics = baseline.get("metrics") or {}
    for key, value in c_metrics.items():
        if isinstance(value, (int, float)) and isinstance(b_metrics.get(key), (int, float)):
            deltas[key] = round(value - b_metrics[key], 4)
    return {"candidate": candidate, "baseline": baseline, "delta": deltas}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--baseline-bundle", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        result = collect(args.bundle.expanduser().resolve())
        if args.baseline_bundle:
            result = compare(result, collect(args.baseline_bundle.expanduser().resolve()))
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, EvidenceError, json.JSONDecodeError) as exc:
        result = {"schemaVersion": 1, "status": "FAIL", "errors": [str(exc)]}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") not in {"FAIL"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
