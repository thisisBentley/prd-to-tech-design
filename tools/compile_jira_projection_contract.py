#!/usr/bin/env python3
"""Compile a deterministic Jira projection contract from a Jira snapshot and PRD."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from jira_projection import artifact_metadata, now, normalize_title
from semantic_convergence import validate_schema_value


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jira-snapshot", type=Path, required=True)
    parser.add_argument("--prd", type=Path, required=True)
    parser.add_argument("--workflow-id", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--jira-description", type=Path)
    parser.add_argument("--overview", type=Path)
    parser.add_argument("--prototype", type=Path)
    parser.add_argument("--title-mapping-reason", default="")
    parser.add_argument("--review-verdict", default="")
    parser.add_argument("--g1-verdict", default="")
    parser.add_argument("--prd-status", default="")
    args = parser.parse_args()

    snapshot = load(args.jira_snapshot)
    prd = artifact_metadata(args.prd)
    issue_key = snapshot.get("issueKey") or snapshot.get("issue_key") or snapshot.get("key")
    summary = snapshot.get("summary") or snapshot.get("jiraSummary") or snapshot.get("jira_summary")
    if not issue_key or not summary:
        raise SystemExit("Jira snapshot must contain issueKey and summary")
    prd_title = prd["title"] or summary
    mapping_reason = args.title_mapping_reason.strip() or None
    mapping_status = "MATCHED" if normalize_title(prd_title) == normalize_title(summary) else ("EXPLICIT_MAPPING" if mapping_reason else "BLOCKED")
    source_issue = snapshot.get("sourceIssue") or snapshot.get("source_issue") or prd.get("sourceIssue")
    parent_issue = snapshot.get("parentIssue") or snapshot.get("parent_issue") or prd.get("parentIssue")
    artifacts = {"prd": {"path": prd["path"], "sha256": prd["sha256"]}}
    for name, path in (("jiraDescription", args.jira_description), ("overview", args.overview), ("prototype", args.prototype)):
        if path and path.exists():
            data = artifact_metadata(path)
            artifacts[name] = {"path": data["path"], "sha256": data["sha256"]}
    contract = {
        "schemaVersion": 1,
        "contractId": "JPC-" + hashlib.sha256((args.workflow_id + issue_key + summary).encode()).hexdigest()[:16],
        "workflowId": args.workflow_id,
        "target": {
            "issueKey": issue_key,
            "jiraSummary": summary,
            "jiraUrl": snapshot.get("url") or snapshot.get("jiraUrl"),
            "jiraStatus": snapshot.get("status"),
            "owner": snapshot.get("owner"),
        },
        "lineage": {
            "sourceIssue": source_issue,
            "parentIssue": parent_issue,
            "allowedLineageIssueKeys": [key for key in (source_issue, parent_issue) if key],
        },
        "titleProjection": {
            "requirementName": summary,
            "prdTitle": prd_title,
            "issueDescriptionTitle": summary,
            "overviewTitle": None,
            "prototypeTitle": None,
            "titleMappingStatus": mapping_status,
            "mappingReason": mapping_reason,
        },
        "statusProjection": {
            "jiraStatus": snapshot.get("status"),
            "reviewVerdict": args.review_verdict or snapshot.get("reviewVerdict"),
            "g1Verdict": args.g1_verdict or snapshot.get("g1Verdict"),
            "prdStatus": args.prd_status or prd.get("status"),
            "notes": snapshot.get("statusNotes"),
        },
        "artifacts": artifacts,
        "policy": {
            "rejectInternalMetadataInExternalDescription": True,
            "requireCurrentIssueKeyInArtifacts": True,
        },
        "createdAt": now(),
    }
    schema_errors = validate_schema_value(contract, "jira-projection-contract.schema.json")
    if schema_errors:
        raise SystemExit("invalid Jira Projection Contract: " + "; ".join(schema_errors))
    save(args.out, contract)
    print(json.dumps({"status": "PASS" if mapping_status != "BLOCKED" else "BLOCKED", "contractId": contract["contractId"], "titleMappingStatus": mapping_status, "out": str(args.out.resolve())}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
