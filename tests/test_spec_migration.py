from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = "scripts" if (ROOT / "scripts").exists() else "tools"
DECISION = ROOT / SCRIPTS / "spec_baseline_decision.py"
MIGRATION = ROOT / SCRIPTS / "prepare_spec_migration.py"
GOVERNANCE_EXAMPLE = ROOT / "examples" / "prototype-governance" / "spec-governance-report.json"


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(argv, expect: int = 0):
    process = subprocess.run([sys.executable, *map(str, argv)], text=True, capture_output=True)
    if process.returncode != expect:
        raise AssertionError(f"exit {process.returncode} != {expect}\nstdout={process.stdout}\nstderr={process.stderr}")
    return json.loads(process.stdout) if process.stdout.strip() else {}


class SpecMigrationTests(unittest.TestCase):
    def setup_source(self, td: str):
        root = Path(td)
        repo = root / "spec"
        scope = repo / "rules"
        scope.mkdir(parents=True)
        (scope / "prototype.md").write_text("committed baseline\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "qa@example.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "QA"], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "initial"], check=True)
        (scope / "prototype.md").write_text("uncommitted local rule\n", encoding="utf-8")
        (scope / "prototype.md.bak").write_text("backup\n", encoding="utf-8")
        return root, repo, scope

    def create_decision(self, root: Path, repo: Path, scope: Path) -> Path:
        out = root / "decision.json"
        run([
            DECISION, "create", "--repository", repo, "--scope", scope,
            "--source-id", "bot-prd-specs-gitlab", "--required-file", "prototype.md",
            "--decision-owner", "product-spec-owner", "--out", out, "--json",
        ])
        return out

    def setup_delivery(self, root: Path) -> Path:
        delivery = root / "delivery"
        delivery.mkdir()
        (delivery / "PRD_DELIVERY.md").write_text("PRD\n", encoding="utf-8")
        (delivery / "Prototype.html").write_text("prototype\n", encoding="utf-8")
        files = []
        for name in ("PRD_DELIVERY.md", "Prototype.html"):
            path = delivery / name
            files.append({"path": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        save(delivery / "PACKAGE_MANIFEST.json", {"revision": "v4.11", "files": files})
        return delivery

    def governance(self, root: Path) -> Path:
        value = json.loads(GOVERNANCE_EXAMPLE.read_text())
        value["artifactRevision"] = "v4.11"
        value["status"] = "BLOCKED"
        value["validationProfile"] = "SPEC_SOURCE_UNVERIFIED"
        value["productionEligible"] = False
        path = root / "governance.json"
        save(path, value)
        return path

    def test_decision_freezes_committed_and_local_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope = self.setup_source(td)
            decision_path = self.create_decision(root, repo, scope)
            decision = json.loads(decision_path.read_text())
            self.assertEqual(decision["status"], "PENDING")
            self.assertTrue(decision_path.with_suffix(".md").is_file())
            self.assertEqual(decision["source"]["sourceState"], "DIRTY_WORKTREE")
            self.assertEqual(len(decision["source"]["dirtySnapshot"]), 2)
            self.assertNotEqual(
                decision["source"]["committedFiles"][0]["sha256"],
                decision["source"]["candidateFiles"][0]["sha256"],
            )
            self.assertRegex(decision["source"]["diffSha256"], r"^[a-f0-9]{64}$")
            self.assertFalse(decision["invariants"]["automaticApproval"])

    def test_decision_requires_explicit_approval_and_valid_option(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope = self.setup_source(td)
            decision_path = self.create_decision(root, repo, scope)
            approved_path = root / "approved.json"
            run([
                DECISION, "decide", "--decision", decision_path,
                "--select", "COMMIT_LOCAL_CHANGE", "--approved-by", "spec-owner",
                "--approval-ref", "JIRA-COMMENT-1", "--rationale", "Adopt the reviewed UI Resource rules.",
                "--out", approved_path, "--json",
            ])
            approved = json.loads(approved_path.read_text())
            self.assertEqual(approved["status"], "APPROVED")
            self.assertEqual(approved["approval"]["selectedOption"], "COMMIT_LOCAL_CHANGE")
            self.assertEqual(run([DECISION, "verify", "--decision", approved_path, "--json"])["status"], "PASS")
            run([
                DECISION, "decide", "--decision", approved_path,
                "--select", "ADOPT_COMMITTED_BASELINE", "--approved-by", "spec-owner",
                "--approval-ref", "JIRA-COMMENT-2", "--rationale", "Second approval.",
                "--out", root / "second.json", "--json",
            ], expect=1)

    def test_stale_decision_cannot_be_approved(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope = self.setup_source(td)
            decision = self.create_decision(root, repo, scope)
            (scope / "prototype.md").write_text("changed after decision\n", encoding="utf-8")
            run([
                DECISION, "decide", "--decision", decision,
                "--select", "COMMIT_LOCAL_CHANGE", "--approved-by", "spec-owner",
                "--approval-ref", "JIRA-COMMENT-4", "--rationale", "Stale approval.",
                "--out", root / "approved.json", "--json",
            ], expect=1)

    def test_migration_waits_for_pending_decision(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope = self.setup_source(td)
            decision = self.create_decision(root, repo, scope)
            delivery = self.setup_delivery(root)
            out = root / "migration"
            package = run([
                MIGRATION, "--delivery-root", delivery, "--governance-report", self.governance(root),
                "--decision", decision, "--target-revision", "v4.12",
                "--artifact-profile", "PRD_PLUS_PROTOTYPE", "--out-dir", out, "--json",
            ])["document"]
            self.assertEqual(package["status"], "WAITING_FOR_DECISION")
            self.assertFalse(package["executionReady"])
            self.assertFalse(package["releaseEligible"])
            self.assertEqual(package["targetRevision"], "v4.12")
            self.assertIn("DO_NOT_COPY_OLD_FINAL_SEAL", package["exclusions"])
            self.assertTrue((out / "MIGRATION_PLAN.md").is_file())
            self.assertTrue((out / "HISTORICAL_EVIDENCE.json").is_file())
            self.assertTrue((out / "workspace" / "README.md").is_file())
            self.assertEqual(sorted(item.name for item in (out / "workspace" / "01-delivery").iterdir()), [".delivery"])
            self.assertFalse((out / "workspace" / "01-delivery" / "Prototype.html").exists())

    def test_approved_decision_prepares_execution_without_release_eligibility(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope = self.setup_source(td)
            pending = self.create_decision(root, repo, scope)
            approved = root / "approved.json"
            run([
                DECISION, "decide", "--decision", pending,
                "--select", "ADOPT_COMMITTED_BASELINE", "--approved-by", "spec-owner",
                "--approval-ref", "JIRA-COMMENT-3", "--rationale", "Keep the committed baseline.",
                "--out", approved, "--json",
            ])
            delivery = self.setup_delivery(root)
            out = root / "migration"
            package = run([
                MIGRATION, "--delivery-root", delivery, "--governance-report", self.governance(root),
                "--decision", approved, "--target-revision", "v4.12",
                "--artifact-profile", "PRD_PLUS_PROTOTYPE", "--out-dir", out, "--json",
            ])["document"]
            self.assertEqual(package["status"], "READY_FOR_EXECUTION")
            self.assertTrue(package["executionReady"])
            self.assertFalse(package["releaseEligible"])
            self.assertEqual(package["decision"]["selectedOption"], "ADOPT_COMMITTED_BASELINE")
            self.assertTrue(all(item["role"] == "HISTORICAL_ONLY" for item in package["historicalArtifacts"]))
            self.assertEqual({item["gateId"] for item in package["gates"]}, {"R0", "O1", "U1", "U2", "QA", "Q1", "G1"})

    def test_migration_refuses_same_revision_and_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope = self.setup_source(td)
            decision = self.create_decision(root, repo, scope)
            delivery = self.setup_delivery(root)
            governance = self.governance(root)
            out = root / "migration"
            args = [
                MIGRATION, "--delivery-root", delivery, "--governance-report", governance,
                "--decision", decision, "--target-revision", "v4.12",
                "--artifact-profile", "PRD_PLUS_PROTOTYPE", "--out-dir", out, "--json",
            ]
            run(args)
            run(args, expect=1)
            run([
                MIGRATION, "--delivery-root", delivery, "--governance-report", governance,
                "--decision", decision, "--target-revision", "v4.11",
                "--artifact-profile", "PRD_PLUS_PROTOTYPE", "--out-dir", root / "same", "--json",
            ], expect=1)


if __name__ == "__main__":
    unittest.main()
