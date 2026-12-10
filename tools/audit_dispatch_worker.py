#!/usr/bin/env python3
"""Dispatch an Audit Job to the deterministic checker or the Codex audit adapter."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
Q1_WORKER = ROOT / "audit_q1_deterministic_worker.py"
CODEX_WORKER = ROOT / "audit_worker.py"


def main() -> int:
    if "--job" not in sys.argv or "--out" not in sys.argv:
        print("--job and --out are required", file=sys.stderr)
        return 2
    job = Path(sys.argv[sys.argv.index("--job") + 1]).resolve()
    out = Path(sys.argv[sys.argv.index("--out") + 1]).resolve()
    envelope = json.loads(job.read_text(encoding="utf-8"))
    job_id = str((envelope.get("job") or {}).get("jobId", ""))
    executor_type = str((envelope.get("job") or {}).get("executorType", ""))
    if executor_type == "DETERMINISTIC" and job_id.endswith("Q1-CLOSURE-DETERMINISTIC"):
        completed = subprocess.run([sys.executable, str(Q1_WORKER), "--job", str(job), "--out", str(out)], check=False)
        return completed.returncode
    argv = [sys.executable, str(CODEX_WORKER), *sys.argv[1:]]
    os.execv(sys.executable, argv)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
