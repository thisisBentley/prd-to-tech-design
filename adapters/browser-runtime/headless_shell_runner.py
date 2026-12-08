#!/usr/bin/env python3
"""Real Chromium headless-shell runner for standalone prototype smoke verification."""
from __future__ import annotations

import glob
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
    candidates.extend(sorted(glob.glob(str(Path.home() / "Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell")), reverse=True))
    for value in candidates:
        if value and Path(value).is_file() and os.access(value, os.X_OK):
            return Path(value)
    raise FileNotFoundError("Chromium headless shell not found")


def command_for(browser: Path, prototype: Path, screenshot: Path) -> list[str]:
    return [
        str(browser),
        "--headless",
        "--single-process",
        "--no-sandbox",
        "--disable-gpu",
        "--disable-software-rasterizer",
        "--hide-scrollbars",
        "--window-size=1440,900",
        f"--screenshot={screenshot}",
        "--dump-dom",
        prototype.as_uri(),
    ]


def main() -> int:
    request = json.load(sys.stdin)
    prototype = Path(request["prototypePath"]).resolve()
    evidence_dir = Path(request.get("evidenceDir") or prototype.parent / "runtime-evidence").resolve()
    evidence_dir.mkdir(parents=True, exist_ok=True)
    browser = find_browser()
    prefix = evidence_dir / "runtime"
    dom_path = prefix.with_suffix(".dom.html")
    screenshot_path = prefix.with_suffix(".png")
    stderr_path = prefix.with_suffix(".stderr.log")

    version_process = subprocess.run([str(browser), "--version"], capture_output=True, text=True, timeout=10, check=False)
    version = (version_process.stdout or version_process.stderr).strip()
    dom = ""
    stderr = ""
    return_code = None
    timed_out = False
    try:
        process = subprocess.run(
            command_for(browser, prototype, screenshot_path),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        dom = process.stdout or ""
        stderr = process.stderr or ""
        return_code = process.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        dom = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        stderr += "\nBROWSER_TIMEOUT"
        return_code = -1

    dom_path.write_text(dom, encoding="utf-8")
    stderr_path.write_text(stderr, encoding="utf-8")
    page_loaded = bool(re.search(r"<html[\s>]|<!doctype html", dom, re.I))
    fatal_match = re.search(
        r"(FATAL:|MachPortRendezvous|bootstrap_check_in|Aw, Snap|ERR_FILE_NOT_FOUND|BROWSER_TIMEOUT|chrome-headless-shell.*crash)",
        stderr + "\n" + dom,
        re.I,
    )
    environment_match = re.search(
        r"(MachPortRendezvous|bootstrap_check_in|Permission denied \(1100\)|sandbox_apply: Operation not permitted)",
        stderr,
        re.I,
    )
    checks = [
        {
            "checkId": "BROWSER.EXECUTABLE",
            "status": "passed" if version else "failed",
            "observed": version or "version unavailable",
            "expected": "Chromium headless shell executable",
            "evidenceRefs": [str(stderr_path)],
        },
        {
            "checkId": "BROWSER.LAUNCH",
            "status": "passed" if return_code is not None and return_code >= 0 else "failed",
            "observed": version or "launch attempted",
            "expected": "Chromium headless shell launches",
            "evidenceRefs": [str(dom_path), str(stderr_path)],
        },
        {
            "checkId": "BROWSER.PAGE_LOADED",
            "status": "passed" if page_loaded else "failed",
            "observed": len(dom),
            "expected": "prototype DOM rendered",
            "evidenceRefs": [str(dom_path)],
        },
        {
            "checkId": "BROWSER.NO_FATAL_ERROR",
            "status": "failed" if fatal_match else "passed",
            "observed": fatal_match.group(0) if fatal_match else "none",
            "expected": "no browser/page fatal errors",
            "evidenceRefs": [str(dom_path), str(stderr_path)],
        },
        {
            "checkId": "BROWSER.RUNNER",
            "status": "passed" if return_code == 0 else "failed",
            "observed": f"returnCode={return_code}",
            "expected": "zero",
            "evidenceRefs": [str(stderr_path)],
        },
    ]
    if page_loaded and return_code == 0:
        status = "PASS"
        browser_error = None
    elif environment_match and not page_loaded:
        status = "ENVIRONMENT_BLOCKED"
        browser_error = environment_match.group(0)
    else:
        status = "FAIL"
        browser_error = fatal_match.group(0) if fatal_match else f"browser runner exited {return_code}"

    payload = {
        "schemaVersion": 2,
        "status": status,
        "executionMode": "real-browser",
        "runtimeEvidenceLevel": "REAL_BROWSER",
        "browserVersion": version,
        "workflowId": request.get("workflowId"),
        "prototypeRevision": request.get("prototypeRevision"),
        "runRoot": request.get("runRoot"),
        "screenshots": [str(screenshot_path)] if screenshot_path.is_file() else [],
        "domSnapshots": [str(dom_path)],
        "traces": [],
        "consoleErrors": [],
        "pageErrors": [],
        "requestFailures": [],
        "scenarioResults": [],
        "checks": checks,
        "environmentError": browser_error if status == "ENVIRONMENT_BLOCKED" else None,
        "error": browser_error,
        "returnCode": return_code,
        "stderrPath": str(stderr_path),
        "stderr": stderr[-8000:],
        "checkedAt": datetime.now(timezone.utc).isoformat(),
    }
    print(json.dumps(payload, ensure_ascii=False))
    if status == "PASS":
        return 0
    if status == "ENVIRONMENT_BLOCKED":
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
