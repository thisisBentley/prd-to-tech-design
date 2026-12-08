from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "adapters" / "external-gates" / "jira_auto_gate_adapter.py"
SCRIPTS = ROOT / "scripts" if (ROOT / "scripts").exists() else ROOT / "tools"
SCHEMAS = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"
sys.path.insert(0, str(SCRIPTS))
from validate_json_schemas import load as schema_load, validate as schema_validate

BOT_AUTHOR = "软件业务skills agent"


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def comment(comment_id: str, author: str, created: str, body: str) -> dict:
    return {"id": comment_id, "author": {"displayName": author}, "created": created, "body": body}


def transition(history_id: str, author: str, created: str, source: str, target: str) -> dict:
    return {
        "id": history_id,
        "author": {"displayName": author},
        "created": created,
        "items": [{"field": "status", "fromString": source, "toString": target}],
    }


def issue(bad_message: str = "冲突") -> dict:
    bad_qa = f"""h3. QA-需求准入门禁结果v1.1

*结论：暂不通过：1 项未关闭*

||编号||类型||事项||当前问题||关闭条件||
|1|材料冲突|{bad_message}|同一结果存在两种写法。|统一结果|

完整清单及原文依据见附件：{{{{DEMO-1-需求准入门禁清单-v1.1.html}}}}
材料版本：PRD v2.6（Jira 附件 70001、70002）
"""
    bad_g1 = f"""h3. G1 需求准入结论（复审）：退回补充（流转至需求设计）

* 结论：退回补充
* QA 评论：80001
* 状态流转：退回需求设计

h4. MUST（8 项）
# (x) *5.1 事实源*（MUST）：{bad_message}
# (/) *5.2 目标与范围*（MUST）：明确
# (/) *5.3 核心链路*（MUST）：明确
# (x) *5.4 业务规则*（MUST）：规则冲突
# (/) *5.5 状态与权限*（MUST）：明确
# (/) *5.6 业务数据*（MUST）：明确
# (/) *5.7 异常恢复*（MUST）：明确
# (/) *5.8 验收标准*（MUST）：明确
"""
    pass_qa = """h3. QA-需求准入门禁结果v1.2

*结论：通过*

完整清单及原文依据见附件：{{DEMO-1-需求准入门禁清单-v1.2.html}}
材料版本：PRD v2.7（Jira 附件 70003）
"""
    pass_g1 = """h3. G1 需求准入结论（复审）：通过（允许进入开发设计中）

* 结论：通过
* QA 评论：80003
* 状态流转：未流转（通过，保持当前状态：评审中）

h4. MUST（8 项）
# (/) *5.1 事实源*（MUST）：唯一
# (/) *5.2 目标与范围*（MUST）：明确
# (/) *5.3 核心链路*（MUST）：明确
# (/) *5.4 业务规则*（MUST）：唯一
# (/) *5.5 状态与权限*（MUST）：明确
# (/) *5.6 业务数据*（MUST）：明确
# (/) *5.7 异常恢复*（MUST）：明确
# (/) *5.8 验收标准*（MUST）：明确
"""
    return {
        "key": "DEMO-1",
        "fields": {
            "status": {"name": "评审中"},
            "comment": {"comments": [
                comment("80001", BOT_AUTHOR, "2026-11-27T15:20:00.985+0800", bad_qa),
                comment("80002", BOT_AUTHOR, "2026-11-27T15:20:30.985+0800", bad_g1),
                comment("80003", BOT_AUTHOR, "2026-11-27T15:49:00.123+0800", pass_qa),
                comment("80004", BOT_AUTHOR, "2026-11-27T15:49:30.123+0800", pass_g1),
            ]},
            "attachment": [
                {"id": "70003", "filename": "DEMO-1-需求准入门禁清单-v1.2.html", "size": 30},
                {"id": "70004", "filename": "Demo_PRD_DELIVERY.md", "size": 40},
            ],
        },
        "changelog": {"histories": [
            transition("9001", "产品经理", "2026-11-27T15:06:24.368+0800", "需求设计", "评审中"),
            transition("9002", BOT_AUTHOR, "2026-11-27T15:21:39.898+0800", "评审中", "需求设计"),
            transition("9003", "产品经理", "2026-11-27T15:44:23.171+0800", "需求设计", "评审中"),
        ]},
    }


def run_case(root: Path, issue_value: dict, gate_type: str, comment_id: str):
    issue_path = root / "issue.json"
    case_path = root / "case.json"
    save(issue_path, issue_value)
    save(case_path, {"schemaVersion": 1, "jiraKey": "DEMO-1", "gateType": gate_type, "commentId": comment_id})
    env = dict(os.environ)
    env.update({
        "JIRA_EXTERNAL_ISSUE_JSON": str(issue_path),
        "JIRA_GATE_BOT_AUTHOR": BOT_AUTHOR,
        "JIRA_GATE_TOOL_ID": "jira-auto-gate-evidence-reader",
        "JIRA_GATE_TOOL_VERSION": "1.0.0",
        "JIRA_GATE_TOOL_COMMIT": "abcdef1",
    })
    process = subprocess.run([sys.executable, str(ADAPTER), str(case_path)], text=True, capture_output=True, env=env)
    parsed = json.loads(process.stdout) if process.stdout.strip() else None
    return process, parsed


class JiraAutoGateAdapterTests(unittest.TestCase):
    def test_server_known_bad_is_bound_to_review_transition_and_findings(self):
        with tempfile.TemporaryDirectory() as td:
            process, result = run_case(Path(td), issue(), "G1", "80002")
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertEqual(result["verdict"], "NEEDS_FIX")
            self.assertFalse(result["closureEligible"])
            self.assertEqual([item["findingId"] for item in result["findings"]], ["QA-80001-F1"])
            self.assertIn("G1.MUST.FACT_SOURCE", [item["ruleId"] for item in result["ruleResults"] if item["status"] == "FAIL"])
            self.assertEqual(result["triggerEvidence"]["reviewTransition"]["id"], "9001")
            self.assertEqual(result["triggerEvidence"]["gateReturnTransition"]["id"], "9002")
            self.assertEqual(result["triggerEvidence"]["gateRuleVersion"], "v1.1")
            self.assertEqual([item["attachmentId"] for item in result["candidateArtifacts"]], ["70001", "70002"])
            schema = schema_load(SCHEMAS / "external-gate-verdict.schema.json")
            self.assertEqual(schema_validate(result, schema, schema), [])

    def test_server_control_pass_is_closed_and_reads_only_real_attachment_refs(self):
        with tempfile.TemporaryDirectory() as td:
            process, result = run_case(Path(td), issue(), "G1", "80004")
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertEqual(result["verdict"], "PASS")
            self.assertTrue(result["closureEligible"])
            self.assertEqual(result["findings"], [])
            self.assertEqual(result["triggerEvidence"]["reviewTransition"]["id"], "9003")
            self.assertIsNone(result["triggerEvidence"]["gateReturnTransition"])
            self.assertEqual(
                [item["attachmentId"] for item in result["candidateArtifacts"]],
                ["70003"],
            )
            self.assertNotIn("80003", [item["attachmentId"] for item in result["candidateArtifacts"]])
            schema = schema_load(SCHEMAS / "external-gate-verdict.schema.json")
            self.assertEqual(schema_validate(result, schema, schema), [])

    def test_pass_without_review_transition_is_not_closure_eligible(self):
        with tempfile.TemporaryDirectory() as td:
            value = issue()
            value["changelog"] = {"histories": []}
            process, result = run_case(Path(td), value, "G1", "80004")
            self.assertEqual(process.returncode, 0)
            self.assertEqual(result["verdict"], "PASS")
            self.assertFalse(result["closureEligible"])
            self.assertEqual(result["releaseState"], "BLOCKED")
            self.assertIn("REVIEW_TRANSITION_NOT_FOUND", result["targetBinding"]["bindingErrors"])


if __name__ == "__main__":
    unittest.main()
