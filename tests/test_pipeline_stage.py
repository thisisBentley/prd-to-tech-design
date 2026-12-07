import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
sys.path.insert(0, str(TOOLS))
from pipeline_stage import run_stage


class PipelineStageTests(unittest.TestCase):
    def test_stage_result_has_stable_contract(self):
        with tempfile.TemporaryDirectory() as td:
            result = run_stage("TEST_STAGE", [sys.executable, "-c", "import json; print(json.dumps({'status':'PASS'}))"], Path(td))
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["stageId"], "TEST_STAGE")
            self.assertEqual(result["result"]["status"], "PASS")

    def test_stage_failure_is_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            result = run_stage("TEST_FAILURE", [sys.executable, "-c", "raise SystemExit(3)"], Path(td), expect_zero=False)
            self.assertEqual(result["status"], "FAILED")
            self.assertEqual(result["returnCode"], 3)
            self.assertTrue(result["errors"])


if __name__ == "__main__":
    unittest.main()
