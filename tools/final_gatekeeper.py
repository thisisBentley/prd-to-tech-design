#!/usr/bin/env python3
"""Run the local end-to-end gatekeeper after the multi-agent review chain.

Order:
1. Validate Delivery Gate Result v2 and sealed bundle.
2. Validate source provenance and cross-artifact preflight when a prototype exists.
3. Validate Tech Solution ledgers, decision closure, T1/R1 and architecture gates.
4. Run the deterministic multi-agent chain gatekeeper.
5. Emit a composite final-gatekeeper result.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import hmac
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")
sys.path.insert(0, str(SCRIPTS))

from semantic_convergence import validate_schema_value  # noqa: E402
from evidence_signing import verify_document_signature  # noqa: E402
from execution_evidence import EvidenceError, EvidenceWriter, latest_bundle, load_evidence_policy, read_jsonl, verify_bundle  # noqa: E402
from validate_capability_repair_evidence import evaluate as evaluate_capability_repair  # noqa: E402


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def run(cmd: list[str]) -> dict[str, Any]:
    proc = subprocess.run(cmd, text=True, capture_output=True)
    parsed: Any = None
    for text in (proc.stdout, proc.stderr):
        text = text.strip()
        if not text:
            continue
        try:
            parsed = json.loads(text)
            break
        except Exception:
            continue
    return {
        "command": cmd,
        "exitCode": proc.returncode,
        "status": "PASS" if proc.returncode == 0 else "FAIL",
        "result": parsed,
        "stdout": proc.stdout[-4000:],
        "stderr": proc.stderr[-4000:],
    }


def one(pattern: str, base: Path) -> Path | None:
    matches = sorted(base.glob(pattern))
    return matches[0] if len(matches) == 1 else None


def load_json(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def latest_gate_result(delivery: Path, revision: str | None, gate: str) -> dict[str, Any] | None:
    root = delivery / ".delivery" / "gate-results"
    candidates = []
    if revision:
        candidates.append(root / revision / f"{gate}.json")
    candidates.extend(sorted(root.glob(f"*/{gate}.json"), key=lambda p: p.stat().st_mtime, reverse=True))
    for path in candidates:
        if path.exists():
            data = load_json(path)
            if data is not None:
                return data
    return None


def validate_artifact_profile_runtime(run_root: Path, delivery: Path) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    state = load_json(delivery / ".delivery" / "state.json") or {}
    phase2 = state.get("phase2") or {}
    orchestration = load_json(run_root / ".agents" / "orchestration.json") or {}
    prototype_status = phase2.get("prototypeStatus") or orchestration.get("prototypeStatus")
    profile = phase2.get("artifactProfile") or orchestration.get("artifactProfile")
    prototype = one("*_Prototype.html", delivery)
    prototype_triggered = prototype is not None and prototype_status != "NOT_TRIGGERED" and profile not in {"PRD_ONLY", "EXTERNAL_UI_BOUNDARY"}

    if not prototype_triggered:
        for gate in ("U1", "U2"):
            result = latest_gate_result(delivery, phase2.get("revision"), gate)
            observed = (result or {}).get("result")
            ok = observed in {"NOT_APPLICABLE", "NOT_TRIGGERED"}
            checks.append({
                "checkId": f"FINAL.DELIVERY.{gate}.NOT_APPLICABLE",
                "status": "passed" if ok else "failed",
                "exitCode": 0 if ok else 2,
                "evidenceRefs": [str(delivery / ".delivery" / "gate-results")],
                "observed": observed or "missing",
                "expected": "NOT_APPLICABLE or NOT_TRIGGERED when Prototype is not triggered",
            })
        return checks

    runtime_files = sorted(
        [
            *(delivery / ".delivery" / "reviews").glob("**/runtime-result.json"),
            *(delivery / ".delivery").glob("prototype-runtime*.json"),
            *(run_root / ".agents" / "quality").glob("prototype-runtime*.json"),
        ],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not runtime_files:
        checks.append({
            "checkId": "FINAL.DELIVERY.RUNTIME.AUTHORITY",
            "status": "failed",
            "exitCode": 2,
            "evidenceRefs": [str(prototype)],
            "observed": "no prototype runtime evidence",
            "expected": "REAL_BROWSER evidence bound to the current Prototype hash",
        })
        return checks

    runtime_path = runtime_files[0]
    data = load_json(runtime_path) or {}
    diagnostics = data.get("consoleDiagnostics") or data.get("consoleErrors") or []
    page_errors = data.get("pageErrors") or []
    request_failures = data.get("requestFailures") or []
    prototype_hash = hashlib.sha256(prototype.read_bytes()).hexdigest()
    runtime_level = data.get("runtimeEvidenceLevel")
    execution_mode = data.get("executionMode")
    hash_matches = data.get("prototypeHash") == prototype_hash
    clean = not diagnostics and not page_errors and not request_failures
    authoritative = (
        data.get("status") == "PASS"
        and runtime_level == "REAL_BROWSER"
        and execution_mode == "real-browser"
        and hash_matches
        and clean
    )
    checks.append({
        "checkId": "FINAL.DELIVERY.RUNTIME.AUTHORITY",
        "status": "passed" if authoritative else "failed",
        "exitCode": 0 if authoritative else 2,
        "evidenceRefs": [str(runtime_path), str(prototype)],
        "observed": {
            "status": data.get("status"),
            "runtimeEvidenceLevel": runtime_level,
            "executionMode": execution_mode,
            "prototypeHashMatches": hash_matches,
            "consoleDiagnostics": len(diagnostics),
            "pageErrors": len(page_errors),
            "requestFailures": len(request_failures),
        },
        "expected": "PASS + REAL_BROWSER + real-browser + matching Prototype hash + zero runtime errors",
    })
    return checks


def run_evidence_only_gate(args: argparse.Namespace) -> int:
    run_root = args.run_root.expanduser().resolve()
    out_path = run_root / ".agents" / "final-gatekeeper.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_bundle = args.evidence_bundle.expanduser().resolve() if args.evidence_bundle else latest_bundle(run_root)
    checks: list[dict[str, Any]] = []
    errors: list[str] = []
    if evidence_bundle is None or not evidence_bundle.exists():
        result = {
            "schemaVersion": 1,
            "status": "FAIL",
            "mode": "EVIDENCE_ONLY",
            "releaseEligible": False,
            "m7ExitEligible": False,
            "runRoot": str(run_root),
            "requirementName": args.requirement_name,
            "checks": [{"checkId": "FINAL.EVIDENCE.BUNDLE", "status": "failed", "exitCode": 2, "evidenceRefs": [], "observed": "missing evidence bundle", "expected": "candidate evidence bundle"}],
            "errors": ["missing evidence bundle"],
            "checkedAt": now(),
        }
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    try:
        manifest = json.loads((evidence_bundle / "run-manifest.json").read_text(encoding="utf-8"))
        if manifest.get("status") == "SEALED":
            verification = verify_bundle(evidence_bundle)
            result = {
                "schemaVersion": 1,
                "status": "EVIDENCE_ONLY_READY" if verification.get("status") == "PASS" else "FAIL",
                "mode": "EVIDENCE_ONLY",
                "releaseEligible": False,
                "m7ExitEligible": False,
                "runRoot": str(run_root),
                "requirementName": args.requirement_name,
                "checks": [{"checkId": "FINAL.EVIDENCE.BUNDLE", "status": "passed" if verification.get("status") == "PASS" else "failed", "exitCode": 0 if verification.get("status") == "PASS" else 2, "evidenceRefs": [str(evidence_bundle)], "observed": verification, "expected": "SEALED evidence bundle with intact chain"}],
                "errors": verification.get("errors", []),
                "checkedAt": now(),
            }
        else:
            writer = EvidenceWriter(evidence_bundle)
            candidate = verify_bundle(evidence_bundle, require_sealed=False)
            checks.append({
                "checkId": "FINAL.EVIDENCE.BUNDLE",
                "status": "passed" if candidate.get("status") == "PASS" else "failed",
                "exitCode": 0 if candidate.get("status") == "PASS" else 2,
                "evidenceRefs": [str(evidence_bundle)],
                "observed": candidate,
                "expected": "candidate evidence bundle with intact event chain",
            })
            patches = read_jsonl(evidence_bundle / "patches.jsonl")
            reentry = read_jsonl(evidence_bundle / "reentry.jsonl")
            reentry_ok = not patches or (bool(reentry) and all(record.get("acceptedRevision") or record.get("targetRevision") for record in reentry))
            checks.append({
                "checkId": "FINAL.EVIDENCE.REENTRY",
                "status": "passed" if reentry_ok else "failed",
                "exitCode": 0 if reentry_ok else 2,
                "evidenceRefs": [str(evidence_bundle / "patches.jsonl"), str(evidence_bundle / "reentry.jsonl")],
                "observed": {"patchCount": len(patches), "reentryCount": len(reentry)},
                "expected": "every patched candidate has an accepted MAINLINE_REENTRY revision",
            })
            gate_status = "EVIDENCE_ONLY_READY" if all(item["status"] == "passed" for item in checks) else "FAIL"
            writer.record_final_gate({
                "status": gate_status,
                "mode": "EVIDENCE_ONLY",
                "releaseEligible": False,
                "m7ExitEligible": False,
                "runRoot": str(run_root),
                "requirementName": args.requirement_name,
                "checks": checks,
            })
            if gate_status != "EVIDENCE_ONLY_READY":
                result = {
                    "schemaVersion": 1,
                    "status": "FAIL",
                    "mode": "EVIDENCE_ONLY",
                    "releaseEligible": False,
                    "m7ExitEligible": False,
                    "runRoot": str(run_root),
                    "requirementName": args.requirement_name,
                    "checks": checks,
                    "errors": [item["checkId"] for item in checks if item["status"] != "passed"],
                    "checkedAt": now(),
                }
            else:
                if not args.reviewer_id or not args.reviewer_context_id or not args.review_rule_pack:
                    raise ValueError("--reviewer-id, --reviewer-context-id and --review-rule-pack are required for evidence-only gating")
                review_out = args.independent_evidence_review or (run_root / ".agents" / "reviews" / "independent-evidence-review.json")
                review_cmd = [
                    sys.executable, str(SCRIPTS / "independent_evidence_review.py"),
                    "--run-root", str(run_root), "--bundle", str(evidence_bundle),
                    "--rule-pack", str(args.review_rule_pack.expanduser().resolve()),
                    "--reviewer-id", args.reviewer_id,
                    "--reviewer-context-id", args.reviewer_context_id,
                    "--reviewer-authority-id", args.reviewer_authority_id or "audit",
                    "--role", args.review_role or "audit",
                    "--out", str(review_out.resolve()),
                ]
                if args.review_policy:
                    review_cmd.extend(["--policy", str(args.review_policy.expanduser().resolve())])
                if args.review_signing_key_id:
                    review_cmd.extend(["--signing-key-id", args.review_signing_key_id])
                if args.allow_missing_external:
                    review_cmd.append("--allow-missing-external")
                if args.require_external:
                    review_cmd.append("--require-external")
                review_run = run(review_cmd)
                review = load_json(review_out.resolve()) or {}
                review_errors = validate_schema_value(review, "evidence-review-report.schema.json")
                policy = load_evidence_policy(args.review_policy) if args.review_policy else load_evidence_policy()
                signing = policy.get("signing") or {}
                registry_text = str(signing.get("keyRegistry") or "")
                registry_path = Path(registry_text) if registry_text else None
                if registry_path and not registry_path.is_absolute():
                    registry_path = Path(__file__).resolve().parents[1] / registry_path
                review_signature_errors = verify_document_signature(review, registry_path) if review.get("signature") else ([] if not (signing.get("required") or args.review_signing_key_id or manifest.get("signingKeyId")) else ["review signature required but missing"])
                review_errors.extend(f"signature: {item}" for item in review_signature_errors)
                review_ok = (
                    not review_errors
                    and review.get("status") == "PASS"
                    and review.get("runId") == manifest.get("runId")
                    and review.get("bundlePath") == str(evidence_bundle)
                    and review.get("reviewerId") != manifest.get("executorId")
                    and review.get("candidateChainRoot") == verify_bundle(evidence_bundle, require_sealed=False).get("chainRoot")
                )
                checks.append({
                    "checkId": "FINAL.EVIDENCE.INDEPENDENT_REVIEW",
                    "status": "passed" if review_ok else "failed",
                    "exitCode": 0 if review_ok else 2,
                    "evidenceRefs": [str(review_out.resolve())],
                    "observed": {"reviewStatus": review.get("status"), "errors": review_errors[:10], "reviewRun": review_run.get("result")},
                    "expected": "PASS independent evidence review bound to the current candidate chain",
                })
                if review_ok:
                    review_hash = hashlib.sha256(review_out.resolve().read_bytes()).hexdigest()
                    sealed = writer.seal(review_binding={"reviewedChainRoot": review.get("candidateChainRoot"), "reviewReportSha256": review_hash})
                    checks.append({
                        "checkId": "FINAL.EVIDENCE.SEAL",
                        "status": "passed" if sealed.get("status") == "PASS" else "failed",
                        "exitCode": 0 if sealed.get("status") == "PASS" else 2,
                        "evidenceRefs": [str(evidence_bundle / "evidence-index.json")],
                        "observed": sealed,
                        "expected": "sealed signed evidence bundle with indexed review binding",
                    })
                else:
                    checks.append({"checkId": "FINAL.EVIDENCE.SEAL", "status": "failed", "exitCode": 2, "evidenceRefs": [str(evidence_bundle)], "observed": "independent review failed", "expected": "seal only after independent review passes"})
                result = {
                    "schemaVersion": 1,
                    "status": "EVIDENCE_ONLY_READY" if all(item["status"] == "passed" for item in checks) else "FAIL",
                    "mode": "EVIDENCE_ONLY",
                    "releaseEligible": False,
                    "m7ExitEligible": False,
                    "runRoot": str(run_root),
                    "requirementName": args.requirement_name,
                    "evidenceBundle": str(evidence_bundle),
                    "independentEvidenceReview": str(review_out.resolve()),
                    "checks": checks,
                    "errors": [],
                    "checkedAt": now(),
                }
    except (EvidenceError, OSError, ValueError, json.JSONDecodeError) as exc:
        result = {
            "schemaVersion": 1,
            "status": "FAIL",
            "mode": "EVIDENCE_ONLY",
            "releaseEligible": False,
            "m7ExitEligible": False,
            "runRoot": str(run_root),
            "requirementName": args.requirement_name,
            "checks": checks,
            "errors": [str(exc)],
            "checkedAt": now(),
        }
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") == "EVIDENCE_ONLY_READY" else 1



def external_parity_admission(path: Path | None, mode: str) -> dict[str, Any] | None:
    if mode == "off":
        return None
    report = load_json(path) if path and path.is_file() else None
    errors = validate_schema_value(report, "external-adapter-parity-report.schema.json") if report else ["EXTERNAL_PARITY_REPORT_MISSING"]
    status = report.get("status") if report else "MISSING"
    production_eligible = bool(report.get("productionEligible")) if report else False
    if mode == "gate":
        passed = not errors and status == "CONFIGURED_AND_VERIFIED" and production_eligible
        expected = "CONFIGURED_AND_VERIFIED external adapter with productionEligible=true"
    else:
        passed = not errors and status in {"CONFIGURED_AND_VERIFIED", "FIXTURE_VERIFIED"}
        expected = "CONFIGURED_AND_VERIFIED or FIXTURE_VERIFIED parity report"
    return {
        "checkId": "FINAL.EXTERNAL.ADAPTER_PARITY",
        "status": "passed" if passed else "failed",
        "evidenceRefs": [str(path) if path else "external-adapter-parity-report.json"],
        "observed": {
            "status": status,
            "productionEligible": production_eligible,
            "errors": errors[:10],
        },
        "expected": expected,
    }


def rule_pack_generation_binding(delivery: Path) -> dict[str, Any]:
    rule_pack_path = delivery / ".delivery" / "rule-pack.json"
    obligations_path = delivery / ".delivery" / "generation-obligations.json"
    errors: list[str] = []
    rule_pack = load_json(rule_pack_path) if rule_pack_path.is_file() else None
    obligations = load_json(obligations_path) if obligations_path.is_file() else None
    if rule_pack is None:
        errors.append("rule-pack.json missing")
    else:
        errors.extend(validate_schema_value(rule_pack, "rule-pack.schema.json"))
    if obligations is None:
        errors.append("generation-obligations.json missing")
    else:
        errors.extend(validate_schema_value(obligations, "generation-obligations.schema.json"))
    declarations_path = delivery / ".delivery" / "obligation-declarations.json"
    declarations = load_json(declarations_path) if declarations_path.is_file() else None
    if declarations is not None:
        errors.extend(validate_schema_value(declarations, "obligation-declarations.schema.json"))
        if obligations is not None and declarations.get("rulePackContentSha256") != obligations.get("rulePackContentSha256"):
            errors.append("declaration rulePackContentSha256 does not match generation obligations")
    if rule_pack is not None and obligations is not None:
        actual_file_sha = hashlib.sha256(rule_pack_path.read_bytes()).hexdigest()
        if obligations.get("rulePackFileSha256") != actual_file_sha:
            errors.append("generation obligations rulePackFileSha256 does not match current rule pack")
        if obligations.get("rulePackContentSha256") != rule_pack.get("contentSha256"):
            errors.append("generation obligations rulePackContentSha256 does not match rule pack content")
        if obligations.get("rulePackSource") != "RULE_PACK":
            errors.append("generation obligations were built from legacy policy pack")
        for item in obligations.get("obligations", []):
            rule_id = item.get("ruleId")
            source_rule = next((rule for rule in rule_pack.get("rules", []) if rule.get("ruleId") == rule_id), None)
            if source_rule is None:
                errors.append(f"obligation rule absent from rule pack: {rule_id}")
                continue
            if item.get("executionKind") != (source_rule.get("execution") or {}).get("kind"):
                errors.append(f"obligation executionKind drift: {rule_id}")
            if item.get("productionStatus") != source_rule.get("productionStatus"):
                errors.append(f"obligation productionStatus drift: {rule_id}")
    return {
        "checkId": "FINAL.DELIVERY.RULE_PACK_BINDING",
        "status": "passed" if not errors else "failed",
        "evidenceRefs": [str(rule_pack_path), str(obligations_path), str(declarations_path)],
        "observed": {
            "rulePackContentSha256": (rule_pack or {}).get("contentSha256"),
            "obligationRulePackContentSha256": (obligations or {}).get("rulePackContentSha256"),
            "declarationRulePackContentSha256": (declarations or {}).get("rulePackContentSha256"),
            "errors": errors[:20],
        },
        "expected": "generation obligations consume the current Rule Pack file and content hash",
    }


def agent_enforcement_admission(path: Path | None, mode: str) -> dict[str, Any] | None:
    if mode == "off":
        return None
    report = load_json(path) if path and path.is_file() else None
    errors = validate_schema_value(report, "agent-enforcement-report.schema.json") if report else ["AGENT_ENFORCEMENT_REPORT_MISSING"]
    if mode == "gate":
        passed = not errors and report.get("status") == "PASS" and report.get("productionEligible") is True
        expected = "PASS agent enforcement report with productionEligible=true"
    else:
        passed = not errors and report.get("status") in {"PASS", "PARTIAL"}
        expected = "PASS or PARTIAL agent enforcement report"
    return {
        "checkId": "FINAL.DELIVERY.AGENT_ENFORCEMENT",
        "status": "passed" if passed else "failed",
        "evidenceRefs": [str(path) if path else "agent-enforcement-report.json"],
        "observed": {
            "status": (report or {}).get("status"),
            "productionEligible": (report or {}).get("productionEligible"),
            "taskCount": (report or {}).get("taskCount"),
            "errors": errors[:10],
        },
        "expected": expected,
    }


def capability_repair_admission(package_evidence_path: Path, delivery: Path, mode: str) -> dict[str, Any] | None:
    if mode == "off":
        return None
    package = load_json(package_evidence_path) if package_evidence_path.is_file() else None
    errors: list[str] = []
    if package is None:
        errors.append("PACKAGE_EVIDENCE_MISSING")
    else:
        errors.extend(validate_schema_value(package, "delivery-package-evidence.schema.json"))
    rule_pack_path = delivery / ".delivery" / "rule-pack.json"
    report_value = (package or {}).get("capabilityRepairCyclePath")
    report_path = Path(report_value) if report_value else None
    evaluation = evaluate_capability_repair(report_path, rule_pack_path, mode)
    errors.extend(evaluation.get("errors") or [])
    if package is not None:
        if package.get("capabilityRepairCycleMode") != mode:
            errors.append("PACKAGE_CAPABILITY_REPAIR_MODE_MISMATCH")
        if package.get("capabilityRepairStatus") != evaluation.get("status"):
            errors.append("PACKAGE_CAPABILITY_REPAIR_STATUS_MISMATCH")
        if bool(package.get("capabilityRepairProductionEligible")) != bool(evaluation.get("productionEligible")):
            errors.append("PACKAGE_CAPABILITY_REPAIR_ELIGIBILITY_MISMATCH")
        if report_path and report_path.is_file():
            actual_sha = hashlib.sha256(report_path.read_bytes()).hexdigest()
            if package.get("capabilityRepairCycleSha256") != actual_sha:
                errors.append("PACKAGE_CAPABILITY_REPAIR_HASH_MISMATCH")
        if package.get("capabilityRepairRulePackContentSha256") != evaluation.get("rulePackContentSha256"):
            errors.append("PACKAGE_CAPABILITY_REPAIR_RULE_PACK_MISMATCH")
    if mode == "gate":
        passed = not errors and evaluation.get("status") == "PASS" and evaluation.get("productionEligible") is True
        expected = "PASS NO_REPAIR/AUTO_REPAIRED evidence bound to the current Rule Pack"
    else:
        passed = not errors and evaluation.get("status") in {"PASS", "WARN"}
        expected = "schema-valid PASS or advisory WARN capability repair evidence"
    return {
        "checkId": "FINAL.DELIVERY.CAPABILITY_REPAIR",
        "status": "passed" if passed else "failed",
        "evidenceRefs": [str(package_evidence_path), str(report_path) if report_path else "capability-repair-cycle.json"],
        "observed": {
            "mode": mode,
            "packageStatus": (package or {}).get("capabilityRepairStatus"),
            "reportStatus": evaluation.get("reportStatus"),
            "bindingStatus": evaluation.get("status"),
            "productionEligible": evaluation.get("productionEligible"),
            "errors": errors[:20],
        },
        "expected": expected,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--requirement-name", required=True)
    parser.add_argument("--skip-delivery", action="store_true")
    parser.add_argument("--skip-tech", action="store_true")
    parser.add_argument("--trust-kernel-run", type=Path, help="Require an M7.6-0 Trust Kernel READY decision before bundle finalization.")
    parser.add_argument("--allow-missing-trust-kernel", action="store_true", help="Legacy migration escape only; records an explicit waiver.")
    parser.add_argument("--submission-contract", type=Path, help="Require a CLOSED M7.6-B Submission Contract.")
    parser.add_argument("--submission-manifest", type=Path, help="Require the matching submission bundle manifest.")
    parser.add_argument("--allow-missing-submission-contract", action="store_true", help="Legacy migration escape only; records an explicit waiver.")
    parser.add_argument("--consumer-acceptance-report", type=Path, action="append", help="Consumer acceptance report for a real requirement. Repeat for at least two distinct real cases.")
    parser.add_argument("--allow-missing-consumer-acceptance", action="store_true", help="Legacy migration escape only; records an explicit waiver.")
    parser.add_argument("--evidence-bundle", type=Path, help="Sealed evidence bundle to validate and bind to this final gate result.")
    parser.add_argument("--require-evidence", action="store_true", default=True, help="Fail when no evidence bundle is available. This is the production default.")
    parser.add_argument("--allow-missing-evidence", action="store_true", help="Explicit fixture-only opt-out from the production evidence requirement.")
    parser.add_argument("--independent-evidence-review", type=Path, help="Independent Evidence Review report to bind to this final gate.")
    parser.add_argument("--require-independent-review", action="store_true", help="Require a PASS Independent Evidence Review report.")
    parser.add_argument("--evidence-only", action="store_true", help="Run evidence-level admission only; never sets releaseEligible=true.")
    parser.add_argument("--reviewer-id")
    parser.add_argument("--reviewer-context-id")
    parser.add_argument("--reviewer-authority-id", default="audit")
    parser.add_argument("--review-role", default="audit")
    parser.add_argument("--review-rule-pack", type=Path)
    parser.add_argument("--review-policy", type=Path)
    parser.add_argument("--review-signing-key-id")
    parser.add_argument("--allow-missing-external", action="store_true")
    parser.add_argument("--require-external", action="store_true")
    parser.add_argument("--spec-governance-report", type=Path)
    parser.add_argument("--spec-governance-mode", choices=["off", "advisory", "gate"], default="off")
    parser.add_argument("--external-parity-report", type=Path)
    parser.add_argument("--external-parity-mode", choices=["off", "advisory", "gate"], default="off")
    parser.add_argument("--agent-enforcement-report", type=Path)
    parser.add_argument("--agent-enforcement-mode", choices=["off", "advisory", "gate"], default="off")
    parser.add_argument("--capability-repair-mode", choices=["off", "advisory", "gate"], default="off")
    args = parser.parse_args()
    if args.allow_missing_evidence:
        args.require_evidence = False
    if args.evidence_only:
        return run_evidence_only_gate(args)

    run_root = args.run_root.expanduser().resolve()
    delivery = run_root / "01-delivery"
    tech = run_root / "02-tech-solution"
    out_path = run_root / ".agents" / "final-gatekeeper.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []

    def add(check_id: str, result: dict[str, Any], evidence: list[str]) -> None:
        checks.append({
            "checkId": check_id,
            "status": "passed" if result["status"] == "PASS" else "failed",
            "exitCode": result["exitCode"],
            "evidenceRefs": evidence,
            "observed": (result.get("result") or {}).get("status") if isinstance(result.get("result"), dict) else result["status"],
            "expected": "PASS",
        })

    if args.trust_kernel_run and args.trust_kernel_run.is_file():
        trust_data = load_json(args.trust_kernel_run) or {}
        trust_errors = validate_schema_value(trust_data, "trust-kernel-run.schema.json")
        trust_ready = not trust_errors and trust_data.get("status") == "READY"
        checks.append({
            "checkId": "FINAL.TRUST_KERNEL.BINDING",
            "status": "passed" if trust_ready else "failed",
            "evidenceRefs": [str(args.trust_kernel_run.resolve())],
            "observed": trust_data.get("status") if not trust_errors else trust_errors[:5],
            "expected": "READY and schema-valid trust-kernel run",
        })
    elif args.allow_missing_trust_kernel:
        checks.append({
            "checkId": "FINAL.TRUST_KERNEL.BINDING",
            "status": "failed",
            "evidenceRefs": [],
            "observed": "explicit legacy waiver; not production eligible",
            "expected": "READY trust-kernel run by default",
        })
    else:
        checks.append({
            "checkId": "FINAL.TRUST_KERNEL.BINDING",
            "status": "failed",
            "evidenceRefs": [],
            "observed": "missing trust-kernel run",
            "expected": "READY trust-kernel run by default",
        })

    if args.submission_contract and args.submission_manifest and args.submission_contract.is_file() and args.submission_manifest.is_file():
        result = run([
            sys.executable,
            str(SCRIPTS / "validate_submission_contract.py"),
            "--contract", str(args.submission_contract.resolve()),
            "--manifest", str(args.submission_manifest.resolve()),
            "--out", str(out_path.parent / "submission-readiness.json"),
        ])
        add("FINAL.SUBMISSION.CONTRACT", result, [str(args.submission_contract.resolve()), str(args.submission_manifest.resolve())])
    elif args.allow_missing_submission_contract:
        checks.append({
            "checkId": "FINAL.SUBMISSION.CONTRACT",
            "status": "failed",
            "evidenceRefs": [],
            "observed": "explicit legacy waiver; not production eligible",
            "expected": "CLOSED submission contract and manifest by default",
        })
    else:
        checks.append({
            "checkId": "FINAL.SUBMISSION.CONTRACT",
            "status": "failed",
            "evidenceRefs": [str(args.submission_contract) if args.submission_contract else "", str(args.submission_manifest) if args.submission_manifest else ""],
            "observed": "missing submission contract or bundle manifest",
            "expected": "CLOSED submission contract and manifest by default",
        })

    if args.consumer_acceptance_report:
        reports: list[dict[str, Any]] = []
        report_errors: list[str] = []
        for path in args.consumer_acceptance_report:
            data = load_json(path) or {}
            errors = validate_schema_value(data, "consumer-acceptance-report.schema.json")
            report_errors.extend(f"{path}: {item}" for item in errors)
            if not errors:
                reports.append(data)
        case_ids = {str(item.get("caseId") or "") for item in reports if item.get("caseId")}
        consumer_ready = (
            not report_errors
            and len(reports) >= 2
            and len(case_ids) >= 2
            and all(item.get("status") == "PASS" and item.get("caseClassification") == "REAL" and item.get("m7ExitEvidenceEligible") is True for item in reports)
        )
        checks.append({
            "checkId": "FINAL.CONSUMER.ACCEPTANCE",
            "status": "passed" if consumer_ready else "failed",
            "evidenceRefs": [str(path.resolve()) for path in args.consumer_acceptance_report],
            "observed": {"reports": len(reports), "distinctCaseIds": sorted(case_ids), "errors": report_errors[:10]},
            "expected": "at least two distinct REAL consumer acceptance reports with status PASS and m7ExitEvidenceEligible=true",
        })
    elif args.allow_missing_consumer_acceptance:
        checks.append({
            "checkId": "FINAL.CONSUMER.ACCEPTANCE",
            "status": "failed",
            "evidenceRefs": [],
            "observed": "explicit legacy waiver; not production eligible",
            "expected": "two distinct REAL consumer acceptance reports by default",
        })
    else:
        checks.append({
            "checkId": "FINAL.CONSUMER.ACCEPTANCE",
            "status": "failed",
            "evidenceRefs": [],
            "observed": "missing consumer acceptance reports",
            "expected": "two distinct REAL consumer acceptance reports by default",
        })

    if not args.skip_delivery:
        if not delivery.exists():
            add("FINAL.DELIVERY.PRESENT", {"status": "FAIL", "exitCode": 2, "result": None}, [str(delivery)])
        else:
            checks.extend(validate_artifact_profile_runtime(run_root, delivery))
            gate_files = sorted((delivery / ".delivery" / "gate-results").glob("*/*.json"))
            r = run([sys.executable, str(SCRIPTS / "gate_contract_validator.py"), "--json", *map(str, gate_files)])
            add("FINAL.DELIVERY.GATE_CONTRACT", r, [str(p) for p in gate_files])
            bundle_cmd = [sys.executable, str(SCRIPTS / "validate_delivery_bundle.py"), "--json", str(delivery)]
            if args.trust_kernel_run:
                bundle_cmd.extend(["--trust-kernel-run", str(args.trust_kernel_run.resolve())])
            r = run(bundle_cmd)
            add("FINAL.DELIVERY.BUNDLE", r, [str(delivery)])
            policy_lock = delivery / ".delivery" / "policy-lock.json"
            gate_dir = delivery / ".delivery" / "gate-results"
            revision = (load_json(delivery / ".delivery" / "final-seal.json") or {}).get("revision")
            configured_gate_dir = gate_dir / str(revision) if revision else gate_dir
            coverage_out = run_root / ".agents" / "gate-rule-coverage.json"
            if policy_lock.exists() and configured_gate_dir.exists():
                r = run([sys.executable, str(SCRIPTS / "validate_gate_rule_coverage.py"), "--policy-lock", str(policy_lock), "--gate-dir", str(configured_gate_dir), "--out", str(coverage_out)])
                add("FINAL.DELIVERY.RULE_COVERAGE", r, [str(policy_lock), str(configured_gate_dir), str(coverage_out)])
            else:
                checks.append({"checkId": "FINAL.DELIVERY.RULE_COVERAGE", "status": "failed", "evidenceRefs": [str(policy_lock), str(configured_gate_dir)], "observed": "policy lock or gate results missing", "expected": "all applicable gate rules are proven executed"})
            checks.append(rule_pack_generation_binding(delivery))
            capability_check = capability_repair_admission(run_root / ".agents" / "quality" / "package-evidence.json", delivery, args.capability_repair_mode)
            if capability_check is not None:
                checks.append(capability_check)
            readiness_out = run_root / ".agents" / "delivery-readiness.json"
            r = run([sys.executable, str(SCRIPTS / "verify_delivery_bundle_integrity.py"), "--bundle", str(delivery), "--out", str(readiness_out)])
            add("FINAL.DELIVERY.READINESS", r, [str(readiness_out)])
            prd = one("*_PRD_DELIVERY.md", delivery)
            overview = one("*_Overview.html", delivery)
            prototype = one("*_Prototype.html", delivery)
            manifest = one("*prototype-manifest.json", delivery)
            if prototype:
                if manifest:
                    cmd = [sys.executable, str(SCRIPTS / "validate_prototype_binding.py"), "--prototype", str(prototype), "--manifest", str(manifest), "--json"]
                    if prd:
                        cmd.extend(["--prd", str(prd)])
                    r = run(cmd)
                    add("FINAL.DELIVERY.PROTOTYPE_BINDING", r, [str(prototype), str(manifest)])
                else:
                    checks.append({"checkId": "FINAL.DELIVERY.PROTOTYPE_BINDING", "status": "failed", "evidenceRefs": [str(prototype)], "observed": "prototype-manifest.json missing", "expected": "stable PRD/Prototype/AC machine binding"})
            if prd and overview:
                cmd = [sys.executable, str(SCRIPTS / "validate_source_provenance.py"), "--json", str(delivery), "--prd", str(prd), "--overview", str(overview)]
                if prototype:
                    cmd += ["--prototype", str(prototype)]
                r = run(cmd)
                add("FINAL.DELIVERY.PROVENANCE", r, [str(p) for p in [prd, overview, prototype] if p])
            else:
                add("FINAL.DELIVERY.PROVENANCE", {"status": "FAIL", "exitCode": 2, "result": None}, [str(delivery)])
            if prd and prototype:
                r = run([sys.executable, str(SCRIPTS / "check_cross_artifact_contracts.py"), "--prd", str(prd), "--prototype", str(prototype), "--json"])
                add("FINAL.DELIVERY.CROSS_ARTIFACT", r, [str(prd), str(prototype)])
            elif prd:
                checks.append({"checkId": "FINAL.DELIVERY.CROSS_ARTIFACT", "status": "passed", "evidenceRefs": [str(prd)], "observed": "prototype not triggered", "expected": "PASS or not triggered"})
            else:
                add("FINAL.DELIVERY.CROSS_ARTIFACT", {"status": "FAIL", "exitCode": 2, "result": None}, [str(delivery)])

            if args.spec_governance_mode != "off":
                governance_path = args.spec_governance_report or (run_root / ".agents" / "quality" / "spec-governance.json")
                governance = load_json(governance_path) or {}
                governance_errors = validate_schema_value(governance, "spec-governance-report.schema.json") if governance else ["SPEC_GOVERNANCE_REPORT_MISSING"]
                if args.spec_governance_mode == "gate":
                    governance_ok = not governance_errors and governance.get("status") == "PASS" and governance.get("productionEligible") is True
                else:
                    governance_ok = not governance_errors and governance.get("status") in {"PASS", "WARN"}
                checks.append({
                    "checkId": "FINAL.DELIVERY.SPEC_GOVERNANCE",
                    "status": "passed" if governance_ok else "failed",
                    "evidenceRefs": [str(governance_path)],
                    "observed": {
                        "status": governance.get("status"),
                        "validationProfile": governance.get("validationProfile"),
                        "productionEligible": governance.get("productionEligible"),
                        "errors": governance_errors[:10],
                    },
                    "expected": "canonical production-eligible specification provenance in gate mode, or PASS/WARN in advisory mode",
                })

    parity_check = external_parity_admission(args.external_parity_report, args.external_parity_mode)
    if parity_check is not None:
        checks.append(parity_check)
    enforcement_check = agent_enforcement_admission(args.agent_enforcement_report, args.agent_enforcement_mode)
    if enforcement_check is not None:
        checks.append(enforcement_check)

    if not args.skip_tech:
        if not tech.exists():
            add("FINAL.TECH.PRESENT", {"status": "FAIL", "exitCode": 2, "result": None}, [str(tech)])
        else:
            r = run([sys.executable, str(SCRIPTS / "phase3.py"), "validate", "--run-root", str(run_root), "--requirement-name", args.requirement_name, "--require-ready"])
            add("FINAL.TECH.PHASE3", r, [str(tech)])

    domain_passed = bool(checks) and all(c["status"] == "passed" for c in checks)
    if domain_passed:
        orchestration = load_json(run_root / ".agents" / "orchestration.json") or {}
        if orchestration.get("status") == "READY" and orchestration.get("currentStage") == "READY":
            r = run([sys.executable, str(SCRIPTS / "orchestrate.py"), "validate", "--run-root", str(run_root)])
            add("FINAL.AGENT.REVIEW_CHAIN", r, [str(run_root / ".agents" / "orchestration.json")])
        else:
            r = run([sys.executable, str(SCRIPTS / "orchestrate.py"), "gatekeeper", "--run-root", str(run_root)])
            add("FINAL.AGENT.REVIEW_CHAIN", r, [str(run_root / ".agents" / "orchestration.json")])
    else:
        checks.append({
            "checkId": "FINAL.AGENT.REVIEW_CHAIN",
            "status": "failed",
            "exitCode": 2,
            "evidenceRefs": [str(run_root / ".agents" / "orchestration.json")],
            "observed": "skipped because domain gates failed",
            "expected": "run only after domain gates pass",
        })

    pre_evidence_passed = bool(checks) and all(c["status"] == "passed" for c in checks)
    evidence_bundle = args.evidence_bundle.expanduser().resolve() if args.evidence_bundle else latest_bundle(run_root)
    bundle_manifest: dict[str, Any] | None = None
    candidate_verification: dict[str, Any] | None = None
    writer: EvidenceWriter | None = None
    if evidence_bundle is None or not evidence_bundle.exists():
        if args.require_evidence:
            checks.append({
                "checkId": "FINAL.EVIDENCE.BUNDLE",
                "status": "failed",
                "exitCode": 2,
                "evidenceRefs": [str(evidence_bundle) if evidence_bundle else str(run_root / ".agents" / "evidence")],
                "observed": "missing evidence bundle",
                "expected": "candidate or sealed evidence bundle with intact hash chain",
            })
    else:
        try:
            bundle_manifest = json.loads((evidence_bundle / "run-manifest.json").read_text(encoding="utf-8"))
            if bundle_manifest.get("status") == "SEALED":
                candidate_verification = verify_bundle(evidence_bundle)
            else:
                writer = EvidenceWriter(evidence_bundle)
                final_gate_path = evidence_bundle / "final-gate.json"
                existing_gate = load_json(final_gate_path) or {}
                if existing_gate.get("status") not in {"PASS", "READY"}:
                    writer.record_final_gate({
                        "status": "PASS" if pre_evidence_passed else "FAIL",
                        "runRoot": str(run_root),
                        "requirementName": args.requirement_name,
                        "checks": checks,
                    })
                candidate_verification = verify_bundle(evidence_bundle, require_sealed=False)
            checks.append({
                "checkId": "FINAL.EVIDENCE.BUNDLE",
                "status": "passed" if candidate_verification.get("status") == "PASS" else "failed",
                "exitCode": 0 if candidate_verification.get("status") == "PASS" else 2,
                "evidenceRefs": [str(evidence_bundle)],
                "observed": {"status": candidate_verification.get("status"), "bundleStatus": candidate_verification.get("bundleStatus"), "eventCount": candidate_verification.get("eventCount"), "chainRoot": candidate_verification.get("chainRoot"), "errors": candidate_verification.get("errors", [])[:10]},
                "expected": "candidate or sealed evidence bundle with intact Finding-to-FinalGate hash chain",
            })
        except (EvidenceError, OSError, ValueError, json.JSONDecodeError) as exc:
            checks.append({
                "checkId": "FINAL.EVIDENCE.BUNDLE",
                "status": "failed",
                "exitCode": 2,
                "evidenceRefs": [str(evidence_bundle)],
                "observed": str(exc),
                "expected": "candidate or sealed evidence bundle with intact Finding-to-FinalGate hash chain",
            })
    if evidence_bundle and evidence_bundle.exists() and (evidence_bundle / "patches.jsonl").exists():
        patches = read_jsonl(evidence_bundle / "patches.jsonl")
        reentry_records = read_jsonl(evidence_bundle / "reentry.jsonl") if (evidence_bundle / "reentry.jsonl").exists() else []
        if not patches:
            reentry_ok = True
            reentry_observed = "no patched candidate"
        else:
            reentry_ok = bool(reentry_records) and all(
                (record.get("acceptedRevision") or record.get("targetRevision"))
                for record in reentry_records
            )
            reentry_observed = {"patchCount": len(patches), "reentryCount": len(reentry_records), "acceptedRevisions": [record.get("acceptedRevision") or record.get("targetRevision") for record in reentry_records]}
        checks.append({
            "checkId": "FINAL.EVIDENCE.REENTRY",
            "status": "passed" if reentry_ok else "failed",
            "exitCode": 0 if reentry_ok else 2,
            "evidenceRefs": [str(evidence_bundle / "patches.jsonl"), str(evidence_bundle / "reentry.jsonl")],
            "observed": reentry_observed,
            "expected": "every patched candidate has an accepted MAINLINE_REENTRY revision",
        })

    if args.independent_evidence_review or args.require_independent_review:
        review_path = args.independent_evidence_review.expanduser().resolve() if args.independent_evidence_review else None
        if review_path is None or not review_path.is_file():
            checks.append({
                "checkId": "FINAL.EVIDENCE.INDEPENDENT_REVIEW",
                "status": "failed",
                "exitCode": 2,
                "evidenceRefs": [str(review_path)] if review_path else [],
                "observed": "missing independent evidence review report",
                "expected": "PASS independent review bound to the current evidence chain",
            })
        else:
            review = load_json(review_path) or {}
            review_errors = validate_schema_value(review, "evidence-review-report.schema.json")
            policy = load_evidence_policy()
            signing = policy.get("signing") or {}
            registry_text = str(signing.get("keyRegistry") or "")
            registry_path = Path(registry_text) if registry_text else None
            if registry_path and not registry_path.is_absolute():
                registry_path = Path(__file__).resolve().parents[1] / registry_path
            signature_errors = verify_document_signature(review, registry_path) if review.get("signature") else ([] if not signing.get("required") else ["review signature required but missing"])
            review_errors.extend(f"signature: {item}" for item in signature_errors)
            expected_chain_root = candidate_verification.get("chainRoot") if candidate_verification else None
            review_ok = (
                not review_errors
                and review.get("status") == "PASS"
                and review.get("resultAuthority") == "EVIDENCE_REVIEW_ONLY"
                and review.get("releaseEligible") is False
                and bundle_manifest is not None
                and review.get("runId") == bundle_manifest.get("runId")
                and review.get("bundlePath") == str(evidence_bundle)
                and review.get("reviewerId") != bundle_manifest.get("executorId")
                and review.get("candidateChainRoot") == expected_chain_root
                and review.get("reviewedBundleStatus") == (candidate_verification or {}).get("bundleStatus")
            )
            checks.append({
                "checkId": "FINAL.EVIDENCE.INDEPENDENT_REVIEW",
                "status": "passed" if review_ok else "failed",
                "exitCode": 0 if review_ok else 2,
                "evidenceRefs": [str(review_path)],
                "observed": {
                    "status": review.get("status"),
                    "errors": review_errors[:10],
                    "reviewerId": review.get("reviewerId"),
                    "authorExecutorId": bundle_manifest.get("executorId") if bundle_manifest else None,
                    "reviewedChainRoot": review.get("candidateChainRoot"),
                    "currentChainRoot": expected_chain_root,
                    "reviewedBundleStatus": review.get("reviewedBundleStatus"),
                    "currentBundleStatus": (candidate_verification or {}).get("bundleStatus"),
                },
                "expected": "PASS independent review bound to the unchanged current evidence chain and a distinct reviewer",
            })

    if evidence_bundle and evidence_bundle.exists() and bundle_manifest and bundle_manifest.get("status") != "SEALED":
        ready_to_seal = bool(checks) and all(c["status"] == "passed" for c in checks)
        if ready_to_seal and writer is not None:
            try:
                sealed = writer.seal()
                checks.append({
                    "checkId": "FINAL.EVIDENCE.SEAL",
                    "status": "passed" if sealed.get("status") == "PASS" else "failed",
                    "exitCode": 0 if sealed.get("status") == "PASS" else 2,
                    "evidenceRefs": [str(evidence_bundle / "evidence-index.json")],
                    "observed": {"status": sealed.get("status"), "chainRoot": sealed.get("chainRoot"), "errors": sealed.get("errors", [])[:10]},
                    "expected": "sealed evidence bundle with intact file index",
                })
            except (EvidenceError, OSError, ValueError) as exc:
                checks.append({
                    "checkId": "FINAL.EVIDENCE.SEAL",
                    "status": "failed",
                    "exitCode": 2,
                    "evidenceRefs": [str(evidence_bundle)],
                    "observed": str(exc),
                    "expected": "sealed evidence bundle with intact file index",
                })
        else:
            checks.append({
                "checkId": "FINAL.EVIDENCE.SEAL",
                "status": "failed",
                "exitCode": 2,
                "evidenceRefs": [str(evidence_bundle)],
                "observed": "deferred until all gate checks and independent review pass",
                "expected": "seal only after all checks pass",
            })
    passed = bool(checks) and all(c["status"] == "passed" for c in checks)
    readiness_path = run_root / ".agents" / "delivery-readiness.json"
    readiness = json.loads(readiness_path.read_text(encoding="utf-8")) if readiness_path.exists() else {}
    result = {
        "schemaVersion": 1,
        "status": "READY" if passed else "FAIL",
        "runRoot": str(run_root),
        "requirementName": args.requirement_name,
        "contentReady": bool(readiness.get("contentReady")),
        "evidenceReady": bool(readiness.get("evidenceReady")),
        "bundleReady": bool(readiness.get("bundleReady")),
        "designReady": bool(readiness.get("designReady")),
        "checks": checks,
        "checkedAt": now(),
    }
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
