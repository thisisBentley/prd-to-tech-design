#!/usr/bin/env python3
"""Deterministic local parity fixture. Never represents an external gate."""
from __future__ import annotations

import json
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")
tool = {"toolId": "gitlab-prd-tool", "version": "V2.3.0", "sourceCommit": "0000000"}
if "known-bad" in text:
    print(json.dumps({
        "verdict": "NEEDS_FIX",
        "tool": tool,
        "findings": [
            {"findingId": "F-PARITY-001", "ruleId": "B1.PERMISSION", "severity": "BLOCKING"},
        ],
        "ruleResults": [
            {"ruleId": "B1.PERMISSION", "status": "FAILED"},
            {"ruleId": "C2.FAILURE_RECOVERY", "status": "FAILED"},
        ],
    }))
else:
    print(json.dumps({"verdict": "PASS", "tool": tool, "findings": [], "ruleResults": []}))
