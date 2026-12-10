#!/usr/bin/env python3
"""Deterministic executor for the Q1 closure audit job."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GATES = ["R0", "G1", "O1", "U1", "U2", "QA"]


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(job_path: Path, out_path: Path) -> int:
    envelope = load(job_path)
    job = envelope["job"]
    artifact_root = Path(envelope["artifactRoot"]).resolve()
    context = artifact_root.parent / ".audit-context"
    manifest = load(context / "input-manifest.json")
    job_plan = load(context / "job-audit-plan.json")
    checks: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []

    def add(check_id: str, passed: bool, rule_ids: list[str], evidence: list[str], observed: str, expected: str) -> None:
        checks.append({
            "checkId": check_id,
            "status": "passed" if passed else "failed",
            "evidenceRefs": evidence,
            "observed": observed,
            "expected": expected,
            "policyRuleIds": rule_ids,
            "unitIds": list(job.get("unitTargets") or ["PACKAGE"]),
        })
        if not passed:
            findings.append({
                "findingId": f"Q1-DETERMINISTIC-{len(findings)+1:03d}",
                "severity": "BLOCKING",
                "title": f"{check_id} failed",
                "policyRuleIds": rule_ids,
                "evidenceRefs": evidence,
                "impact": "Q1 closure cannot be accepted from the frozen upstream evidence.",
                "closeCondition": "Repair the missing or inconsistent Q1 evidence and rerun the full audit.",
                "owner": "deterministic-gatekeeper",
            })

    # Verify every job input copied into the isolated view.
    manifest_errors: list[str] = []
    for item in manifest.get("files", []):
        path = artifact_root / str(item.get("path", ""))
        if not path.is_file():
            manifest_errors.append(f"missing {item.get('path')}")
        elif digest(path) != item.get("sha256"):
            manifest_errors.append(f"hash mismatch {item.get('path')}")
    add(
        "Q1.INPUT_MANIFEST",
        not manifest_errors,
        ["Q1.HASH_STABILITY"],
        [str(context / "input-manifest.json"), str(artifact_root)],
        "all frozen job inputs match the manifest" if not manifest_errors else "; ".join(manifest_errors),
        "every frozen job input is present and hash-stable",
    )

    gate_dir = artifact_root / ".audit-evidence" / "gate-results" / str(envelope["revision"])
    gate_docs: dict[str, dict[str, Any]] = {}
    gate_parse_errors: list[str] = []
    for gate in GATES:
        path = gate_dir / f"{gate}.json"
        if not path.is_file():
            gate_parse_errors.append(f"missing {gate}.json")
            continue
        data = load(path)
        gate_docs[gate] = data
        if data.get("gate") != gate:
            gate_parse_errors.append(f"{gate}: gate field is {data.get('gate')!r}")
        if data.get("revision") != envelope["revision"]:
            gate_parse_errors.append(f"{gate}: revision mismatch")
        if data.get("result") != "PASS":
            gate_parse_errors.append(f"{gate}: result is {data.get('result')!r}")
    summary_path = gate_dir / "summary.json"
    if not summary_path.is_file():
        gate_parse_errors.append("missing summary.json")
    add(
        "Q1.UPSTREAM",
        not gate_parse_errors,
        ["Q1.UPSTREAM"],
        [str(gate_dir / f"{gate}.json") for gate in GATES] + [str(summary_path)],
        "R0, G1, O1, U1, U2 and QA all PASS on the audit revision" if not gate_parse_errors else "; ".join(gate_parse_errors),
        "all upstream gates PASS on the frozen audit revision",
    )

    blocking_errors: list[str] = []
    for gate, data in gate_docs.items():
        if int(data.get("blockingCount", 1)) != 0:
            blocking_errors.append(f"{gate}: blockingCount={data.get('blockingCount')}")
        if data.get("findings"):
            blocking_errors.append(f"{gate}: findings present")
    if summary_path.is_file():
        summary = load(summary_path)
        if summary.get("revision") != envelope["revision"]:
            blocking_errors.append("summary revision mismatch")
        if any(summary.get("results", {}).get(gate) != "PASS" for gate in GATES + ["Q1"]):
            blocking_errors.append("summary contains non-PASS gate")
    add(
        "Q1.BLOCKING",
        not blocking_errors,
        ["Q1.BLOCKING"],
        [str(gate_dir / f"{gate}.json") for gate in GATES] + [str(summary_path)],
        "all upstream gates have zero blockers and the summary is all PASS" if not blocking_errors else "; ".join(blocking_errors),
        "upstream blocker count is zero and summary results are PASS",
    )

    hash_errors: list[str] = []
    reference_hashes: dict[str, str] | None = None
    for gate, data in gate_docs.items():
        object_hashes = data.get("objectHashes") or {}
        if not isinstance(object_hashes, dict) or not object_hashes:
            hash_errors.append(f"{gate}: empty objectHashes")
            continue
        if reference_hashes is None:
            reference_hashes = object_hashes
        elif object_hashes != reference_hashes:
            hash_errors.append(f"{gate}: objectHashes differ")
    for relative, expected in sorted((reference_hashes or {}).items()):
        path = artifact_root / relative
        if not path.is_file():
            hash_errors.append(f"missing artifact {relative}")
        elif digest(path) != expected:
            hash_errors.append(f"hash mismatch {relative}")
    add(
        "Q1.HASH_STABILITY",
        not hash_errors,
        ["Q1.HASH_STABILITY"],
        [str(gate_dir / f"{gate}.json") for gate in GATES],
        f"verified {len(reference_hashes or {})} shared gate object hashes" if not hash_errors else "; ".join(hash_errors),
        "all gates share one object hash ledger and every frozen artifact matches",
    )

    contract_paths = [p for p in job.get("inputFiles", []) if p.endswith("external-skill-contract.json")]
    contract_path = artifact_root / (contract_paths[0] if contract_paths else ".delivery/hardening/external-skill-contract.json")
    contract_errors: list[str] = []
    if not contract_path.is_file():
        contract_errors.append("external contract missing")
    else:
        contract = load(contract_path)
        if contract.get("status") != "PASS":
            contract_errors.append(f"status={contract.get('status')!r}")
        if contract.get("workflowId") != envelope["workflowId"]:
            contract_errors.append("workflowId mismatch")
        if contract.get("targetRevision") != envelope["revision"]:
            contract_errors.append("targetRevision mismatch")
        if (contract.get("sourceLock") or {}).get("status") != "PASS":
            contract_errors.append("source lock is not PASS")
        if int((contract.get("metrics") or {}).get("failed", 1)) != 0:
            contract_errors.append("contract has failed checks")
        if contract.get("findings"):
            contract_errors.append("contract has findings")
    add(
        "Q1.EXTERNAL_SKILL_CONTRACT",
        not contract_errors,
        ["Q1.EXTERNAL_SKILL_CONTRACT"],
        [str(contract_path)],
        "source-locked contract PASS and revision-bound" if not contract_errors else "; ".join(contract_errors),
        "external contract PASS on the audit workflow and revision with zero failed checks",
    )

    bound_rules = set(job.get("sourcePolicyRuleIds", []))
    covered = {rule for check in checks for rule in check.get("policyRuleIds", [])}
    missing = sorted(bound_rules - covered)
    status = "PASS" if not findings and not missing else "FAIL"
    if missing:
        findings.append({
            "findingId": "Q1-DETERMINISTIC-MISSING-RULE",
            "severity": "BLOCKING",
            "title": "Q1 deterministic result omits bound policy rules",
            "policyRuleIds": missing,
            "evidenceRefs": [str(context / "job-audit-plan.json")],
            "impact": "Rule coverage is incomplete.",
            "closeCondition": "Regenerate the deterministic result with all bound rules.",
            "owner": "deterministic-gatekeeper",
        })
    result = {
        "schemaVersion": 1,
        "auditRunId": envelope["auditRunId"],
        "jobId": job["jobId"],
        "auditPlanSha256": envelope["auditPlanSha256"],
        "workflowId": envelope["workflowId"],
        "revision": envelope["revision"],
        "policyLockSha256": envelope["policyLockSha256"],
        "executorType": "DETERMINISTIC",
        "executorId": "q1-closure-deterministic-worker-v1",
        "executorContextId": envelope["executorContextId"],
        "independentContext": True,
        "status": status,
        "checks": checks,
        "findings": findings,
        "checkedAt": datetime.now(timezone.utc).isoformat(),
        "executorTranscript": (
            "Deterministic read-only Q1 closure audit. Verified all frozen job input hashes, parsed "
            "R0/G1/O1/U1/U2/QA gate results and summary, checked all upstream gate statuses and blockers, "
            "verified the shared object-hash ledger against frozen artifacts, and verified the external "
            "skill contract workflow/revision binding, source lock, failed-check count and findings. "
            f"Covered bound rules: {', '.join(sorted(covered))}. No Producer transcript was used."
        ),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": status, "jobId": job["jobId"], "out": str(out_path)}, ensure_ascii=False))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(run(args.job.resolve(), args.out.resolve()))
