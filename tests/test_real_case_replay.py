import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
REPLAY = TOOLS / "replay_real_case.py"


class RealCaseReplayTests(unittest.TestCase):
    def test_replay_imports_real_inputs_and_accepts_reentry(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            artifact = base / "PRD.md"
            artifact.write_text("# Real candidate\n", encoding="utf-8")
            rule_pack = base / "rule-pack.json"
            rule_pack.write_text(json.dumps({"schemaVersion": 1, "rulePackId": "RP-REPLAY", "rules": []}), encoding="utf-8")
            findings = base / "findings.json"
            findings.write_text(json.dumps([{"findingId": "F-REAL-1", "severity": "BLOCKING", "decisionRequired": False}]), encoding="utf-8")
            decisions = base / "decisions.jsonl"
            decisions.write_text(json.dumps({"decisionId": "D-REAL-1", "status": "confirmed", "owner": "product"}) + "\n", encoding="utf-8")
            patches = base / "patches.jsonl"
            patches.write_text(json.dumps({"patchId": "P-REAL-1", "revision": "r44", "afterHash": "b" * 64}) + "\n", encoding="utf-8")
            reverify = base / "reverify.json"
            reverify.write_text(json.dumps({"status": "CLOSED", "closedFindingIds": ["F-REAL-1"], "newBlockingFindingIds": []}), encoding="utf-8")
            manifest = base / "replay-manifest.json"
            manifest.write_text(json.dumps({
                "schemaVersion": 1,
                "caseId": "ZY20260119-1043",
                "workflowId": "WF-REAL-1043",
                "requirementName": "Real 1043 Replay",
                "revision": "r44",
                "toStage": "DELIVERY_REVIEW",
                "artifactProfile": "PRD_ONLY",
                "prototypeStatus": "NOT_TRIGGERED",
                "uiOwnership": "NONE",
                "rulePackId": "RP-REPLAY",
                "rulePackHash": __import__("hashlib").sha256(rule_pack.read_bytes()).hexdigest(),
                "artifacts": [{"kind": "PRD", "path": "PRD.md"}],
                "findingsPath": "findings.json",
                "decisionsPath": "decisions.jsonl",
                "patchesPath": "patches.jsonl",
                "reverifyPath": "reverify.json",
            }, ensure_ascii=False), encoding="utf-8")
            run_root = base / "run"
            proc = subprocess.run([sys.executable, "-B", str(REPLAY), "--run-root", str(run_root), "--manifest", str(manifest)], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "PASS", report)
            self.assertEqual(report["reentryStatus"], "ACCEPTED")
            self.assertEqual(report["finalRevision"], "r44")
            state = json.loads((run_root / ".agents" / "orchestration.json").read_text(encoding="utf-8"))
            self.assertEqual(state["currentStage"], "DELIVERY_REVIEW")
            self.assertEqual(state["reentry"][0]["acceptedRevision"], "r44")
            bundle = Path(report["evidenceBundlePath"])
            self.assertTrue((bundle / "findings.json").exists())
            self.assertTrue((bundle / "decisions.jsonl").exists())
            self.assertTrue((bundle / "patches.jsonl").exists())
            self.assertTrue((bundle / "reentry.jsonl").exists())

    def test_replay_rejects_unclosed_finding(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            artifact = base / "PRD.md"
            artifact.write_text("# Real candidate\n", encoding="utf-8")
            findings = base / "findings.json"
            findings.write_text(json.dumps([{"findingId": "F-REAL-1", "severity": "BLOCKING"}]), encoding="utf-8")
            decisions = base / "decisions.json"; decisions.write_text("[]", encoding="utf-8")
            patches = base / "patches.json"; patches.write_text("[]", encoding="utf-8")
            reverify = base / "reverify.json"
            reverify.write_text(json.dumps({"status": "CLOSED", "closedFindingIds": [], "newBlockingFindingIds": []}), encoding="utf-8")
            manifest = base / "replay-manifest.json"
            manifest.write_text(json.dumps({
                "caseId": "CASE-BAD", "workflowId": "WF-BAD", "requirementName": "Bad Replay", "revision": "r1",
                "artifacts": [{"kind": "PRD", "path": "PRD.md"}], "findingsPath": "findings.json",
                "decisionsPath": "decisions.json", "patchesPath": "patches.json", "reverifyPath": "reverify.json",
            }), encoding="utf-8")
            proc = subprocess.run([sys.executable, "-B", str(REPLAY), "--run-root", str(base / "run"), "--manifest", str(manifest)], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("not accepted", " ".join(report["errors"]))


if __name__ == "__main__":
    unittest.main()
