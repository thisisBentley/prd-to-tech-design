import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
EVIDENCE = TOOLS / "execution_evidence.py"
ORCH = TOOLS / "orchestrate.py"
FINAL_GATE = TOOLS / "final_gatekeeper.py"

sys.path.insert(0, str(TOOLS))
from execution_evidence import EvidenceError, EvidenceWriter, latest_bundle, verify_bundle  # noqa: E402


class ExecutionEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        previous_secret = os.environ.get("EVIDENCE_SIGNING_SECRET")
        os.environ["EVIDENCE_SIGNING_SECRET"] = "evidence-test-secret"
        def restore_secret():
            if previous_secret is None:
                os.environ.pop("EVIDENCE_SIGNING_SECRET", None)
            else:
                os.environ["EVIDENCE_SIGNING_SECRET"] = previous_secret
        self.addCleanup(restore_secret)
        self.root = Path(self.tmp.name) / "CASE-1"
        self.root.mkdir()

    def run_cli(self, *args, expect=0):
        proc = subprocess.run([sys.executable, "-B", *map(str, args)], text=True, capture_output=True)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def make_bundle(self):
        writer = EvidenceWriter.create(self.root, "WF-1", case_id="CASE-1", run_id="run-test-001")
        writer.record_stage_transition("DISCOVERY_AUTHORING", "DELIVERY_SEALED", "IN_PROGRESS")
        writer.record_finding({"findingId": "F-1", "ruleId": "R-1", "severity": "BLOCKING", "evidenceRefs": ["PRD#1"]})
        writer.record_decision({"decisionId": "D-1", "status": "confirmed", "decisionRequired": True, "owner": "product"})
        writer.record_patch({"patchId": "P-1", "beforeHash": "a" * 64, "afterHash": "b" * 64, "revision": "r2"})
        writer.record_reverify({"findingId": "F-1", "status": "CLOSED", "newBlockingFindingIds": []})
        writer.record_reentry({"fromState": "CAPABILITY_REVERIFY", "toState": "MAINLINE_REENTRY", "acceptedRevision": "r2"})
        writer.record_final_gate({"status": "PASS", "checks": [{"checkId": "FINAL.EVIDENCE.BUNDLE", "status": "passed"}]})
        return writer

    def test_bundle_round_trip_and_chain_verification(self):
        writer = self.make_bundle()
        result = writer.seal()
        self.assertEqual(result["status"], "PASS", result)
        self.assertTrue((writer.bundle_dir / "evidence-index.json").exists())
        self.assertTrue((writer.bundle_dir / "run-manifest.json").exists())
        self.assertTrue((writer.bundle_dir / "events.jsonl").exists())
        self.assertTrue((writer.bundle_dir / "reentry.jsonl").exists())
        self.assertTrue((writer.bundle_dir / "final-gate.json").exists())
        self.assertEqual(json.loads((writer.bundle_dir / "run-manifest.json").read_text())["status"], "SEALED")

    def test_tampered_event_is_rejected(self):
        writer = self.make_bundle()
        self.assertEqual(writer.seal()["status"], "PASS")
        events_path = writer.bundle_dir / "events.jsonl"
        lines = events_path.read_text(encoding="utf-8").splitlines()
        event = json.loads(lines[1])
        event["payload"]["severity"] = "NON_BLOCKING"
        lines[1] = json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        events_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = verify_bundle(writer.bundle_dir)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("payloadHash" in item or "eventHash" in item for item in result["errors"]))

    def test_tampered_indexed_file_is_rejected(self):
        writer = self.make_bundle()
        self.assertEqual(writer.seal()["status"], "PASS")
        final_gate = writer.bundle_dir / "final-gate.json"
        data = json.loads(final_gate.read_text(encoding="utf-8"))
        data["status"] = "FAIL"
        final_gate.write_text(json.dumps(data), encoding="utf-8")
        result = verify_bundle(writer.bundle_dir)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("indexed file hash mismatch: final-gate.json", result["errors"])

    def test_append_after_seal_is_rejected(self):
        writer = self.make_bundle()
        writer.seal()
        with self.assertRaises(EvidenceError):
            writer.record_action({"action": "too_late"})

    def test_orchestrate_init_creates_evidence_bundle(self):
        result = self.run_cli(
            ORCH, "init", "--run-root", self.root, "--workflow-id", "WF-ORCH",
            "--requirement-name", "Evidence Demo", "--evidence-run-id", "run-orch-001",
        )
        self.assertEqual(result["status"], "READY")
        self.assertEqual(result["evidenceRunId"], "run-orch-001")
        bundle = self.root / result["evidenceBundlePath"]
        self.assertTrue(bundle.is_dir())
        manifest = json.loads((bundle / "run-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["workflowId"], "WF-ORCH")
        self.assertEqual(manifest["status"], "RUNNING")

    def test_final_gate_requires_evidence_when_requested(self):
        result = self.run_cli(
            FINAL_GATE, "--run-root", self.root, "--requirement-name", "Evidence Demo",
            "--skip-delivery", "--skip-tech", "--require-evidence", expect=1,
        )
        evidence = [item for item in result["checks"] if item["checkId"] == "FINAL.EVIDENCE.BUNDLE"]
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["status"], "failed")
        self.assertIn("missing evidence bundle", evidence[0]["observed"])


if __name__ == "__main__":
    unittest.main()
