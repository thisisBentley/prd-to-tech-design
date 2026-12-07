#!/usr/bin/env python3
"""Resolve UI resource selection and write hash-bound machine evidence."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ui_resources import resolve_resource, save


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, required=True, help="ui-resources.json or .yaml")
    parser.add_argument("--selection", type=Path, help="ui-resource-selection.json or .yaml")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = resolve_resource(args.registry, args.selection)
    save(args.out, result)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"status": result["status"], "mode": result["mode"], "errors": result["errors"], "out": str(args.out.resolve())}, ensure_ascii=False))
    return 0 if result["status"] == "RESOLVED" else 2 if result["status"] == "UNCONFIGURED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
