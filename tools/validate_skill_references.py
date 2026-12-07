#!/usr/bin/env python3
"""Fail when a built Skill references a concrete local path that is absent."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOTS = ("adapters", "agents", "config", "docs", "examples", "references", "scripts", "templates", "tests")
PATH_RE = re.compile(r"(?<![\w./-])((?:%s)/[A-Za-z0-9_./<>*${}-]+)" % "|".join(ROOTS))
BACKTICK_RE = re.compile(r"`([^`\n]+)`")


def concrete(path: str) -> bool:
    if any(token in path for token in ("<", ">", "*", "${", "$")):
        return False
    if path.endswith(("/", ".", ".md/", ".py/")):
        return False
    return True


def references(text: str) -> set[str]:
    found: set[str] = set()
    for match in PATH_RE.finditer(text):
        found.add(match.group(1).rstrip(".,;:)"))
    for match in BACKTICK_RE.finditer(text):
        value = match.group(1).strip()
        if value.startswith(tuple(root + "/" for root in ROOTS)):
            found.add(value.rstrip(".,;:)"))
    return found


def validate(root: Path) -> list[str]:
    skill = root / "SKILL.md"
    if not skill.is_file():
        return ["SKILL.md is missing"]
    missing = []
    for path in sorted(references(skill.read_text(encoding="utf-8"))):
        if not concrete(path):
            continue
        if not (root / path).exists():
            missing.append(path)
    return [f"missing Skill reference: {path}" for path in missing]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    errors = validate(args.root.resolve())
    result = {"status": "PASS" if not errors else "FAIL", "root": str(args.root.resolve()), "errors": errors}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
