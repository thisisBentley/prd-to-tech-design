import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
ORCH = TOOLS / "orchestrate.py"


def stamp():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class MainlineReentryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "REQ-REENTRY"
        self.root.mkdir()

    def run_cli(self, *args, expect=0):
        proc = subprocess.run([sys.executable, "-B", str(ORCH), *map(str, args)], text=True, capture_output=True)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def init(self):
        return self.run_cli("init", "--run-root", self.root, "--workflow-id", "WF-REENTRY", "--requirement-name", "Reentry Demo", "--evidence-run-id", "run-reentry-1")

    def handoff(self):
        artifact = self.root / "PRD.md"
        artifact.write_text("# PRD\n", encoding="utf-8")
        data = {
            "schemaVersion": 1, "handoffId": "HO-R2", "workflowId": "WF-REENTRY",
            "fromAgent": "delivery-producer", "toAgents": ["delivery-reviewer"], "phase": "delivery", "revision": "r2",
            "producerContextId": "producer-context", "artifacts": [{"path": "PRD.md", "sha256": sha(artifact), "kind": "PRD"}],
            "decisions": [], "openFindings": [], "unknowns": [], "requestedReviews": ["prd-completeness"], "createdAt": stamp(),
        }
        path = self.root / "handoff-r2.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_reentry_accepts_closed_revision(self):
        self.init()
        handoff = self.handoff()
        reverify = self.root / "reverify.json"
        reverify.write_text(json.dumps({"status": "CLOSED", "closedFindingIds": ["F-1"], "newBlockingFindingIds": [], "findingId": "F-1"}), encoding="utf-8")
        result = self.run_cli("reentry", "--run-root", self.root, "--handoff", handoff, "--revision", "r2", "--reverify", reverify, "--finding-ids", "F-1", "--to-stage", "DELIVERY_REVIEW")
        self.assertEqual(result["status"], "ACCEPTED")
        state = json.loads((self.root / ".agents" / "orchestration.json").read_text(encoding="utf-8"))
        self.assertEqual(state["currentStage"], "DELIVERY_REVIEW")
        self.assertEqual(state["reentry"][0]["acceptedRevision"], "r2")
        bundle = self.root / state["evidenceBundlePath"]
        records = [json.loads(line) for line in (bundle / "reentry.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(records[0]["acceptedRevision"], "r2")

    def test_reentry_rejects_open_finding_and_stays_blocked(self):
        self.init()
        handoff = self.handoff()
        reverify = self.root / "reverify-open.json"
        reverify.write_text(json.dumps({"status": "CLOSED", "closedFindingIds": [], "newBlockingFindingIds": []}), encoding="utf-8")
        result = self.run_cli("reentry", "--run-root", self.root, "--handoff", handoff, "--revision", "r2", "--reverify", reverify, "--finding-ids", "F-1", "--to-stage", "DELIVERY_REVIEW", expect=1)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("findings not closed", " ".join(result["errors"]))
        state = json.loads((self.root / ".agents" / "orchestration.json").read_text(encoding="utf-8"))
        self.assertEqual(state["currentStage"], "DISCOVERY_AUTHORING")
        self.assertNotIn("reentry", state)


if __name__ == "__main__":
    unittest.main()
