#!/usr/bin/env python3
"""Recompute seven Delivery gate results from the current candidate and evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate
from verify_delivery_bundle_integrity import validate_binding

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"
GATES = ["R0", "G1", "O1", "U1", "U2", "QA", "Q1"]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(check_id: str, passed: bool, refs: list[Path | str], observed: Any, expected: Any) -> dict[str, Any]:
    return {
        "checkId": check_id,
        "status": "passed" if passed else "failed",
        "evidenceRefs": [str(ref) for ref in refs],
        "observed": str(observed),
        "expected": str(expected),
    }


def validate_gate(payload: dict[str, Any]) -> None:
    schema = schema_load(SCHEMA_DIR / "gate-result.schema.json")
    errors = schema_validate(payload, schema, schema)
    if errors:
        raise ValueError("; ".join(errors))


def build_gate(gate: str, checks: list[dict[str, Any]], *, revision: str, review_id: str, candidate_hashes: dict[str, str], policy_sha: str) -> dict[str, Any]:
    failures = [item["checkId"] for item in checks if item["status"] != "passed"]
    payload = {
        "schemaVersion": 2,
        "gate": gate,
        "revision": revision,
        "frozenCopy": f".delivery/candidate-revisions/{revision}",
        "independentContext": True,
        "reviewRunId": review_id,
        "result": "PASS" if not failures else "NEEDS_FIX",
        "ruleSetVersion": "delivery-final-v1",
        "objectHashes": candidate_hashes,
        "checks": checks,
        "findings": failures,
        "blockingCount": len(failures),
        "completionStatus": "complete",
        "tool": "deterministic-gate-runner-v1",
        "policyLockSha256": policy_sha,
        "checkedAt": now(),
    }
    validate_gate(payload)
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--workflow-id", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--m2-dir", type=Path, required=True)
    parser.add_argument("--semantic-review", type=Path, required=True)
    parser.add_argument("--quality-exit", type=Path, required=True)
    parser.add_argument("--declarations-validation", type=Path)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--review-id")
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    dd = bundle / ".delivery"
    candidate_path = dd / "candidate-seal.json"
    candidate = load(candidate_path, {})
    if candidate.get("status") != "CANDIDATE_SEALED" or candidate.get("revision") != args.revision:
        print(json.dumps({"status": "BLOCKED", "error": "candidate seal is missing or revision-mismatched"}, ensure_ascii=False))
        return 1
    hashes = candidate.get("artifactHashes") or {}
    policy_path = dd / "policy-lock.json"
    policy_sha = sha(policy_path)
    review_id = args.review_id or "review-" + secrets.token_hex(4)
    frozen = bundle / (candidate.get("frozenCopy") or f".delivery/candidate-revisions/{args.revision}")
    prd = frozen / "PRD_DELIVERY.md"
    prototype = frozen / "Prototype.html" if (frozen / "Prototype.html").is_file() else None
    manifest = frozen / "prototype-manifest.json" if (frozen / "prototype-manifest.json").is_file() else None
    decision = dd / "decision-context.json"
    semantic = args.semantic_review.resolve()
    quality = args.quality_exit.resolve()
    m2 = args.m2_dir.resolve()
    run_root = m2.parent.parent if m2.name == "m2" and m2.parent.name == ".agents" else m2.parent
    runtime = m2 / "prototype-runtime.json"
    preflight = m2 / "prototype-preflight.json"
    consistency = m2 / "artifact-consistency.json"
    overview_gate = m2 / "overview-projection-gate.json"
    runtime_ac = dd / "hardening" / "runtime-ac-coverage.json"
    external = dd / "hardening" / "external-skill-contract.json"
    semantic_doc = load(semantic, {})
    decision_doc = load(decision, {})
    runtime_doc = load(runtime, {})
    quality_doc = load(quality, {})
    declarations_validation = load(args.declarations_validation.resolve(), {}) if args.declarations_validation else None
    binding = validate_binding(prototype, manifest, prd) if prototype and manifest else {"status": "NOT_APPLICABLE", "findings": []}
    prd_text = prd.read_text(encoding="utf-8", errors="replace") if prd.is_file() else ""

    gate_checks: dict[str, list[dict[str, Any]]] = {
        "R0": [
            check("R0.CANDIDATE_SEAL", candidate_path.is_file() and bool(hashes), [candidate_path], candidate.get("status"), "CANDIDATE_SEALED"),
            check("R0.ARTIFACT_HASHES", all((frozen / name).is_file() and sha(frozen / name) == digest for name, digest in hashes.items()), [frozen], len(hashes), "all candidate hashes match"),
        ],
        "G1": [
            check("G1.DECISION_READINESS", decision_doc.get("decisionReadiness") == "READY" and int(decision_doc.get("openBlockingCount", 1)) == 0, [decision], decision_doc.get("decisionReadiness"), "READY with zero blockers"),
            check("G1.SEMANTIC_REVIEW", semantic_doc.get("verdict") == "ACCEPTED" and int(semantic_doc.get("blockingCount", 1)) == 0, [semantic], semantic_doc.get("verdict"), "ACCEPTED"),
            check("G1.PRD_STRUCTURE", "FR-001" in prd_text and "AC-001" in prd_text, [prd], {"hasFr": "FR-001" in prd_text, "hasAc": "AC-001" in prd_text}, "FR/AC traceability present"),
        ],
        "O1": [
            check("O1.PROJECTION", load(overview_gate, {}).get("status") == "PASS", [overview_gate], load(overview_gate, {}).get("status"), "PASS"),
            check("O1.OVERVIEW_PRESENT", (frozen / "Overview.html").is_file(), [frozen / "Overview.html"], (frozen / "Overview.html").is_file(), True),
        ],
        "U1": [
            check(
                "U1.PREFLIGHT",
                load(preflight, {}).get("status") in ({"PASS"} if prototype else {"PASS", "NOT_APPLICABLE"}),
                [preflight],
                load(preflight, {}).get("status"),
                "PASS" if prototype else "PASS or NOT_APPLICABLE",
            ),
            check(
                "U1.RUNTIME",
                (
                    runtime_doc.get("status") == "PASS"
                    and runtime_doc.get("runtimeEvidenceLevel") == "REAL_BROWSER"
                    and runtime_doc.get("prototypeHash") == sha(prototype)
                    and str(runtime_doc.get("workflowId")) == args.workflow_id
                    and str(runtime_doc.get("prototypeRevision")) == args.revision
                    and bool(runtime_doc.get("runRoot"))
                    and Path(str(runtime_doc.get("runRoot"))).resolve() == run_root
                ) if prototype else runtime_doc.get("status") in {"PASS", "NOT_APPLICABLE"},
                [runtime, prototype] if prototype else [runtime],
                {
                    "status": runtime_doc.get("status"),
                    "hash": runtime_doc.get("prototypeHash"),
                    "workflowId": runtime_doc.get("workflowId"),
                    "revision": runtime_doc.get("prototypeRevision"),
                    "runRoot": runtime_doc.get("runRoot"),
                },
                "current Prototype REAL_BROWSER evidence bound to this workflow, revision and run root" if prototype else "runtime not applicable",
            ),
            check(
                "U1.PROTOTYPE_BINDING",
                binding.get("status") == "PASS" if prototype else binding.get("status") == "NOT_APPLICABLE",
                [prototype, manifest] if prototype and manifest else [bundle],
                binding.get("findings", []),
                "PASS" if prototype else "NOT_APPLICABLE",
            ),
        ],
        "U2": [
            check(
                "U2.CONSISTENCY",
                load(consistency, {}).get("status") in ({"PASS"} if prototype else {"PASS", "NOT_APPLICABLE"}),
                [consistency],
                load(consistency, {}).get("status"),
                "PASS" if prototype else "PASS or NOT_APPLICABLE",
            ),
            check("U2.POLICY_LOCK", policy_path.is_file(), [policy_path], policy_path.is_file(), True),
        ],
        "QA": [
            check("QA.QUALITY_EXIT", quality_doc.get("status") == "PASS" and int(quality_doc.get("blockingCount", 1)) == 0, [quality], quality_doc.get("status"), "PASS"),
            check("QA.RUNTIME_AC", load(runtime_ac, {}).get("status") == "PASS", [runtime_ac], load(runtime_ac, {}).get("status"), "PASS"),
            *([
                check(
                    "QA.OBLIGATION_DECLARATIONS",
                    declarations_validation.get("status") == "PASS" and not declarations_validation.get("errors"),
                    [args.declarations_validation.resolve()],
                    {"status": declarations_validation.get("status"), "required": declarations_validation.get("requiredDeclarations"), "declared": declarations_validation.get("declaredRequired")},
                    "PASS with every declarationRequired obligation declared",
                )
            ] if args.declarations_validation else []),
        ],
    }
    out_dir = (args.out_dir or (dd / "gate-results" / args.revision)).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, dict[str, Any]] = {}
    upstream = ["R0", "G1", "O1", "U1", "U2", "QA"]
    for gate in upstream:
        results[gate] = build_gate(gate, gate_checks[gate], revision=args.revision, review_id=review_id, candidate_hashes=hashes, policy_sha=policy_sha)
        (out_dir / f"{gate}.json").write_text(json.dumps(results[gate], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    q1_checks = [
        check("Q1.UPSTREAM", all(results[g]["result"] == "PASS" for g in upstream), [out_dir / f"{g}.json" for g in upstream], {g: results[g]["result"] for g in upstream}, "all upstream gates PASS"),
        check("Q1.EXTERNAL_CONTRACT", load(external, {}).get("status") == "PASS", [external], load(external, {}).get("status"), "PASS"),
    ]
    results["Q1"] = build_gate("Q1", q1_checks, revision=args.revision, review_id=review_id, candidate_hashes=hashes, policy_sha=policy_sha)
    (out_dir / "Q1.json").write_text(json.dumps(results["Q1"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {"schemaVersion": 1, "workflowId": args.workflow_id, "revision": args.revision, "reviewRunId": review_id, "results": {g: results[g]["result"] for g in GATES}, "checkedAt": now()}
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    review_dir = dd / "reviews" / review_id
    review_dir.mkdir(parents=True, exist_ok=True)
    transcript = review_dir / "transcript.log"
    transcript.write_text("deterministic gate runner\n" + json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    envelope = {"schemaVersion": 1, "reviewRunId": review_id, "revision": args.revision, "worker": {"kind": "process", "identity": "deterministic-gate-runner-v1"}, "inputHashes": hashes, "transcript": transcript.name, "result": "COMPLETE", "createdAt": now()}
    (review_dir / "envelope.json").write_text(json.dumps(envelope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "COMPLETE" if all(v == "PASS" for v in summary["results"].values()) else "NEEDS_FIX", "reviewRunId": review_id, "results": summary["results"], "out": str(out_dir)}, ensure_ascii=False, indent=2))
    return 0 if all(v == "PASS" for v in summary["results"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
