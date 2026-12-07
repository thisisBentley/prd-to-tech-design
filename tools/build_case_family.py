#!/usr/bin/env python3
"""Normalize issue aliases, versions, findings and training boundaries into one Case Family."""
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


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve(base: Path, value: str) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (base / path).resolve()


def build(spec_path: Path) -> dict[str, Any]:
    spec = load(spec_path)
    base = spec_path.parent
    profile_path = resolve(base, spec["profilePath"])
    profile = load(profile_path)
    sources = []
    for item in spec.get("sourceArtifacts", []):
        path = resolve(base, item["path"])
        if not path.is_file():
            raise ValueError(f"source artifact missing: {path}")
        sources.append({"path": str(path), "sha256": sha(path), "kind": item.get("kind", "SOURCE")})
    version_chain = list(profile.get("versionChain") or profile.get("versions") or [])
    finding_pairs = []
    findings = list(profile.get("reviewFindings") or [])
    repairs = list(profile.get("repairs") or [])
    for index, repair in enumerate(repairs, 1):
        finding_ids = repair.get("findingIds") or repair.get("findingIds", [])
        matched = [item for item in findings if item.get("id") in finding_ids or item.get("findingId") in finding_ids]
        finding_pairs.append({"pairId": str(repair.get("id") or repair.get("repairId") or f"REPAIR-{index:03d}"), "findingIds": finding_ids, "findings": matched, "repair": repair, "outcome": "RECORDED"})
    for finding in findings:
        if not any(finding.get("id") in (pair.get("findingIds") or []) or finding.get("findingId") in (pair.get("findingIds") or []) for pair in finding_pairs):
            finding_pairs.append({"pairId": f"UNPAIRED-{finding.get('id') or finding.get('findingId') or len(finding_pairs)+1}", "findingIds": [finding.get("id") or finding.get("findingId")], "findings": [finding], "repair": None, "outcome": "UNPAIRED"})
    deltas = list(spec.get("decisionDeltas") or [])
    episode_refs = [str(item) for item in spec.get("episodeRefs", [])]
    result = {
        "schemaVersion": 1,
        "familyId": spec["familyId"],
        "canonicalKey": spec["canonicalKey"],
        "title": spec["title"],
        "aliases": spec["aliases"],
        "sourceArtifacts": sources,
        "versionChain": version_chain,
        "decisionDeltas": deltas,
        "findingRepairPairs": finding_pairs,
        "episodeRefs": episode_refs,
        "trainingUses": profile.get("allowedTrainingUses", spec.get("trainingUses", [])),
        "notAllowedAs": profile.get("notAllowedAs", spec.get("notAllowedAs", [])),
        "observedOutcome": spec.get("observedOutcome", {"projectOutcome": profile.get("projectOutcome"), "stageOutcome": profile.get("stageOutcome"), "qualityTier": profile.get("qualityTier")}),
        "status": "READY_FOR_REVIEW",
        "createdAt": now(),
    }
    if not sources or not episode_refs or not result["trainingUses"]:
        result["status"] = "INCOMPLETE"
    schema = schema_load(SCHEMA_DIR / "case-family-normalization.schema.json")
    errors = schema_validate(result, schema, schema)
    if errors:
        raise ValueError("; ".join(errors))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = build(args.spec.resolve())
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": result["status"], "familyId": result["familyId"], "out": str(args.out.resolve())}, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "READY_FOR_REVIEW" else 1
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "BLOCKED", "errors": [str(exc)]}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
