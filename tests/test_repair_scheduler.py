import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
SCHEDULER = TOOLS / "repair_scheduler.py"
EVIDENCE = TOOLS / "execution_evidence.py"

sys.path.insert(0, str(TOOLS))
from repair_scheduler import plan  # noqa: E402


class RepairSchedulerTests(unittest.TestCase):
    def test_decision_required_always_goes_to_human(self):
        result = plan([{"findingId": "F-1", "severity": "BLOCKING", "decisionRequired": True, "autoFixable": True, "writeScope": ["PRD"]}])
        route = result["routes"][0]
        self.assertEqual(route["route"], "ASK_HUMAN")
        self.assertEqual(route["reason"], "DECISION_REQUIRED")
        self.assertTrue(route["blockedAutoFix"])

    def test_auto_fix_requires_explicit_scope(self):
        result = plan([{"findingId": "F-1", "severity": "NON_BLOCKING", "autoFixable": True}])
        self.assertEqual(result["routes"][0]["route"], "ESCALATE")
        self.assertEqual(result["routes"][0]["reason"], "AUTO_FIX_WRITE_SCOPE_MISSING")

    def test_safe_fix_with_scope_is_auto_fix(self):
        result = plan([{"findingId": "F-1", "severity": "NON_BLOCKING", "autoFixable": True, "writeScope": ["PRD §3"]}])
        self.assertEqual(result["routes"][0]["route"], "AUTO_FIX")
        self.assertEqual(result["summary"]["AUTO_FIX"], 1)

    def test_unknown_finding_escalates(self):
        result = plan([{"findingId": "F-1", "severity": "BLOCKING", "ownerRole": "architect", "closeCondition": "close"}])
        self.assertEqual(result["routes"][0]["route"], "ESCALATE")

    def test_routing_can_be_written_into_evidence_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            findings = root / "findings.json"
            findings.write_text(json.dumps([{"findingId": "F-1", "severity": "NON_BLOCKING", "autoFixable": True, "writeScope": ["PRD"]}]), encoding="utf-8")
            init = subprocess.run([sys.executable, "-B", str(EVIDENCE), "init", "--run-root", str(root), "--workflow-id", "WF-1", "--run-id", "run-scheduler"], text=True, capture_output=True)
            self.assertEqual(init.returncode, 0, init.stdout + init.stderr)
            bundle = root / ".agents" / "evidence" / "runs" / "run-scheduler"
            proc = subprocess.run([sys.executable, "-B", str(SCHEDULER), "plan", "--findings", str(findings), "--evidence-bundle", str(bundle)], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result["status"], "PLANNED")
            self.assertEqual(result["evidenceEventId"], "evt-000002")
            actions = (bundle / "actions.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(actions), 1)
            self.assertIn("repair_routing_planned", actions[0])


if __name__ == "__main__":
    unittest.main()
