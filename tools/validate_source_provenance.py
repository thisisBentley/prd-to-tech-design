#!/usr/bin/env python3
"""Validate artifact provenance, source locks and cross-artifact version consistency.

This catches prototype/overview metadata pointing at a different PRD version,
and distinguishes canonical UI-resource evidence from legacy ui-pack bindings.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spec_source_lock import verify_lock
from ui_resources import verify_prototype_binding, verify_resolution


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find_version(text: str, labels: list[str]) -> str | None:
    for label in labels:
        patterns = [
            rf"{re.escape(label)}\s*[:=]\s*[\"']?v?(\d+(?:\.\d+)+)",
            rf"{re.escape(label)}[^>\n]*content\s*=\s*[\"']v?(\d+(?:\.\d+)+)",
            rf"{re.escape(label)}[^>\n]*[\"']v?(\d+(?:\.\d+)+)[\"']",
        ]
        for pattern in patterns:
            m = re.search(pattern, text, re.I)
            if m:
                return f"v{m.group(1)}"
    return None


def validate(
    root: Path,
    prd: Path,
    prototype: Path | None,
    overview: Path | None,
    expected_version: str | None,
    selection: Path | None = None,
    resolution: Path | None = None,
    spec_source_lock: Path | None = None,
    require_canonical: bool = False,
) -> list[str]:
    errors: list[str] = []
    prd_text = prd.read_text(encoding="utf-8", errors="replace")
    version = expected_version or find_version(prd_text, ["当前版本", "prdVersion", "PRD version", "版本"])
    if not version:
        errors.append("cannot determine PRD version")
    if prototype and prototype.exists():
        text = prototype.read_text(encoding="utf-8", errors="replace")
        declared = find_version(text, ["source-prd-version", "sourcePrdVersion", "prdVersion", "PRD version"])
        if declared and version and declared.lower() != version.lower():
            errors.append(f"prototype declares {declared}, expected {version}")
        if not declared:
            errors.append("prototype does not declare source PRD version")
    if overview and overview.exists():
        text = overview.read_text(encoding="utf-8", errors="replace")
        declared = find_version(text, ["source-prd-version", "sourcePrdVersion", "prdVersion", "PRD version"])
        if declared and version and declared.lower() != version.lower():
            errors.append(f"overview declares {declared}, expected {version}")
    elif overview:
        errors.append(f"overview missing: {overview}")

    lock = root / ".delivery" / "ui-pack.lock.json"
    canonical_resolution = resolution or (root / ".delivery" / "ui-resource-resolution.json")
    canonical_selection = selection or (root / ".delivery" / "ui-resource-selection.json")
    ui_mode = "LEGACY"
    if canonical_resolution.is_file():
        verification = verify_resolution(canonical_resolution, canonical_selection if canonical_selection.is_file() else None, None)
        if verification.get("status") != "PASS":
            errors.extend(f"ui resource resolution: {item}" for item in verification.get("errors", []))
        if prototype and prototype.is_file():
            binding = verify_prototype_binding(prototype, canonical_resolution)
            errors.extend(f"ui resource prototype binding: {item}" for item in binding.get("errors", []))
        ui_mode = str(verification.get("mode") or "MISSING")
    elif require_canonical:
        errors.append("canonical ui-resource-resolution.json is required")
    elif lock.exists():
        try:
            data = json.loads(lock.read_text(encoding="utf-8"))
            for key in ["packHash", "standardsHash", "resourceIndexHash"]:
                value = data.get(key)
                if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
                    errors.append(f"ui-pack.lock {key} is missing or not sha256")
            for gate in ["u1Gate", "u2Gate"]:
                if not isinstance(data.get(gate), dict) or not data.get(gate).get("version"):
                    errors.append(f"ui-pack.lock {gate}.version is missing")
        except Exception as exc:
            errors.append(f"invalid ui-pack.lock.json: {exc}")
    else:
        errors.append("missing canonical ui-resource-resolution.json or .delivery/ui-pack.lock.json")

    if spec_source_lock is not None:
        source_verification = verify_lock(spec_source_lock)
        if source_verification.get("status") != "PASS":
            errors.extend(f"spec source: {item}" for item in source_verification.get("errors", []))
    elif require_canonical:
        errors.append("spec-source-lock.json is required")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="01-delivery root")
    parser.add_argument("--prd", type=Path, required=True)
    parser.add_argument("--prototype", type=Path)
    parser.add_argument("--overview", type=Path)
    parser.add_argument("--version")
    parser.add_argument("--ui-resource-selection", type=Path)
    parser.add_argument("--ui-resource-resolution", type=Path)
    parser.add_argument("--spec-source-lock", type=Path)
    parser.add_argument("--require-canonical", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    selection = args.ui_resource_selection.resolve() if args.ui_resource_selection else None
    resolution = args.ui_resource_resolution.resolve() if args.ui_resource_resolution else None
    spec_lock = args.spec_source_lock.resolve() if args.spec_source_lock else None
    errors = validate(
        root,
        args.prd.resolve(),
        args.prototype.resolve() if args.prototype else None,
        args.overview.resolve() if args.overview else None,
        args.version,
        selection,
        resolution,
        spec_lock,
        args.require_canonical,
    )
    prd_text = args.prd.read_text(encoding="utf-8", errors="replace")
    version = args.version or find_version(prd_text, ["当前版本", "prdVersion", "PRD version", "版本"])
    ui_resolution = resolution or (root / ".delivery" / "ui-resource-resolution.json")
    legacy_lock = root / ".delivery" / "ui-pack.lock.json"
    result = {
        "schemaVersion": 1,
        "status": "PASS" if not errors else "FAIL",
        "prd": str(args.prd.resolve()),
        "prdVersion": version,
        "prdHash": sha256(args.prd.resolve()),
        "prototype": str(args.prototype.resolve()) if args.prototype else None,
        "prototypeHash": sha256(args.prototype.resolve()) if args.prototype and args.prototype.exists() else None,
        "overview": str(args.overview.resolve()) if args.overview else None,
        "overviewHash": sha256(args.overview.resolve()) if args.overview and args.overview.exists() else None,
        "uiResourceMode": "CANONICAL" if ui_resolution.is_file() else ("LEGACY" if legacy_lock.is_file() else "MISSING"),
        "uiResourceResolution": str(ui_resolution) if ui_resolution.is_file() else None,
        "specSourceLock": str(spec_lock) if spec_lock else None,
        "specSourceStatus": verify_lock(spec_lock).get("status") if spec_lock else None,
        "validationProfile": "CANONICAL_VALID" if not errors and ui_resolution.is_file() else ("LEGACY_VALID" if not errors else "SPEC_SOURCE_UNVERIFIED"),
        "checkedAt": datetime.now(timezone.utc).isoformat(),
        "errors": errors,
    }
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"status: {result['status']}")
        for error in errors:
            print(f"- {error}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
