#!/usr/bin/env python3
"""Validate that a PRD change-history table is ordered from newest to oldest version."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from prd_version_history import validate_version_history


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prd", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = validate_version_history(args.prd.read_text(encoding="utf-8"))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "versions": report["versions"], "expectedOrder": report["expectedOrder"], "out": str(args.out.resolve())}, ensure_ascii=False))
    return 0 if report["status"] in {"PASS", "NOT_APPLICABLE"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
