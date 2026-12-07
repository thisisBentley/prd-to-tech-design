#!/usr/bin/env python3
"""Create a final seal only from a complete, current-revision evidence chain.

The immutable Candidate Seal owns content artifacts. Gates.md and Workflow.md
are evidence projections generated after the candidate is frozen; they are
bound by ``gateProjectionHashes`` instead of being folded back into the content
hash set (which would create a self-referential seal).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PASS = {"PASS", "PASS_WITH_NONBLOCKING"}
GATES = ["R0", "G1", "O1", "U1", "U2", "QA", "Q1"]
PROJECTION_NAMES = {"Gates.md", "Workflow.md"}


def load(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def markdown_gate(text: str, gate: str) -> str | None:
    match = re.search(rf"^\|\s*{re.escape(gate)}\s*\|\s*([A-Z_]+)\s*\|", text, re.M)
    return match.group(1) if match else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    bundle = args.bundle.resolve()
    dd = bundle / ".delivery"
    candidate_path = dd / "candidate-seal.json"
    candidate = load(candidate_path, {})
    frozen = bundle / str(candidate.get("frozenCopy") or "")
    gate_dir = dd / "gate-results" / args.revision
    gates = {gate: load(gate_dir / f"{gate}.json", {}) for gate in GATES}
    projection_manifest_path = dd / "gate-projections-manifest.json"
    projection_manifest = load(projection_manifest_path, {})
    errors: list[str] = []

    if candidate.get("status") != "CANDIDATE_SEALED" or candidate.get("revision") != args.revision:
        errors.append("candidate seal unavailable for revision")
    if not frozen.is_dir():
        errors.append("candidate frozen copy is missing")

    candidate_hashes = candidate.get("artifactHashes") or {}
    for gate, data in gates.items():
        if data.get("result") not in PASS or data.get("revision") != args.revision:
            errors.append(f"{gate} is not passing for {args.revision}")
        if (data.get("objectHashes") or {}) != candidate_hashes:
            errors.append(f"{gate} objectHashes do not match the sealed candidate")

    runs = {str(data.get("reviewRunId")) for data in gates.values() if data.get("reviewRunId")}
    if len(runs) != 1:
        errors.append("gates do not share one reviewRunId")
    review_id = next(iter(runs), None)
    envelope_path = dd / "reviews" / str(review_id) / "envelope.json"
    envelope = load(envelope_path, {}) if review_id else {}
    if not envelope or envelope.get("worker", {}).get("kind") != "process":
        errors.append("independent process review envelope missing")
    if envelope:
        if str(envelope.get("reviewRunId")) != str(review_id):
            errors.append("review envelope reviewRunId does not match gates")
        if str(envelope.get("revision")) != args.revision:
            errors.append("review envelope revision does not match gates")
        if (envelope.get("inputHashes") or {}) != candidate_hashes:
            errors.append("review envelope inputHashes do not match the sealed candidate")

    # Verify byte stability of the immutable candidate and collect content hashes.
    content_hashes: dict[str, str] = {}
    for name, expected in candidate_hashes.items():
        path = frozen / name
        if not path.is_file():
            errors.append(f"frozen artifact missing: {name}")
            continue
        actual = sha(path)
        if actual != expected:
            errors.append(f"artifact changed after candidate seal: {name}")
        if Path(name).name not in PROJECTION_NAMES:
            content_hashes[name] = actual

    # Gate projections are separate evidence views. They must be generated from
    # the exact gate summary and match the result table byte-for-byte.
    summary_path = gate_dir / "summary.json"
    if projection_manifest.get("status") != "COMPLETE":
        errors.append("gate projection manifest is missing or not COMPLETE")
    if projection_manifest.get("revision") != args.revision:
        errors.append("gate projection manifest revision mismatch")
    if projection_manifest.get("reviewRunId") != review_id:
        errors.append("gate projection manifest reviewRunId mismatch")
    declared_results = projection_manifest.get("results") or {}
    for gate in GATES:
        if declared_results.get(gate) != gates[gate].get("result"):
            errors.append(f"gate projection manifest {gate} result mismatch")
    if not summary_path.is_file():
        errors.append("gate summary is missing")
    elif projection_manifest.get("gateSummarySha256") != sha(summary_path):
        errors.append("gate projection manifest summary hash mismatch")
    declared_projection_hashes = projection_manifest.get("projectionHashes") or {}
    actual_projection_hashes: dict[str, str] = {}
    for name in sorted(PROJECTION_NAMES):
        path = bundle / name
        if not path.is_file():
            errors.append(f"gate projection missing: {name}")
            continue
        actual_projection_hashes[name] = sha(path)
        if declared_projection_hashes.get(name) != actual_projection_hashes[name]:
            errors.append(f"gate projection hash mismatch: {name}")
        text = path.read_text(encoding="utf-8")
        for gate in GATES:
            if markdown_gate(text, gate) != gates[gate].get("result"):
                errors.append(f"{name} {gate} does not match gate result")

    if errors:
        print(json.dumps({"status": "BLOCKED", "errors": errors, "reviewRunId": review_id}, ensure_ascii=False, indent=2))
        return 1

    payload = {
        "schemaVersion": 2,
        "status": "DESIGN_READY",
        "bundleId": candidate.get("bundleId"),
        "workflowId": candidate.get("workflowId"),
        "revision": args.revision,
        "reviewRunId": review_id,
        "finalizedAt": datetime.now(timezone.utc).isoformat(),
        "candidateSeal": ".delivery/candidate-seal.json",
        "candidateSealSha256": sha(candidate_path),
        "artifactHashes": content_hashes,
        "gateProjectionHashes": actual_projection_hashes,
        "gateProjectionsManifest": ".delivery/gate-projections-manifest.json",
        "gateResultsDir": f".delivery/gate-results/{args.revision}",
        "gateResultSummarySha256": sha(summary_path),
        "gateResults": {gate: gates[gate]["result"] for gate in GATES},
        "openBlockingFindings": sum(int(gates[gate].get("blockingCount", 0)) for gate in GATES),
        "independentExecution": True,
        "artifactsUnchangedDuringReview": True,
    }
    out = (args.out or (dd / "final-seal.json")).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "DESIGN_READY", "reviewRunId": review_id, "out": str(out)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
