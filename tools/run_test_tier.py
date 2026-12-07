#!/usr/bin/env python3
"""Run one deterministic test tier and emit a machine-readable report."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tier", choices=["fast", "contract", "pipeline", "release"], required=True)
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "test-tiers.json")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.resolve().read_text(encoding="utf-8"))
    tier = next((item for item in config.get("tiers", []) if item.get("tierId") == args.tier), None)
    if tier is None:
        raise SystemExit(f"unknown test tier: {args.tier}")
    if tier["mode"] == "discover":
        command = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
        modules: list[str] = []
    else:
        modules = list(tier.get("modules") or [])
        command = [sys.executable, "-m", "unittest", *modules]
    start = time.monotonic()
    process = subprocess.run(command, cwd=args.root.resolve(), text=True, capture_output=True, check=False)
    report = {
        "schemaVersion": 1,
        "tierId": args.tier,
        "status": "PASS" if process.returncode == 0 else "FAIL",
        "returnCode": process.returncode,
        "durationSeconds": round(time.monotonic() - start, 3),
        "command": command,
        "modules": modules,
        "stdoutTail": (process.stdout or "")[-12000:],
        "stderrTail": (process.stderr or "")[-12000:],
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    schema = schema_load(SCHEMA_DIR / "test-tier-report.schema.json")
    errors = schema_validate(report, schema, schema)
    if errors:
        raise SystemExit("; ".join(errors))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return process.returncode


if __name__ == "__main__":
    raise SystemExit(main())
