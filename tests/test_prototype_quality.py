import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
QUALITY = TOOLS / "validate_prototype_quality.py"
BINDING = TOOLS / "validate_prototype_binding.py"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PrototypeQualityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_cli(self, *args, expect=0):
        proc = subprocess.run([sys.executable, "-B", *map(str, args)], text=True, capture_output=True)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def write_clean(self):
        prototype = self.root / "Prototype.html"
        prototype.write_text("""<!doctype html>
<html><body>
<div id="app">
  <div data-ai-id="image-thumbnail" class="thumbnail">图片缩略图</div>
</div>
<script>
new Vue({ data: { activeSessionId: 'S-MAIN', sessions: [{ id: 'S-MAIN', title: '主流程会话' }] } })
</script>
</body></html>
""", encoding="utf-8")
        manifest = self.root / "prototype-manifest.json"
        manifest.write_text(json.dumps({
            "schemaVersion": 1,
            "manifestId": "M-QUALITY",
            "workflowId": "WF-QUALITY",
            "prototypeRevision": "r1",
            "prototypePath": "Prototype.html",
            "prototypeHash": sha(prototype),
            "artifactRole": "PRODUCT_PROTOTYPE",
            "runtimeMode": "SELF_CONTAINED",
            "defaultSessionId": "S-MAIN",
            "semanticDecisionIds": ["SD-FAQ-LINK"],
            "elements": [{
                "uiElementId": "UI-IMAGE-THUMBNAIL",
                "frIds": ["FR-003"],
                "acIds": ["AC-007"],
                "visibleLabel": "图片缩略图",
                "states": ["selected", "large-preview"],
                "bindingType": "UI_INTERACTION",
                "selector": "[data-ai-id='image-thumbnail']",
                "action": "click/dblclick",
                "expectedResult": "click selects the message and dblclick opens the image",
                "evidenceRef": "runtime/U1.IMAGE_THUMBNAIL_SELECTED.json",
            }],
            "createdAt": "2026-11-26T00:00:00+00:00",
        }, ensure_ascii=False), encoding="utf-8")
        runtime_evidence = self.root / "runtime" / "U1.IMAGE_THUMBNAIL_SELECTED.json"
        runtime_evidence.parent.mkdir(parents=True, exist_ok=True)
        runtime_evidence.write_text(json.dumps({"status": "PASS", "checkIds": ["U1.IMAGE_THUMBNAIL_SELECTED"]}), encoding="utf-8")
        decisions = self.root / "semantic-decisions.json"
        decisions.write_text(json.dumps({
            "schemaVersion": 1,
            "workflowId": "WF-QUALITY",
            "decisions": [{
                "semanticDecisionId": "SD-FAQ-LINK",
                "canonicalDecision": "FAQ title is blue and non-navigable; FAQ answer link is underlined and clickable.",
                "rejectedInterpretations": ["FAQ title is clickable", "answer link only appears in the popover"],
                "sourceEvidence": ["user://conversation/5902"],
                "affectedArtifacts": ["Prototype.html", "prototype-manifest.json"],
                "regressionCases": ["U1.FAQ_TITLE_NO_NAVIGATION", "U1.FAQ_ANSWER_LINK_CLICKABLE"],
                "confirmedBy": "product-owner",
                "confirmedAt": "2026-11-26T00:00:00+00:00",
            }],
            "createdAt": "2026-11-26T00:00:00+00:00",
        }, ensure_ascii=False), encoding="utf-8")
        return prototype, manifest, decisions

    def test_clean_product_prototype_passes(self):
        prototype, manifest, decisions = self.write_clean()
        result = self.run_cli(QUALITY, "--prototype", prototype, "--manifest", manifest, "--semantic-decisions", decisions)
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["metrics"]["hiddenBindingMarkers"], 0)
        self.assertEqual(result["metrics"]["semanticDecisionCount"], 1)

    def test_r32_style_pollution_fails(self):
        prototype = self.root / "Prototype.html"
        prototype.write_text("""<!doctype html><html><head>
<link rel="stylesheet" href="http://172.16.20.175:8088/browser-dist/dist/bundle.min.css">
<meta name="prototype-skill-path" content="/Users/bentley/.codex/skills/zy-prototype/SKILL.md">
</head><body>
<div class="assistant-log-binding-markers"><span data-ai-id="binding-ac-001" data-ai-fr="FR-001" data-ai-ac="AC-001"></span></div>
<div data-ai-id="image-thumbnail">图片缩略图</div>
<script>
new Vue({ data: {
  activeSessionId: 'S-ALL-SCENARIOS',
  sessions: [
    { id: 'S-ALL-SCENARIOS', title: '全场景命中示例' },
    { id: 'S-1', title: 'FAQ 标题与答案均为空示例' },
    { id: 'S-2', title: '图片地址失效示例' },
    { id: 'S-3', title: '语义模型输出缺失示例' },
    { id: 'S-4', title: '多能力图片解析失败示例' },
    { id: 'S-5', title: 'FAQ 答案为空示例' },
    { id: 'S-6', title: 'FAQ 链接异常示例' },
    { id: 'S-7', title: '未命中知识示例' },
    { id: 'S-8', title: '上线前历史会话' }
  ]
} })
</script></body></html>
""", encoding="utf-8")
        manifest = self.root / "prototype-manifest.json"
        manifest.write_text(json.dumps({
            "schemaVersion": 1, "manifestId": "M-BAD", "workflowId": "WF-BAD", "prototypeRevision": "r32",
            "prototypePath": "Prototype.html", "prototypeHash": sha(prototype),
            "artifactRole": "PRODUCT_PROTOTYPE", "runtimeMode": "SELF_CONTAINED", "defaultSessionId": "S-ALL-SCENARIOS",
            "elements": [{"uiElementId": "UI-IMAGE-THUMBNAIL", "frIds": ["FR-003"], "acIds": ["AC-007"], "visibleLabel": "图片缩略图", "states": ["selected"], "bindingType": "UI_INTERACTION", "selector": "[data-ai-id='image-thumbnail']"}],
            "createdAt": "2026-11-26T00:00:00+00:00",
        }, ensure_ascii=False), encoding="utf-8")
        result = self.run_cli(QUALITY, "--prototype", prototype, "--manifest", manifest, expect=1)
        failed = {item["checkId"] for item in result["checks"] if item["status"] == "failed"}
        self.assertIn("PROTOTYPE.NO_FORBIDDEN_MARKERS", failed)
        self.assertIn("PROTOTYPE.TEST_FIXTURE_SEPARATION", failed)
        self.assertIn("PROTOTYPE.SESSION_BUDGET", failed)
        self.assertIn("PROTOTYPE.RUNTIME_PORTABILITY", failed)
        self.assertIn("PROTOTYPE.BEHAVIORAL_BINDINGS", failed)
        self.assertIn("PROTOTYPE.SEMANTIC_DECISION_REGRESSION", failed)

    def test_intranet_remote_mode_can_declare_remote_runtime(self):
        prototype, manifest, decisions = self.write_clean()
        text = prototype.read_text(encoding="utf-8").replace("</head>", '<link rel="stylesheet" href="http://172.16.20.175:8088/browser-dist/dist/bundle.min.css"></head>')
        prototype.write_text(text, encoding="utf-8")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["runtimeMode"] = "INTRANET_REMOTE"
        data["prototypeHash"] = sha(prototype)
        manifest.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        result = self.run_cli(QUALITY, "--prototype", prototype, "--manifest", manifest, "--semantic-decisions", decisions)
        self.assertEqual(result["status"], "PASS", result)

    def test_binding_validator_rejects_hidden_ac_placeholder(self):
        prototype = self.root / "Prototype.html"
        prototype.write_text('<html><body><span data-ai-id="binding-ac-001" data-ai-fr="FR-001" data-ai-ac="AC-001"></span></body></html>', encoding="utf-8")
        manifest = self.root / "prototype-manifest.json"
        manifest.write_text(json.dumps({"schemaVersion": 1, "manifestId": "M", "workflowId": "WF", "prototypeRevision": "r1", "prototypePath": "Prototype.html", "prototypeHash": sha(prototype), "elements": [{"uiElementId": "binding-ac-001", "frIds": ["FR-001"], "acIds": ["AC-001"], "visibleLabel": "binding-ac-001", "states": ["bound"]}], "createdAt": "2026-11-26T00:00:00+00:00"}, ensure_ascii=False), encoding="utf-8")
        prd = self.root / "PRD.md"
        prd.write_text("- FR-001\n- AC-001\n", encoding="utf-8")
        result = self.run_cli(BINDING, "--prototype", prototype, "--manifest", manifest, "--prd", prd, "--json", expect=1)
        failed = {item["checkId"] for item in result["checks"] if item["status"] == "failed"} if "checks" in result else set(result.get("findings", []))
        self.assertTrue("BINDING.NO_HIDDEN_AC_PLACEHOLDER" in failed or "BINDING.NO_HIDDEN_AC_PLACEHOLDER" in result.get("findings", []))


    def test_binding_validator_supports_product_selector_mode(self):
        prototype, manifest, decisions = self.write_clean()
        prd = self.root / "PRD.md"
        prd.write_text("- FR-003\n- AC-007\n", encoding="utf-8")
        result = self.run_cli(BINDING, "--prototype", prototype, "--manifest", manifest, "--prd", prd, "--json")
        self.assertEqual(result["status"], "PASS", result)
        self.assertIn("BINDING.PRODUCT_MODE", {item["checkId"] for item in result["checks"]})

    def test_semantic_decision_requires_regression_case(self):
        prototype, manifest, decisions = self.write_clean()
        data = json.loads(decisions.read_text(encoding="utf-8"))
        data["decisions"][0]["regressionCases"] = []
        decisions.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        result = self.run_cli(QUALITY, "--prototype", prototype, "--manifest", manifest, "--semantic-decisions", decisions, expect=1)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("regressionCases" in item for item in result["findings"]))


if __name__ == "__main__":
    unittest.main()
