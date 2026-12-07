import json
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
sys.path.insert(0, str(SCRIPTS))
CYCLE = SCRIPTS / "run_audit_repair_cycle.py"
LOCK = SCRIPTS / "build_policy_lock.py"
AUDIT_WORKER = ROOT / "tests" / "fixtures" / "audit" / "cycle_audit_worker.py"
REPAIR_WORKER = ROOT / "tests" / "fixtures" / "audit" / "cycle_repair_worker.py"
PROFILE = ROOT / "config" / "audit-profiles" / "prd-only.json"
CROSSWALK = ROOT / "config" / "audit-crosswalk" / "delivery-toolbox-v2.json"


class AuditRepairCycleTests(unittest.TestCase):
    def run_tool(self, executable, *args, expect=0):
        process = subprocess.run([sys.executable, str(executable), *map(str, args)], text=True, capture_output=True)
        self.assertEqual(process.returncode, expect, process.stdout + process.stderr)
        return json.loads(process.stdout)

    def make_bundle(self, root: Path):
        run_root = root / "run"
        bundle = run_root / "01-delivery"
        dd = bundle / ".delivery"
        bundle.mkdir(parents=True)
        dd.mkdir()
        (bundle / "PRD_DELIVERY.md").write_text("""# PRD_DELIVERY

## Requirement Summary
User views a result.

## Functional Requirements
- FR-001: user can view result

## Acceptance Criteria
- AC-001: result is visible for FR-001

## Permissions
- task-owner ALLOWED view result
- viewer DENIED edit result

## States
- default: precondition defined by PRD and reachable from home
""", encoding="utf-8")
        (bundle / "Overview.html").write_text("<html>FR-001 AC-001</html>\n", encoding="utf-8")
        (bundle / "Jira_Description.md").write_text("## 1. 背景\nDemo\n- FR-001\n", encoding="utf-8")
        self.run_tool(LOCK, "--artifact-profile", "PRD_ONLY", "--requirement-types", "CRUD", "--prototype-status", "NOT_TRIGGERED", "--ui-ownership", "NONE", "--out", dd / "policy-lock.json")
        return run_root, bundle

    def make_capability_repair_pack(self, root: Path):
        from compile_rule_pack import compile_pack

        policy = ROOT / "core" / "gate-policy-current.json"
        if not policy.exists():
            policy = ROOT / "references" / "gate-policy-current.json"
        compiled = compile_pack(policy, CROSSWALK, ROOT / "config" / "ui-capability-pack" / "pack.json")
        rule = next(item for item in compiled["rules"] if item["ruleId"] == "R0.ARTIFACT_SET")
        rule["execution"] = {
            "kind": "DETERMINISTIC",
            "predicate": "FILE_PRESENT",
            "params": {
                "files": ["capability-marker.txt"],
                "match": "all",
                "autoFixable": True,
                "writeScope": ["capability-marker.txt", "PRD_DELIVERY.md"],
            },
        }
        pack = dict(compiled)
        pack["rules"] = [rule]
        pack["metrics"] = {
            "ruleCount": 1,
            "activeCount": 1,
            "licenseBlockedCount": 0,
            "deterministicCount": 1,
            "semanticCount": 0,
            "blockingCount": 1,
        }
        content = {key: value for key, value in pack.items() if key not in {"contentSha256", "compiledAt"}}
        pack["contentSha256"] = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        path = root / "capability-rule-pack.json"
        path.write_text(json.dumps(pack, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path

    def test_cycle_repairs_active_artifact_builds_new_revision_and_reaudits(self):
        with tempfile.TemporaryDirectory() as td:
            run_root, bundle = self.make_bundle(Path(td))
            result = self.run_tool(CYCLE, "--run-root", run_root, "--bundle", bundle, "--workflow-id", "WF-CYCLE", "--requirement-name", "Demo", "--max-rounds", "2", "--profile", PROFILE, "--crosswalk", CROSSWALK, "--audit-worker", sys.executable, AUDIT_WORKER.resolve(), "--repair-worker", sys.executable, REPAIR_WORKER.resolve())
            self.assertEqual(result.get("status"), "AUDIT_PASS", result)
            self.assertEqual(result.get("revision"), "r2", result)
            report = json.loads(Path(result["out"]).read_text())
            self.assertEqual(len(report["rounds"]), 2)
            self.assertEqual(report["rounds"][0]["revision"], "r1")
            self.assertEqual(report["rounds"][1]["revision"], "r2")
            self.assertTrue((bundle / ".delivery" / "candidate-revisions" / "r1").exists())
            self.assertTrue((bundle / ".delivery" / "candidate-revisions" / "r2").exists())
            self.assertIn("# repaired", (bundle / "PRD_DELIVERY.md").read_text())
            self.assertEqual(json.loads((bundle / ".delivery" / "candidate-seal.json").read_text())["revision"], "r2")
            ledger = json.loads((bundle / ".delivery" / "findings.json").read_text())
            self.assertEqual(ledger["metrics"]["openBlocking"], 0)
            self.assertEqual(ledger["metrics"]["resolved"], 1)
            self.assertEqual(ledger["entries"][0]["status"], "resolved")
            self.assertEqual(ledger["entries"][0]["repairAttempts"], 1)

    def test_cycle_blocks_when_repair_worker_reports_no_change(self):
        with tempfile.TemporaryDirectory() as td:
            run_root, bundle = self.make_bundle(Path(td))
            no_change = Path(td) / "no_change.py"
            no_change.write_text("""import argparse,json\np=argparse.ArgumentParser(); p.add_argument('--bundle'); p.add_argument('--findings'); p.add_argument('--revision'); p.add_argument('--out'); a=p.parse_args(); open(a.out,'w').write(json.dumps({'schemaVersion':1,'status':'PASS','revision':a.revision,'changedArtifacts':[],'repairedRootCauses':[],'repairTranscript':'none'}));\n""", encoding="utf-8")
            result = self.run_tool(CYCLE, "--run-root", run_root, "--bundle", bundle, "--workflow-id", "WF-CYCLE", "--requirement-name", "Demo", "--max-rounds", "1", "--profile", PROFILE, "--crosswalk", CROSSWALK, "--audit-worker", sys.executable, AUDIT_WORKER.resolve(), "--repair-worker", sys.executable, no_change.resolve(), expect=1)
            self.assertEqual(result["status"], "AUDIT_BLOCKED")
            self.assertTrue(any("changed no active artifacts" in error for error in result["errors"]))

    def test_cycle_gate_rebuilds_and_activates_derived_consumer_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            run_root, bundle = self.make_bundle(Path(td))
            result = self.run_tool(CYCLE, "--run-root", run_root, "--bundle", bundle, "--workflow-id", "WF-CYCLE", "--requirement-name", "Demo", "--max-rounds", "2", "--profile", PROFILE, "--crosswalk", CROSSWALK, "--audit-worker", sys.executable, AUDIT_WORKER.resolve(), "--repair-worker", sys.executable, REPAIR_WORKER.resolve(), "--derived-rebuild-mode", "gate")
            self.assertEqual(result.get("status"), "AUDIT_PASS", result)
            report = json.loads(Path(result["out"]).read_text())
            derived = report["derivedRebuild"]
            self.assertEqual(derived["status"], "PASS")
            self.assertEqual(derived["consumerRebindSync"]["status"], "PASS")

    def test_cycle_ingests_external_findings_into_repair_ledger(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run_root, bundle = self.make_bundle(root)
            external = root / "external-skill-report.json"
            external.write_text(json.dumps({"findings": [{
                "id": "G1-EXT-001", "title": "External contract finding", "severity": "P0",
                "ruleId": "G1.MUST.EXTERNAL", "category": "SPEC_CONTRADICTION",
                "artifact": "PRD_DELIVERY.md", "rootCauseId": "ROOT-EXT-001",
                "evidenceRefs": ["external-report.json#finding-1"],
            }]}), encoding="utf-8")
            result = self.run_tool(CYCLE, "--run-root", run_root, "--bundle", bundle, "--workflow-id", "WF-CYCLE", "--requirement-name", "Demo", "--max-rounds", "2", "--profile", PROFILE, "--crosswalk", CROSSWALK, "--audit-worker", sys.executable, AUDIT_WORKER.resolve(), "--repair-worker", sys.executable, REPAIR_WORKER.resolve(), "--external-findings", external, "--external-skill-id", "bot-prd-specs-gitlab", "--derived-rebuild-mode", "gate")
            self.assertEqual(result.get("status"), "AUDIT_PASS", result)
            report = json.loads(Path(result["out"]).read_text())
            self.assertEqual(report["externalFindingCount"], 1)
            ledger = json.loads((bundle / ".delivery" / "findings.json").read_text())
            external_entries = [item for item in ledger["entries"] if item["findingId"].startswith("EXT-")]
            self.assertEqual(len(external_entries), 1)
            self.assertEqual(external_entries[0]["status"], "resolved")

    def test_cycle_stops_when_same_finding_survives_two_rounds(self):
        with tempfile.TemporaryDirectory() as td:
            run_root, bundle = self.make_bundle(Path(td))
            persistent_repair = Path(td) / "persistent_repair.py"
            persistent_repair.write_text("""import argparse,json,pathlib\np=argparse.ArgumentParser(); p.add_argument('--bundle'); p.add_argument('--findings'); p.add_argument('--revision'); p.add_argument('--out'); a=p.parse_args(); path=pathlib.Path(a.bundle)/'PRD_DELIVERY.md'; path.write_text(path.read_text()+'\\nrepair attempt\\n'); open(a.out,'w').write(json.dumps({'schemaVersion':1,'status':'PASS','revision':a.revision,'changedArtifacts':['PRD_DELIVERY.md'],'repairedRootCauses':['F-REPAIR-ME'],'repairTranscript':'attempted'}));\n""", encoding="utf-8")
            result = self.run_tool(CYCLE, "--run-root", run_root, "--bundle", bundle, "--workflow-id", "WF-CYCLE", "--requirement-name", "Demo", "--max-rounds", "2", "--profile", PROFILE, "--crosswalk", CROSSWALK, "--audit-worker", sys.executable, AUDIT_WORKER.resolve(), "--repair-worker", sys.executable, persistent_repair.resolve(), expect=1)
            self.assertEqual(result["status"], "AUDIT_BLOCKED")
            self.assertTrue(any("unchanged for two repair rounds" in error for error in result["errors"]))
            ledger = json.loads((bundle / ".delivery" / "findings.json").read_text())
            self.assertEqual(ledger["entries"][0]["unresolvedRounds"], 2)
            self.assertEqual(ledger["entries"][0]["status"], "open")

    def test_cycle_integrates_capability_repair_before_audit_and_revisions(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run_root, bundle = self.make_bundle(root)
            rule_pack = self.make_capability_repair_pack(root)
            capability_worker = root / "capability_worker.py"
            capability_worker.write_text(
                "import argparse,json\n"
                "from pathlib import Path\n"
                "p=argparse.ArgumentParser(); p.add_argument('--request'); p.add_argument('--out'); a=p.parse_args()\n"
                "req=json.loads(Path(a.request).read_text()); root=Path(req['artifactRoot'])\n"
                "(root/'capability-marker.txt').write_text('closed\\n')\n"
                "prd=root/'PRD_DELIVERY.md'; prd.write_text(prd.read_text()+'\\n# repaired\\n')\n"
                "Path(a.out).write_text(json.dumps({'status':'PASS','changedArtifacts':['capability-marker.txt','PRD_DELIVERY.md']}))\n",
                encoding="utf-8",
            )
            result = self.run_tool(
                CYCLE,
                "--run-root", run_root,
                "--bundle", bundle,
                "--workflow-id", "WF-CAP-CYCLE",
                "--requirement-name", "Demo",
                "--max-rounds", "2",
                "--profile", PROFILE,
                "--crosswalk", CROSSWALK,
                "--audit-worker", sys.executable, AUDIT_WORKER.resolve(),
                "--repair-worker", sys.executable, REPAIR_WORKER.resolve(),
                "--capability-repair-mode", "gate",
                "--capability-rule-pack", rule_pack,
                "--capability-repair-worker", sys.executable, capability_worker.resolve(),
                "--artifact-profile", "PRD_ONLY",
                "--requirement-types", "CRUD",
                "--prototype-status", "NOT_TRIGGERED",
                "--ui-ownership", "NONE",
            )
            self.assertEqual(result.get("status"), "AUDIT_PASS", result)
            self.assertEqual(result.get("revision"), "r2", result)
            report = json.loads(Path(result["out"]).read_text())
            self.assertEqual(report["capabilityRepairMode"], "gate")
            self.assertEqual(report["capabilityRepairStatus"], "NO_REPAIR")
            self.assertEqual(report["capabilityRepairOutcome"], "AUTO_REPAIRED")
            capability_rounds = report["capabilityRepairRounds"]
            self.assertEqual(len(capability_rounds), 2)
            self.assertEqual(capability_rounds[0]["revision"], "r1")
            self.assertEqual(capability_rounds[0]["status"], "AUTO_REPAIRED")
            self.assertEqual(capability_rounds[1]["revision"], "r2")
            self.assertEqual(capability_rounds[1]["status"], "NO_REPAIR")
            self.assertTrue((bundle / "capability-marker.txt").is_file())
            self.assertEqual(json.loads((bundle / ".delivery" / "candidate-seal.json").read_text())["revision"], "r2")
            self.assertIn("# repaired", (bundle / "PRD_DELIVERY.md").read_text())

if __name__ == "__main__":
    unittest.main()
