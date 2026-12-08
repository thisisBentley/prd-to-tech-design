#!/usr/bin/env python3
"""Validate semantic consistency of the current Roadmap's live sections."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


STALE_MARKERS = [
    "Data Collection Ledger / Sample Library",
    "当前状态：PLANNED / P0 NEXT",
    "代码改造：NOT_STARTED",
    "checkpoint 未推送",
    "DESIGN_READY=false",
    "U1/Q1 NEEDS_FIX",
]


def live_text(text: str) -> tuple[str, list[str]]:
    lines = text.splitlines()
    errors: list[str] = []
    current = "\n".join(lines[:220])
    start = next((index for index, line in enumerate(lines) if line.startswith("## 7.2B ")), None)
    end = next((index for index, line in enumerate(lines) if line.startswith("## 7.3A ")), None)
    if start is None or end is None or end <= start:
        errors.append("roadmap live section 7.2B..7.3A not found")
        section = ""
    else:
        section = "\n".join(lines[start:end])
    return current + "\n" + section, errors


def validate(roadmap: Path, expected_version: str | None = None, expected_baseline: str | None = None) -> list[str]:
    text = roadmap.read_text(encoding="utf-8")
    live, errors = live_text(text)
    for marker in STALE_MARKERS:
        if marker in live:
            errors.append(f"stale current-state marker: {marker}")
    if not re.search(r"^- 当前迭代：\d+$", live, re.M):
        errors.append("current iteration line missing")
    if "M7.7" not in live:
        errors.append("current live section does not mention M7.7")
    if "IN_PROGRESS" not in live:
        errors.append("current live section does not state IN_PROGRESS")
    if expected_version and expected_version not in live:
        errors.append(f"current live section does not mention version {expected_version}")
    if expected_baseline and expected_baseline not in live:
        errors.append(f"current live section does not mention baseline {expected_baseline}")
    if "M7 Exit：BLOCKED" not in live and "M7 Exit 仍为 `BLOCKED`" not in live and "M7 Exit 仍由" not in live:
        errors.append("current M7 Exit blocker statement missing")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roadmap", type=Path, required=True)
    parser.add_argument("--expected-version")
    parser.add_argument("--expected-baseline")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    errors = validate(args.roadmap.resolve(), args.expected_version, args.expected_baseline)
    result = {"schemaVersion": 1, "status": "PASS" if not errors else "FAIL", "roadmap": str(args.roadmap.resolve()), "errors": errors}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
