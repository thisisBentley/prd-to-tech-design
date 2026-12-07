from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = "scripts" if (ROOT / "scripts").exists() else "tools"
VALIDATOR = ROOT / SCRIPTS / "validate_release_state.py"


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(argv, expect=0):
    process = subprocess.run([sys.executable, *map(str, argv)], text=True, capture_output=True)
    if process.returncode != expect:
        raise AssertionError(f"exit {process.returncode} != {expect}\nstdout={process.stdout}\nstderr={process.stderr}")
    return json.loads(process.stdout)


class ReleaseStateTests(unittest.TestCase):
    def setup_state(self, root: Path):
        milestone = {"id": "M7.7", "status": "IN_PROGRESS", "slice": "FINAL_GATE_EVIDENCE_PIPELINE", "runId": "WF-1"}
        save(root / "config" / "release-state.json", {
            "schemaVersion": 1,
            "version": "0.68.1",
            "baselineId": "B-67",
            "releaseEligible": False,
            "currentMilestone": milestone,
        })
        save(root / "config" / "versioning" / "version-manifest.json", {
            "baselineId": "B-67",
            "localSkill": {"version": "0.68.1"},
            "currentMilestone": milestone,
        })
        save(root / "config" / "versioning" / "local-release-manifest.json", {
            "version": "0.68.1",
            "baselineId": "B-67",
            "releaseEligible": False,
            "source": {"head": "a" * 40},
        })
        save(root / "config" / "versioning" / "shared-sync-report.json", {
            "baselineId": "B-67",
            "status": "PASS",
            "expectedOpenSourceCommit": "a" * 40,
            "errors": [],
        })

    def test_release_state_passes_when_all_projections_agree(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.setup_state(root)
            result = run([VALIDATOR, "--root", root])
            self.assertEqual(result["status"], "PASS")

    def test_stale_milestone_status_is_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.setup_state(root)
            path = root / "config" / "versioning" / "version-manifest.json"
            manifest = json.loads(path.read_text())
            manifest["currentMilestone"]["status"] = "ENGINEERING_COMPLETE"
            save(path, manifest)
            result = run([VALIDATOR, "--root", root], expect=1)
            self.assertEqual(result["status"], "FAIL")
            self.assertTrue(any("currentMilestone.status" in item for item in result["errors"]))

    def test_stale_shared_sync_report_is_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.setup_state(root)
            path = root / "config" / "versioning" / "shared-sync-report.json"
            report = json.loads(path.read_text())
            report["baselineId"] = "B-39"
            save(path, report)
            result = run([VALIDATOR, "--root", root], expect=1)
            self.assertTrue(any("shared-sync baseline" in item for item in result["errors"]))


if __name__ == "__main__":
    unittest.main()
