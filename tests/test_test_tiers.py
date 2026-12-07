import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")


class TestTierTests(unittest.TestCase):
    def test_fast_tier_passes(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "fast.json"
            process = subprocess.run([sys.executable, str(TOOLS / "run_test_tier.py"), "--tier", "fast", "--root", ROOT, "--out", out], capture_output=True, text=True)
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            report = json.loads(out.read_text())
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["tierId"], "fast")


if __name__ == "__main__":
    unittest.main()
