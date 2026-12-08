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
from execution_evidence import EvidenceWriter, latest_bundle, sha256_file, verify_bundle  # noqa: E402

RUNNER = TOOLS / "external_check_runner.py"
METRICS = TOOLS / "evidence_metrics.py"


class ExternalEvidenceTests(unittest.TestCase):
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
        self.root = Path(self.tmp.name) / "RUN"
        self.root.mkdir()
        self.candidate = self.root / "candidate.md"
        self.candidate.write_text("# candidate\n", encoding="utf-8")
        self.writer = EvidenceWriter.create(self.root, "WF-EXT", case_id="CASE-EXT", run_id="run-ext-1")
        self.writer.update_artifacts({"finalRevision": "r2", "artifacts": [{"kind": "PRD", "path": str(self.candidate), "sha256": sha256_file(self.candidate)}]})
        self.writer.record_finding({"findingId": "F-1", "severity": "BLOCKING", "decisionRequired": False})
        self.writer.record_reverify({"findingId": "F-1", "status": "CLOSED", "newBlockingFindingIds": []})
        self.writer.record_patch({"patchId": "P-1", "revision": "r2", "afterHash": sha256_file(self.candidate)})
        self.writer.record_reentry({"fromState": "CAPABILITY_REVERIFY", "toState": "MAINLINE_REENTRY", "acceptedRevision": "r2"})

    def run_cli(self, tool, *args, expect=0):
        proc = subprocess.run([sys.executable, "-B", str(tool), *map(str, args)], text=True, capture_output=True)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def test_external_runner_keeps_raw_output_and_hash(self):
        result = self.run_cli(
            RUNNER, "--run-root", self.root, "--tool-id", "gitlab-prd-tool",
            "--tool-version", "V2.3.0", "--tool-commit", "abc123", "--candidate", self.candidate,
            "--check-id", "ext-1", "--", sys.executable, "-B", "-c",
            'import json; print(json.dumps({"status": "PASS", "findings": []}))',
        )
        self.assertEqual(result["status"], "PASS", result)
        self.assertTrue((self.writer.bundle_dir / "external-checks" / "ext-1" / "stdout.raw").exists())
        self.assertTrue((self.writer.bundle_dir / "external-checks" / "ext-1" / "stderr.raw").exists())
        self.writer.record_final_gate({"status": "PASS", "checks": [{"checkId": "FINAL.EVIDENCE.BUNDLE", "status": "passed"}]})
        self.writer.seal()
        self.assertEqual(verify_bundle(self.writer.bundle_dir)["status"], "PASS")
        index = json.loads((self.writer.bundle_dir / "evidence-index.json").read_text())
        self.assertIn("external-checks/ext-1/stdout.raw", index["files"])

    def test_external_runner_fails_nonzero_command(self):
        result = self.run_cli(
            RUNNER, "--run-root", self.root, "--tool-id", "gitlab-prd-tool",
            "--tool-version", "V2.3.0", "--candidate", self.candidate,
            "--check-id", "ext-fail", "--", sys.executable, "-B", "-c", "raise SystemExit(2)",
            expect=1,
        )
        self.assertEqual(result["status"], "FAIL")
        self.writer.record_final_gate({"status": "PASS", "checks": []})
        self.writer.seal()
        events = (self.writer.bundle_dir / "external-check.jsonl").read_text(encoding="utf-8")
        self.assertIn('"status":"FAIL"', events)


    def test_registered_adapter_runs_and_records_adapter_identity(self):
        config = self.root / "adapters.json"
        config.write_text(json.dumps({"schemaVersion": 1, "adapters": [{
            "adapterId": "fixture-adapter", "displayName": "Fixture", "toolVersion": "fixture-v1",
            "enabled": True, "command": [sys.executable, "-B", "-c", "import json; print(json.dumps({'status':'PASS'}))"],
            "timeoutSeconds": 10, "status": "CONFIGURED", "notes": "fixture"
        }]}), encoding="utf-8")
        result = self.run_cli(
            RUNNER, "--run-root", self.root, "--adapter-config", config, "--adapter-id", "fixture-adapter",
            "--candidate", self.candidate, "--check-id", "adapter-1",
        )
        self.assertEqual(result["status"], "PASS", result)
        event = json.loads((self.writer.bundle_dir / "external-check.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(event["adapterId"], "fixture-adapter")
        self.assertEqual(event["adapterStatus"], "CONFIGURED")
        self.assertEqual(event["toolVersion"], "fixture-v1")

    def test_unconfigured_adapter_fails_without_running(self):
        config = self.root / "adapters.json"
        config.write_text(json.dumps({"schemaVersion": 1, "adapters": [{
            "adapterId": "gitlab", "displayName": "GitLab", "toolVersion": "V2.3.0",
            "enabled": False, "command": [], "timeoutSeconds": 10, "status": "UNCONFIGURED", "notes": "not wired"
        }]}), encoding="utf-8")
        result = self.run_cli(
            RUNNER, "--run-root", self.root, "--adapter-config", config, "--adapter-id", "gitlab",
            "--candidate", self.candidate, expect=1,
        )
        self.assertEqual(result["status"], "UNCONFIGURED")
        self.assertFalse((self.writer.bundle_dir / "external-check.jsonl").read_text(encoding="utf-8").strip())

    def test_metrics_are_derived_from_sealed_evidence(self):
        self.run_cli(
            RUNNER, "--run-root", self.root, "--tool-id", "gitlab-prd-tool",
            "--tool-version", "V2.3.0", "--candidate", self.candidate,
            "--check-id", "ext-metrics", "--", sys.executable, "-B", "-c",
            'import json; print(json.dumps({"status": "PASS"}))',
        )
        self.writer.record_final_gate({"status": "PASS", "checks": []})
        self.writer.seal()
        result = self.run_cli(METRICS, "--bundle", self.writer.bundle_dir)
        self.assertEqual(result["status"], "PASS", result)
        metrics = result["metrics"]
        self.assertEqual(metrics["findingClosureRate"], 1.0)
        self.assertEqual(metrics["reentrySuccessRate"], 1.0)
        self.assertEqual(metrics["externalCheckPassCount"], 1)
        self.assertTrue(metrics["externalZeroBlocking"])
        self.assertIsNone(metrics["falsePositiveRate"])
        self.assertIn("falsePositiveRate", result["unverifiedMetrics"])


if __name__ == "__main__":
    unittest.main()
