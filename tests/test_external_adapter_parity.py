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
TOOL = ROOT / SCRIPTS / "validate_external_adapter_parity.py"
sys.path.insert(0, str(ROOT / SCRIPTS))
from final_gatekeeper import external_parity_admission
from validate_external_adapter_parity import resolve_contract_path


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


class ExternalAdapterParityTests(unittest.TestCase):
    def setup_case(self, td: str, execution_class: str = "EXTERNAL_REAL", mode: str = "correct"):
        root = Path(td)
        input_schema = root / "input.schema.json"
        output_schema = root / "output.schema.json"
        save(input_schema, {"type": "object"})
        save(output_schema, {"type": "object"})
        adapter = root / "adapter.py"
        if mode == "correct":
            body = '''
import json,sys
text=open(sys.argv[1],encoding="utf-8").read()
tool={"toolId":"gitlab-prd-tool","version":"V2.3.0","sourceCommit":"abc1234"}
if "known-bad" in text:
 print(json.dumps({"verdict":"NEEDS_FIX","tool":tool,"findings":[{"findingId":"F-1","ruleId":"R-1","severity":"BLOCKING"}]}))
else:
 print(json.dumps({"verdict":"PASS","tool":tool,"findings":[]}))
'''
        elif mode == "miss":
            body = '''
import json
print(json.dumps({"verdict":"PASS","tool":{"toolId":"gitlab-prd-tool","version":"V2.3.0","sourceCommit":"abc1234"},"findings":[]}))
'''
        elif mode == "gap":
            body = '''
import json,sys
text=open(sys.argv[1],encoding="utf-8").read()
if "known-bad" in text:
 print(json.dumps({"verdict":"NEEDS_FIX","tool":{"toolId":"gitlab-prd-tool","version":"V2.3.0","sourceCommit":"abc1234"},"findings":[{"findingId":"F-1","severity":"BLOCKING"}]}))
else:
 print(json.dumps({"verdict":"PASS","tool":{"toolId":"gitlab-prd-tool","version":"V2.3.0","sourceCommit":"abc1234"},"findings":[]}))
'''
        elif mode == "wrong-tool":
            body = '''
import json,sys
text=open(sys.argv[1],encoding="utf-8").read()
tool={"toolId":"other-tool","version":"V0","sourceCommit":"fffffff"}
if "known-bad" in text:
 print(json.dumps({"verdict":"NEEDS_FIX","tool":tool,"findings":[{"findingId":"F-1","ruleId":"R-1","severity":"BLOCKING"}]}))
else:
 print(json.dumps({"verdict":"PASS","tool":tool,"findings":[]}))
'''
        else:
            raise ValueError(mode)
        adapter.write_text(body, encoding="utf-8")
        known_bad = root / "known-bad.json"
        control = root / "control-pass.json"
        known_bad.write_text('{"case":"known-bad"}\n', encoding="utf-8")
        control.write_text('{"case":"control-pass"}\n', encoding="utf-8")
        corpus = root / "corpus.json"
        save(corpus, {
            "schemaVersion": 1,
            "corpusId": "test-corpus",
            "version": "1.0.0",
            "cases": [
                {"caseId": "KNOWN-BAD", "category": "KNOWN_BAD", "gateType": "G1", "inputPath": "known-bad.json", "expected": {"verdict": "NEEDS_FIX", "findingIds": ["F-1"], "ruleIds": ["R-1"], "notApplicableRuleIds": []}},
                {"caseId": "CONTROL", "category": "CONTROL_PASS", "gateType": "G1", "inputPath": "control-pass.json", "expected": {"verdict": "PASS", "findingIds": [], "ruleIds": [], "notApplicableRuleIds": []}},
            ],
        })
        evidence = root / "read-only-evidence.json"
        save(evidence, {"enforcement": "CONTAINER", "verified": True})
        profile = root / "profile.json"
        save(profile, {
            "schemaVersion": 1,
            "profileId": "test-profile",
            "adapterId": "external-test",
            "tool": {"toolId": "gitlab-prd-tool", "version": "V2.3.0", "sourceCommit": "abc1234"},
            "executionClass": execution_class,
            "gateTypes": ["G1"],
            "readOnlyBoundary": {
                "declared": execution_class == "EXTERNAL_REAL",
                "enforcement": "CONTAINER" if execution_class == "EXTERNAL_REAL" else "NONE",
                "evidencePath": str(evidence) if execution_class == "EXTERNAL_REAL" else None,
                "evidenceSha256": sha(evidence) if execution_class == "EXTERNAL_REAL" else None,
            },
            "inputContract": {"schemaId": "input", "schemaPath": str(input_schema), "schemaSha256": sha(input_schema)},
            "outputContract": {"schemaId": "output", "schemaPath": str(output_schema), "schemaSha256": sha(output_schema)},
            "parity": {"corpusPath": str(corpus), "minimumKnownBadRecall": 1.0, "maximumFalsePositiveRate": 0.0, "requireRuleLevelComparison": True},
        })
        registry = root / "registry.json"
        save(registry, {"schemaVersion": 1, "adapters": [{
            "adapterId": "external-test", "displayName": "External Test", "toolVersion": "V2.3.0", "toolCommit": "abc1234",
            "enabled": True, "command": [sys.executable, str(adapter), "{case}"], "timeoutSeconds": 10,
            "status": "CONFIGURED", "notes": "test", "profilePath": str(profile),
        }]})
        return root, registry

    def test_real_adapter_with_known_bad_recall_and_rule_coverage_is_production_eligible(self):
        with tempfile.TemporaryDirectory() as td:
            root, registry = self.setup_case(td)
            result = run([TOOL, "--adapter-config", registry, "--adapter-id", "external-test", "--out-dir", root / "out", "--json"])
            self.assertEqual(result["status"], "CONFIGURED_AND_VERIFIED")
            self.assertTrue(result["productionEligible"])
            self.assertEqual(result["metrics"]["knownBadRecall"], 1.0)
            self.assertEqual(result["metrics"]["coverageGapCount"], 0)
            raw = Path(result["document"]["rawOutputDir"])
            self.assertTrue((raw / "KNOWN-BAD" / "stdout.raw").is_file())
            self.assertEqual(external_parity_admission(Path(result["report"]), "gate")["status"], "passed")

    def test_local_fixture_is_verified_but_never_production_eligible(self):
        with tempfile.TemporaryDirectory() as td:
            root, registry = self.setup_case(td, "LOCAL_FIXTURE")
            result = run([TOOL, "--adapter-config", registry, "--adapter-id", "external-test", "--out-dir", root / "out", "--json"])
            self.assertEqual(result["status"], "FIXTURE_VERIFIED")
            self.assertFalse(result["productionEligible"])

    def test_adapter_that_returns_pass_for_known_bad_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root, registry = self.setup_case(td, mode="miss")
            result = run([TOOL, "--adapter-config", registry, "--adapter-id", "external-test", "--out-dir", root / "out"], expect=1)
            self.assertEqual(result["status"], "FAILED")
            self.assertFalse(result["productionEligible"])

    def test_rule_coverage_gap_blocks_even_when_finding_is_detected(self):
        with tempfile.TemporaryDirectory() as td:
            root, registry = self.setup_case(td, mode="gap")
            result = run([TOOL, "--adapter-config", registry, "--adapter-id", "external-test", "--out-dir", root / "out"], expect=1)
            self.assertEqual(result["status"], "FAILED")
            self.assertGreater(result["metrics"]["coverageGapCount"], 0)

    def test_tool_identity_mismatch_blocks_parity(self):
        with tempfile.TemporaryDirectory() as td:
            root, registry = self.setup_case(td, mode="wrong-tool")
            result = run([TOOL, "--adapter-config", registry, "--adapter-id", "external-test", "--out-dir", root / "out"], expect=1)
            self.assertEqual(result["status"], "FAILED")
            self.assertTrue(any("TOOL_IDENTITY" in item or "PARITY.CASE_EXECUTION" in item for item in result["failures"]))

    def test_final_gate_requires_production_eligibility_in_gate_mode(self):
        with tempfile.TemporaryDirectory() as td:
            root, registry = self.setup_case(td, "LOCAL_FIXTURE")
            result = run([TOOL, "--adapter-config", registry, "--adapter-id", "external-test", "--out-dir", root / "out", "--json"])
            report_path = Path(result["report"])
            gate = external_parity_admission(report_path, "gate")
            advisory = external_parity_admission(report_path, "advisory")
            self.assertEqual(gate["status"], "failed")
            self.assertEqual(advisory["status"], "passed")

    def test_contract_path_falls_back_to_installed_references_layout(self):
        if not (ROOT / "references").exists():
            self.skipTest("installed Skill layout only")
        path = resolve_contract_path("schemas/external-gate-input.schema.json")
        self.assertEqual(path.parent.name, "references")
        self.assertTrue(path.is_file())

    def test_real_gitlab_adapter_is_explicitly_unconfigured(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            result = run([TOOL, "--adapter-config", ROOT / "config" / "external-check-adapters.json", "--adapter-id", "gitlab-prd-tool", "--out-dir", root, "--json"], expect=2)
            self.assertEqual(result["status"], "UNCONFIGURED")
            self.assertFalse(result["productionEligible"])
            report_path = Path(result["report"])
            self.assertEqual(external_parity_admission(report_path, "gate")["status"], "failed")
            self.assertEqual(external_parity_admission(report_path, "advisory")["status"], "failed")


if __name__ == "__main__":
    unittest.main()
