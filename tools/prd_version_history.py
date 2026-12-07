#!/usr/bin/env python3
"""Deterministic PRD version-history ordering checks and bounded normalization."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any

VERSION_RE = re.compile(r"\bv(\d+(?:\.\d+)+)\b", re.I)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def version_key(value: str) -> tuple[int, ...]:
    match = VERSION_RE.search(value)
    return tuple(int(part) for part in match.group(1).split(".")) if match else (-1,)


def find_history_table(lines: list[str]) -> tuple[int, int, str | None]:
    start = None
    section = None
    for index, line in enumerate(lines):
        if line.startswith("#") and re.search(r"版本.*变更|变更.*记录|change\s*history|version\s*history", line, re.I):
            start = index + 1
            section = line.lstrip("#").strip()
            break
    if start is None:
        return -1, -1, None
    end = len(lines)
    for index in range(start, len(lines)):
        if lines[index].startswith("#"):
            end = index
            break
    return start, end, section


def version_row_indices(lines: list[str], start: int, end: int) -> list[int]:
    return [index for index in range(start, end) if lines[index].lstrip().startswith("|") and VERSION_RE.search(lines[index])]


def validate_version_history(text: str) -> dict[str, Any]:
    lines = text.splitlines()
    start, end, section = find_history_table(lines)
    if start < 0:
        return {
            "schemaVersion": 1,
            "reportId": "PRD-VERSION-HISTORY-NA-" + hashlib.sha256(text.encode()).hexdigest()[:12],
            "status": "NOT_APPLICABLE",
            "section": None,
            "versions": [],
            "expectedOrder": [],
            "outOfOrder": False,
            "createdAt": now(),
        }
    indices = version_row_indices(lines, start, end)
    versions = [VERSION_RE.search(lines[index]).group(0).lower() for index in indices]
    expected = sorted(versions, key=version_key, reverse=True)
    return {
        "schemaVersion": 1,
        "reportId": "PRD-VERSION-HISTORY-" + hashlib.sha256((section or "") .encode() + text.encode()).hexdigest()[:12],
        "status": "PASS" if versions == expected else "BLOCKED",
        "section": section,
        "versions": versions,
        "expectedOrder": expected,
        "outOfOrder": versions != expected,
        "createdAt": now(),
    }


def normalize_version_history(text: str) -> tuple[str, dict[str, Any]]:
    lines = text.splitlines()
    start, end, section = find_history_table(lines)
    if start < 0:
        return text, validate_version_history(text)
    indices = version_row_indices(lines, start, end)
    sorted_rows = sorted((lines[index] for index in indices), key=lambda line: version_key(VERSION_RE.search(line).group(0)), reverse=True)
    for index, row in zip(indices, sorted_rows):
        lines[index] = row
    normalized = "\n".join(lines) + ("\n" if text.endswith("\n") else "")
    return normalized, validate_version_history(normalized)
