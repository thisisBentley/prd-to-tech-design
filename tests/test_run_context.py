import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")


class RunContextTests(unittest.TestCase):
    def test_builds_and_updates_stable_context_id(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); out = root / ".agents" / "run-context.json"
            args = [sys.executable, str(TOOLS / "build_run_context.py"),
                    "--workflow-id", "WF-CONTEXT", "--revision", "r1",
                    "--run-root", root, "--artifact-root", root / "01-delivery",
                    "--artifact-profile", "PRD_ONLY", "--prototype-status", "NOT_TRIGGERED", "--ui-ownership", "NONE",
                    "--requirement-types", "CRUD,UI", "--audit-mode", "gate",
                    "--capability-repair-mode", "advisory", "--agent-enforcement-mode", "advisory",
                    "--spec-governance-mode", "advisory", "--out", out]
            first = subprocess.run(args, text=True, capture_output=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            document = json.loads(out.read_text())
            self.assertEqual(document["revision"], "r1")
            self.assertEqual(document["requirementTypes"], ["CRUD", "UI"])
            context_id = document["contextId"]
            second = subprocess.run(args[:args.index("--revision") + 1] + ["r2"] + args[args.index("--revision") + 2:] + ["--existing", out], text=True, capture_output=True)
            self.assertEqual(second.returncode, 0, second.stderr)
            updated = json.loads(out.read_text())
            self.assertEqual(updated["contextId"], context_id)
            self.assertEqual(updated["revision"], "r2")


if __name__ == "__main__":
    unittest.main()
