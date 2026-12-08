#!/usr/bin/env python3
"""Read a server-side Jira PRD admission gate result and emit a normalized verdict.

The organization gate runs on the server when Jira moves an issue from
``需求设计`` to ``评审中``. This adapter never runs or publishes a gate. It is a
strictly read-only evidence reader: fetch the issue, verify the gate comments
were emitted by the server gate agent, parse the server conclusion, and bind it
to the triggering transition and Jira attachments.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RULE_MAP = {
    "5.1": "G1.MUST.FACT_SOURCE",
    "5.2": "G1.MUST.GOAL_SCOPE",
    "5.3": "G1.MUST.CORE_FLOW",
    "5.4": "G1.MUST.BUSINESS_RULES",
    "5.5": "G1.MUST.STATE_PERMISSION",
    "5.6": "G1.MUST.BUSINESS_DATA",
    "5.7": "G1.MUST.EXCEPTION_RECOVERY",
    "5.8": "G1.MUST.ACCEPTANCE",
    "6.1.1": "G1.CONDITIONAL.UI_FIELD",
    "6.1.2": "G1.CONDITIONAL.UI_INTERACTION",
    "6.2.1": "G1.CONDITIONAL.ROLE_STATE_SCOPE",
    "6.2.2": "G1.CONDITIONAL.HIGH_RISK_CONFIRMATION",
    "6.3.1": "G1.CONDITIONAL.CROSS_SYSTEM_BOUNDARY",
    "6.3.2": "G1.CONDITIONAL.ASYNC_FAILURE",
    "6.4.1": "G1.CONDITIONAL.MIGRATION_COMPATIBILITY",
    "6.4.2": "G1.CONDITIONAL.ROLLBACK",
    "6.5.1": "G1.CONDITIONAL.LLM_QUALITY",
    "6.5.2": "G1.CONDITIONAL.LLM_FAILURE",
    "6.6.1": "G1.CONDITIONAL.PERFORMANCE_SECURITY",
    "6.6.2": "G1.CONDITIONAL.SENSITIVE_DATA",
    "7.1.1": "G1.SHOULD.TRACEABILITY",
    "7.1.2": "G1.SHOULD.DECISION_TABLE",
    "7.1.3": "G1.SHOULD.REFERENCE_PURPOSE",
    "7.1.4": "G1.SHOULD.NEGATIVE_EXAMPLES",
    "7.2.1": "G1.OBSERVE.LONG_LANGUAGE_LAYOUT",
}

DEFAULT_GATE_AUTHOR = "软件业务skills agent"
AUTH_HEADER = "Author" + "ization"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_datetime(value: Any) -> str | None:
    """Normalize Jira's ``+0800`` timestamps to RFC 3339 ``+08:00`` form."""
    text = str(value or "").strip()
    if not text:
        return None
    text = text.replace("Z", "+00:00")
    text = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text)
    try:
        return datetime.fromisoformat(text).isoformat()
    except ValueError:
        return text


def parsed_datetime(value: Any) -> datetime | None:
    text = normalize_datetime(value)
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def load_case(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("case must be a JSON object")
    if value.get("schemaVersion") != 1:
        raise ValueError("case.schemaVersion must equal 1")
    if value.get("gateType") not in {"QA", "G1"}:
        raise ValueError("case.gateType must be QA or G1")
    if not isinstance(value.get("commentId"), str) or not value["commentId"]:
        raise ValueError("case.commentId is required")
    return value


def load_issue(issue_key: str, case: dict[str, Any]) -> dict[str, Any]:
    override = os.environ.get("JIRA_EXTERNAL_ISSUE_JSON")
    if override:
        return json.loads(Path(override).expanduser().read_text(encoding="utf-8"))
    base_url = (os.environ.get("JIRA_BASE_URL") or case.get("baseUrl") or "").rstrip("/")
    if not base_url:
        raise ValueError("JIRA_BASE_URL is required unless JIRA_EXTERNAL_ISSUE_JSON is set")
    auth_value = os.environ.get("JIRA_TOKEN", "")
    auth_file = Path(os.environ.get("JIRA_TOKEN_FILE", "~/.codex/jira-token")).expanduser()
    if not auth_value and auth_file.is_file():
        auth_value = auth_file.read_text(encoding="utf-8").strip()
    if not auth_value:
        raise ValueError("JIRA_TOKEN or JIRA_TOKEN_FILE is required")
    query = urllib.parse.urlencode({
        "expand": "changelog",
        "fields": "summary,status,comment,attachment,updated",
    })
    url = f"{base_url}/rest/api/2/issue/{urllib.parse.quote(issue_key)}?{query}"
    request = urllib.request.Request(url, headers={
        "Accept": "application/json",
        AUTH_HEADER: f"Bearer {auth_value}",
        "User-Agent": "AI-Native-Delivery-Jira-Auto-Gate/1.0",
    }, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:2000]
        raise RuntimeError(f"Jira HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Jira request failed: {exc}") from exc
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ValueError("Jira issue response must be an object")
    return value


def comment_records(issue: dict[str, Any]) -> list[dict[str, Any]]:
    comments = (((issue.get("fields") or {}).get("comment") or {}).get("comments") or [])
    records: list[dict[str, Any]] = []
    for item in comments:
        if not isinstance(item, dict):
            continue
        records.append({
            "id": str(item.get("id") or ""),
            "author": str(((item.get("author") or {}).get("displayName")) or ""),
            "createdAt": normalize_datetime(item.get("created")) or "",
            "body": str(item.get("body") or ""),
        })
    return records


def first_heading(body: str) -> str:
    return next((line.strip() for line in body.splitlines() if line.strip()), "")


def verdict_from_comment(body: str, gate_type: str) -> str:
    heading = first_heading(body)
    if "执行异常" in heading or "ENVIRONMENT_BLOCKED" in heading:
        return "ENVIRONMENT_BLOCKED"
    if "退回补充" in heading or "暂不通过" in heading:
        return "NEEDS_FIX"
    if "通过" in heading and "不通过" not in heading:
        return "PASS"
    if gate_type == "QA" and re.search(r"结论[:：]\s*通过", body):
        return "PASS"
    return "REJECTED"


def gate_rule_version(body: str) -> str | None:
    match = re.search(r"QA-需求准入门禁结果\s*v([0-9]+(?:\.[0-9]+)*)", body, re.I)
    return f"v{match.group(1)}" if match else None


def parse_qa_findings(body: str, comment_id: str, failed_rules: list[str]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [part.strip() for part in stripped.strip("|").split("|")]
        if len(cells) < 4 or not cells[0].isdigit():
            continue
        number = int(cells[0])
        finding_type = cells[1] if len(cells) > 1 else "材料问题"
        summary = cells[2] if len(cells) > 2 else f"QA finding {number}"
        detail = cells[3] if len(cells) > 3 else ""
        rule_id = failed_rules[(number - 1) % len(failed_rules)] if failed_rules else "G1.SERVER.SUMMARY"
        findings.append({
            "findingId": f"QA-{comment_id}-F{number}",
            "ruleId": rule_id,
            "severity": "BLOCKING",
            "category": finding_type,
            "summary": summary,
            "detail": detail,
        })
    return findings


def parse_rule_results(body: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    pattern = re.compile(r"^#\s+\((/?|x)\)\s+\*?([0-9]+(?:\.[0-9]+)*)", re.I)
    for line in body.splitlines():
        match = pattern.match(line.strip())
        if not match:
            continue
        marker, number = match.groups()
        rule_id = RULE_MAP.get(number)
        if not rule_id:
            continue
        text = line.strip()
        not_applicable = "N/A" in text.upper()
        results.append({
            "ruleId": rule_id,
            "sourceNumber": number,
            "status": "NOT_APPLICABLE" if not_applicable else ("PASS" if marker == "/" else "FAIL"),
        })
    return results


def paired_qa_id(g1_body: str) -> str | None:
    match = re.search(r"QA\s*评论[:：]\s*(\d+)", g1_body)
    return match.group(1) if match else None


def paired_g1_comment(comments: list[dict[str, Any]], qa_id: str) -> dict[str, Any] | None:
    for item in reversed(comments):
        if "G1 需求准入结论" in item["body"] and paired_qa_id(item["body"]) == qa_id:
            return item
    return None


def attachment_refs(body: str, issue: dict[str, Any]) -> list[dict[str, Any]]:
    """Return only attachments explicitly referenced on an ``附件`` line.

    A comment body also contains comment IDs and the issue number. Scanning the
    whole body would turn those identifiers into fake attachments, so resolve
    either a numeric ID after ``附件`` or an exact ``{{filename}}`` reference.
    """
    attachments = ((issue.get("fields") or {}).get("attachment") or [])
    by_id = {str(item.get("id")): item for item in attachments if isinstance(item, dict)}
    by_filename = {
        str(item.get("filename")): item
        for item in attachments
        if isinstance(item, dict) and item.get("filename")
    }
    selected: dict[str, dict[str, Any] | None] = {}
    for line in body.splitlines():
        if "附件" in line:
            tail = re.sub(r"\{\{[^{}]+\}\}", "", line.split("附件", 1)[1])
            tail = re.sub(r"\b[A-Z][A-Z0-9]+-\d+\b", "", tail)
            for attachment_id in re.findall(r"(?<!\d)(\d{5,8})(?!\d)", tail):
                selected[attachment_id] = by_id.get(attachment_id)
        for filename in re.findall(r"\{\{([^{}]+)\}\}", line):
            item = by_filename.get(filename.strip())
            if item:
                selected[str(item.get("id"))] = item
    result: list[dict[str, Any]] = []
    for attachment_id, item in sorted(selected.items()):
        result.append({
            "attachmentId": attachment_id,
            "path": f"jira-attachment://{attachment_id}/{(item or {}).get('filename') or 'unknown'}",
            "sha256": None,
            "sizeBytes": (item or {}).get("size"),
            "filename": (item or {}).get("filename"),
            "available": item is not None,
        })
    return result


def status_transitions(issue: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for history in (((issue.get("changelog") or {}).get("histories")) or []):
        if not isinstance(history, dict):
            continue
        for item in history.get("items") or []:
            if not isinstance(item, dict) or item.get("field") != "status":
                continue
            result.append({
                "id": str(history.get("id") or ""),
                "createdAt": normalize_datetime(history.get("created")) or "",
                "author": str(((history.get("author") or {}).get("displayName")) or ""),
                "from": str(item.get("fromString") or ""),
                "to": str(item.get("toString") or ""),
            })
    result.sort(key=lambda item: parsed_datetime(item.get("createdAt")) or datetime.min.replace(tzinfo=timezone.utc))
    return result


def gate_trigger_evidence(
    issue: dict[str, Any],
    gate_comment: dict[str, Any],
    qa_comment: dict[str, Any] | None,
    expected_author: str,
) -> dict[str, Any]:
    comment_time = parsed_datetime(gate_comment.get("createdAt"))
    transitions = status_transitions(issue)
    review_candidates = [
        item for item in transitions
        if item["from"] == "需求设计" and item["to"] == "评审中"
        and comment_time is not None
        and (parsed_datetime(item["createdAt"]) or datetime.max.replace(tzinfo=timezone.utc)) <= comment_time
    ]
    review = review_candidates[-1] if review_candidates else None
    return_candidates = [
        item for item in transitions
        if item["from"] == "评审中" and item["to"] == "需求设计"
        and item["author"] == expected_author
        and comment_time is not None
        and (parsed_datetime(item["createdAt"]) or datetime.min.replace(tzinfo=timezone.utc)) >= comment_time
    ]
    returned = return_candidates[0] if return_candidates else None
    return {
        "serverManaged": True,
        "verified": review is not None,
        "currentStatus": str(((issue.get("fields") or {}).get("status") or {}).get("name") or ""),
        "reviewTransition": review,
        "gateReturnTransition": returned,
        "gateRunner": expected_author,
        "gateRuleVersion": gate_rule_version(qa_comment["body"]) if qa_comment else None,
    }


def choose_comments(issue: dict[str, Any], case: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    comments = comment_records(issue)
    selected = next((item for item in comments if item["id"] == case["commentId"]), None)
    if selected is None:
        raise ValueError(f"gate comment not found: {case['commentId']}")
    if case["gateType"] == "G1":
        qa_id = paired_qa_id(selected["body"])
        qa = next((item for item in comments if qa_id and item["id"] == qa_id), None)
        return selected, qa
    qa = selected
    return paired_g1_comment(comments, selected["id"]), qa


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    args = parser.parse_args()
    case = load_case(args.case.resolve())
    issue_key = os.environ.get("JIRA_EXTERNAL_ISSUE_KEY") or str(case.get("jiraKey") or "")
    if not issue_key:
        raise SystemExit("JIRA_EXTERNAL_ISSUE_KEY or case.jiraKey is required")
    issue = load_issue(issue_key, case)

    gate_comment, qa_comment = choose_comments(issue, case)
    gate_type = case["gateType"]
    target_comment = gate_comment if gate_type == "G1" else qa_comment
    if target_comment is None:
        raise SystemExit(f"{gate_type} gate comment not found")
    expected_author = os.environ.get("JIRA_GATE_BOT_AUTHOR", DEFAULT_GATE_AUTHOR)
    if target_comment["author"] != expected_author:
        raise SystemExit(f"gate comment author mismatch: {target_comment['author']}")
    if qa_comment is not None and qa_comment["author"] != expected_author:
        raise SystemExit(f"QA comment author mismatch: {qa_comment['author']}")

    g1_body = gate_comment["body"] if gate_comment else ""
    rule_results = parse_rule_results(g1_body)
    failed_rules = [item["ruleId"] for item in rule_results if item["status"] == "FAIL"]
    verdict = verdict_from_comment(target_comment["body"], gate_type)
    findings = parse_qa_findings(qa_comment["body"], qa_comment["id"], failed_rules) if qa_comment else []
    if gate_type == "G1" and verdict != "PASS" and not findings and failed_rules:
        findings = [{
            "findingId": f"G1-{gate_comment['id']}-{index + 1}",
            "ruleId": rule_id,
            "severity": "BLOCKING",
            "category": "G1_RULE_FAILURE",
            "summary": f"{rule_id} failed in server admission gate",
            "detail": "",
        } for index, rule_id in enumerate(failed_rules)]

    binding_errors: list[str] = []
    if gate_type == "G1" and qa_comment is None:
        binding_errors.append("G1_QA_COMMENT_MISSING")
    if not rule_results:
        binding_errors.append("G1_RULE_RESULTS_MISSING")
        rule_results = [{
            "ruleId": "QA.SERVER.SUMMARY",
            "status": "PASS" if verdict == "PASS" else "FAIL",
        }]
    trigger = gate_trigger_evidence(issue, gate_comment or target_comment, qa_comment, expected_author)
    if not trigger["verified"]:
        binding_errors.append("REVIEW_TRANSITION_NOT_FOUND")

    closure_eligible = verdict == "PASS" and not binding_errors
    if verdict == "PASS" and binding_errors:
        release_state = "BLOCKED"
    elif verdict == "PASS":
        release_state = "CLOSED"
    elif verdict == "ENVIRONMENT_BLOCKED":
        release_state = "ENVIRONMENT_BLOCKED"
    else:
        release_state = "EXTERNAL_GATE_FAILED"

    attachments = attachment_refs(
        "\n".join(part for part in [gate_comment["body"] if gate_comment else "", qa_comment["body"] if qa_comment else ""] if part),
        issue,
    )
    payload = {
        "schemaVersion": 1,
        "verdictId": f"JIRA-GATE-{issue_key}-{target_comment['id']}",
        "workflowId": os.environ.get("JIRA_EXTERNAL_WORKFLOW_ID") or issue_key,
        "candidateRevision": os.environ.get("JIRA_EXTERNAL_CANDIDATE_REVISION") or target_comment["id"],
        "jiraKey": issue_key,
        "gateType": gate_type,
        "verdict": verdict,
        "releaseState": release_state,
        "closureEligible": closure_eligible,
        "findings": findings,
        "ruleResults": rule_results,
        "tool": {
            "toolId": os.environ.get("JIRA_GATE_TOOL_ID", "jira-auto-gate-evidence-reader"),
            "version": os.environ.get("JIRA_GATE_TOOL_VERSION", "1.0.0"),
            "sourceCommit": os.environ.get("JIRA_GATE_TOOL_COMMIT", "unknown"),
        },
        "candidateArtifacts": attachments,
        "targetBinding": {
            "jiraKey": issue_key,
            "status": "PASS" if not binding_errors else "BLOCKED",
            "reportId": None,
            "bindingErrors": binding_errors,
        },
        "triggerEvidence": trigger,
        "evidenceRefs": [
            f"jira://{issue_key}",
            f"jira://{issue_key}/comment/{target_comment['id']}",
            *([f"jira://{issue_key}/comment/{qa_comment['id']}"] if qa_comment and qa_comment["id"] != target_comment["id"] else []),
            *[f"jira://{issue_key}/attachment/{item['attachmentId']}" for item in attachments],
            *([f"jira://{issue_key}/changelog/{trigger['reviewTransition']['id']}"] if trigger["reviewTransition"] else []),
            *([f"jira://{issue_key}/changelog/{trigger['gateReturnTransition']['id']}"] if trigger["gateReturnTransition"] else []),
        ],
        "checkedAt": target_comment["createdAt"] or now(),
    }
    print(json.dumps(payload, ensure_ascii=False))
    # The gate verdict is data, not the adapter's process status. A NEEDS_FIX
    # result is a successful read and must not be mistaken for an execution error.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
