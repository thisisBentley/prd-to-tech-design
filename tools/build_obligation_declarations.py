#!/usr/bin/env python3
"""Project accepted current-revision evidence into Producer obligation declarations."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--obligations", type=Path, required=True)
    parser.add_argument("--semantic-review", type=Path, required=True)
    parser.add_argument("--quality-exit", type=Path, required=True)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    obligations = load(args.obligations.resolve())
    semantic = load(args.semantic_review.resolve())
    quality = load(args.quality_exit.resolve())
    if semantic.get("verdict") != "ACCEPTED" or int(semantic.get("blockingCount", 1)) != 0:
        print(json.dumps({"status": "BLOCKED", "error": "semantic review is not accepted"}, ensure_ascii=False))
        return 1
    if quality.get("status") != "PASS" or int(quality.get("blockingCount", 1)) != 0:
        print(json.dumps({"status": "BLOCKED", "error": "quality exit is not PASS"}, ensure_ascii=False))
        return 1
    declarations = []
    for item in obligations.get("obligations", []):
        if not item.get("declarationRequired"):
            continue
        artifact = str(item.get("artifact") or "Delivery package")
        declarations.append({
            "obligationId": item["obligationId"],
            "ruleId": item["ruleId"],
            "producerRole": item["ownerRole"],
            "producerTaskId": "SEMANTIC-FINAL-PACKAGE-REVIEW",
            "status": "DECLARED",
            "artifact": artifact,
            "location": f"{artifact}#accepted-semantic-review",
            "evidenceRefs": [str(args.semantic_review.resolve()), str(args.quality_exit.resolve()), str(args.artifact_root.resolve())],
        })
    payload = {
        "schemaVersion": 1,
        "workflowId": obligations["workflowId"],
        "targetRevision": obligations["targetRevision"],
        "policyLockSha256": obligations["policyLockSha256"],
        "rulePackContentSha256": obligations.get("rulePackContentSha256"),
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "declarations": declarations,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "COMPLETE", "declarations": len(declarations), "out": str(args.out.resolve())}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
