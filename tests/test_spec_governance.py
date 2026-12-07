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
SPEC_LOCK = ROOT / SCRIPTS / "spec_source_lock.py"
GOVERNANCE = ROOT / SCRIPTS / "validate_spec_governance.py"
POLICY_LOCK = ROOT / SCRIPTS / "build_policy_lock.py"
RESOLVER = ROOT / SCRIPTS / "resolve_ui_resources.py"
POLICY = ROOT / "config" / "spec-governance-policy.json"


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(argv, expect=0):
    process = subprocess.run([sys.executable, *map(str, argv)], text=True, capture_output=True)
    if process.returncode != expect:
        raise AssertionError(f"exit {process.returncode} != {expect}\nstdout={process.stdout}\nstderr={process.stderr}")
    return json.loads(process.stdout) if process.stdout.strip() else {}


class SpecGovernanceTests(unittest.TestCase):
    def setup_repo(self, td: str):
        root = Path(td)
        repo = root / "spec"
        scope = repo / "rules"
        scope.mkdir(parents=True)
        (scope / "prototype.md").write_text("prototype specification v1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "qa@example.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "QA"], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "initial"], check=True)
        head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        return root, repo, scope, head

    def create_lock(self, root: Path, repo: Path, scope: Path, head: str, expect: int = 0) -> Path:
        out = root / "locks" / "spec-source-lock.json"
        run([
            SPEC_LOCK, "create", "--repository", repo, "--scope", scope,
            "--source-id", "bot-prd-specs-gitlab", "--required-file", "prototype.md",
            "--out", out, "--locked-by", "qa", "--expected-commit", head, "--json",
        ], expect=expect)
        return out

    def setup_delivery(self, root: Path) -> Path:
        delivery = root / "delivery"
        (delivery / ".delivery").mkdir(parents=True)
        save(delivery / ".delivery" / "ui-pack.lock.json", {
            "packHash": "a" * 64, "standardsHash": "b" * 64, "resourceIndexHash": "c" * 64,
            "u1Gate": {"version": "1.3"}, "u2Gate": {"version": "1.1"},
        })
        return delivery

    def build_policy(self, delivery: Path, source_lock: Path | None, expect: int = 0) -> Path:
        out = delivery / ".delivery" / "policy-lock.json"
        args = [POLICY_LOCK, "--artifact-profile", "PRD_PLUS_PROTOTYPE", "--prototype-status", "TRIGGERED", "--ui-ownership", "LOCAL", "--out", out]
        if source_lock:
            args.extend(["--spec-source-lock", source_lock, "--spec-source-mode", "gate"])
        run(args, expect=expect)
        return out

    def add_canonical_ui(self, root: Path, delivery: Path) -> None:
        pack = root / "pack"
        (pack / "references").mkdir(parents=True)
        (pack / "SKILL.md").write_text("generator\n", encoding="utf-8")
        (pack / "references" / "index.md").write_text("standards\n", encoding="utf-8")
        registry = root / "ui-resources.json"
        save(registry, {"schemaVersion": 1, "status": "CONFIGURED", "resources": [{
            "id": "zyui", "type": "pack", "name": "ZY UI", "version": "1.2.0", "path": str(pack),
            "platforms": ["web"], "productTypes": ["b2b_admin"], "enabled": True,
            "generator": {"skill": "zy-ui-html-prototyping", "version": "1.1", "entry": "SKILL.md"},
            "standards": {"entry": "references/index.md"},
        }]})
        selection = root / "selection.json"
        save(selection, {
            "schemaVersion": 1, "mode": "PACK", "resourceId": "zyui", "reason": "test",
            "qualityProfile": "TEAM_UI_PACK", "selectedBy": "qa", "selectedAt": "2026-11-27T00:00:00+00:00",
        })
        resolution = root / "resolution.json"
        run([RESOLVER, "--registry", registry, "--selection", selection, "--out", resolution])
        (delivery / ".delivery" / "ui-resource-selection.json").write_bytes(selection.read_bytes())
        packaged_resolution = delivery / ".delivery" / "ui-resource-resolution.json"
        packaged_resolution.write_bytes(resolution.read_bytes())
        resolution_data = json.loads(resolution.read_text())
        digest = hashlib.sha256(packaged_resolution.read_bytes()).hexdigest()
        (delivery / "Demo_Prototype.html").write_text(
            '<!doctype html><html><head>'
            f'<meta name="ui-resource-resolution-sha256" content="{digest}">'
            '<meta name="ui-resource-mode" content="PACK">'
            '<meta name="ui-resource-id" content="zyui">'
            '<meta name="ui-resource-generator" content="zy-ui-html-prototyping">'
            f'<meta name="ui-resource-generator-version" content="{resolution_data["generator"]["version"]}">'
            '</head><body></body></html>\n',
            encoding="utf-8",
        )

    def assess(self, delivery: Path, expect: int = 0, historical: bool = False) -> dict:
        out = delivery.parent / "spec-governance-report.json"
        args = [GOVERNANCE, "--delivery-root", delivery, "--artifact-profile", "PRD_PLUS_PROTOTYPE", "--mode", "gate", "--out", out, "--json"]
        if historical:
            args.append("--historical-only")
        run(args, expect=expect)
        return json.loads(out.read_text(encoding="utf-8"))

    def test_clean_pinned_source_lock_verifies(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope, head = self.setup_repo(td)
            lock = self.create_lock(root, repo, scope, head)
            result = run([SPEC_LOCK, "verify", "--lock", lock, "--json"])
            self.assertEqual(result["status"], "PASS")
            data = json.loads(lock.read_text())
            self.assertEqual(data["sourceState"], "COMMITTED_CLEAN")
            self.assertEqual(data["verificationStatus"], "VERIFIED_PINNED")

    def test_remote_check_can_verify_a_local_bare_remote(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope, head = self.setup_repo(td)
            remote = root / "remote.git"
            subprocess.run(["git", "clone", "--bare", str(repo), str(remote)], check=True, capture_output=True)
            lock = root / "locks" / "spec-source-lock.json"
            run([
                SPEC_LOCK, "create", "--repository", repo, "--scope", scope,
                "--source-id", "bot-prd-specs-gitlab", "--required-file", "prototype.md",
                "--out", lock, "--locked-by", "qa", "--expected-commit", head,
                "--verify-remote", "--remote", remote, "--remote-ref", "HEAD", "--json",
            ])
            data = json.loads(lock.read_text())
            self.assertEqual(data["verificationStatus"], "VERIFIED_REMOTE")
            self.assertEqual(data["remoteVerification"]["status"], "MATCH")
            self.assertEqual(data["remoteVerification"]["observedCommit"], head)
            self.assertEqual(run([SPEC_LOCK, "verify", "--lock", lock, "--json"])["status"], "PASS")

    def test_unreachable_remote_is_not_production_verified(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope, head = self.setup_repo(td)
            lock = root / "locks" / "spec-source-lock.json"
            run([
                SPEC_LOCK, "create", "--repository", repo, "--scope", scope,
                "--source-id", "bot-prd-specs-gitlab", "--required-file", "prototype.md",
                "--out", lock, "--locked-by", "qa", "--expected-commit", head,
                "--verify-remote", "--remote", root / "missing-remote.git", "--remote-ref", "HEAD", "--json",
            ], expect=1)
            data = json.loads(lock.read_text())
            self.assertEqual(data["verificationStatus"], "UNREACHABLE")
            self.assertEqual(data["status"], "UNREACHABLE")

    def test_scope_dirty_source_lock_is_not_verified(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope, head = self.setup_repo(td)
            (scope / "prototype.md").write_text("uncommitted local rule\n", encoding="utf-8")
            lock = self.create_lock(root, repo, scope, head, expect=1)
            data = json.loads(lock.read_text())
            self.assertEqual(data["status"], "DIRTY")
            self.assertEqual(data["sourceState"], "DIRTY_WORKTREE")
            self.assertTrue(data["scope"]["dirtyFiles"])

    def test_file_tamper_after_lock_is_detected(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope, head = self.setup_repo(td)
            lock = self.create_lock(root, repo, scope, head)
            (scope / "prototype.md").write_text("tampered after lock\n", encoding="utf-8")
            result = run([SPEC_LOCK, "verify", "--lock", lock, "--json"], expect=1)
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("SOURCE_FILE_DRIFT", result["errors"])
            self.assertIn("SOURCE_SCOPE_DIRTY", result["errors"])

    def test_canonical_governance_passes_production_gate(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope, head = self.setup_repo(td)
            lock = self.create_lock(root, repo, scope, head)
            delivery = self.setup_delivery(root)
            (delivery / ".delivery" / "spec-source-lock.json").write_bytes(lock.read_bytes())
            self.add_canonical_ui(root, delivery)
            self.build_policy(delivery, delivery / ".delivery" / "spec-source-lock.json")
            report = self.assess(delivery)
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["validationProfile"], "CANONICAL_VALID")
            self.assertTrue(report["productionEligible"])
            self.assertFalse(report["impact"]["externalGateInherited"])

    def test_dirty_spec_source_blocks_canonical_claim(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope, head = self.setup_repo(td)
            lock = self.create_lock(root, repo, scope, head)
            delivery = self.setup_delivery(root)
            (delivery / ".delivery" / "spec-source-lock.json").write_bytes(lock.read_bytes())
            self.add_canonical_ui(root, delivery)
            self.build_policy(delivery, delivery / ".delivery" / "spec-source-lock.json")
            (scope / "prototype.md").write_text("changed after policy lock\n", encoding="utf-8")
            report = self.assess(delivery, expect=1)
            self.assertEqual(report["status"], "BLOCKED")
            self.assertEqual(report["validationProfile"], "SPEC_SOURCE_UNVERIFIED")
            self.assertFalse(report["productionEligible"])
            self.assertIn("SPEC_SOURCE_NOT_PRODUCTION_ELIGIBLE", report["errors"])

    def test_new_verified_source_with_legacy_ui_is_migration_candidate(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope, head = self.setup_repo(td)
            lock = self.create_lock(root, repo, scope, head)
            delivery = self.setup_delivery(root)
            (delivery / ".delivery" / "spec-source-lock.json").write_bytes(lock.read_bytes())
            self.build_policy(delivery, delivery / ".delivery" / "spec-source-lock.json")
            report = self.assess(delivery, expect=1)
            self.assertEqual(report["validationProfile"], "MIGRATION_CANDIDATE")
            self.assertFalse(report["productionEligible"])
            self.assertEqual(report["impact"]["requiredRevision"], "NEW_REVISION_REQUIRED")
            self.assertIn("U2", report["impact"]["gatesToRerun"])
            self.assertEqual(report["impact"]["oldRevisionRole"], "HISTORICAL_ONLY")

    def test_legacy_evidence_is_historical_only_not_production(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope, head = self.setup_repo(td)
            delivery = self.setup_delivery(root)
            self.build_policy(delivery, None)
            report = self.assess(delivery, historical=True)
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["validationProfile"], "LEGACY_VALID")
            self.assertFalse(report["productionEligible"])
            self.assertTrue(report["historicalUsable"])
            production = self.assess(delivery, expect=1)
            self.assertEqual(production["validationProfile"], "SPEC_SOURCE_UNVERIFIED")
            self.assertFalse(production["productionEligible"])

    def test_policy_lock_gate_rejects_dirty_source(self):
        with tempfile.TemporaryDirectory() as td:
            root, repo, scope, head = self.setup_repo(td)
            (scope / "prototype.md").write_text("dirty\n", encoding="utf-8")
            lock = self.create_lock(root, repo, scope, head, expect=1)
            delivery = self.setup_delivery(root)
            self.build_policy(delivery, lock, expect=1)


if __name__ == "__main__":
    unittest.main()
