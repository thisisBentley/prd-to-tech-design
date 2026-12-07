#!/usr/bin/env python3
"""Validate Jira identity, title, lineage, status separation and external-description hygiene."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from jira_projection import validate_projection
from semantic_convergence import validate_schema_value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--prd", type=Path, required=True)
    parser.add_argument("--jira-description", type=Path, required=True)
    parser.add_argument("--overview", type=Path)
    parser.add_argument("--prototype", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    contract_errors = validate_schema_value(contract, "jira-projection-contract.schema.json")
    if contract_errors:
        report = {"schemaVersion": 1, "reportId": "JIRA-PROJECTION-INVALID", "contractId": str(contract.get("contractId", "unknown")), "status": "BLOCKED", "checks": [{"checkId": "CONTRACT.SCHEMA", "status": "failed", "observed": contract_errors, "expected": "valid Jira Projection Contract", "evidenceRefs": [str(args.contract.resolve())]}], "createdAt": datetime.now(timezone.utc).isoformat()}
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": "BLOCKED", "failedChecks": ["CONTRACT.SCHEMA"], "out": str(args.out.resolve())}, ensure_ascii=False))
        return 1
    paths = {"prd": args.prd.resolve(), "jiraDescription": args.jira_description.resolve()}
    if args.overview:
        paths["overview"] = args.overview.resolve()
    if args.prototype:
        paths["prototype"] = args.prototype.resolve()
    report = validate_projection(contract, paths)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "failedChecks": [item["checkId"] for item in report["checks"] if item["status"] == "failed"], "out": str(args.out.resolve())}, ensure_ascii=False))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
