#!/usr/bin/env python3
"""Normalize PRD version-history row order without changing row content."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from prd_version_history import normalize_version_history


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prd", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    original = args.prd.read_text(encoding="utf-8")
    repaired, validation = normalize_version_history(original)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(repaired, encoding="utf-8")
    report = {
        "schemaVersion": 1,
        "repairId": "PRD-VERSION-HISTORY-REPAIR-" + hashlib.sha256(str(args.prd.resolve()).encode()).hexdigest()[:12],
        "status": "PASS" if validation["status"] in {"PASS", "NOT_APPLICABLE"} else "BLOCKED",
        "nonSemantic": True,
        "changed": original != repaired,
        "originalSha256": hashlib.sha256(original.encode()).hexdigest(),
        "repairedSha256": hashlib.sha256(repaired.encode()).hexdigest(),
        "validation": validation,
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "changed": report["changed"], "versions": validation["versions"], "out": str(args.out.resolve()), "report": str(args.report.resolve())}, ensure_ascii=False))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
