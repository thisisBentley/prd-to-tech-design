#!/usr/bin/env python3
"""Split broad Package Evidence into hash-bound domain extensions."""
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


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_refs(data: dict[str, Any]) -> list[str]:
    return sorted({value for value in data.values() if isinstance(value, str) and ("/" in value or value.endswith(".json"))})


def build(package: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    groups = {
        "DELIVERY": ["workflowId", "artifactProfile", "revision", "artifacts", "gates", "artifactQualityPath", "deliveryReadiness", "designReady"],
        "CAPABILITY": ["capabilityRepairCyclePath", "capabilityRepairCycleSha256", "capabilityRepairCycleStatus", "capabilityRepairCycleMode", "capabilityRepairStatus", "capabilityRepairProductionEligible", "capabilityRepairValidationPath", "capabilityRepairOutcome", "rulePackPath", "rulePackSha256", "rulePackContentSha256"],
        "AGENT_ENFORCEMENT": ["agentEnforcementPath", "agentEnforcementSha256", "agentEnforcementStatus", "agentEnforcementProductionEligible", "agentEnforcementMode"],
        "PROTOTYPE_QUALITY": ["prototypeQualityPath", "prototypeQualityStatus", "prototypeQualityMode", "prototypeManifestPath", "runtimeEvidencePath"],
        "SPEC_GOVERNANCE": ["specGovernancePath", "specGovernanceSha256", "specGovernanceStatus", "specGovernanceProfile", "specGovernanceProductionEligible"],
        "AUDIT": ["auditMode", "repairMode", "repairCycle", "finalRevision", "auditStageStatus", "auditStage", "auditPlan", "auditSummary", "auditRunnerReport"],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    refs = []
    for domain, keys in groups.items():
        data = {key: package[key] for key in keys if key in package}
        extension = {
            "schemaVersion": 1,
            "extensionId": f"PEXT-{domain}",
            "domain": domain,
            "status": str(data.get("capabilityRepairStatus") or data.get("agentEnforcementStatus") or data.get("specGovernanceStatus") or data.get("auditStageStatus") or data.get("status") or "RECORDED"),
            "productionEligible": bool(data.get("capabilityRepairProductionEligible") or data.get("agentEnforcementProductionEligible") or data.get("specGovernanceProductionEligible") or package.get("productionEligible", False)),
            "sourceRefs": source_refs(data),
            "data": data,
            "createdAt": now(),
        }
        schema = schema_load(SCHEMA_DIR / "package-evidence-extension.schema.json")
        errors = schema_validate(extension, schema, schema)
        if errors:
            raise ValueError(f"{domain}: {'; '.join(errors)}")
        path = out_dir / f"{domain.lower()}.json"
        path.write_text(json.dumps(extension, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        refs.append({"extensionId": extension["extensionId"], "domain": domain, "path": str(path.resolve()), "sha256": sha(path), "status": extension["status"], "productionEligible": extension["productionEligible"]})
    manifest = {"schemaVersion": 1, "status": "PASS", "extensions": refs, "createdAt": now()}
    schema = schema_load(SCHEMA_DIR / "package-evidence-extension-manifest.schema.json")
    errors = schema_validate(manifest, schema, schema)
    if errors:
        raise ValueError("; ".join(errors))
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-evidence", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--manifest-out", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest = build(load(args.package_evidence.resolve()), args.out_dir.resolve())
        args.manifest_out.parent.mkdir(parents=True, exist_ok=True)
        args.manifest_out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "BLOCKED", "errors": [str(exc)]}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
