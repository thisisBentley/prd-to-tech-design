#!/usr/bin/env python3
"""Independent review of a sealed execution evidence bundle.

The reviewer reads only sealed evidence, the frozen Rule Pack and candidate
artifact hashes. It does not consume the producer's narrative or modify the
bundle. The report is written outside the sealed bundle.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evidence_signing import SigningError, sign_document, verify_document_signature
from execution_evidence import (
    EvidenceError,
    load_evidence_policy,
    read_json,
    read_jsonl,
    sha256_file,
    verify_bundle,
)

SCHEMA_VERSION = 1


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def check(check_id: str, status: str, evidence_refs: list[str], observed: Any, expected: Any) -> dict[str, Any]:
    return {
        "checkId": check_id,
        "status": status,
        "evidenceRefs": evidence_refs or ["evidence-bundle"],
        "observed": observed,
        "expected": expected,
    }


def resolve_artifact(path_text: str, run_root: Path) -> Path:
    path = Path(path_text)
    return path.resolve() if path.is_absolute() else (run_root / path).resolve()


def collect_closed_findings(reverify: list[dict[str, Any]]) -> set[str]:
    closed: set[str] = set()
    for record in reverify:
        status = str(record.get("status") or "").upper()
        if status in {"CLOSED", "PASS", "RESOLVED"} and record.get("findingId"):
            closed.add(str(record["findingId"]))
        for key in ("closedFindingIds", "closedFindings", "verifiedFindingIds"):
            for item in record.get(key) or []:
                closed.add(str(item))
    return closed


def collect_new_blocking(reverify: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for record in reverify:
        for key in ("newBlockingFindingIds", "newBlockingFindings"):
            for item in record.get(key) or []:
                out.append(str(item))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--rule-pack", type=Path, required=True)
    parser.add_argument("--reviewer-id", required=True)
    parser.add_argument("--reviewer-context-id", required=True)
    parser.add_argument("--reviewer-authority-id", default="audit")
    parser.add_argument("--role", default="audit")
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--require-external", action="store_true", help="Require a bound external-check record.")
    parser.add_argument("--allow-missing-external", action="store_true", help="Explicit waiver for internal-only evidence review.")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--signing-key-id")
    args = parser.parse_args()

    run_root = args.run_root.expanduser().resolve()
    bundle = args.bundle.expanduser().resolve() if args.bundle else run_root / ".agents" / "evidence" / "runs" / ""
    if args.bundle is None:
        pointer = run_root / ".agents" / "evidence" / "current.json"
        if not pointer.exists():
            raise SystemExit("no evidence bundle pointer found")
        pointer_data = json.loads(pointer.read_text(encoding="utf-8"))
        bundle = (run_root / ".agents" / "evidence" / str(pointer_data.get("bundlePath", ""))).resolve()
    policy = load_evidence_policy(args.policy)
    out_path = args.out.expanduser().resolve() if args.out else run_root / ".agents" / "reviews" / "independent-evidence-review.json"
    report_id = f"evidence-review-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(3)}"
    checks: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    warnings: list[str] = []

    manifest_path = bundle / "run-manifest.json"
    if not manifest_path.exists():
        report = {
            "schemaVersion": SCHEMA_VERSION,
            "reportId": report_id,
            "status": "FAIL",
            "runId": None,
            "workflowId": None,
            "reviewerId": args.reviewer_id,
            "reviewerContextId": args.reviewer_context_id,
            "reviewerAuthorityId": args.reviewer_authority_id,
            "authorExecutorId": None,
            "bundlePath": str(bundle),
            "bundleChainRoot": None,
            "candidateChainRoot": None,
            "reviewedBundleStatus": None,
            "rulePackId": None,
            "rulePackHash": None,
            "resultAuthority": "EVIDENCE_REVIEW_ONLY",
            "releaseEligible": False,
            "trainingEligible": False,
            "checks": [check("REVIEW.BUNDLE.PRESENT", "failed", [str(manifest_path)], "missing", "SEALED evidence bundle")],
            "findings": [{"findingId": "EVIDENCE-BUNDLE-MISSING", "severity": "BLOCKING", "title": "Evidence bundle missing", "evidenceRefs": [str(manifest_path)], "closeCondition": "provide a sealed evidence bundle"}],
            "warnings": [],
            "checkedAt": now(),
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1

    manifest = read_json(manifest_path)
    verification = verify_bundle(bundle, require_sealed=False)
    checks.append(check(
        "REVIEW.BUNDLE.VERIFICATION",
        "passed" if verification.get("status") == "PASS" else "failed",
        [str(manifest_path), str(bundle / "evidence-index.json")],
        {"status": verification.get("status"), "eventCount": verification.get("eventCount"), "errors": verification.get("errors", [])[:10]},
        "sealed bundle with continuous event chain and intact file index",
    ))

    allowed_roles = (policy.get("access") or {}).get("readerRoles") or []
    checks.append(check(
        "REVIEW.POLICY.ACCESS",
        "passed" if args.role in allowed_roles else "failed",
        [str(args.policy or "config/evidence-policy.json")],
        {"role": args.role, "allowedRoles": allowed_roles},
        "reviewer role is allowed to read evidence",
    ))

    independent = (
        args.reviewer_id != manifest.get("executorId")
        and args.reviewer_context_id != manifest.get("executorContextId", manifest.get("executorId"))
        and args.reviewer_authority_id != manifest.get("authorityId")
    )
    checks.append(check(
        "REVIEW.INDEPENDENCE",
        "passed" if independent else "failed",
        [str(manifest_path)],
        {
            "reviewerId": args.reviewer_id,
            "reviewerContextId": args.reviewer_context_id,
            "reviewerAuthorityId": args.reviewer_authority_id,
            "authorExecutorId": manifest.get("executorId"),
            "authorContextId": manifest.get("executorContextId", manifest.get("executorId")),
            "authorAuthorityId": manifest.get("authorityId"),
        },
        "reviewer, context and authority are distinct from the author",
    ))

    try:
        rule_pack = read_json(args.rule_pack.expanduser().resolve())
        rule_pack_hash = sha256_file(args.rule_pack.expanduser().resolve())
        expected_hash = manifest.get("rulePackHash")
        bound = bool(expected_hash) and rule_pack_hash == expected_hash
        checks.append(check(
            "REVIEW.RULE_PACK.BINDING",
            "passed" if bound else "failed",
            [str(args.rule_pack.expanduser().resolve()), str(manifest_path)],
            {"rulePackId": rule_pack.get("rulePackId") or rule_pack.get("rulePack", {}).get("id"), "rulePackHash": rule_pack_hash, "manifestRulePackHash": expected_hash},
            "candidate Rule Pack hash equals the hash recorded in the run manifest",
        ))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        rule_pack = {}
        rule_pack_hash = None
        checks.append(check("REVIEW.RULE_PACK.BINDING", "failed", [str(args.rule_pack), str(manifest_path)], str(exc), "valid Rule Pack bound to the run"))

    artifacts_data = read_json(bundle / "artifacts.json") if (bundle / "artifacts.json").exists() else {}
    artifacts = artifacts_data.get("artifacts") or []
    artifact_errors = []
    if not isinstance(artifacts, list) or not artifacts:
        artifact_errors.append("artifacts.json contains no candidate artifacts")
        artifacts = []
    for item in artifacts:
        if not isinstance(item, dict):
            artifact_errors.append("invalid artifact record")
            continue
        raw_path = item.get("path")
        expected_hash = item.get("sha256")
        if not raw_path or not expected_hash:
            artifact_errors.append("artifact record missing path or sha256")
            continue
        artifact_path = resolve_artifact(str(raw_path), run_root)
        if not artifact_path.is_file():
            artifact_errors.append(f"artifact missing: {artifact_path}")
        elif sha256_file(artifact_path) != expected_hash:
            artifact_errors.append(f"artifact hash mismatch: {artifact_path}")
    checks.append(check(
        "REVIEW.ARTIFACTS.HASH_BINDING",
        "passed" if not artifact_errors else "failed",
        [str(bundle / "artifacts.json")],
        {"artifactCount": len(artifacts), "errors": artifact_errors[:10]},
        "every recorded candidate artifact exists and matches its recorded SHA-256",
    ))

    findings_data = read_json(bundle / "findings.json") if (bundle / "findings.json").exists() else []
    findings_data = findings_data if isinstance(findings_data, list) else []
    reverify = read_jsonl(bundle / "reverify.jsonl")
    closed = collect_closed_findings(reverify)
    new_blocking = collect_new_blocking(reverify)
    open_blocking = []
    for item in findings_data:
        severity = str(item.get("severity") or "").upper()
        fid = str(item.get("findingId") or item.get("id") or "")
        status = str(item.get("status") or "").lower()
        if severity == "BLOCKING" and fid not in closed and status not in {"closed", "resolved", "accepted_risk"}:
            open_blocking.append(fid or "unknown")
    closure_ok = not open_blocking and not new_blocking
    checks.append(check(
        "REVIEW.FINDINGS.CLOSURE",
        "passed" if closure_ok else "failed",
        [str(bundle / "findings.json"), str(bundle / "reverify.jsonl")],
        {"blockingFindings": len([item for item in findings_data if str(item.get("severity") or "").upper() == "BLOCKING"]), "closedFindingIds": sorted(closed), "openBlockingFindingIds": sorted(open_blocking), "newBlockingFindingIds": sorted(new_blocking)},
        "all blocking Findings are closed and reverify introduces no new blocking Finding",
    ))

    decisions = read_jsonl(bundle / "decisions.jsonl")
    decision_required_count = sum(1 for item in findings_data if bool(item.get("decisionRequired")))
    confirmed_decisions = [item for item in decisions if str(item.get("status") or "").lower() in {"confirmed", "closed"}]
    decisions_ok = len(confirmed_decisions) >= decision_required_count
    checks.append(check(
        "REVIEW.DECISIONS.BINDING",
        "passed" if decisions_ok else "failed",
        [str(bundle / "decisions.jsonl"), str(bundle / "findings.json")],
        {"decisionRequiredFindings": decision_required_count, "confirmedDecisions": len(confirmed_decisions)},
        "each decision-required Finding has a confirmed human decision record",
    ))

    patches = read_jsonl(bundle / "patches.jsonl")
    reentry = read_jsonl(bundle / "reentry.jsonl")
    final_revision = str(artifacts_data.get("finalRevision") or manifest.get("revision") or "")
    accepted_revisions = [str(item.get("acceptedRevision") or item.get("targetRevision") or "") for item in reentry]
    reentry_ok = True if not patches else bool(reentry) and (not final_revision or final_revision in accepted_revisions)
    checks.append(check(
        "REVIEW.REENTRY.BINDING",
        "passed" if reentry_ok else "failed",
        [str(bundle / "patches.jsonl"), str(bundle / "reentry.jsonl")],
        {"patchCount": len(patches), "finalRevision": final_revision, "acceptedRevisions": accepted_revisions},
        "a patched candidate is accepted back by the mainline and matches the final revision",
    ))

    final_gate = read_json(bundle / "final-gate.json") if (bundle / "final-gate.json").exists() else {}
    gate_checks = final_gate.get("checks") or []
    failed_gate_checks = [item.get("checkId") for item in gate_checks if isinstance(item, dict) and item.get("status") == "failed"]
    gate_ok = final_gate.get("status") in {"PASS", "READY", "EVIDENCE_ONLY_READY"} and not failed_gate_checks
    checks.append(check(
        "REVIEW.FINAL_GATE.BINDING",
        "passed" if gate_ok else "failed",
        [str(bundle / "final-gate.json")],
        {"status": final_gate.get("status"), "failedChecks": failed_gate_checks},
        "final gate passed with no failed gate check",
    ))

    external = read_jsonl(bundle / "external-check.jsonl")
    if external:
        external_ok = all(item.get("status") in {"PASS", "READY"} for item in external)
        external_status = "passed" if external_ok else "failed"
        expected_external = "external check records are PASS/READY"
    elif args.allow_missing_external and not args.require_external:
        external_status = "not_applicable"
        expected_external = "explicit external-check waiver"
        warnings.append("external-check evidence waived explicitly")
    else:
        external_status = "unverified"
        expected_external = "bound external-check evidence"
    checks.append(check(
        "REVIEW.EXTERNAL.BINDING",
        external_status,
        [str(bundle / "external-check.jsonl")],
        {"records": len(external)},
        expected_external,
    ))

    failing = [item for item in checks if item["status"] not in {"passed", "not_applicable"}]
    for item in failing:
        findings.append({
            "findingId": f"EVIDENCE-{item['checkId'].replace('.', '-')}",
            "severity": "BLOCKING",
            "title": f"Independent evidence review failed: {item['checkId']}",
            "evidenceRefs": item["evidenceRefs"],
            "closeCondition": item["expected"],
        })
    status = "PASS" if not findings else "FAIL"
    report = {
        "schemaVersion": SCHEMA_VERSION,
        "reportId": report_id,
        "status": status,
        "runId": manifest.get("runId"),
        "workflowId": manifest.get("workflowId"),
        "reviewerId": args.reviewer_id,
        "reviewerContextId": args.reviewer_context_id,
        "reviewerAuthorityId": args.reviewer_authority_id,
        "authorExecutorId": manifest.get("executorId"),
        "bundlePath": str(bundle),
        "bundleChainRoot": verification.get("chainRoot"),
        "candidateChainRoot": verification.get("chainRoot"),
        "reviewedBundleStatus": verification.get("bundleStatus"),
        "rulePackId": rule_pack.get("rulePackId") or rule_pack.get("rulePack", {}).get("id"),
        "rulePackHash": rule_pack_hash,
        "resultAuthority": "EVIDENCE_REVIEW_ONLY",
        "releaseEligible": False,
        "trainingEligible": False,
        "checks": checks,
        "findings": findings,
        "warnings": warnings,
        "checkedAt": now(),
    }
    signing = policy.get("signing") or {}
    require_signing = bool(signing.get("required") or args.signing_key_id)
    try:
        registry_text = str(signing.get("keyRegistry") or "")
        registry_path = Path(registry_text) if registry_text else None
        if registry_path and not registry_path.is_absolute():
            registry_path = Path(__file__).resolve().parents[1] / registry_path
        report["signature"] = sign_document(
            report,
            signer_id=args.reviewer_id,
            authority_id=args.reviewer_authority_id,
            key_id=args.signing_key_id,
            registry_path=registry_path,
        )
    except SigningError as exc:
        if require_signing:
            report["status"] = "FAIL"
            report["findings"].append({
                "findingId": "EVIDENCE-REVIEW-SIGNING",
                "severity": "BLOCKING",
                "title": "Independent evidence review signature failed",
                "evidenceRefs": [str(out_path)],
                "closeCondition": "configure a valid review signing key and resign the report",
            })
            status = "FAIL"
        else:
            report.setdefault("warnings", []).append(f"review report unsigned: {exc}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
