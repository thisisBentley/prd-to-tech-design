#!/usr/bin/env python3
"""Deterministic Finding routing for bounded repair.

Routing is intentionally conservative:

* business decisions always go to ASK_HUMAN;
* AUTO_FIX requires an explicit autoFixable flag and a non-empty writeScope;
* everything else goes to ESCALATE with an owner and close condition.

The scheduler does not modify artifacts.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from execution_evidence import EvidenceError, EvidenceWriter


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def finding_id(finding: dict[str, Any], index: int) -> str:
    return str(finding.get("findingId") or finding.get("id") or f"finding-{index:03d}")


def as_findings(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        for key in ("findings", "items", "routes"):
            if isinstance(value.get(key), list):
                value = value[key]
                break
        else:
            value = [value]
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError("findings input must be a JSON array or an object containing a findings array")
    return value


def classify(finding: dict[str, Any], index: int) -> dict[str, Any]:
    fid = finding_id(finding, index)
    severity = str(finding.get("severity") or "").upper()
    decision_required = bool(finding.get("decisionRequired"))
    auto_fixable = bool(finding.get("autoFixable"))
    write_scope = finding.get("writeScope") or finding.get("write_scope") or []
    if isinstance(write_scope, str):
        write_scope = [write_scope]
    if not isinstance(write_scope, list):
        write_scope = []
    write_scope = [str(item) for item in write_scope if str(item).strip()]
    owner = finding.get("ownerRole") or finding.get("owner")
    close_condition = finding.get("closeCondition")
    base = {
        "findingId": fid,
        "ruleId": finding.get("ruleId"),
        "severity": severity or "UNKNOWN",
        "decisionRequired": decision_required,
        "autoFixable": auto_fixable,
        "writeScope": write_scope,
        "ownerRole": owner,
        "closeCondition": close_condition,
        "evidenceRefs": finding.get("evidenceRefs") or [],
    }
    if decision_required:
        return {
            **base,
            "route": "ASK_HUMAN",
            "reason": "DECISION_REQUIRED",
            "blockedAutoFix": auto_fixable,
            "requires": ["2-3 options", "consequences", "recommendation", "human decision"],
        }
    if auto_fixable and not write_scope:
        return {
            **base,
            "route": "ESCALATE",
            "reason": "AUTO_FIX_WRITE_SCOPE_MISSING",
            "requires": ["ownerRole", "writeScope", "closeCondition"],
        }
    if auto_fixable:
        return {
            **base,
            "route": "AUTO_FIX",
            "reason": "EXPLICIT_SAFE_REPAIR",
            "requires": ["bounded patch", "before/after hash", "capability reverify"],
        }
    return {
        **base,
        "route": "ESCALATE",
        "reason": "NOT_PROVEN_SAFE_FOR_AUTO_FIX",
        "requires": ["ownerRole", "closeCondition"],
    }


def plan(findings: list[dict[str, Any]]) -> dict[str, Any]:
    routes = [classify(finding, index) for index, finding in enumerate(findings, 1)]
    auto = [item for item in routes if item["route"] == "AUTO_FIX"]
    human = [item for item in routes if item["route"] == "ASK_HUMAN"]
    escalate = [item for item in routes if item["route"] == "ESCALATE"]
    return {
        "schemaVersion": 1,
        "status": "PLANNED",
        "findingCount": len(routes),
        "routes": routes,
        "summary": {
            "AUTO_FIX": len(auto),
            "ASK_HUMAN": len(human),
            "ESCALATE": len(escalate),
        },
        "blocking": any(item.get("severity") == "BLOCKING" for item in routes),
        "autoFixAllowed": len(auto) > 0,
    }


def _attach_evidence(bundle: Path | None, result: dict[str, Any]) -> dict[str, Any]:
    if bundle is None:
        return result
    writer = EvidenceWriter(bundle)
    event = writer.record_action({"action": "repair_routing_planned", "summary": result["summary"], "routes": result["routes"]})
    result = {**result, "evidenceEventId": event["eventId"], "evidenceBundlePath": str(bundle)}
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    plan_parser = sub.add_parser("plan", help="route Findings into AUTO_FIX / ASK_HUMAN / ESCALATE")
    plan_parser.add_argument("--findings", type=Path, required=True)
    plan_parser.add_argument("--out", type=Path)
    plan_parser.add_argument("--evidence-bundle", type=Path)
    args = parser.parse_args()
    try:
        findings = as_findings(load_json(args.findings))
        result = plan(findings)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        bundle = args.evidence_bundle.expanduser().resolve() if args.evidence_bundle else None
        if bundle is not None:
            result = _attach_evidence(bundle, result)
    except (OSError, ValueError, EvidenceError, json.JSONDecodeError) as exc:
        result = {"status": "FAIL", "errors": [str(exc)]}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") != "FAIL" else 1


if __name__ == "__main__":
    raise SystemExit(main())
