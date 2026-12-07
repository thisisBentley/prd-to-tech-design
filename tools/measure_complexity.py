#!/usr/bin/env python3
"""Measure repository complexity and enforce growth explanations against a baseline."""
from __future__ import annotations

import argparse
import ast
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_lines(path: Path) -> int:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").count("\n")
    except OSError:
        return 0


def count_files(path: Path, suffixes: tuple[str, ...]) -> tuple[int, int]:
    if not path.is_dir():
        return 0, 0
    files = [item for item in path.rglob("*") if item.is_file() and item.suffix in suffixes]
    return len(files), sum(read_lines(item) for item in files)


def pipeline_argument_count(path: Path) -> int:
    if not path.is_file():
        return 0
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return sum(1 for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument")


def dirty_count(root: Path) -> int:
    try:
        result = subprocess.run(["git", "-C", str(root), "status", "--short"], capture_output=True, text=True, check=False)
        return len([line for line in result.stdout.splitlines() if line.strip()])
    except OSError:
        return 0


def measure(root: Path, regression_seconds: float | None) -> dict[str, Any]:
    tools, tool_lines = count_files(root / "tools", (".py", ".mjs"))
    schemas, schema_lines = count_files(root / "schemas", (".json",))
    tests, test_lines = count_files(root / "tests", (".py",))
    docs, doc_lines = count_files(root / "docs", (".md",))
    package_schema = root / "schemas" / "delivery-package-evidence.schema.json"
    package_properties = 0
    if package_schema.is_file():
        try:
            package_properties = len((json.loads(package_schema.read_text(encoding="utf-8")) or {}).get("properties", {}))
        except json.JSONDecodeError:
            package_properties = 0
    status_registry = root / "config" / "status-registry.json"
    status_count = 0
    if status_registry.is_file():
        try:
            status_count = len((json.loads(status_registry.read_text(encoding="utf-8")) or {}).get("statuses", []))
        except json.JSONDecodeError:
            status_count = 0
    return {
        "toolCount": tools,
        "schemaCount": schemas,
        "testCount": tests,
        "docCount": docs,
        "deliveryPipelineArgumentCount": pipeline_argument_count(root / "tools" / "delivery_pipeline.py"),
        "packageEvidencePropertyCount": package_properties,
        "statusVocabularyCount": status_count,
        "dirtyEntryCount": dirty_count(root),
        "toolLines": tool_lines,
        "schemaLines": schema_lines,
        "testLines": test_lines,
        "docLines": doc_lines,
        "fullRegressionSeconds": regression_seconds,
    }


def validate(value: dict[str, Any]) -> list[str]:
    schema = schema_load(SCHEMA_DIR / "complexity-report.schema.json")
    return schema_validate(value, schema, schema)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--growth-reason")
    parser.add_argument("--full-regression-seconds", type=float)
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    baseline_path = args.baseline.resolve()
    metrics = measure(root, args.full_regression_seconds)
    baseline = None
    if baseline_path.is_file():
        try:
            baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            baseline = None
    delta = {key: value - (baseline.get("metrics", {}).get(key) or 0) for key, value in metrics.items() if isinstance(value, (int, float)) and isinstance((baseline or {}).get("metrics", {}).get(key), (int, float))}
    growth = {key: value for key, value in delta.items() if value > 0}
    if baseline is None:
        status = "BASELINE_CREATED"
    elif growth and not args.growth_reason:
        status = "COMPLEXITY_BUDGET_BLOCKED"
    else:
        status = "PASS"
    report = {"schemaVersion": 1, "status": status, "sourceRoot": str(root), "generatedAt": now(), "baselinePath": str(baseline_path), "metrics": metrics, "delta": delta, "growthReason": args.growth_reason, "errors": [] if not (growth and not args.growth_reason) else ["complexity growth requires --growth-reason"]}
    errors = validate(report)
    if errors:
        raise ValueError("; ".join(errors))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.write_baseline or baseline is None:
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if status in {"BASELINE_CREATED", "PASS"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
