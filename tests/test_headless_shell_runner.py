from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "adapters" / "browser-runtime" / "headless_shell_runner.py"


class HeadlessShellRunnerTests(unittest.TestCase):
    def write_browser(self, path: Path, body: str) -> Path:
        path.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
        path.chmod(0o755)
        return path

    def run_runner(self, browser: Path, prototype: Path, evidence: Path):
        request = {
            "prototypePath": str(prototype),
            "evidenceDir": str(evidence),
            "workflowId": "WF-TEST",
            "prototypeRevision": "r1",
            "runRoot": str(evidence.parent),
        }
        environment = dict(os.environ)
        environment["PLAYWRIGHT_CHROMIUM_EXECUTABLE"] = str(browser)
        return subprocess.run([sys.executable, str(RUNNER)], input=json.dumps(request), text=True, capture_output=True, env=environment)

    def test_single_process_browser_outputs_real_page_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prototype = root / "Prototype.html"
            prototype.write_text("<!doctype html><html><body>ok</body></html>", encoding="utf-8")
            browser = self.write_browser(root / "fake-browser", """
import sys
from pathlib import Path
if '--version' in sys.argv:
    print('Fake Chromium 1.0')
    raise SystemExit(0)
for value in sys.argv:
    if value.startswith('--screenshot='):
        Path(value.split('=', 1)[1]).write_bytes(b'png')
print('<!doctype html><html><body>rendered</body></html>')
""")
            evidence = root / "evidence"
            process = self.run_runner(browser, prototype, evidence)
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            payload = json.loads(process.stdout)
            self.assertEqual(payload["status"], "PASS")
            self.assertEqual(payload["workflowId"], "WF-TEST")
            self.assertEqual(payload["prototypeRevision"], "r1")
            self.assertGreater((evidence / "runtime.dom.html").stat().st_size, 0)
            self.assertTrue((evidence / "runtime.png").is_file())
            self.assertTrue((evidence / "runtime.stderr.log").is_file())

    def test_environment_failure_is_classified_and_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prototype = root / "Prototype.html"
            prototype.write_text("<!doctype html><html></html>", encoding="utf-8")
            browser = self.write_browser(root / "fake-browser", """
import sys
if '--version' in sys.argv:
    print('Fake Chromium 1.0')
    raise SystemExit(0)
print('FATAL: MachPortRendezvous bootstrap_check_in Permission denied (1100)', file=sys.stderr)
raise SystemExit(133)
""")
            evidence = root / "evidence"
            process = self.run_runner(browser, prototype, evidence)
            self.assertEqual(process.returncode, 2, process.stdout + process.stderr)
            payload = json.loads(process.stdout)
            self.assertEqual(payload["status"], "ENVIRONMENT_BLOCKED")
            self.assertIn("MachPortRendezvous", payload["environmentError"])
            self.assertIn("FATAL", (evidence / "runtime.stderr.log").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
