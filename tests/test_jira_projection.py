import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
COMPILE = TOOLS / "compile_jira_projection_contract.py"
VALIDATE = TOOLS / "validate_jira_projection.py"
GENERATE = TOOLS / "generate_jira_description.py"
REPAIR = TOOLS / "repair_jira_projection.py"
VERSION_REPAIR = TOOLS / "repair_prd_version_history.py"
PACKAGE = TOOLS / "build_projection_repair_package.py"


class JiraProjectionTests(unittest.TestCase):
    def run_tool(self, tool, *args, expect=0):
        result = subprocess.run([sys.executable, str(tool), *map(str, args)], text=True, capture_output=True)
        self.assertEqual(result.returncode, expect, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def fixture(self, root: Path, prd_title: str = "托管模式差异化开场优化", include_internal: bool = False):
        prd = root / "PRD_DELIVERY.md"
        prd.write_text(
            f"# {prd_title}\n\n"
            "- Issue Key: `ZY20260119-1043`\n"
            "- Source Issue: `ZY20260119-506`\n"
            "- 当前 PRD 版本: `v1.1`\n\n"
            "## Functional Requirements\n- FR-001: 开场策略可配置。\n\n"
            "## Acceptance Criteria\n- AC-001: FR-001 可验证。\n",
            encoding="utf-8",
        )
        jira = root / "Jira_Description.md"
        prefix = "<!-- delivery-adapter: internal -->\n" if include_internal else ""
        jira.write_text(
            f"{prefix}# {prd_title}\n\n## 1. 背景\n业务背景\n\n"
            "## 2. 现状\n现状\n\n## 3. 目标\n目标\n\n"
            "## 4. 功能点\n- FR-001: 开场策略可配置。\n\n需求编号：ZY20260119-1043\n",
            encoding="utf-8",
        )
        snapshot = root / "jira-snapshot.json"
        snapshot.write_text(json.dumps({
            "schemaVersion": 1,
            "issueKey": "ZY20260119-1043",
            "summary": prd_title,
            "url": "https://jira.example/browse/ZY20260119-1043",
            "status": "评审中",
            "sourceIssue": "ZY20260119-506",
        }, ensure_ascii=False), encoding="utf-8")
        return prd, jira, snapshot

    def compile_and_validate(self, root: Path, prd: Path, jira: Path, snapshot: Path, mapping_reason="", expect=0):
        contract = root / "projection-contract.json"
        self.run_tool(COMPILE, "--jira-snapshot", snapshot, "--prd", prd, "--workflow-id", "WF-JPC", "--jira-description", jira, "--out", contract, "--title-mapping-reason", mapping_reason)
        report = root / "projection-report.json"
        result = self.run_tool(VALIDATE, "--contract", contract, "--prd", prd, "--jira-description", jira, "--out", report, expect=expect)
        return result, json.loads(report.read_text(encoding="utf-8"))

    def test_matched_projection_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prd, jira, snapshot = self.fixture(root)
            result, report = self.compile_and_validate(root, prd, jira, snapshot)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(report["status"], "PASS")

    def test_title_drift_is_blocked_without_explicit_mapping(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prd, jira, snapshot = self.fixture(root, prd_title="PRD 内部名称")
            snapshot_data = json.loads(snapshot.read_text(encoding="utf-8"))
            snapshot_data["summary"] = "Jira 对外摘要"
            snapshot.write_text(json.dumps(snapshot_data, ensure_ascii=False), encoding="utf-8")
            jira.write_text(jira.read_text(encoding="utf-8").replace("PRD 内部名称", "Jira 对外摘要"), encoding="utf-8")
            _, report = self.compile_and_validate(root, prd, jira, snapshot, expect=1)
            self.assertEqual(report["status"], "BLOCKED")
            self.assertIn("TARGET.TITLE_MAPPING", {item["checkId"] for item in report["checks"] if item["status"] == "failed"})

    def test_explicit_title_mapping_allows_projection(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prd, jira, snapshot = self.fixture(root, prd_title="PRD 内部名称")
            snapshot_data = json.loads(snapshot.read_text(encoding="utf-8"))
            snapshot_data["summary"] = "Jira 对外摘要"
            snapshot.write_text(json.dumps(snapshot_data, ensure_ascii=False), encoding="utf-8")
            jira.write_text(jira.read_text(encoding="utf-8").replace("PRD 内部名称", "Jira 对外摘要"), encoding="utf-8")
            result, report = self.compile_and_validate(root, prd, jira, snapshot, "历史需求名称与 Jira 当前摘要的显式映射")
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(report["status"], "PASS")

    def test_internal_metadata_in_external_description_is_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prd, jira, snapshot = self.fixture(root, include_internal=True)
            _, report = self.compile_and_validate(root, prd, jira, snapshot, expect=1)
            failed = {item["checkId"] for item in report["checks"] if item["status"] == "failed"}
            self.assertIn("JIRA_DESCRIPTION.NO_INTERNAL_METADATA", failed)

    def test_contract_generator_keeps_external_description_clean(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prd, _, snapshot = self.fixture(root)
            contract = root / "projection-contract.json"
            self.run_tool(COMPILE, "--jira-snapshot", snapshot, "--prd", prd, "--workflow-id", "WF-JPC", "--out", contract)
            jira = root / "Jira_Description.md"
            sidecar = root / "jira-projection-manifest.json"
            self.run_tool(GENERATE, "--prd", prd, "--requirement-key", "ZY20260119-1043", "--contract", contract, "--metadata-out", sidecar, "--out", jira)
            body = jira.read_text(encoding="utf-8")
            self.assertIn("# 托管模式差异化开场优化", body)
            self.assertIn("ZY20260119-1043", body)
            self.assertNotIn("source-prd-sha256", body)
            self.assertIn("sourcePrdSha256", sidecar.read_text(encoding="utf-8"))

    def test_compiler_accepts_canonical_snapshot_key_and_prd_delivery_suffix(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prd, _, snapshot = self.fixture(root)
            prd.write_text(prd.read_text(encoding="utf-8").replace("# 托管模式差异化开场优化", "# 托管模式差异化开场优化 PRD-DELIVERY"), encoding="utf-8")
            data = json.loads(snapshot.read_text(encoding="utf-8"))
            data["key"] = data.pop("issueKey")
            snapshot.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            contract = root / "projection-contract.json"
            self.run_tool(COMPILE, "--jira-snapshot", snapshot, "--prd", prd, "--workflow-id", "WF-JPC", "--out", contract)
            compiled = json.loads(contract.read_text(encoding="utf-8"))
            self.assertEqual(compiled["target"]["issueKey"], "ZY20260119-1043")
            self.assertEqual(compiled["titleProjection"]["titleMappingStatus"], "MATCHED")

    def test_bounded_repair_fixes_projection_only_without_rewriting_business_content(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prd, jira, snapshot = self.fixture(root, prd_title="PRD 内部名称", include_internal=True)
            snapshot_data = json.loads(snapshot.read_text(encoding="utf-8"))
            snapshot_data["summary"] = "Jira 对外摘要"
            snapshot.write_text(json.dumps(snapshot_data, ensure_ascii=False), encoding="utf-8")
            jira.write_text(jira.read_text(encoding="utf-8").replace("PRD 内部名称", "旧标题"), encoding="utf-8")
            contract = root / "projection-contract.json"
            self.run_tool(COMPILE, "--jira-snapshot", snapshot, "--prd", prd, "--workflow-id", "WF-JPC", "--title-mapping-reason", "官方摘要与历史 PRD 名称的显式映射", "--out", contract)
            out_dir = root / "repaired"
            report = root / "repair-report.json"
            result = self.run_tool(REPAIR, "--contract", contract, "--prd", prd, "--jira-description", jira, "--out-dir", out_dir, "--out", report)
            self.assertEqual(result["status"], "PASS")
            repaired_prd = (out_dir / prd.name).read_text(encoding="utf-8")
            self.assertIn("FR-001: 开场策略可配置", repaired_prd)
            self.assertIn("issue_key: ZY20260119-1043", repaired_prd)
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["nonSemantic"], True)

    def test_projection_repair_can_normalize_version_history_in_shadow(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prd, jira, snapshot = self.fixture(root)
            history = "\n## 版本与变更记录\n\n| 日期 | 版本 | 说明 |\n|---|---|---|\n| 2026-01-03 | v1.0 | old |\n| 2026-01-04 | v1.2 | new |\n| 2026-01-04 | v1.1 | mid |\n"
            prd.write_text(prd.read_text(encoding="utf-8") + history, encoding="utf-8")
            out = root / "repaired-prd.md"
            report = root / "version-report.json"
            result = self.run_tool(VERSION_REPAIR, "--prd", prd, "--out", out, "--report", report)
            self.assertTrue(result["changed"])
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["validation"]["versions"], ["v1.2", "v1.1", "v1.0"])


    def test_projection_repair_package_is_human_gated_and_local_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prd, jira, snapshot = self.fixture(root)
            contract = root / "projection-contract.json"
            self.run_tool(COMPILE, "--jira-snapshot", snapshot, "--prd", prd, "--workflow-id", "WF-JPC", "--out", contract)
            repaired = root / "repaired"
            repair_report = root / "repair-report.json"
            self.run_tool(REPAIR, "--contract", contract, "--prd", prd, "--jira-description", jira, "--out-dir", repaired, "--out", repair_report)
            package_path = root / "package.json"
            result = self.run_tool(PACKAGE, "--contract", contract, "--repair-report", repair_report, "--out", package_path)
            package = json.loads(package_path.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "READY_FOR_HUMAN_APPROVAL")
            self.assertTrue(package["approvalRequired"])
            self.assertFalse(package["remoteWriteAllowed"])
            self.assertEqual(package["scope"], "PROJECTION_ONLY")

    def test_projection_repair_package_blocks_tampered_shadow(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prd, jira, snapshot = self.fixture(root)
            contract = root / "projection-contract.json"
            self.run_tool(COMPILE, "--jira-snapshot", snapshot, "--prd", prd, "--workflow-id", "WF-JPC", "--out", contract)
            repaired = root / "repaired"
            repair_report = root / "repair-report.json"
            self.run_tool(REPAIR, "--contract", contract, "--prd", prd, "--jira-description", jira, "--out-dir", repaired, "--out", repair_report)
            (repaired / prd.name).write_text("tampered\n", encoding="utf-8")
            result = self.run_tool(PACKAGE, "--contract", contract, "--repair-report", repair_report, "--out", root / "package.json", expect=1)
            self.assertEqual(result["status"], "BLOCKED")

if __name__ == "__main__":
    unittest.main()
