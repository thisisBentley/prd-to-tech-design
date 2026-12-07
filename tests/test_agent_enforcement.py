from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
sys.path.insert(0, str(SCRIPTS))
from audit_agent_enforcement import audit
from final_gatekeeper import agent_enforcement_admission


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class AgentEnforcementTests(unittest.TestCase):
    def setup_run(self, root: Path, task_id: str = "TASK-1", runtime_status: str = "SUCCEEDED", sandbox: str = "READY", handoff: bool = False):
        charter = ROOT / "config" / "agent-authority-charter.json"
        task_path = root / ".agents" / "tasks" / f"{task_id}.task.json"
        result_path = root / "result.json"
        runtime_path = root / ".agents" / "runtime" / f"{task_id}.json"
        input_path = root / "input.md"
        input_path.write_text("frozen\n", encoding="utf-8")
        task = {
            "schemaVersion": 1, "taskId": task_id, "workflowId": "WF-ENF", "stage": "delivery", "role": "prd-producer",
            "objective": "produce", "inputs": [{"path": "input.md", "sha256": sha(input_path)}],
            "constraints": ["bounded"], "expectedOutputs": ["result.json"], "reviewMode": "produce",
            "writeScope": ["result.json"], "readOnlyFrozenInputs": False, "runtime": "process",
            "authorityCharterPath": str(charter), "authorityCharterSha256": sha(charter),
            "processSandbox": {"mode": "WORKSPACE_WRITE", "providerPreference": "AUTO", "allowedWritePaths": ["result.json"], "requireEnforcement": True},
        }
        save(task_path, task)
        save(result_path, {
            "schemaVersion": 1, "status": "DONE", "outputs": [{"path": "result.json"}],
            "authorityBoundary": {"charterSha256": sha(charter), "outputsOnly": True, "sharedStateWritten": False, "handoffAuthored": handoff, "selfApproved": False},
        })
        save(runtime_path, {
            "schemaVersion": 1, "taskId": task_id, "workflowId": "WF-ENF", "agentId": "agent-1", "contextId": "ctx-1",
            "runtime": "process", "status": runtime_status, "taskManifest": str(task_path), "taskManifestSha256": sha(task_path),
            "structuredResultPath": str(result_path), "structuredResultSha256": sha(result_path),
            "processSandbox": {"schemaVersion": 1, "taskId": task_id, "runtime": "process", "mode": "WORKSPACE_WRITE", "provider": "SANDBOX_EXEC" if sandbox != "UNAVAILABLE" else "NONE", "status": sandbox, "enforced": sandbox == "READY", "allowedWritePaths": [str(result_path)], "deniedWritePaths": [str(input_path)], "profilePath": str(root / "profile.sb") if sandbox == "READY" else None, "profileSha256": ("a" * 64 if sandbox == "READY" else None), "reason": "test", "checkedAt": "2026-11-30T00:00:00+00:00"},
            "processSandboxReportPath": str(root / ".agents" / "runtime" / "sandboxes" / task_id / "report.json"),
            "createdAt": "2026-11-30T00:00:00+00:00", "updatedAt": "2026-11-30T00:00:00+00:00",
        })
        return task_path, runtime_path, result_path

    def test_complete_enforcement_report_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.setup_run(root)
            report = audit(root, "WF-ENF", "r1", ROOT / "config" / "agent-authority-charter.json")
            self.assertEqual(report["status"], "PASS")
            self.assertTrue(report["productionEligible"])
            self.assertEqual(report["taskCount"], 1)

    def test_unavailable_sandbox_is_partial_not_pass(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.setup_run(root, sandbox="UNAVAILABLE")
            report = audit(root, "WF-ENF", "r1", ROOT / "config" / "agent-authority-charter.json")
            self.assertNotEqual(report["status"], "PASS")
            self.assertFalse(report["productionEligible"])

    def test_handoff_authored_result_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.setup_run(root, handoff=True)
            report = audit(root, "WF-ENF", "r1", ROOT / "config" / "agent-authority-charter.json")
            self.assertEqual(report["status"], "FAIL")
            self.assertFalse(report["productionEligible"])
            self.assertTrue(any("authorityBoundary" in item["title"] for item in report["findings"]))

    def test_final_gate_gate_mode_requires_production_eligibility(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.setup_run(root, sandbox="UNAVAILABLE")
            report = audit(root, "WF-ENF", "r1", ROOT / "config" / "agent-authority-charter.json")
            report_path = root / "agent-enforcement.json"
            save(report_path, report)
            self.assertEqual(agent_enforcement_admission(report_path, "advisory")["status"], "passed")
            self.assertEqual(agent_enforcement_admission(report_path, "gate")["status"], "failed")

    def test_missing_runtime_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _, runtime, _ = self.setup_run(root)
            runtime.unlink()
            report = audit(root, "WF-ENF", "r1", ROOT / "config" / "agent-authority-charter.json")
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any("runtime record missing" in item["title"] for item in report["findings"]))


if __name__ == "__main__":
    unittest.main()
