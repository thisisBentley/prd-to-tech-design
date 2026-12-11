import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ExampleEvidencePathTests(unittest.TestCase):
    def test_reviewer_transcripts_are_portable_and_resolvable(self):
        examples = ROOT / "examples"
        reviewed = 0
        for path in sorted(examples.rglob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict) or "reviewerTranscript" not in payload:
                continue
            reference = str(payload["reviewerTranscript"])
            self.assertFalse(Path(reference).is_absolute(), f"{path}: absolute transcript {reference}")
            self.assertFalse(reference.startswith("~/"), f"{path}: home-relative transcript {reference}")
            self.assertTrue((ROOT / reference).is_file(), f"{path}: missing transcript {reference}")
            reviewed += 1
        self.assertGreater(reviewed, 0)


if __name__ == "__main__":
    unittest.main()
