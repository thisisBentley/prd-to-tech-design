from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = "scripts" if (ROOT / "scripts").exists() else "tools"
RESOLVER = ROOT / SCRIPTS / "resolve_ui_resources.py"
sys.path.insert(0, str(ROOT / SCRIPTS))
from ui_resources import verify_prototype_binding, verify_resolution


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class UIResourceTests(unittest.TestCase):
    def setup_pack(self, td: str):
        root = Path(td)
        pack = root / "pack"
        (pack / "references").mkdir(parents=True)
        (pack / "SKILL.md").write_text("generator v1\n", encoding="utf-8")
        (pack / "references" / "index.md").write_text("standards v1\n", encoding="utf-8")
        registry = root / "ui-resources.json"
        save(registry, {
            "schemaVersion": 1,
            "status": "CONFIGURED",
            "resources": [{
                "id": "zyui",
                "type": "pack",
                "name": "ZY UI",
                "version": "1.2.0",
                "path": str(pack),
                "platforms": ["web"],
                "productTypes": ["b2b_admin"],
                "enabled": True,
                "generator": {"skill": "zy-ui-html-prototyping", "version": "1.1", "entry": "SKILL.md"},
                "standards": {"entry": "references/index.md"},
            }],
        })
        selection = root / "selection.json"
        save(selection, {
            "schemaVersion": 1,
            "mode": "PACK",
            "resourceId": "zyui",
            "reason": "test pack",
            "qualityProfile": "TEAM_UI_PACK",
            "selectedBy": "qa",
            "selectedAt": "2026-11-27T00:00:00+00:00",
        })
        return pack, registry, selection

    def run_resolver(self, registry: Path, selection: Path | None, out: Path, expect: int = 0) -> dict:
        args = [sys.executable, str(RESOLVER), "--registry", str(registry), "--out", str(out), "--json"]
        if selection:
            args.extend(["--selection", str(selection)])
        process = subprocess.run(args, text=True, capture_output=True)
        self.assertEqual(process.returncode, expect, process.stdout + process.stderr)
        return json.loads(out.read_text(encoding="utf-8"))

    def test_pack_resolution_binds_registry_selection_and_generator_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            pack, registry, selection = self.setup_pack(td)
            out = Path(td) / "resolution.json"
            result = self.run_resolver(registry, selection, out)
            self.assertEqual(result["status"], "RESOLVED")
            self.assertEqual(result["mode"], "PACK")
            self.assertEqual(result["resource"]["path"], str(pack.resolve()))
            for key in ("registrySha256", "selectionSha256", "generatorSourceSha256", "standardsSourceSha256"):
                self.assertRegex(result[key], r"^[a-f0-9]{64}$")
            self.assertEqual(verify_resolution(out, selection, registry)["status"], "PASS")

            (pack / "SKILL.md").write_text("generator tampered\n", encoding="utf-8")
            broken = verify_resolution(out, selection, registry)
            self.assertEqual(broken["status"], "FAIL")
            self.assertIn("GENERATOR_HASH_DRIFT", broken["errors"])

    def test_prototype_must_bind_exact_resolution_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack, registry, selection = self.setup_pack(td)
            out = root / "resolution.json"
            resolution = self.run_resolver(registry, selection, out)
            digest = json.loads(out.read_text()) and __import__("hashlib").sha256(out.read_bytes()).hexdigest()
            prototype = root / "Demo_Prototype.html"
            prototype.write_text(
                '<!doctype html><html><head>'
                f'<meta name="ui-resource-resolution-sha256" content="{digest}">'
                '<meta name="ui-resource-mode" content="PACK">'
                f'<meta name="ui-resource-id" content="{resolution["resource"]["id"]}">'
                f'<meta name="ui-resource-generator" content="{resolution["generator"]["skill"]}">'
                f'<meta name="ui-resource-generator-version" content="{resolution["generator"]["version"]}">'
                '</head></html>\n',
                encoding="utf-8",
            )
            self.assertEqual(verify_prototype_binding(prototype, out)["status"], "PASS")
            (root / "selection.json").write_text((root / "selection.json").read_text() + "\n", encoding="utf-8")
            self.run_resolver(registry, selection, out)
            self.assertEqual(verify_prototype_binding(prototype, out)["status"], "FAIL")

    def test_custom_requires_existing_design_direction(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            registry = root / "ui-resources.json"
            save(registry, {"schemaVersion": 1, "status": "CONFIGURED", "resources": [{
                "id": "design", "type": "design_system", "name": "Design", "version": "1",
                "path": str(root), "platforms": ["web"], "productTypes": ["consumer"], "enabled": True,
            }]})
            selection = root / "selection.json"
            save(selection, {
                "schemaVersion": 1, "mode": "CUSTOM", "reason": "custom design",
                "qualityProfile": "CUSTOM_DESIGN", "selectedBy": "qa",
                "selectedAt": "2026-11-27T00:00:00+00:00", "designDirectionPath": "missing.md",
            })
            result = self.run_resolver(registry, selection, root / "resolution.json", expect=1)
            self.assertEqual(result["status"], "BLOCKED")
            self.assertIn("DESIGN_DIRECTION_MISSING", result["errors"])

            (root / "missing.md").write_text("direction\n", encoding="utf-8")
            result = self.run_resolver(registry, selection, root / "resolution.json")
            self.assertEqual(result["mode"], "CUSTOM")
            self.assertIn("designDirectionSha256", result)

    def test_unconfigured_registry_never_falls_back_to_zyui(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            registry = root / "ui-resources.json"
            save(registry, {"schemaVersion": 1, "status": "UNCONFIGURED", "resources": []})
            result = self.run_resolver(registry, None, root / "resolution.json", expect=2)
            self.assertEqual(result["status"], "UNCONFIGURED")
            self.assertEqual(result["mode"], "UNCONFIGURED")


if __name__ == "__main__":
    unittest.main()
