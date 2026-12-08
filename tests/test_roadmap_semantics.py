import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
VALIDATE = TOOLS / "validate_roadmap_semantics.py"


def run(argv, expect=0):
    process = subprocess.run([sys.executable, str(VALIDATE), *map(str, argv)], text=True, capture_output=True)
    if process.returncode != expect:
        raise AssertionError(f"exit {process.returncode} != {expect}\n{process.stdout}\n{process.stderr}")
    return json.loads(process.stdout)


class RoadmapSemanticTests(unittest.TestCase):
    def roadmap(self, root: Path, stale: bool = False) -> Path:
        path = root / "roadmap.md"
        stale_marker = "\n当前状态：PLANNED / P0 NEXT\n代码改造：NOT_STARTED\n" if stale else ""
        path.write_text(
            "# Roadmap\n- 当前迭代：144\n当前版本 `1.2.3`；baseline `B-1`\n"
            "## 7.2B M7.7 Capability Plane\nM7.7：IN_PROGRESS\nM7 Exit：BLOCKED\n" + stale_marker +
            "\n## 7.3A 后置路线\n",
            encoding="utf-8",
        )
        return path

    def test_current_live_sections_pass(self):
        with tempfile.TemporaryDirectory() as td:
            result = run(["--roadmap", self.roadmap(Path(td)), "--expected-version", "1.2.3", "--expected-baseline", "B-1"])
            self.assertEqual(result["status"], "PASS")

    def test_stale_live_status_fails(self):
        with tempfile.TemporaryDirectory() as td:
            result = run(["--roadmap", self.roadmap(Path(td), stale=True)], expect=1)
            self.assertEqual(result["status"], "FAIL")
            self.assertTrue(any("PLANNED / P0 NEXT" in item for item in result["errors"]))


if __name__ == "__main__":
    unittest.main()
