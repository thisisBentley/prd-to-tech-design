from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools") / "audit_q1_deterministic_worker.py"
GATES = ["R0", "G1", "O1", "U1", "U2", "QA"]


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Q1DeterministicWorkerTests(unittest.TestCase):
    def setup_job(self, root: Path):
        artifacts = root / "artifacts"
        artifacts.mkdir()
        artifact = artifacts / "artifact.txt"
        artifact.write_text("frozen\n", encoding="utf-8")
        context = artifacts.parent / ".audit-context"
        save(context / "input-manifest.json", {
            "schemaVersion": 1,
            "jobId": "AUD-Q1",
            "files": [{"path": "artifact.txt", "sha256": sha(artifact)}],
        })
        save(context / "job-audit-plan.json", {"schemaVersion": 1, "jobs": [{"jobId": "AUD-Q1"}]})
        revision = "r1"
        object_hashes = {"artifact.txt": sha(artifact)}
        gate_dir = artifacts / ".audit-evidence" / "gate-results" / revision
        for gate in GATES:
            save(gate_dir / f"{gate}.json", {
                "schemaVersion": 2,
                "gate": gate,
                "revision": revision,
                "result": "PASS",
                "blockingCount": 0,
                "findings": [],
                "objectHashes": object_hashes,
            })
        save(gate_dir / "summary.json", {
            "schemaVersion": 1,
            "revision": revision,
            "results": {gate: "PASS" for gate in GATES + ["Q1"]},
        })
        contract = artifacts / ".delivery" / "hardening" / "external-skill-contract.json"
        save(contract, {
            "schemaVersion": 1,
            "workflowId": "WF-Q1",
            "targetRevision": revision,
            "status": "PASS",
            "sourceLock": {"status": "PASS"},
            "metrics": {"failed": 0},
            "findings": [],
        })
        envelope = {
            "schemaVersion": 1,
            "auditRunId": "audit-run-q1",
            "executorContextId": "ctx-q1",
            "workflowId": "WF-Q1",
            "revision": revision,
            "auditPlanPath": str(context / "source-audit-plan.json"),
            "auditPlanSha256": "a" * 64,
            "jobPlanPath": str(context / "job-audit-plan.json"),
            "jobPlanSha256": sha(context / "job-audit-plan.json"),
            "artifactRoot": str(artifacts),
            "sourceArtifactRoot": str(artifacts),
            "policyLockPath": str(context / "policy-lock.json"),
            "policyLockSha256": "b" * 64,
            "job": {
                "jobId": "AUD-PRD-PROTOTYPE-AUDIT-Q1-CLOSURE-DETERMINISTIC",
                "jobType": "RULE_AUDIT",
                "sourcePolicyRuleIds": ["Q1.UPSTREAM", "Q1.BLOCKING", "Q1.HASH_STABILITY", "Q1.EXTERNAL_SKILL_CONTRACT"],
                "sourceSkillId": "delivery-core",
                "sourceSkillCheckIds": ["Q1.UPSTREAM", "Q1.BLOCKING", "Q1.HASH_STABILITY", "Q1.EXTERNAL_SKILL_CONTRACT"],
                "executorType": "DETERMINISTIC",
                "owner": "deterministic-gatekeeper",
                "requiredEvidence": ["upstream gate results", "gate object hashes", "source-locked external artifact contract"],
                "passCondition": "all bound rules pass",
                "inputFiles": [
                    f".audit-evidence/gate-results/{revision}/{gate}.json" for gate in GATES
                ] + [
                    f".audit-evidence/gate-results/{revision}/summary.json",
                    ".delivery/hardening/external-skill-contract.json",
                ],
                "unitTargets": ["PACKAGE"],
            },
        }
        job = root / "job.json"
        save(job, envelope)
        return job, artifact

    def run_worker(self, job: Path, out: Path):
        return subprocess.run(
            [sys.executable, str(WORKER), "--job", str(job), "--out", str(out)],
            text=True,
            capture_output=True,
        )

    def test_q1_worker_passes_complete_hash_bound_gate_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            job, _ = self.setup_job(root)
            out = root / "result.json"
            process = self.run_worker(job, out)
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            result = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "PASS")
            self.assertEqual({rule for c in result["checks"] for rule in c["policyRuleIds"]}, {
                "Q1.UPSTREAM", "Q1.BLOCKING", "Q1.HASH_STABILITY", "Q1.EXTERNAL_SKILL_CONTRACT"
            })

    def test_q1_worker_fails_closed_on_artifact_hash_drift(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            job, artifact = self.setup_job(root)
            artifact.write_text("tampered\n", encoding="utf-8")
            out = root / "result.json"
            process = self.run_worker(job, out)
            self.assertNotEqual(process.returncode, 0)
            result = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("Q1.HASH_STABILITY", {rule for f in result["findings"] for rule in f["policyRuleIds"]})


if __name__ == "__main__":
    unittest.main()
