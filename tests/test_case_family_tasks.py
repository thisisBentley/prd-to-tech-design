import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")


def family(family_id: str, alias: str) -> dict:
    return {
        "schemaVersion": 1,
        "familyId": family_id,
        "canonicalKey": alias,
        "title": "Task fixture",
        "aliases": [{"key": alias, "role": "CANONICAL", "relation": "canonical"}],
        "sourceArtifacts": [{"path": "source.json", "sha256": "0" * 64, "kind": "SOURCE"}],
        "versionChain": [{"round": "R0", "outcome": "FAILED"}],
        "decisionDeltas": [{"deltaId": "D-1", "category": "SOURCE_CONFLICT", "before": "A", "after": "B", "evidenceRefs": ["source.json"]}],
        "findingRepairPairs": [{"pairId": "P-1", "findingIds": ["F-1"], "repair": {"action": "fix"}, "outcome": "RECORDED"}],
        "episodeRefs": ["episode.json"],
        "trainingUses": ["REVIEW_CORPUS", "REPAIR_CORPUS", "EVALUATION_CORPUS"],
        "notAllowedAs": ["GOLD_FORMAL_FULL_PROJECT", "POSITIVE_FINAL_OUTPUT_SFT"],
        "observedOutcome": {"qualityTier": "GOLD_TRAJECTORY", "stageOutcome": "GOLD_STAGE_FORMAL", "projectOutcome": "IN_PROGRESS"},
        "status": "READY_FOR_REVIEW",
        "createdAt": "2026-12-02T00:00:00Z",
    }


class CaseFamilyTaskTests(unittest.TestCase):
    def test_permanent_regression_rules_are_registered(self):
        rules = json.loads((ROOT / "config" / "case-family-regression-rules.json").read_text(encoding="utf-8"))["rules"]
        by_id = {item["ruleId"]: item for item in rules}
        required = {
            "REG-448-FAQ-SOURCE-SEMANTICS": "FAQ 删除保留 ID",
            "REG-448-PROTOTYPE-STATE-PRESERVATION": "原草稿",
            "REG-448-PARAMETER-LIMITS": "数量上限",
            "REG-448-AUDIT-NOT-RUN-BOUNDARY": "Audit Track 未运行",
        }
        for rule_id, phrase in required.items():
            self.assertIn(rule_id, by_id)
            self.assertIn(phrase, by_id[rule_id]["expected"])

    def test_builds_three_tasks_and_keeps_family_split_atomic(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            first = root / "first.json"
            second = root / "second.json"
            first.write_text(json.dumps(family("CASEFAM-FIRST", "FIRST-1")), encoding="utf-8")
            second.write_text(json.dumps(family("CASEFAM-SECOND", "SECOND-1")), encoding="utf-8")
            config = root / "rules.json"
            config.write_text(json.dumps({"schemaVersion": 1, "rules": [{"ruleId": "REG-FIRST", "familyIds": ["CASEFAM-FIRST", "CASEFAM-SECOND"], "title": "Rule", "expected": "Do not invent", "evidenceRefs": ["D-1"]}]}), encoding="utf-8")
            out = root / "out"
            process = subprocess.run([
                sys.executable, str(TOOLS / "build_case_family_tasks.py"),
                "--family", first, "--family", second,
                "--regression-config", config, "--out-dir", out,
            ], capture_output=True, text=True)
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            manifest = json.loads((out / "task-set.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["counts"]["tasks"], 6)
            self.assertEqual(len(manifest["taskIds"]), 6)
            self.assertNotIn("tasks", manifest)
            self.assertEqual({item["split"] for item in manifest["sourceFamilies"]}, {"validation", "test"})
            tasks = []
            for task_file in manifest["taskFiles"]:
                tasks.extend(json.loads(line) for line in (out / task_file["path"]).read_text(encoding="utf-8").splitlines() if line.strip())
            self.assertEqual({task["taskId"] for task in tasks}, set(manifest["taskIds"]))
            for task in tasks:
                self.assertFalse(task["trainingApproved"])
                self.assertTrue(task["provenance"]["familySplitUnit"])
                self.assertEqual(task["split"], next(item["split"] for item in manifest["sourceFamilies"] if item["familyId"] == task["familyId"]))

    def build_package(self, root: Path) -> Path:
        first = root / "first.json"
        second = root / "second.json"
        first.write_text(json.dumps(family("CASEFAM-FIRST", "FIRST-1")), encoding="utf-8")
        second.write_text(json.dumps(family("CASEFAM-SECOND", "SECOND-1")), encoding="utf-8")
        config = root / "rules.json"
        config.write_text(json.dumps({"schemaVersion": 1, "rules": [{"ruleId": "REG-FIRST", "familyIds": ["CASEFAM-FIRST", "CASEFAM-SECOND"], "title": "Rule", "expected": "Do not invent", "evidenceRefs": ["D-1"]}]}), encoding="utf-8")
        out = root / "out"
        process = subprocess.run([
            sys.executable, str(TOOLS / "build_case_family_tasks.py"),
            "--family", first, "--family", second,
            "--regression-config", config, "--out-dir", out,
        ], capture_output=True, text=True)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        return out

    def test_audit_passes_with_pending_approval_and_never_unlocks_training(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            package = self.build_package(root)
            audit_path = root / "audit.json"
            ledger_path = root / "ledger.json"
            process = subprocess.run([
                sys.executable, str(TOOLS / "audit_case_family_tasks.py"),
                "--task-set", package / "task-set.json", "--regression-config", root / "rules.json",
                "--out", audit_path, "--emit-ledger-template", ledger_path, "--strict",
            ], capture_output=True, text=True)
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertEqual(audit["status"], "PASS")
            self.assertEqual(audit["approval"]["status"], "PENDING_MANUAL_APPROVAL")
            self.assertFalse(audit["trainingEligible"])
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
            self.assertEqual(ledger["status"], "PENDING_MANUAL_APPROVAL")
            self.assertFalse(ledger["trainingEligible"])

    def test_audit_blocks_hash_drift(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            package = self.build_package(root)
            (package / "review-tasks.jsonl").write_text("{}\n", encoding="utf-8")
            process = subprocess.run([
                sys.executable, str(TOOLS / "audit_case_family_tasks.py"),
                "--task-set", package / "task-set.json", "--regression-config", root / "rules.json",
                "--out", root / "audit.json", "--strict",
            ], capture_output=True, text=True)
            self.assertEqual(process.returncode, 1)
            audit = json.loads((root / "audit.json").read_text(encoding="utf-8"))
            self.assertEqual(audit["status"], "BLOCKED")
            self.assertGreater(audit["blockingCount"], 0)

    def test_approval_ledger_cannot_activate_training(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            package = self.build_package(root)
            ledger_path = root / "ledger.json"
            subprocess.run([
                sys.executable, str(TOOLS / "audit_case_family_tasks.py"),
                "--task-set", package / "task-set.json", "--regression-config", root / "rules.json",
                "--out", root / "initial-audit.json", "--emit-ledger-template", ledger_path,
            ], check=True, capture_output=True, text=True)
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
            ledger["trainingEligible"] = True
            ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
            process = subprocess.run([
                sys.executable, str(TOOLS / "audit_case_family_tasks.py"),
                "--task-set", package / "task-set.json", "--approval-ledger", ledger_path,
                "--regression-config", root / "rules.json", "--out", root / "audit.json", "--strict",
            ], capture_output=True, text=True)
            self.assertEqual(process.returncode, 1)
            audit = json.loads((root / "audit.json").read_text(encoding="utf-8"))
            self.assertEqual(audit["status"], "BLOCKED")
            self.assertFalse(audit["trainingEligible"])


if __name__ == "__main__":
    unittest.main()
