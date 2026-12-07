#!/usr/bin/env python3
"""Shared execution contract for Delivery Pipeline stages."""
from __future__ import annotations

import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_stage(stage_id: str, argv: list[str], cwd: Path, expect_zero: bool = True) -> dict[str, Any]:
    started = now()
    start = time.monotonic()
    process = subprocess.run(argv, cwd=cwd, text=True, capture_output=True, check=False)
    finished = now()
    parsed: Any = {}
    if process.stdout.strip():
        try:
            parsed = json.loads(process.stdout)
        except json.JSONDecodeError:
            parsed = {}
    errors = [] if process.returncode == 0 else [process.stderr.strip() or f"stage exited with {process.returncode}"]
    result = {
        "schemaVersion": 1,
        "stageId": stage_id,
        "status": "PASS" if process.returncode == 0 else "FAILED",
        "returnCode": process.returncode,
        "command": argv,
        "outputs": [],
        "errors": errors,
        "startedAt": started,
        "finishedAt": finished,
        "durationSeconds": round(time.monotonic() - start, 3),
        "result": parsed,
        "stdout": process.stdout,
        "stderr": process.stderr,
    }
    if expect_zero and process.returncode != 0:
        raise RuntimeError(f"pipeline stage failed ({stage_id}): {' '.join(argv)}\n{process.stdout}\n{process.stderr}")
    return result
