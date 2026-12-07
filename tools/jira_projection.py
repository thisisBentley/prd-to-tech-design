#!/usr/bin/env python3
"""Shared parsing and deterministic checks for Jira-to-artifact projections."""
from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ISSUE_RE = re.compile(r"\b[A-Z][A-Z0-9]+-[0-9]+\b")
INTERNAL_MARKERS = (
    "delivery-adapter",
    "source-prd:",
    "source-prd-sha256:",
    "projection-version:",
    "internal delivery artifact",
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def clean_title(value: str) -> str:
    value = re.sub(r"^\s*#+\s*", "", value).strip()
    value = re.sub(r"^(?:PRD(?:_DELIVERY)?|需求|Issue Description)\s*[:：-]\s*", "", value, flags=re.I)
    value = re.sub(r"\s+PRD[-_ ]?DELIVERY\s*$", "", value, flags=re.I)
    value = re.sub(r"\s+Issue Description\s*$", "", value, flags=re.I)
    return value.strip(" `#")


def first_markdown_title(text: str) -> str | None:
    for line in text.splitlines():
        if re.match(r"^\s*#\s+", line):
            title = clean_title(line)
            if title:
                return title
    return None


def first_html_title(text: str) -> str | None:
    match = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    if match:
        value = html.unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip()
        return value or None
    match = re.search(r"<h1[^>]*>(.*?)</h1>", text, re.I | re.S)
    if match:
        value = html.unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip()
        return value or None
    return None


def metadata_value(text: str, labels: tuple[str, ...]) -> str | None:
    label_expr = "|".join(re.escape(label) for label in labels)
    match = re.search(rf"^\s*(?:[-*]\s*)?(?:{label_expr})\s*[:：]\s*(.+?)\s*$", text, re.I | re.M)
    if match:
        return match.group(1).strip().strip("`\"") or None
    match = re.search(rf"^\s*\|\s*(?:{label_expr})\s*\|\s*([^|\n]+?)\s*\|", text, re.I | re.M)
    return match.group(1).strip().strip("`\"") if match else None


def artifact_metadata(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() in {".html", ".htm"}:
        title = first_html_title(text)
    else:
        title = first_markdown_title(text)
    return {
        "path": str(path.resolve()),
        "sha256": sha256(path),
        "title": title,
        "issueKey": metadata_value(text, ("Issue Key", "Requirement ID", "issue_key", "issue-key")),
        "sourceIssue": metadata_value(text, ("Source Issue", "Source Requirement", "source_issue", "source-issue")),
        "parentIssue": metadata_value(text, ("Parent Issue", "parent_issue", "parent-issue")),
        "text": text,
    }


def normalize_issue(value: str | None) -> str | None:
    if not value:
        return None
    match = ISSUE_RE.search(value)
    return match.group(0) if match else value.strip().strip("`")


def normalize_title(value: str | None) -> str:
    return re.sub(r"\s+", " ", clean_title(value or "")).casefold()


def contains_internal_metadata(text: str) -> list[str]:
    lowered = text.casefold()
    return [marker for marker in INTERNAL_MARKERS if marker.casefold() in lowered]


def check(check_id: str, observed: Any, expected: Any, evidence: list[str]) -> dict[str, Any]:
    return {
        "checkId": check_id,
        "status": "passed" if observed == expected else "failed",
        "observed": observed,
        "expected": expected,
        "evidenceRefs": evidence,
    }


def validate_projection(contract: dict[str, Any], paths: dict[str, Path]) -> dict[str, Any]:
    target = contract["target"]
    title = contract["titleProjection"]
    lineage = contract["lineage"]
    policy = contract["policy"]
    checks: list[dict[str, Any]] = []
    prd = artifact_metadata(paths["prd"])
    jira = artifact_metadata(paths["jiraDescription"])
    checks.append(check("TARGET.ISSUE_KEY.PRD", normalize_issue(prd["issueKey"]), target["issueKey"], [str(paths["prd"])]))
    checks.append(check("TARGET.SUMMARY.JIRA_DESCRIPTION", normalize_title(jira["title"]), normalize_title(target["jiraSummary"]), [str(paths["jiraDescription"])]))
    checks.append(check("TARGET.TITLE_MAPPING", title["titleMappingStatus"] in {"MATCHED", "EXPLICIT_MAPPING"}, True, ["contract:titleProjection"]))
    if title["titleMappingStatus"] == "MATCHED":
        checks.append(check("TARGET.TITLE.MATCHED", normalize_title(prd["title"]), normalize_title(target["jiraSummary"]), [str(paths["prd"]), "contract:titleProjection"]))
    else:
        checks.append(check("TARGET.TITLE.EXPLICIT_REASON", bool(title.get("mappingReason")), True, ["contract:titleProjection"]))
    if policy.get("requireCurrentIssueKeyInArtifacts", True):
        for artifact_name, artifact in (("PRD", prd), ("JIRA_DESCRIPTION", jira)):
            checks.append(check(f"TARGET.{artifact_name}.CURRENT_KEY", target["issueKey"] in artifact["text"], True, [str(paths[artifact_name.replace("_", "").lower()]) if artifact_name == "PRD" else str(paths["jiraDescription"])]))
    for field_name, expected in (("sourceIssue", lineage.get("sourceIssue")), ("parentIssue", lineage.get("parentIssue"))):
        if expected:
            observed = expected in prd["text"] or expected in jira["text"]
            checks.append(check(f"LINEAGE.{field_name.upper()}", observed, True, [str(paths["prd"]), str(paths["jiraDescription"])]))
    if policy.get("rejectInternalMetadataInExternalDescription", True):
        markers = contains_internal_metadata(jira["text"])
        checks.append(check("JIRA_DESCRIPTION.NO_INTERNAL_METADATA", markers, [], [str(paths["jiraDescription"])]))
    status = contract["statusProjection"]
    checks.append(check("STATUS.SEPARATED", all(key in status for key in ("jiraStatus", "reviewVerdict", "g1Verdict", "prdStatus")), True, ["contract:statusProjection"]))
    for name, path in paths.items():
        if name in {"prd", "jiraDescription"} or not path.exists():
            continue
        artifact = artifact_metadata(path)
        checks.append(check(f"TARGET.{name.upper()}.CURRENT_KEY", target["issueKey"] in artifact["text"], True, [str(path)]))
    return {
        "schemaVersion": 1,
        "reportId": "JIRA-PROJECTION-" + hashlib.sha256((contract["contractId"] + target["issueKey"]).encode()).hexdigest()[:16],
        "contractId": contract["contractId"],
        "status": "PASS" if all(item["status"] == "passed" for item in checks) else "BLOCKED",
        "checks": checks,
        "createdAt": now(),
    }
