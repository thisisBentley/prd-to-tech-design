import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
sys.path.insert(0, str(TOOLS))
from execution_evidence import EvidenceWriter, sha256_file, verify_bundle  # noqa: E402


class EvidenceSigningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "RUN"
        self.root.mkdir()
        self.rule_pack = self.root / "rule-pack.json"
        self.rule_pack.write_text(json.dumps({"schemaVersion": 1, "rulePackId": "RP-SIGN", "rules": []}), encoding="utf-8")
        self.artifact = self.root / "PRD.md"
        self.artifact.write_text("# PRD\n", encoding="utf-8")

    def make_bundle(self, run_id="run-sign"):
        writer = EvidenceWriter.create(self.root, "WF-SIGN", case_id="CASE-SIGN", run_id=run_id, executor_id="orchestrator", authority_id="mainline", rule_pack_id="RP-SIGN", rule_pack_hash=sha256_file(self.rule_pack))
        writer.update_artifacts({"finalRevision": "r1", "artifacts": [{"kind": "PRD", "path": str(self.artifact), "sha256": sha256_file(self.artifact)}]})
        writer.record_finding({"findingId": "F-1", "severity": "BLOCKING"})
        writer.record_reverify({"findingId": "F-1", "status": "CLOSED", "newBlockingFindingIds": []})
        writer.record_patch({"patchId": "P-1", "revision": "r1", "afterHash": sha256_file(self.artifact)})
        writer.record_reentry({"acceptedRevision": "r1", "fromState": "CAPABILITY_REVERIFY", "toState": "MAINLINE_REENTRY"})
        writer.record_final_gate({"status": "PASS", "checks": [{"checkId": "FINAL.EVIDENCE.BUNDLE", "status": "passed"}]})
        return writer

    def test_signed_seal_verifies_and_detects_tamper(self):
        with mock.patch.dict(os.environ, {"EVIDENCE_SIGNING_SECRET": "unit-test-secret"}):
            writer = self.make_bundle()
            sealed = writer.seal()
            self.assertEqual(sealed["status"], "PASS", sealed)
            index = json.loads((writer.bundle_dir / "evidence-index.json").read_text())
            self.assertEqual(index["signature"]["keyId"], "local-evidence-hmac-v1")
            self.assertNotIn("unit-test-secret", (writer.bundle_dir / "evidence-index.json").read_text())
            index["chainRoot"] = "f" * 64
            (writer.bundle_dir / "evidence-index.json").write_text(json.dumps(index), encoding="utf-8")
            broken = verify_bundle(writer.bundle_dir)
            self.assertEqual(broken["status"], "FAIL")
            self.assertTrue(any("signature" in item or "chainRoot" in item for item in broken["errors"]))

    def test_required_signing_without_secret_fails_closed(self):
        policy = json.loads((ROOT / "config" / "evidence-policy.json").read_text())
        policy["signing"]["required"] = True
        policy_path = self.root / "required-policy.json"
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        writer = EvidenceWriter.create(self.root, "WF-REQ", run_id="run-required", executor_id="orchestrator", authority_id="mainline", rule_pack_hash=sha256_file(self.rule_pack), policy_path=policy_path)
        writer.update_artifacts({"finalRevision": "r1", "artifacts": [{"kind": "PRD", "path": str(self.artifact), "sha256": sha256_file(self.artifact)}]})
        writer.record_final_gate({"status": "PASS", "checks": []})
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(Exception):
                writer.seal()


if __name__ == "__main__":
    unittest.main()
