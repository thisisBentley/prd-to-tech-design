#!/usr/bin/env python3
"""Validate the canonical status registry and all transition references."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_registry(path: Path) -> list[str]:
    value = load(path)
    schema = schema_load(SCHEMA_DIR / "status-registry.schema.json")
    errors = schema_validate(value, schema, schema)
    statuses = {item["statusId"] for item in value.get("statuses", [])}
    for item in value.get("statuses", []):
        unknown = sorted(set(item.get("allowedNextStates", [])) - statuses)
        if unknown:
            errors.append(f"{item['statusId']}: unknown allowedNextStates {unknown}")
        if item.get("statusId") in {"PASS", "NO_REPAIR"} and item.get("productionEligibility") == "NEVER":
            errors.append(f"{item['statusId']}: success-like status cannot be permanently production-ineligible")
        if item.get("statusId") in {"BLOCKED", "FAILED", "NOT_PROVEN", "ENVIRONMENT_BLOCKED", "HUMAN_REQUIRED"} and item.get("productionEligibility") != "NEVER":
            errors.append(f"{item['statusId']}: blocking/decision status must be production-ineligible")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=ROOT / "config" / "status-registry.json")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        errors = validate_registry(args.registry.resolve())
        result = {"status": "PASS" if not errors else "BLOCKED", "registry": str(args.registry.resolve()), "errors": errors}
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        result = {"status": "BLOCKED", "registry": str(args.registry.resolve()), "errors": [str(exc)]}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
