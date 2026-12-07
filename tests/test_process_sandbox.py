from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
sys.path.insert(0, str(SCRIPTS))
from process_sandbox import prepare, sandbox_profile, select_provider, wrap_command


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ProcessSandboxTests(unittest.TestCase):
    def make_task(self, root: Path):
        frozen = root / "artifacts" / "PRD.md"
        frozen.parent.mkdir(parents=True)
        frozen.write_text("frozen\n", encoding="utf-8")
        result = root / ".agents" / "results" / "TASK.json"
        task = {
            "taskId": "TASK-SANDBOX",
            "runtime": "process",
            "inputs": [{"path": "artifacts/PRD.md", "sha256": sha(frozen)}],
            "processSandbox": {
                "mode": "WORKSPACE_WRITE",
                "providerPreference": "SANDBOX_EXEC",
                "allowedWritePaths": ["out", ".agents/results"],
                "requireEnforcement": True,
            },
        }
        return task, frozen, result

    def test_profile_allows_only_result_temp_and_declared_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            task, frozen, result = self.make_task(root)
            task["_sandboxResultPath"] = str(result)
            profile = sandbox_profile(root, task)
            self.assertIn("(deny default)", profile)
            self.assertIn(f'(literal "{result.resolve()}")', profile)
            self.assertIn(f'(subpath "{(root / "out").resolve()}")', profile)
            self.assertNotIn(f'(subpath "{frozen.parent.resolve()}")', profile)

    def test_unavailable_provider_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            task, frozen, result = self.make_task(root)
            with mock.patch("process_sandbox.select_provider", return_value=("NONE", False, "provider missing")):
                wrapped, report, errors, env = wrap_command(task, root, [sys.executable, "-c", "pass"], result)
            self.assertEqual(wrapped, [sys.executable, "-c", "pass"])
            self.assertEqual(report["status"], "UNAVAILABLE")
            self.assertTrue(errors and "SANDBOX_PROVIDER_UNAVAILABLE" in errors[0])
            self.assertEqual(env, {})

    def test_real_provider_blocks_frozen_input_write_when_available(self):
        provider, available, detail = select_provider("AUTO")
        if not available:
            self.skipTest(f"process sandbox unavailable: {provider}: {detail}")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            task, frozen, result = self.make_task(root)
            task["processSandbox"]["providerPreference"] = provider
            result.parent.mkdir(parents=True, exist_ok=True)
            code = "from pathlib import Path; Path('" + str(result) + "').write_text('ok'); Path('" + str(frozen) + "').write_text('tampered')"
            wrapped, report, errors, env = wrap_command(task, root, [sys.executable, "-c", code], result)
            self.assertFalse(errors, errors)
            proc = subprocess.run(wrapped, cwd=root, env={**__import__('os').environ, **env}, text=True, capture_output=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(frozen.read_text(encoding="utf-8"), "frozen\n")
            self.assertEqual(result.read_text(encoding="utf-8"), "ok")
            self.assertTrue(report["enforced"])


if __name__ == "__main__":
    unittest.main()
