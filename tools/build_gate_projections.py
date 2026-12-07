#!/usr/bin/env python3
"""Project seven gate results into revision-bound Gates.md and Workflow.md.

Gate projections are evidence views, not candidate content. They are generated
after the immutable candidate is sealed, so they must never be fed back into the
candidate artifact hash set.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GATES = ["R0", "G1", "O1", "U1", "U2", "QA", "Q1"]


def load(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def render_gates(workflow_id: str, revision: str, review_id: str, results: dict[str, dict[str, Any]]) -> str:
    rows = "\n".join(
        f"| {gate} | {results[gate]['result']} | {int(results[gate].get('blockingCount', 0))} | `{results[gate].get('tool', 'unknown')}` |"
        for gate in GATES
    )
    return (
        "# Delivery Gates\n\n"
        f"- Workflow: `{workflow_id}`\n"
        f"- Revision: `{revision}`\n"
        f"- Review run: `{review_id}`\n"
        f"- Generated: `{datetime.now(timezone.utc).isoformat()}`\n\n"
        "| Gate | Result | Blocking | Runner |\n"
        "|---|---|---:|---|\n"
        f"{rows}\n"
    )


def render_workflow(workflow_id: str, revision: str, review_id: str, results: dict[str, dict[str, Any]]) -> str:
    rows = "\n".join(f"| {gate} | {results[gate]['result']} |" for gate in GATES)
    status = "PASS" if all(results[gate]["result"] == "PASS" for gate in GATES) else "BLOCKED"
    return (
        "# Delivery Workflow\n\n"
        f"- Workflow: `{workflow_id}`\n"
        f"- Revision: `{revision}`\n"
        f"- Review run: `{review_id}`\n"
        f"- Final gate status: `{status}`\n\n"
        "| Gate | Result |\n"
        "|---|---|\n"
        f"{rows}\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--gate-dir", type=Path)
    parser.add_argument("--out-manifest", type=Path)
    args = parser.parse_args()

    bundle = args.bundle.resolve()
    revision = args.revision
    gate_dir = (args.gate_dir or (bundle / ".delivery" / "gate-results" / revision)).resolve()
    summary_path = gate_dir / "summary.json"
    summary = load(summary_path)
    errors: list[str] = []
    if not summary:
        errors.append(f"gate summary missing: {summary_path}")
    results: dict[str, dict[str, Any]] = {}
    for gate in GATES:
        path = gate_dir / f"{gate}.json"
        data = load(path, {})
        if not data:
            errors.append(f"gate result missing: {path}")
            continue
        results[gate] = data
        if data.get("gate") != gate:
            errors.append(f"{gate}: gate field is {data.get('gate')!r}")
        if data.get("revision") != revision:
            errors.append(f"{gate}: revision is {data.get('revision')!r}, expected {revision!r}")
    if summary:
        if summary.get("revision") != revision:
            errors.append(f"summary revision is {summary.get('revision')!r}, expected {revision!r}")
        declared = summary.get("results") or {}
        for gate in GATES:
            if results.get(gate) and declared.get(gate) != results[gate].get("result"):
                errors.append(f"{gate}: summary={declared.get(gate)!r} result={results[gate].get('result')!r}")
    review_ids = {str(data.get("reviewRunId")) for data in results.values() if data.get("reviewRunId")}
    if len(review_ids) != 1:
        errors.append(f"gate results do not share one reviewRunId: {sorted(review_ids)}")
    review_id = next(iter(review_ids), "")
    if summary and summary.get("reviewRunId") != review_id:
        errors.append("summary reviewRunId does not match gate results")
    workflow_id = str(summary.get("workflowId") or "")
    if not workflow_id:
        errors.append("summary workflowId is missing")

    gates_path = bundle / "Gates.md"
    workflow_path = bundle / "Workflow.md"
    manifest_path = (args.out_manifest or (bundle / ".delivery" / "gate-projections-manifest.json")).resolve()
    if not errors:
        gates_path.write_text(render_gates(workflow_id, revision, review_id, results), encoding="utf-8")
        workflow_path.write_text(render_workflow(workflow_id, revision, review_id, results), encoding="utf-8")
        payload = {
            "schemaVersion": 1,
            "status": "COMPLETE",
            "workflowId": workflow_id,
            "revision": revision,
            "reviewRunId": review_id,
            "gateSummaryPath": str(summary_path),
            "gateSummarySha256": sha(summary_path),
            "projectionHashes": {"Gates.md": sha(gates_path), "Workflow.md": sha(workflow_path)},
            "results": {gate: results[gate]["result"] for gate in GATES},
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        }
        save(manifest_path, payload)
        print(json.dumps({"status": "COMPLETE", "revision": revision, "reviewRunId": review_id, "results": payload["results"], "manifest": str(manifest_path)}, ensure_ascii=False, indent=2))
        return 0

    save(manifest_path, {
        "schemaVersion": 1,
        "workflowId": workflow_id or None,
        "revision": revision,
        "reviewRunId": review_id or None,
        "status": "BLOCKED",
        "errors": errors,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
    })
    print(json.dumps({"status": "BLOCKED", "revision": revision, "errors": errors, "manifest": str(manifest_path)}, ensure_ascii=False, indent=2))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
