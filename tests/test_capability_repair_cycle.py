from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
sys.path.insert(0, str(SCRIPTS))
from run_capability_repair_cycle import run_cycle
from validate_capability_repair_evidence import evaluate as evaluate_repair_evidence
from final_gatekeeper import capability_repair_admission


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CapabilityRepairCycleTests(unittest.TestCase):
    def setup_cycle(self, root: Path, auto: bool = True):
        from compile_rule_pack import compile_pack
        policy_path = ROOT / "core" / "gate-policy-current.json"
        if not policy_path.exists():
            policy_path = ROOT / "references" / "gate-policy-current.json"
        pack = compile_pack(policy_path, ROOT / "config" / "audit-crosswalk" / "delivery-toolbox-v2.json", ROOT / "config" / "ui-capability-pack" / "pack.json")
        pack_path = root / "rule-pack.json"
        save(pack_path, pack)
        artifact = root / "artifacts"
        artifact.mkdir()
        (artifact / "requirements.json").write_text('{"requirements":[]}\n', encoding="utf-8")
        check_result = root / "capability-check.json"
        check = {
            "schemaVersion": 1, "adapterId": "capability-adapter", "adapterVersion": "1.0.0",
            "rulePackId": pack["packId"], "rulePackSha256": sha(pack_path),
            "workflowId": "WF-CYCLE", "revision": "r1", "status": "FAIL",
            "checks": [{"ruleId": "R0.ARTIFACT_SET", "status": "failed", "observed": "missing", "expected": "files present", "evidenceRefs": [], "findingId": "CAP-0123456789ab"}],
            "findings": [{"findingId": "CAP-0123456789ab", "ruleId": "R0.ARTIFACT_SET", "severity": "BLOCKING", "title": "missing seal", "evidenceRefs": [], "impact": "block", "closeCondition": "seal exists", "owner": "delivery-producer", "status": "OPEN", "autoFixable": auto, "writeScope": [".delivery/candidate-seal.json"]}],
            "metrics": {"selected": 1, "passed": 0, "failed": 1, "notExecutable": 0, "notApplicable": 0, "findings": 1},
            "artifactRoot": str(artifact), "checkedAt": "2026-11-30T00:00:00+00:00",
        }
        save(check_result, check)
        return pack_path, check_result, artifact

    def test_auto_fix_worker_creates_scope_file_and_cycle_closes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack, check, artifact = self.setup_cycle(root)
            worker = root / "worker.py"
            worker.write_text(
                "import argparse,json\nfrom pathlib import Path\n"
                "p=argparse.ArgumentParser();p.add_argument('--request');p.add_argument('--out');a=p.parse_args()\n"
                "req=json.loads(Path(a.request).read_text()); root=Path(req['artifactRoot'])\n"
                "(root/'.delivery').mkdir(exist_ok=True); (root/'.delivery'/'candidate-seal.json').write_text('{}')\n"
                "Path(a.out).write_text(json.dumps({'status':'PASS','changedArtifacts':['.delivery/candidate-seal.json']}))\n",
                encoding="utf-8",
            )
            report = run_cycle(pack, check, artifact, root, [sys.executable, str(worker)], None)
            self.assertEqual(report["status"], "AUTO_REPAIRED", report)
            self.assertEqual(report["rounds"][0]["closedFindingIds"], ["CAP-0123456789ab"])
            self.assertEqual(report["rounds"][0]["checkStatus"], "PASS")
            self.assertEqual(report["rounds"][0]["verifyStatus"], "PASS")
            self.assertTrue((artifact / ".delivery" / "candidate-seal.json").is_file())

    def test_repair_evidence_gate_accepts_no_repair_and_rejects_stale_rule_pack(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack, check, artifact = self.setup_cycle(root, auto=False)
            data = json.loads(check.read_text())
            data["status"] = "PASS"
            data["checks"][0]["status"] = "passed"
            data["checks"][0]["findingId"] = None
            data["findings"] = []
            data["metrics"].update({"passed": 1, "failed": 0, "findings": 0})
            save(check, data)
            report = run_cycle(pack, check, artifact, root, None, None)
            report_path = root / "capability-repair-cycle.json"
            save(report_path, report)
            accepted = evaluate_repair_evidence(report_path, pack, "gate")
            self.assertEqual(accepted["status"], "PASS", accepted)
            self.assertTrue(accepted["productionEligible"])
            stale = json.loads(report_path.read_text())
            stale["rulePackContentSha256"] = "0" * 64
            save(report_path, stale)
            rejected = evaluate_repair_evidence(report_path, pack, "gate")
            self.assertEqual(rejected["status"], "FAIL", rejected)
            self.assertIn("RULE_PACK_CONTENT_HASH_MISMATCH", rejected["errors"])

    def test_final_gate_admission_checks_package_hash_and_rule_pack_content(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack, check, artifact = self.setup_cycle(root, auto=False)
            data = json.loads(check.read_text())
            data["status"] = "PASS"
            data["checks"][0]["status"] = "passed"
            data["checks"][0]["findingId"] = None
            data["findings"] = []
            data["metrics"].update({"passed": 1, "failed": 0, "findings": 0})
            save(check, data)
            report = run_cycle(pack, check, artifact, root, None, None)
            delivery = root / "01-delivery"
            bundle = delivery / ".delivery"
            bundle.mkdir(parents=True)
            shutil.copyfile(pack, bundle / "rule-pack.json")
            shutil.copyfile(check, bundle / "capability-repair-check.json")
            report["checkResult"] = "capability-repair-check.json"
            cycle_path = bundle / "capability-repair-cycle.json"
            save(cycle_path, report)
            evaluation = evaluate_repair_evidence(cycle_path, bundle / "rule-pack.json", "gate")
            self.assertEqual(evaluation["status"], "PASS", evaluation)
            package_path = root / "package-evidence.json"
            save(package_path, {
                "schemaVersion": 1,
                "workflowId": "WF-CYCLE",
                "artifactProfile": "PRD_ONLY",
                "revision": "r1",
                "artifacts": [{"kind": "PRD", "path": "PRD_DELIVERY.md", "sha256": "0" * 64}],
                "gates": {},
                "technicalGapsPath": "technical-gaps.json",
                "artifactQualityPath": "artifact-quality.json",
                "createdAt": "2026-11-30T00:00:00+00:00",
                "capabilityRepairCyclePath": str(cycle_path),
                "capabilityRepairCycleSha256": sha(cycle_path),
                "capabilityRepairCycleStatus": "NO_REPAIR",
                "capabilityRepairCycleMode": "gate",
                "capabilityRepairRulePackSha256": evaluation["rulePackSha256"],
                "capabilityRepairRulePackContentSha256": evaluation["rulePackContentSha256"],
                "capabilityRepairStatus": "PASS",
                "capabilityRepairProductionEligible": True,
                "capabilityRepairValidationPath": str(root / "validation.json"),
            })
            check_result = capability_repair_admission(package_path, delivery, "gate")
            self.assertEqual(check_result["status"], "passed", check_result)

    def test_human_required_never_invokes_worker(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack, check, artifact = self.setup_cycle(root)
            data = json.loads(check.read_text())
            data["findings"][0]["decisionRequired"] = True
            save(check, data)
            report = run_cycle(pack, check, artifact, root, [sys.executable, "-c", "raise SystemExit(99)"], None)
            self.assertEqual(report["status"], "HUMAN_REQUIRED")
            self.assertEqual(report["rounds"], [])

    def test_auto_fix_without_worker_blocks(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack, check, artifact = self.setup_cycle(root)
            report = run_cycle(pack, check, artifact, root, None, None)
            self.assertEqual(report["status"], "BLOCKED")

    def test_worker_that_changes_no_artifact_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack, check, artifact = self.setup_cycle(root)
            worker = root / "worker.py"
            worker.write_text(
                "import argparse,json\nfrom pathlib import Path\n"
                "p=argparse.ArgumentParser();p.add_argument('--request');p.add_argument('--out');a=p.parse_args()\n"
                "Path(a.out).write_text(json.dumps({'status':'PASS','changedArtifacts':['.delivery/candidate-seal.json']}))\n",
                encoding="utf-8",
            )
            report = run_cycle(pack, check, artifact, root, [sys.executable, str(worker)], None)
            self.assertEqual(report["status"], "FAILED")
            self.assertTrue(any("changed no artifact" in item for item in report["errors"]))


if __name__ == "__main__":
    unittest.main()
