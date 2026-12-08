import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
sys.path.insert(0, str(TOOLS))
from execution_evidence import EvidenceError, EvidenceWriter, sha256_file, verify_bundle  # noqa: E402

INDEX = TOOLS / "evidence_index.py"
REVIEW = TOOLS / "independent_evidence_review.py"
FINAL_GATE = TOOLS / "final_gatekeeper.py"


class EvidenceGovernanceTests(unittest.TestCase):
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
        self.rule_pack = self.root / "rule-pack.json"
        self.rule_pack.write_text(json.dumps({"schemaVersion": 1, "rulePackId": "RP-TEST", "rules": []}), encoding="utf-8")
        self.artifact = self.root / "PRD.md"
        self.artifact.write_text("# PRD\n", encoding="utf-8")

    def run_cli(self, tool, *args, expect=0):
        proc = subprocess.run([sys.executable, "-B", str(tool), *map(str, args)], text=True, capture_output=True)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def make_bundle(self, external=True, run_id="run-governance", seal=True):
        writer = EvidenceWriter.create(
            self.root,
            "WF-GOV",
            case_id="CASE-1",
            run_id=run_id,
            executor_id="orchestrator",
            authority_id="mainline",
            rule_pack_id="RP-TEST",
            rule_pack_hash=sha256_file(self.rule_pack),
        )
        writer.record_finding({
            "findingId": "F-1",
            "ruleId": "QA.B1",
            "severity": "BLOCKING",
            "decisionRequired": True,
            "password": "super-secret-password",
            "nested": {"authorization": "Bearer top-secret-token"},
        })
        writer.record_decision({"decisionId": "D-1", "status": "confirmed", "decisionRequired": True, "owner": "product", "apiKey": "sk-1234567890abcdef"})
        writer.record_patch({"patchId": "P-1", "beforeHash": "a" * 64, "afterHash": "b" * 64, "revision": "r2"})
        writer.record_reverify({"findingId": "F-1", "status": "CLOSED", "newBlockingFindingIds": []})
        writer.record_reentry({"fromState": "CAPABILITY_REVERIFY", "toState": "MAINLINE_REENTRY", "acceptedRevision": "r2"})
        writer.update_artifacts({"finalRevision": "r2", "artifacts": [{"kind": "PRD", "path": str(self.artifact.resolve()), "sha256": sha256_file(self.artifact)}]})
        writer.record_final_gate({"status": "PASS", "checks": [{"checkId": "FINAL.EVIDENCE.BUNDLE", "status": "passed"}]})
        if external:
            writer.record_external_check({"status": "PASS", "toolId": "gitlab-prd-tool", "candidateHash": sha256_file(self.artifact)})
        if seal:
            writer.seal()
        return writer


    def test_signing_required_fails_closed_without_secret(self):
        writer = EvidenceWriter.create(
            self.root,
            "WF-GOV",
            case_id="CASE-1",
            run_id="run-missing-secret",
            executor_id="orchestrator",
            authority_id="mainline",
            rule_pack_id="RP-TEST",
            rule_pack_hash=sha256_file(self.rule_pack),
        )
        writer.record_final_gate({"status": "PASS", "checks": [{"checkId": "FINAL.EVIDENCE.BUNDLE", "status": "passed"}]})
        os.environ.pop("EVIDENCE_SIGNING_SECRET", None)
        with self.assertRaises(EvidenceError):
            writer.seal()

    def test_final_gate_requires_evidence_by_default(self):
        result = self.run_cli(
            FINAL_GATE, "--run-root", self.root, "--requirement-name", "Evidence Required",
            "--skip-delivery", "--skip-tech", "--allow-missing-trust-kernel",
            "--allow-missing-submission-contract", "--allow-missing-consumer-acceptance",
            expect=1,
        )
        bundle_check = next(item for item in result["checks"] if item["checkId"] == "FINAL.EVIDENCE.BUNDLE")
        self.assertEqual(bundle_check["status"], "failed")

    def test_redaction_and_retention_manifest(self):
        writer = self.make_bundle()
        self.assertEqual(verify_bundle(writer.bundle_dir)["status"], "PASS")
        events_text = (writer.bundle_dir / "events.jsonl").read_text(encoding="utf-8")
        decisions_text = (writer.bundle_dir / "decisions.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("super-secret-password", events_text)
        self.assertNotIn("top-secret-token", events_text)
        self.assertNotIn("sk-1234567890abcdef", decisions_text)
        self.assertIn("[REDACTED]", events_text)
        manifest = json.loads((writer.bundle_dir / "run-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["evidencePolicyId"], "M7.7-EVIDENCE-POLICY-V1")
        self.assertEqual(manifest["trainingEligible"], False)
        self.assertIn("retainUntil", manifest)

    def test_query_access_and_export_permissions(self):
        writer = self.make_bundle()
        result = self.run_cli(INDEX, "query", "--run-root", self.root, "--role", "mainline", "--finding-id", "F-1")
        self.assertEqual(result["status"], "PASS")
        self.assertGreaterEqual(result["returned"], 1)
        denied = self.run_cli(INDEX, "query", "--run-root", self.root, "--role", "viewer", expect=1)
        self.assertEqual(denied["status"], "FAIL")
        out = Path(self.tmp.name) / "exported"
        exported = self.run_cli(INDEX, "export", "--run-root", self.root, "--role", "audit", "--out", out)
        self.assertEqual(exported["status"], "EXPORTED")
        export_manifest = json.loads((out / "evidence-export-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(export_manifest["trainingEligible"], False)
        mainline_export = self.run_cli(INDEX, "export", "--run-root", self.root, "--role", "mainline", "--out", Path(self.tmp.name) / "denied", expect=1)
        self.assertEqual(mainline_export["status"], "FAIL")
        self.assertTrue(writer.bundle_dir.exists())

    def test_archive_requires_approval_and_archiver_role(self):
        writer = self.make_bundle()
        denied = self.run_cli(INDEX, "archive", "--run-root", self.root, "--role", "audit", "--approval", self.root / "missing.json", expect=1)
        self.assertEqual(denied["status"], "FAIL")
        approval = self.root / "approval.json"
        approval.write_text(json.dumps({"schemaVersion": 1, "approvalId": "AP-1", "runId": "run-governance", "approvedBy": "security-owner", "approvedAt": "2026-11-25T00:00:00+00:00", "reason": "retention policy"}), encoding="utf-8")
        archived = self.run_cli(INDEX, "archive", "--run-root", self.root, "--role", "admin", "--approval", approval)
        self.assertEqual(archived["status"], "ARCHIVED")
        self.assertFalse(writer.bundle_dir.exists())
        self.assertTrue(Path(archived["target"]).exists())

    def test_independent_review_passes_complete_evidence(self):
        writer = self.make_bundle()
        out = self.root / ".agents" / "reviews" / "review.json"
        result = self.run_cli(
            REVIEW, "--run-root", self.root, "--bundle", writer.bundle_dir, "--rule-pack", self.rule_pack,
            "--reviewer-id", "independent-auditor", "--reviewer-context-id", "audit-context-1",
            "--reviewer-authority-id", "audit-authority", "--role", "audit",
            "--require-external", "--out", out,
        )
        self.assertEqual(result["status"], "PASS", result)
        self.assertFalse(result["releaseEligible"])
        self.assertFalse(result["trainingEligible"])
        self.assertTrue(out.exists())

    def test_independent_review_rejects_author_and_tampering(self):
        writer = self.make_bundle()
        same_author = self.run_cli(
            REVIEW, "--run-root", self.root, "--bundle", writer.bundle_dir, "--rule-pack", self.rule_pack,
            "--reviewer-id", "orchestrator", "--reviewer-context-id", "audit-context-1",
            "--reviewer-authority-id", "audit-authority", "--role", "audit",
            "--require-external", expect=1,
        )
        self.assertEqual(same_author["status"], "FAIL")
        final_gate = writer.bundle_dir / "final-gate.json"
        data = json.loads(final_gate.read_text(encoding="utf-8"))
        data["status"] = "FAIL"
        final_gate.write_text(json.dumps(data), encoding="utf-8")
        tampered = self.run_cli(
            REVIEW, "--run-root", self.root, "--bundle", writer.bundle_dir, "--rule-pack", self.rule_pack,
            "--reviewer-id", "independent-auditor", "--reviewer-context-id", "audit-context-1",
            "--reviewer-authority-id", "audit-authority", "--role", "audit",
            "--require-external", expect=1,
        )
        self.assertEqual(tampered["status"], "FAIL")



    def test_independent_review_supports_candidate_chain_before_final_seal(self):
        writer = self.make_bundle(seal=False)
        out = self.root / ".agents" / "reviews" / "candidate-review.json"
        result = self.run_cli(
            REVIEW, "--run-root", self.root, "--bundle", writer.bundle_dir, "--rule-pack", self.rule_pack,
            "--reviewer-id", "independent-auditor", "--reviewer-context-id", "audit-context-1",
            "--reviewer-authority-id", "audit-authority", "--role", "audit",
            "--require-external", "--out", out,
        )
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["reviewedBundleStatus"], "RUNNING")
        manifest = json.loads((writer.bundle_dir / "run-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(result["candidateChainRoot"], manifest["lastEventHash"])
        self.assertFalse((writer.bundle_dir / "evidence-index.json").exists())


    def test_evidence_only_gate_reviews_and_seals_without_release_claim(self):
        writer = self.make_bundle(external=False, run_id="run-evidence-only", seal=False)
        result = self.run_cli(
            FINAL_GATE, "--run-root", self.root, "--requirement-name", "Evidence Only",
            "--evidence-only", "--evidence-bundle", writer.bundle_dir,
            "--reviewer-id", "independent-auditor", "--reviewer-context-id", "audit-context-eo",
            "--reviewer-authority-id", "audit-authority", "--review-role", "audit",
            "--review-rule-pack", self.rule_pack, "--allow-missing-external",
        )
        self.assertEqual(result["status"], "EVIDENCE_ONLY_READY", result)
        self.assertFalse(result["releaseEligible"])
        self.assertFalse(result["m7ExitEligible"])
        manifest = json.loads((writer.bundle_dir / "run-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "SEALED")
        index = json.loads((writer.bundle_dir / "evidence-index.json").read_text(encoding="utf-8"))
        review = json.loads(Path(result["independentEvidenceReview"]).read_text(encoding="utf-8"))
        self.assertEqual(index["reviewedChainRoot"], review["candidateChainRoot"])
        self.assertTrue((writer.bundle_dir / "evidence-index.json").exists())

    def test_final_gate_binds_independent_review_check(self):
        writer = self.make_bundle()
        out = self.root / ".agents" / "reviews" / "review.json"
        self.run_cli(
            REVIEW, "--run-root", self.root, "--bundle", writer.bundle_dir, "--rule-pack", self.rule_pack,
            "--reviewer-id", "independent-auditor", "--reviewer-context-id", "audit-context-1",
            "--reviewer-authority-id", "audit-authority", "--role", "audit",
            "--require-external", "--out", out,
        )
        result = self.run_cli(
            FINAL_GATE, "--run-root", self.root, "--requirement-name", "Governance Demo",
            "--skip-delivery", "--skip-tech", "--allow-missing-trust-kernel",
            "--allow-missing-submission-contract", "--allow-missing-consumer-acceptance",
            "--evidence-bundle", writer.bundle_dir, "--require-evidence",
            "--independent-evidence-review", out, "--require-independent-review", expect=1,
        )
        review_check = next(item for item in result["checks"] if item["checkId"] == "FINAL.EVIDENCE.INDEPENDENT_REVIEW")
        self.assertEqual(review_check["status"], "passed", review_check)

    def test_independent_review_marks_missing_external_unverified(self):
        writer = self.make_bundle(external=False, run_id="run-no-external")
        result = self.run_cli(
            REVIEW, "--run-root", self.root, "--bundle", writer.bundle_dir, "--rule-pack", self.rule_pack,
            "--reviewer-id", "independent-auditor", "--reviewer-context-id", "audit-context-1",
            "--reviewer-authority-id", "audit-authority", "--role", "audit", expect=1,
        )
        self.assertEqual(result["status"], "FAIL")
        external = next(item for item in result["checks"] if item["checkId"] == "REVIEW.EXTERNAL.BINDING")
        self.assertEqual(external["status"], "unverified")


if __name__ == "__main__":
    unittest.main()
