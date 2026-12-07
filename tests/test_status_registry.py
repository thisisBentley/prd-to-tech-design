import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")


class ComplexityAndStatusTests(unittest.TestCase):
    def execute(self, script, *args, expect=0):
        proc = subprocess.run([sys.executable, str(TOOLS / script), *map(str, args)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def test_status_registry_is_valid(self):
        result = self.execute("validate_status_registry.py", "--registry", ROOT / "config" / "status-registry.json")
        self.assertEqual(result["status"], "PASS")

    def test_unknown_status_transition_is_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "registry.json"
            value = json.loads((ROOT / "config" / "status-registry.json").read_text())
            value["statuses"][0]["allowedNextStates"].append("UNKNOWN_STATUS")
            path.write_text(json.dumps(value), encoding="utf-8")
            result = self.execute("validate_status_registry.py", "--registry", path, expect=1)
            self.assertEqual(result["status"], "BLOCKED")
            self.assertTrue(any("unknown allowedNextStates" in item for item in result["errors"]))

    def test_complexity_baseline_and_growth_budget(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "tools").mkdir(); (root / "schemas").mkdir(); (root / "tests").mkdir(); (root / "docs").mkdir(); (root / "config").mkdir()
            (root / "tools" / "delivery_pipeline.py").write_text("import argparse\np=argparse.ArgumentParser(); p.add_argument('--x')\n", encoding="utf-8")
            (root / "schemas" / "delivery-package-evidence.schema.json").write_text('{"properties":{"x":{}}}', encoding="utf-8")
            (root / "config" / "status-registry.json").write_text('{"statuses":[{"statusId":"PASS"}]}', encoding="utf-8")
            baseline = root / "baseline.json"; report = root / "report.json"
            first = self.execute("measure_complexity.py", "--root", root, "--baseline", baseline, "--out", report, "--write-baseline")
            self.assertEqual(first["status"], "BASELINE_CREATED")
            (root / "tools" / "new.py").write_text("x\n", encoding="utf-8")
            blocked = self.execute("measure_complexity.py", "--root", root, "--baseline", baseline, "--out", report, expect=1)
            self.assertEqual(blocked["status"], "COMPLEXITY_BUDGET_BLOCKED")
            passed = self.execute("measure_complexity.py", "--root", root, "--baseline", baseline, "--out", report, "--growth-reason", "C0 test fixture")
            self.assertEqual(passed["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
