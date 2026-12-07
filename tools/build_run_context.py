#!/usr/bin/env python3
"""Build the canonical Run Context consumed by Delivery control-plane stages."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def context_id(workflow_id: str, run_root: Path) -> str:
    return "RCTX-" + hashlib.sha256(f"{workflow_id}:{run_root.resolve()}".encode()).hexdigest()[:12]


def build(args: argparse.Namespace) -> dict[str, Any]:
    out = args.out.resolve()
    existing: dict[str, Any] = load(args.existing.resolve()) if args.existing and args.existing.is_file() else {}
    timestamp = now()
    document = {
        "schemaVersion": 1,
        "contextId": existing.get("contextId") or context_id(args.workflow_id, args.run_root),
        "workflowId": args.workflow_id,
        "revision": args.revision,
        "runRoot": str(args.run_root.resolve()),
        "artifactRoot": str(args.artifact_root.resolve()),
        "artifactProfile": args.artifact_profile,
        "prototypeStatus": args.prototype_status,
        "uiOwnership": args.ui_ownership,
        "requirementTypes": sorted(set(item.strip() for item in args.requirement_types.split(",") if item.strip())),
        "paths": {
            "policyLock": str(args.policy_lock.resolve()) if args.policy_lock else None,
            "rulePack": str(args.rule_pack.resolve()) if args.rule_pack else None,
            "generationObligations": str(args.generation_obligations.resolve()) if args.generation_obligations else None,
            "evidenceRoot": str(args.evidence_root.resolve()) if args.evidence_root else None,
            "packageEvidence": str(args.package_evidence.resolve()) if args.package_evidence else None,
            "runContext": str(out),
        },
        "modes": {
            "audit": args.audit_mode,
            "capabilityRepair": args.capability_repair_mode,
            "agentEnforcement": args.agent_enforcement_mode,
            "specGovernance": args.spec_governance_mode,
        },
        "createdAt": existing.get("createdAt") or timestamp,
        "updatedAt": timestamp,
    }
    schema = schema_load(SCHEMA_DIR / "run-context.schema.json")
    errors = schema_validate(document, schema, schema)
    if errors:
        raise ValueError("; ".join(errors))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return document


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflow-id", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--artifact-profile", choices=["PRD_ONLY", "PRD_PLUS_PROTOTYPE", "EXISTING_PROTOTYPE_REVIEW", "EXTERNAL_UI_BOUNDARY"], required=True)
    parser.add_argument("--prototype-status", choices=["TRIGGERED", "NOT_TRIGGERED", "UNKNOWN"], required=True)
    parser.add_argument("--ui-ownership", choices=["LOCAL", "EXTERNAL", "NONE", "UNKNOWN"], required=True)
    parser.add_argument("--requirement-types", default="")
    parser.add_argument("--policy-lock", type=Path)
    parser.add_argument("--rule-pack", type=Path)
    parser.add_argument("--generation-obligations", type=Path)
    parser.add_argument("--evidence-root", type=Path)
    parser.add_argument("--package-evidence", type=Path)
    parser.add_argument("--audit-mode", choices=["off", "gate"], default="off")
    parser.add_argument("--capability-repair-mode", choices=["off", "advisory", "gate"], default="off")
    parser.add_argument("--agent-enforcement-mode", choices=["off", "advisory", "gate"], default="off")
    parser.add_argument("--spec-governance-mode", choices=["off", "advisory", "gate"], default="off")
    parser.add_argument("--existing", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        document = build(args)
        print(json.dumps({"status": "PASS", "contextId": document["contextId"], "out": str(args.out.resolve())}, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "BLOCKED", "errors": [str(exc)]}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
