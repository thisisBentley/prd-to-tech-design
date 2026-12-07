import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")


def save(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class GateResultsBuilderTests(unittest.TestCase):
    def test_builds_shared_review_gates_from_current_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "01-delivery"
            dd = bundle / ".delivery"
            frozen = dd / "candidate-revisions/r1"
            frozen.mkdir(parents=True)
            prd = frozen / "PRD_DELIVERY.md"
            overview = frozen / "Overview.html"
            prototype = frozen / "Prototype.html"
            manifest = frozen / "prototype-manifest.json"
            prd.write_text("# PRD\n\n- FR-001: View result\n- AC-001: Result visible\n", encoding="utf-8")
            overview.write_text("<!doctype html><html><body>Overview</body></html>", encoding="utf-8")
            prototype.write_text('<html><body><section data-ai-id="UI-1" data-ai-fr="FR-001" data-ai-ac="AC-001">Result</section></body></html>', encoding="utf-8")
            save(manifest, {"schemaVersion": 1, "manifestId": "m1", "workflowId": "WF", "prototypeRevision": "r1", "prototypePath": "Prototype.html", "prototypeHash": sha(prototype), "elements": [{"uiElementId": "UI-1", "frIds": ["FR-001"], "acIds": ["AC-001"], "visibleLabel": "Result", "states": ["default"], "permissions": []}], "createdAt": "2026-12-04T00:00:00Z"})
            hashes = {p.name: sha(p) for p in (prd, overview, prototype, manifest)}
            save(dd / "candidate-seal.json", {"bundleId": "B", "workflowId": "WF", "revision": "r1", "status": "CANDIDATE_SEALED", "frozenCopy": ".delivery/candidate-revisions/r1", "artifactHashes": hashes, "createdAt": "2026-12-04T00:00:00Z"})
            save(dd / "decision-context.json", {"decisionReadiness": "READY", "openBlockingCount": 0})
            save(dd / "policy-lock.json", {"status": "PASS"})
            save(dd / "hardening/runtime-ac-coverage.json", {"status": "PASS"})
            save(dd / "hardening/external-skill-contract.json", {"status": "PASS"})
            m2 = root / "m2"
            for name in ("prototype-runtime", "prototype-preflight", "artifact-consistency", "overview-projection-gate"):
                payload = {"status": "PASS", "runtimeEvidenceLevel": "REAL_BROWSER", "prototypeHash": sha(prototype)}
                if name == "prototype-runtime":
                    payload.update({"workflowId": "WF", "prototypeRevision": "r1", "runRoot": str(root)})
                save(m2 / f"{name}.json", payload)
            save(root / "semantic.json", {"verdict": "ACCEPTED", "blockingCount": 0})
            save(root / "quality.json", {"status": "PASS", "blockingCount": 0})
            out = dd / "gate-results/r1"
            proc = subprocess.run([
                sys.executable, str(TOOLS / "build_gate_results_from_evidence.py"),
                "--bundle", str(bundle), "--workflow-id", "WF", "--revision", "r1", "--m2-dir", str(m2),
                "--semantic-review", str(root / "semantic.json"), "--quality-exit", str(root / "quality.json"), "--out-dir", str(out),
            ], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            summary = json.loads((out / "summary.json").read_text())
            self.assertTrue(all(value == "PASS" for value in summary["results"].values()))
            runs = {json.loads((out / f"{gate}.json").read_text())["reviewRunId"] for gate in summary["results"]}
            self.assertEqual(runs, {summary["reviewRunId"]})

    def test_non_prototype_bundle_does_not_require_browser_runtime(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "01-delivery"
            dd = bundle / ".delivery"
            frozen = dd / "candidate-revisions/r1"
            frozen.mkdir(parents=True)
            prd = frozen / "PRD_DELIVERY.md"
            overview = frozen / "Overview.html"
            prd.write_text("# PRD\n\n- FR-001: View result\n- AC-001: Result visible\n", encoding="utf-8")
            overview.write_text("<!doctype html><html><body>Overview</body></html>", encoding="utf-8")
            hashes = {path.name: sha(path) for path in (prd, overview)}
            save(dd / "candidate-seal.json", {"bundleId": "B", "workflowId": "WF", "revision": "r1", "status": "CANDIDATE_SEALED", "frozenCopy": ".delivery/candidate-revisions/r1", "artifactHashes": hashes})
            save(dd / "decision-context.json", {"decisionReadiness": "READY", "openBlockingCount": 0})
            save(dd / "policy-lock.json", {"status": "PASS"})
            save(dd / "hardening/runtime-ac-coverage.json", {"status": "PASS"})
            save(dd / "hardening/external-skill-contract.json", {"status": "PASS"})
            m2 = root / "m2"
            save(m2 / "prototype-runtime.json", {"status": "PASS"})
            save(m2 / "prototype-preflight.json", {"status": "NOT_APPLICABLE"})
            save(m2 / "artifact-consistency.json", {"status": "PASS"})
            save(m2 / "overview-projection-gate.json", {"status": "PASS"})
            save(root / "semantic.json", {"verdict": "ACCEPTED", "blockingCount": 0})
            save(root / "quality.json", {"status": "PASS", "blockingCount": 0})
            out = dd / "gate-results/r1"
            proc = subprocess.run([
                sys.executable, str(TOOLS / "build_gate_results_from_evidence.py"),
                "--bundle", str(bundle), "--workflow-id", "WF", "--revision", "r1", "--m2-dir", str(m2),
                "--semantic-review", str(root / "semantic.json"), "--quality-exit", str(root / "quality.json"), "--out-dir", str(out),
            ], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            u1 = json.loads((out / "U1.json").read_text())
            self.assertEqual(u1["result"], "PASS")

    def test_projects_obligations_only_from_accepted_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            obligations = {
                "schemaVersion": 1, "workflowId": "WF", "targetRevision": "r1",
                "policyLockSha256": "a" * 64, "rulePackContentSha256": "b" * 64,
                "obligations": [{"obligationId": "O-1", "ruleId": "G1.TEST", "ownerRole": "prd-producer", "artifact": "PRD_DELIVERY.md", "declarationRequired": True}],
            }
            save(root / "obligations.json", obligations)
            save(root / "semantic.json", {"verdict": "ACCEPTED", "blockingCount": 0})
            save(root / "quality.json", {"status": "PASS", "blockingCount": 0})
            out = root / "declarations.json"
            proc = subprocess.run([
                sys.executable, str(TOOLS / "build_obligation_declarations.py"),
                "--obligations", str(root / "obligations.json"), "--semantic-review", str(root / "semantic.json"),
                "--quality-exit", str(root / "quality.json"), "--artifact-root", str(root), "--out", str(out),
            ], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = json.loads(out.read_text())
            self.assertEqual(data["declarations"][0]["status"], "DECLARED")

    def test_final_seal_binds_gate_projections_and_refuses_stale_or_failed_gate(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "01-delivery"
            dd = bundle / ".delivery"
            frozen = dd / "candidate-revisions/r1"
            frozen.mkdir(parents=True)
            artifact = frozen / "PRD_DELIVERY.md"
            artifact.write_text("PRD\n", encoding="utf-8")
            candidate_hashes = {"PRD_DELIVERY.md": sha(artifact)}
            save(dd / "candidate-seal.json", {
                "bundleId": "B", "workflowId": "WF", "revision": "r1",
                "status": "CANDIDATE_SEALED", "frozenCopy": ".delivery/candidate-revisions/r1",
                "artifactHashes": candidate_hashes,
            })
            review_id = "review-test"
            save(dd / "reviews" / review_id / "envelope.json", {
                "reviewRunId": review_id, "revision": "r1",
                "worker": {"kind": "process", "identity": "runner"},
                "inputHashes": candidate_hashes,
            })
            out_dir = dd / "gate-results/r1"
            for gate in ["R0", "G1", "O1", "U1", "U2", "QA", "Q1"]:
                save(out_dir / f"{gate}.json", {
                    "gate": gate, "result": "PASS", "revision": "r1",
                    "reviewRunId": review_id, "blockingCount": 0,
                    "objectHashes": candidate_hashes, "tool": "test-runner",
                })
            save(out_dir / "summary.json", {
                "workflowId": "WF", "revision": "r1", "reviewRunId": review_id,
                "results": {gate: "PASS" for gate in ["R0", "G1", "O1", "U1", "U2", "QA", "Q1"]},
            })
            projection = subprocess.run([
                sys.executable, str(TOOLS / "build_gate_projections.py"),
                "--bundle", str(bundle), "--revision", "r1", "--gate-dir", str(out_dir),
            ], text=True, capture_output=True)
            self.assertEqual(projection.returncode, 0, projection.stdout + projection.stderr)
            cmd = [sys.executable, str(TOOLS / "build_final_seal.py"), "--bundle", str(bundle), "--revision", "r1"]
            proc = subprocess.run(cmd, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            sealed = json.loads((dd / "final-seal.json").read_text())
            self.assertEqual(sealed["status"], "DESIGN_READY")
            self.assertEqual(set(sealed["artifactHashes"]), {"PRD_DELIVERY.md"})
            self.assertEqual(set(sealed["gateProjectionHashes"]), {"Gates.md", "Workflow.md"})

            # A projection changed after the final seal must invalidate a retry.
            (dd / "final-seal.json").unlink()
            original_gates = (bundle / "Gates.md").read_text(encoding="utf-8")
            (bundle / "Gates.md").write_text(original_gates + "\nstale\n", encoding="utf-8")
            proc = subprocess.run(cmd, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 1)
            self.assertFalse((dd / "final-seal.json").exists())

            # Restore the projection, then prove a failed gate cannot seal.
            (bundle / "Gates.md").write_text(original_gates, encoding="utf-8")
            save(out_dir / "U1.json", {
                "gate": "U1", "result": "NEEDS_FIX", "revision": "r1",
                "reviewRunId": review_id, "blockingCount": 1,
                "objectHashes": candidate_hashes, "tool": "test-runner",
            })
            save(out_dir / "summary.json", {
                "workflowId": "WF", "revision": "r1", "reviewRunId": review_id,
                "results": {gate: ("NEEDS_FIX" if gate == "U1" else "PASS") for gate in ["R0", "G1", "O1", "U1", "U2", "QA", "Q1"]},
            })
            projection = subprocess.run([
                sys.executable, str(TOOLS / "build_gate_projections.py"),
                "--bundle", str(bundle), "--revision", "r1", "--gate-dir", str(out_dir),
            ], text=True, capture_output=True)
            self.assertEqual(projection.returncode, 0, projection.stdout + projection.stderr)
            proc = subprocess.run(cmd, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 1)
            self.assertFalse((dd / "final-seal.json").exists())


if __name__ == "__main__":
    unittest.main()
