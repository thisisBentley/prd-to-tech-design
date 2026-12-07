import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")


class PackageEvidenceExtensionTests(unittest.TestCase):
    def test_builds_hash_bound_domain_extensions(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); package = root / "package.json"; out = root / "extensions"; manifest = root / "manifest.json"
            package.write_text(json.dumps({
                "schemaVersion": 1,
                "workflowId": "WF-EXT",
                "artifactProfile": "PRD_ONLY",
                "revision": "r1",
                "artifacts": [{"kind": "PRD", "path": "PRD.md", "sha256": "0" * 64}],
                "gates": {},
                "technicalGapsPath": "technical-gaps.json",
                "artifactQualityPath": "artifact-quality.json",
                "createdAt": "2026-12-01T00:00:00+00:00",
                "capabilityRepairStatus": "PASS",
                "capabilityRepairProductionEligible": True,
                "agentEnforcementStatus": "PARTIAL",
                "agentEnforcementProductionEligible": False,
                "runContextPath": "run-context.json",
            }), encoding="utf-8")
            process = subprocess.run([sys.executable, str(TOOLS / "build_package_evidence_extensions.py"), "--package-evidence", package, "--out-dir", out, "--manifest-out", manifest], capture_output=True, text=True)
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            data = json.loads(manifest.read_text())
            self.assertEqual(data["status"], "PASS")
            self.assertEqual(len(data["extensions"]), 6)
            self.assertTrue(all(Path(item["path"]).is_file() for item in data["extensions"]))


if __name__ == "__main__":
    unittest.main()
