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
COMPILER = ROOT / SCRIPTS / "compile_rule_pack.py"
ADAPTER = ROOT / SCRIPTS / "capability_adapter.py"
UI_PACK_REL = "config/ui-capability-pack/pack.json"


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(argv, expect: int = 0):
    process = subprocess.run([sys.executable, *map(str, argv)], text=True, capture_output=True)
    if process.returncode != expect:
        raise AssertionError(f"exit {process.returncode} != {expect}\nstdout={process.stdout}\nstderr={process.stderr}")
    return json.loads(process.stdout) if process.stdout.strip() else {}


class RulePackAdapterTests(unittest.TestCase):
    def compile_pack(self, root: Path) -> Path:
        out = root / "rule-pack.json"
        run([COMPILER, "--out", out])
        return out

    def setup_delivery(self, root: Path) -> tuple[Path, Path]:
        run_root = root / "run"
        delivery = run_root / "01-delivery"
        frozen = delivery / ".delivery" / "candidate-revisions" / "r1"
        frozen.mkdir(parents=True)
        (delivery / "requirements.json").write_text('{"requirements":[]}\n', encoding="utf-8")
        (frozen / "requirements.json").write_text('{"requirements":[]}\n', encoding="utf-8")
        save(delivery / ".delivery" / "candidate-seal.json", {
            "workflowId": "WF-CAP",
            "revision": "r1",
            "status": "CANDIDATE_SEALED",
            "frozenCopy": ".delivery/candidate-revisions/r1",
            "artifactHashes": {"requirements.json": sha(frozen / "requirements.json")},
        })
        save(run_root / ".agents" / "delivery-readiness.json", {"status": "DESIGN_READY", "designReady": True})
        overview = '<html><body>' + ''.join(f'<section><h2>{t}</h2></section>' for t in ["方案摘要", "背景与现状", "目标与范围", "功能与规则", "流程与状态", "验收与风险"]) + '</body></html>'
        (delivery / "Demo_Overview.html").write_text(overview, encoding="utf-8")
        prototype = delivery / "Demo_Prototype.html"
        prototype.write_text('<html><body><button>Action</button></body></html>\n', encoding="utf-8")
        save(delivery / "prototype-manifest.json", {"prototypeHash": sha(prototype), "elements": [{"uiElementId": "UI-1"}]})
        save(run_root / ".agents" / "quality" / "prototype-runtime.json", {"status": "PASS", "runtimeEvidenceLevel": "REAL_BROWSER"})
        save(delivery / ".delivery" / "artifact-consistency.json", {"status": "PASS"})
        save(delivery / ".delivery" / "ui-resource-resolution.json", {"status": "RESOLVED"})
        gate_dir = delivery / ".delivery" / "gate-results" / "r1"
        gate_dir.mkdir(parents=True)
        save(gate_dir / "summary.json", {"status": "PASS", "passedGates": ["R0", "G1", "O1", "U1", "U2", "QA", "Q1"]})
        save(gate_dir / "QA.json", {"status": "PASS", "blockingCount": 0, "findings": []})
        return run_root, delivery

    def check(self, root: Path, pack: Path, run_root: Path, delivery: Path, expect: int = 0, *extra):
        out = root / "check.json"
        result = run([
            ADAPTER, "check", "--rule-pack", pack, "--artifact-root", delivery, "--run-root", run_root,
            "--workflow-id", "WF-CAP", "--revision", "r1", "--out", out, "--json", *extra,
        ], expect=expect)
        return result.get("document", result), out

    def test_compile_pack_has_license_and_execution_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack_path = self.compile_pack(root)
            pack = json.loads(pack_path.read_text())
            self.assertEqual(pack["metrics"]["ruleCount"], 58)
            self.assertEqual(pack["metrics"]["licenseBlockedCount"], 9)
            self.assertGreater(pack["metrics"]["deterministicCount"], 0)
            self.assertTrue(all(item.get("closeCondition") for item in pack["rules"]))
            self.assertTrue(all(item.get("source", {}).get("licenseStatus") for item in pack["rules"]))
            self.assertTrue(all(not Path(source["path"]).is_absolute() for source in pack["sources"]))
            self.assertTrue(all(not Path(item["source"]["locator"].split("#", 1)[0]).is_absolute() for item in pack["rules"] if not item["source"]["locator"].startswith("policy-pack://")))
            baseline = [item for item in pack["rules"] if item["sourceSetId"] == "baseline"]
            self.assertTrue(baseline)
            self.assertTrue(all(item["productionStatus"] == "NOT_APPLICABLE_LICENSE_BLOCKED" for item in baseline))

    def test_default_check_executes_only_deterministic_rules_and_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack = self.compile_pack(root)
            run_root, delivery = self.setup_delivery(root)
            result, _ = self.check(root, pack, run_root, delivery)
            self.assertEqual(result["status"], "PASS", result)
            self.assertEqual(result["metrics"]["notExecutable"], 0)
            self.assertEqual(result["metrics"]["failed"], 0)
            self.assertGreaterEqual(result["metrics"]["passed"], 10)

    def test_failed_rule_creates_consumable_finding_and_verify_closes_it(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack = self.compile_pack(root)
            run_root, delivery = self.setup_delivery(root)
            readiness = run_root / ".agents" / "delivery-readiness.json"
            readiness.unlink()
            failed, check_path = self.check(root, pack, run_root, delivery, 1)
            self.assertEqual(failed["status"], "FAIL")
            self.assertEqual(len(failed["findings"]), 1)
            finding = failed["findings"][0]
            for key in ("findingId", "ruleId", "severity", "title", "evidenceRefs", "impact", "closeCondition", "owner", "status"):
                self.assertIn(key, finding)
            verify_out = root / "verify.json"
            run([ADAPTER, "verify", "--rule-pack", pack, "--check-result", check_path, "--artifact-root", delivery, "--run-root", run_root, "--out", verify_out], expect=1)
            self.assertEqual(json.loads(verify_out.read_text())["findingResults"][0]["status"], "STILL_OPEN")
            save(readiness, {"status": "DESIGN_READY", "designReady": True})
            verified = run([ADAPTER, "verify", "--rule-pack", pack, "--check-result", check_path, "--artifact-root", delivery, "--run-root", run_root, "--out", verify_out, "--json"])
            self.assertEqual(verified["status"], "PASS")
            self.assertEqual(verified["findings"][0]["status"], "CLOSED")

    def test_semantic_rule_is_not_faked_as_deterministic_pass(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack = self.compile_pack(root)
            run_root, delivery = self.setup_delivery(root)
            result, _ = self.check(root, pack, run_root, delivery, 1, "--rule-id", "G1.MUST.ROLES_PERMISSIONS")
            self.assertEqual(result["status"], "PARTIAL")
            self.assertEqual(result["checks"][0]["status"], "not_executable")

    def test_license_blocked_rule_is_not_applicable(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack = self.compile_pack(root)
            run_root, delivery = self.setup_delivery(root)
            result, _ = self.check(root, pack, run_root, delivery, 1, "--rule-id", "WEB.A11Y.FOCUS.VISIBLE")
            self.assertEqual(result["checks"][0]["status"], "not_applicable")
            self.assertEqual(result["checks"][0]["observed"], "LICENSE_BLOCKED")

    def test_explain_returns_one_rule_with_pack_hash(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack = self.compile_pack(root)
            result = run([ADAPTER, "explain", "--rule-pack", pack, "--rule-id", "R0.ARTIFACT_SET", "--json"])
            self.assertEqual(result["status"], "FOUND")
            self.assertEqual(result["rule"]["ruleId"], "R0.ARTIFACT_SET")
            self.assertRegex(result["rulePackSha256"], r"^[a-f0-9]{64}$")


if __name__ == "__main__":
    unittest.main()
