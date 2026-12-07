#!/usr/bin/env python3
"""Turn an applicable policy lock and Rule Pack into frozen producer obligations."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POLICY_PACK = ROOT / "references" / "gate-policy-current.json"
if not DEFAULT_POLICY_PACK.exists():
    DEFAULT_POLICY_PACK = ROOT / "core" / "gate-policy-current.json"

ARTIFACTS = {
    "REPAIR_PRD": "PRD_DELIVERY.md",
    "REPAIR_PROTOTYPE": "Prototype + Prototype Manifest",
    "REPAIR_OVERVIEW": "Overview.html",
    "REPAIR_JIRA": "Jira_Description.md",
    "REPAIR_EVIDENCE": "Delivery evidence bundle",
    "MANUAL_DECISION": "Decision Context",
    "INCOMPLETE": "Delivery evidence bundle",
}


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy-lock", type=Path, required=True)
    parser.add_argument("--rule-pack", type=Path, help="Compiled Rule Pack; preferred over legacy policy pack.")
    parser.add_argument("--policy-pack", type=Path, default=DEFAULT_POLICY_PACK, help="Legacy policy pack fallback.")
    parser.add_argument("--workflow-id", required=True)
    parser.add_argument("--revision", default="r1")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    lock_path = args.policy_lock.resolve()
    lock = load(lock_path)
    obligations: list[dict[str, Any]] = []

    if args.rule_pack:
        pack_path = args.rule_pack.resolve()
        if not pack_path.is_file():
            print(json.dumps({"status": "BLOCKED", "error": f"rule pack missing: {pack_path}"}, ensure_ascii=False))
            return 1
        pack = load(pack_path)
        source_mode = "RULE_PACK"
        by_id = {item["ruleId"]: item for item in pack.get("rules", [])}
        content_sha = str(pack.get("contentSha256") or "")
        if len(content_sha) != 64:
            print(json.dumps({"status": "BLOCKED", "error": "rule pack contentSha256 is missing"}, ensure_ascii=False))
            return 1
    else:
        pack_path = args.policy_pack.resolve()
        pack = load(pack_path)
        source_mode = "LEGACY_POLICY_PACK"
        by_id = {item["ruleId"]: item for item in pack.get("rules", [])}
        content_sha = digest(pack_path)

    for gate in ["R0", "G1", "O1", "U1", "U2", "QA", "Q1"]:
        for rule_id in (lock.get("applicableRules") or {}).get(gate, []):
            rule = by_id.get(rule_id)
            if rule is None:
                print(json.dumps({"status": "BLOCKED", "error": f"rule missing from rule source: {rule_id}"}, ensure_ascii=False))
                return 1
            production_status = str(rule.get("productionStatus") or "ACTIVE")
            execution = rule.get("execution") or {"kind": "SEMANTIC_REVIEW_REQUIRED" if rule.get("checkType") == "SEMANTIC" else "DETERMINISTIC"}
            declaration_required = rule["failureAction"] in {"REPAIR_PRD", "REPAIR_PROTOTYPE", "REPAIR_OVERVIEW", "REPAIR_JIRA"}
            obligations.append({
                "obligationId": f"OBL-{rule_id}",
                "ruleId": rule_id,
                "gate": gate,
                "ownerRole": rule.get("owner") or rule.get("ownerRole"),
                "artifact": ARTIFACTS.get(rule["failureAction"], "Delivery artifact"),
                "title": rule["title"],
                "requiredEvidence": rule["requiredEvidence"],
                "passCondition": rule["passCondition"],
                "closeCondition": rule.get("closeCondition") or f"{rule['passCondition']}; evidence is bound to the current revision",
                "failureAction": rule["failureAction"],
                "declarationRequired": declaration_required,
                "status": "OPEN",
                "sourceRef": rule.get("sourceRef") or ((rule.get("source") or {}).get("locator")) or f"rule-pack://{pack.get('packId', 'legacy')}/{rule_id}",
                "checkType": rule.get("checkType") or "SEMANTIC",
                "executionKind": execution.get("kind", "SEMANTIC_REVIEW_REQUIRED"),
                "productionStatus": production_status,
            })
    payload = {
        "schemaVersion": 1,
        "workflowId": args.workflow_id,
        "targetRevision": args.revision,
        "policyLockPath": str(lock_path),
        "policyLockSha256": digest(lock_path),
        "rulePackPath": str(pack_path),
        "rulePackFileSha256": digest(pack_path),
        "rulePackContentSha256": content_sha,
        "rulePackSource": source_mode,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "obligations": obligations,
        "metrics": {
            "total": len(obligations),
            "open": len(obligations),
            "deterministic": sum(1 for item in obligations if item["executionKind"] == "DETERMINISTIC"),
            "semantic": sum(1 for item in obligations if item["executionKind"] == "SEMANTIC_REVIEW_REQUIRED"),
            "licenseBlocked": sum(1 for item in obligations if item["productionStatus"] != "ACTIVE"),
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "obligations": len(obligations), "source": source_mode, "rulePackContentSha256": content_sha, "out": str(args.out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
