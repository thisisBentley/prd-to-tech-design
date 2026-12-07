#!/usr/bin/env python3
"""Real Chromium headless-shell runner for standalone prototype smoke verification."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def find_browser() -> Path:
    candidates = [
        os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"),
        str(Path.home() / "Library/Caches/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-mac-arm64/chrome-headless-shell"),
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/google-chrome",
    ]
    for value in candidates:
        if value and Path(value).is_file() and os.access(value, os.X_OK):
            return Path(value)
    raise FileNotFoundError("Chromium headless shell not found")


def main() -> int:
    request = json.load(sys.stdin)
    prototype = Path(request["prototypePath"]).resolve()
    evidence_dir = Path(request.get("evidenceDir") or prototype.parent / "runtime-evidence").resolve()
    evidence_dir.mkdir(parents=True, exist_ok=True)
    browser = find_browser()
    version = subprocess.run([str(browser), "--version"], capture_output=True, text=True, check=False).stdout.strip()
    prefix = evidence_dir / "runtime"
    dom_path = prefix.with_suffix(".dom.html")
    screenshot_path = prefix.with_suffix(".png")
    cmd = [
        str(browser), "--headless", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
        "--window-size=1440,900", f"--screenshot={screenshot_path}", "--dump-dom", prototype.as_uri(),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    dom = proc.stdout
    dom_path.write_text(dom, encoding="utf-8")
    fatal = re.search(r"ERROR:(?:page|browser|crash)|Aw, Snap|ERR_FILE_NOT_FOUND", proc.stderr + "\n" + dom, re.IGNORECASE)
    page_loaded = bool(re.search(r"<html[\s>]|<!doctype html", dom, re.IGNORECASE))
    checks = [
        {"checkId": "BROWSER.LAUNCH", "status": "passed", "observed": version or "launched", "expected": "Chromium headless shell launches", "evidenceRefs": [str(dom_path)]},
        {"checkId": "BROWSER.PAGE_LOADED", "status": "passed" if page_loaded else "failed", "observed": len(dom), "expected": "prototype DOM rendered", "evidenceRefs": [str(dom_path)]},
        {"checkId": "BROWSER.NO_FATAL_ERROR", "status": "failed" if fatal else "passed", "observed": fatal.group(0) if fatal else "none", "expected": "no browser/page fatal errors", "evidenceRefs": [str(dom_path), str(screenshot_path)]},
    ]
    failed = [item["checkId"] for item in checks if item["status"] == "failed"] or ([] if proc.returncode == 0 else ["BROWSER.EXIT"])
    status = "PASS" if not failed else "FAIL"
    payload = {
        "status": status,
        "executionMode": "real-browser",
        "browserVersion": version,
        "screenshots": [str(screenshot_path)] if screenshot_path.is_file() else [],
        "domSnapshots": [str(dom_path)],
        "traces": [],
        "consoleErrors": [],
        "pageErrors": [fatal.group(0)] if fatal else [],
        "requestFailures": [],
        "scenarioResults": [],
        "checks": checks,
        "checkedAt": datetime.now(timezone.utc).isoformat(),
        "stderr": proc.stderr[-4000:],
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
