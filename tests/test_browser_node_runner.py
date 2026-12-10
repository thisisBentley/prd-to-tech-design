from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "adapters" / "browser-runtime" / "playwright_node_runner.js"


class BrowserNodeRunnerTests(unittest.TestCase):
    def test_node_runner_is_syntax_valid_and_portable(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        self.assertTrue(RUNNER.is_file())
        process = subprocess.run([node, "--check", str(RUNNER)], text=True, capture_output=True)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        text = RUNNER.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", text)
        self.assertNotIn("/home/", text)
        self.assertIn("require('playwright')", text)
        self.assertIn("runtimeEvidenceLevel: 'REAL_BROWSER'", text)
        self.assertIn("scenarioId", text)
        self.assertIn("assert-hidden", text)
        self.assertIn("assert-disabled", text)

    def test_node_runner_reports_environment_block_without_playwright(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        process = subprocess.run(
            [node, str(RUNNER)],
            input='{"prototypePath":"/tmp/prototype.html","scenarios":[]}',
            text=True,
            capture_output=True,
            env={"PATH": "/usr/bin:/bin", "NODE_PATH": "/nonexistent"},
        )
        self.assertIn(process.returncode, {1, 2})
        self.assertIn('"status":"ENVIRONMENT_BLOCKED"', process.stdout.replace(" ", ""))


if __name__ == "__main__":
    unittest.main()
