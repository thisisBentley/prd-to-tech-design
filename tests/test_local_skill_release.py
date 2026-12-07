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
TOOL = ROOT / SCRIPTS / "local_skill_release.py"


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(argv, expect: int = 0):
    process = subprocess.run([sys.executable, *map(str, argv)], text=True, capture_output=True)
    if process.returncode != expect:
        raise AssertionError(f"exit {process.returncode} != {expect}\nstdout={process.stdout}\nstderr={process.stderr}")
    return json.loads(process.stdout) if process.stdout.strip() else {}


class LocalSkillReleaseTests(unittest.TestCase):
    def setup_release(self, td: str):
        root = Path(td)
        source = root / "source"
        (source / "tools").mkdir(parents=True)
        (source / "schemas").mkdir()
        (source / "config").mkdir()
        (source / "templates").mkdir()
        (source / "docs").mkdir()
        (source / "tests").mkdir()
        (source / "examples" / "prototype-governance").mkdir(parents=True)
        (source / "tools" / "hello.py").write_text("print('hello')\n", encoding="utf-8")
        (source / "schemas" / "hello.schema.json").write_text('{"type":"object"}\n', encoding="utf-8")
        (source / "config" / "policy.json").write_text('{"enabled":true}\n', encoding="utf-8")
        (source / "templates" / "template.md").write_text("template\n", encoding="utf-8")
        (source / "docs" / "guide.md").write_text("guide\n", encoding="utf-8")
        (source / "docs" / "assets").mkdir()
        (source / "docs" / "assets" / "diagram.svg").write_text("<svg/>\n", encoding="utf-8")
        (source / "README.md").write_text("root readme\n", encoding="utf-8")
        (source / "adapters").mkdir()
        (source / "adapters" / "README.md").write_text("adapter readme\n", encoding="utf-8")
        (source / "tests" / "test_smoke.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): self.assertTrue(True)\n", encoding="utf-8")
        (source / "examples" / "prototype-governance" / "demo.json").write_text('{"demo":true}\n', encoding="utf-8")
        (source / "templates" / "section.md").write_text("<!-- BEGIN LOCAL-SKILL-SPEC-GOVERNANCE -->\n## New Section\n<!-- END LOCAL-SKILL-SPEC-GOVERNANCE -->\n", encoding="utf-8")
        (source / "SKILL.md").write_text('---\nname: ai-native-delivery\nmetadata:\n  version: "1.0.0"\n---\n\n# Skill\n', encoding="utf-8")
        subprocess.run(["git", "-C", str(source), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(source), "config", "user.email", "qa@example.com"], check=True)
        subprocess.run(["git", "-C", str(source), "config", "user.name", "QA"], check=True)
        subprocess.run(["git", "-C", str(source), "add", "."], check=True)
        subprocess.run(["git", "-C", str(source), "commit", "-qm", "initial"], check=True)
        (source / "tools" / "hello.py").write_text("print('hello changed')\n", encoding="utf-8")

        config = root / "release.json"
        save(config, {
            "schemaVersion": 1,
            "releaseId": "TEST-LOCAL",
            "version": "9.9.9",
            "baselineId": "TEST-B001",
            "channel": "LOCAL_CANDIDATE",
            "targetSkill": "ai-native-delivery",
            "excludeSegments": ["__pycache__"],
            "mappings": [
                {"source": "tools", "target": "scripts", "include": ["*.py"]},
                {"source": "schemas", "target": "references", "include": ["**/*.json"]},
                {"source": "config", "target": "config", "include": ["**/*"]},
                {"source": "templates", "target": "templates", "include": ["**/*"]},
                {"source": "docs", "target": "references", "include": ["*.md"]},
                {"source": "docs", "target": "docs", "include": ["assets/**/*"]},
                {"source": "examples/prototype-governance", "target": "examples/prototype-governance", "include": ["**/*"]},
                {"source": "tests", "target": "tests", "include": ["**/*"]},
                {"source": ".", "target": ".", "include": ["README.md"]},
            ],
            "skillSection": {"source": "templates/section.md", "marker": "<!-- BEGIN LOCAL-SKILL-SPEC-GOVERNANCE -->"},
        })
        target = root / "target"
        (target / "config" / "versioning").mkdir(parents=True)
        (target / "SKILL.md").write_text('---\nname: ai-native-delivery\nmetadata:\n  version: "1.0.0"\n---\n\n# Old Skill\n', encoding="utf-8")
        save(target / "config" / "versioning" / "version-manifest.json", {
            "schemaVersion": 1,
            "baselineId": "OLD-B000",
            "localSkill": {"name": "ai-native-delivery", "version": "1.0.0", "phases": ["delivery"]},
            "openSource": {"commit": "0" * 40},
        })
        (target / "local-only.txt").write_text("keep me\n", encoding="utf-8")
        return root, source, target, config

    def test_build_install_and_preserve_local_only_files(self):
        with tempfile.TemporaryDirectory() as td:
            root, source, target, config = self.setup_release(td)
            stage = root / "stage"
            built = run([TOOL, "build", "--source-root", source, "--target-root", target, "--config", config, "--stage", stage, "--json"])
            self.assertEqual(built["status"], "BUILT")
            self.assertEqual(built["sourceState"], "DIRTY_WORKTREE")
            self.assertFalse(built["releaseEligible"])
            self.assertTrue((stage / "RELEASE_MANIFEST.json").is_file())
            installed = run([
                TOOL, "install", "--stage", stage, "--target-root", target,
                "--backup-root", root / "backups", "--skip-schema", "--skip-tests", "--skip-shared-sync", "--json",
            ])
            self.assertEqual(installed["status"], "VERIFIED")
            self.assertIn('version: "9.9.9"', (target / "SKILL.md").read_text())
            self.assertIn("## New Section", (target / "SKILL.md").read_text())
            self.assertEqual((target / "local-only.txt").read_text(), "keep me\n")
            self.assertEqual((target / "scripts" / "hello.py").read_text(), "print('hello changed')\n")
            manifest = json.loads((target / "config" / "versioning" / "local-release-manifest.json").read_text())
            self.assertEqual(manifest["fileCount"], len(manifest["files"]))
            self.assertEqual(manifest["verification"]["schemaStatus"], "SKIPPED")
            self.assertTrue((target / "references" / "hello.schema.json").is_file())
            self.assertTrue((target / "tests" / "test_smoke.py").is_file())
            self.assertTrue((target / "config" / "policy.json").is_file())
            self.assertTrue((target / "config" / "versioning" / "local-release-manifest.json").is_file())
            self.assertTrue((target / "README.md").is_file())
            self.assertTrue((target / "docs" / "assets" / "diagram.svg").is_file())
            self.assertFalse((target / "adapters" / "README.md").exists())

    def test_release_config_uses_canonical_adapter_path(self):
        config = json.loads((ROOT / "config" / "local-skill-release.json").read_text(encoding="utf-8"))
        mappings = [item for item in config.get("mappings", []) if item.get("source") == "adapters"]
        self.assertTrue(mappings)
        self.assertEqual(mappings[0].get("target"), "adapters")

    def test_strict_install_rejects_unmanifested_files(self):
        with tempfile.TemporaryDirectory() as td:
            root, source, target, config = self.setup_release(td)
            stage = root / "stage"
            run([TOOL, "build", "--source-root", source, "--target-root", target, "--config", config, "--stage", stage])
            result = run([
                TOOL, "install", "--stage", stage, "--target-root", target,
                "--backup-root", root / "backups", "--skip-schema", "--skip-tests", "--skip-shared-sync", "--strict", "--json",
            ], expect=1)
            self.assertEqual(result["status"], "ROLLED_BACK")
            self.assertEqual((target / "local-only.txt").read_text(), "keep me\n")

    def test_build_rejects_non_portable_test_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root, source, target, config = self.setup_release(td)
            (source / "tests" / "test_bad.py").write_text(
                'from pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\nTOOL = ROOT / "' + "tools" + '" / "hello.py"\n',
                encoding="utf-8",
            )
            run([TOOL, "build", "--source-root", source, "--target-root", target, "--config", config, "--stage", root / "stage"], expect=1)

    def test_stage_tamper_blocks_install_and_target_is_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            root, source, target, config = self.setup_release(td)
            stage = root / "stage"
            run([TOOL, "build", "--source-root", source, "--target-root", target, "--config", config, "--stage", stage])
            original_skill = (target / "SKILL.md").read_text()
            (stage / "scripts" / "hello.py").write_text("tampered\n", encoding="utf-8")
            run([
                TOOL, "install", "--stage", stage, "--target-root", target,
                "--backup-root", root / "backups", "--skip-schema", "--skip-tests", "--skip-shared-sync",
            ], expect=1)
            self.assertEqual((target / "SKILL.md").read_text(), original_skill)

    def test_rollback_restores_previous_skill(self):
        with tempfile.TemporaryDirectory() as td:
            root, source, target, config = self.setup_release(td)
            stage = root / "stage"
            run([TOOL, "build", "--source-root", source, "--target-root", target, "--config", config, "--stage", stage])
            installed = run([
                TOOL, "install", "--stage", stage, "--target-root", target,
                "--backup-root", root / "backups", "--skip-schema", "--skip-tests", "--skip-shared-sync", "--json",
            ])
            self.assertIn('version: "9.9.9"', (target / "SKILL.md").read_text())
            run([TOOL, "rollback", "--backup", installed["backup"], "--target-root", target])
            self.assertIn('version: "1.0.0"', (target / "SKILL.md").read_text())
            self.assertEqual((target / "local-only.txt").read_text(), "keep me\n")


if __name__ == "__main__":
    unittest.main()
