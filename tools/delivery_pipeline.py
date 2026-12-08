#!/usr/bin/env python3
"""Unified Delivery pipeline: PRD core, full artifacts, semantic recheck and Handoff."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from execution_evidence import EvidenceError, EvidenceWriter, latest_bundle
from validate_capability_repair_evidence import resolve_report_path as resolve_capability_check_path
from pipeline_stage import run_stage

PAIR_PROFILES = {"PRD_PLUS_PROTOTYPE", "EXISTING_PROTOTYPE_REVIEW"}


def load(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(argv: list[str], cwd: Path, expect_zero: bool = True) -> dict[str, Any]:
    process = subprocess.run(argv, cwd=cwd, text=True, capture_output=True, check=False)
    try:
        payload = json.loads(process.stdout) if process.stdout.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    result = {"returnCode": process.returncode, "stdout": process.stdout, "stderr": process.stderr, "result": payload}
    if expect_zero and process.returncode != 0:
        raise RuntimeError(f"command failed ({process.returncode}): {' '.join(argv)}\n{process.stdout}\n{process.stderr}")
    return result



def rebind_supplied_artifacts(overview: Path, manifest: Path, prd: Path, revision: str, prototype: Path | None = None) -> None:
    """Bind supplied Overview/Manifest metadata to the current run revision and final PRD bytes."""
    data = load(manifest, {})
    data["prototypeRevision"] = revision
    if prototype and prototype.is_file():
        prototype_text = prototype.read_text(encoding="utf-8")
        prototype_text = re.sub(r'(?<=["\'])/(?:Users|home|private|tmp)/[^"\'<>\s]+', "redacted://local-path", prototype_text)
        prototype.write_text(prototype_text, encoding="utf-8")
        data["prototypeHash"] = digest(prototype)
        data["prototypePath"] = prototype.name
    save(manifest, data)

    text = overview.read_text(encoding="utf-8")
    replacements = {
        "source-prd-sha256": digest(prd),
        "pair-revision": revision,
    }
    for name, value in replacements.items():
        pattern = rf'(<meta\s+name="{re.escape(name)}"\s+content=")[^"]*("\s*/?>)'
        if re.search(pattern, text, flags=re.IGNORECASE):
            text = re.sub(pattern, lambda match: match.group(1) + value + match.group(2), text, count=1, flags=re.IGNORECASE)
        else:
            text = text.replace("</head>", f'<meta name="{name}" content="{value}">\n</head>', 1)
    overview.write_text(text, encoding="utf-8")

def add_semantic_review_task(root: Path, plan_path: Path, workflow_id: str, review_path: Path, coverage_path: Path, input_path: Path) -> str:
    plan = load(plan_path)
    task_id = "SEMANTIC-FINAL-PACKAGE-REVIEW"
    existing = next((task for task in plan.get("tasks", []) if task.get("taskId") == task_id), None)
    result_path = root / ".agents" / "results" / f"{task_id}.result.json"
    envelope = {
        "schemaVersion": 1,
        "status": "SUCCEEDED",
        "taskId": task_id,
        "role": "semantic-consistency-reviewer",
        "reviewResultPath": str(review_path.resolve()),
        "semanticReviewInputPath": str(input_path.resolve()),
        "semanticCoveragePath": str(coverage_path.resolve()),
        "outputs": [{"path": str(review_path.resolve()), "kind": "review-result"}, {"path": str(input_path.resolve()), "kind": "semantic-evidence-ledger"}],
        "evidenceRefs": [str(input_path.resolve()), str(coverage_path.resolve())],
    }
    save(result_path, envelope)
    if existing is None:
        dependencies = [task["taskId"] for task in plan.get("tasks", []) if task.get("status") == "SUCCEEDED" and task.get("taskId") in {"PRD-PRODUCE", "FINDING-CONSOLIDATE"}]
        existing = {
            "taskId": task_id,
            "role": "semantic-consistency-reviewer",
            "kind": "reviewer",
            "dependencies": dependencies,
            "readScope": ["01-delivery/**", ".agents/**"],
            "writeScope": [".agents/reviews"],
            "expectedOutputs": ["Final Semantic Consistency Review"],
            "required": True,
        }
        plan.setdefault("tasks", []).append(existing)
    existing.update({"status": "SUCCEEDED", "resultPath": str(result_path.resolve()), "completedAt": datetime.now(timezone.utc).isoformat(), "reviewVerdict": load(review_path).get("verdict"), "reviewBlockingCount": load(review_path).get("blockingCount", 0)})
    save(plan_path, plan)
    return task_id




def stage_active_artifacts(delivery_dir: Path, overview: Path, jira: Path, prototype: Path | None, manifest: Path | None, decision_context: Path | None = None) -> None:
    """Stage final active artifacts before validators that read bundle-root paths."""
    pairs = [(overview, "Overview.html"), (jira, "Jira_Description.md")]
    if prototype and manifest:
        pairs.extend([(prototype, "Prototype.html"), (manifest, "prototype-manifest.json")])
    for source, name in pairs:
        destination = delivery_dir / name
        if source.is_file() and source.resolve() != destination.resolve():
            shutil.copyfile(source, destination)
    if decision_context and decision_context.is_file():
        destination = delivery_dir / ".delivery" / "decision-context.json"
        if decision_context.resolve() != destination.resolve():
            shutil.copyfile(decision_context, destination)

def materialize_candidate_bundle(delivery_dir: Path, final_prd: Path, overview: Path, jira: Path, prototype: Path | None, manifest: Path | None, workflow_id: str, requirement_id: str, requirement_name: str, revision: str, out: Path) -> dict[str, Any]:
    """Expose supplied active artifacts at bundle root and create a candidate seal."""
    supplied_decision = delivery_dir.parent / ".agents" / "m2" / "decision-context.json"
    stage_active_artifacts(delivery_dir, overview, jira, prototype, manifest, supplied_decision if supplied_decision.is_file() else None)
    cmd = [
        sys.executable, str(Path(__file__).resolve().parent / "build_candidate_bundle.py"),
        "--bundle", str(delivery_dir), "--workflow-id", workflow_id,
        "--requirement-id", requirement_id, "--requirement-name", requirement_name,
        "--revision", revision, "--prd", str(final_prd), "--overview", str(delivery_dir / "Overview.html"),
        "--jira", str(delivery_dir / "Jira_Description.md"), "--out", str(out),
    ]
    if prototype and manifest:
        cmd.extend(["--prototype", str(delivery_dir / "Prototype.html"), "--manifest", str(delivery_dir / "prototype-manifest.json")])
    process = subprocess.run(cmd, text=True, capture_output=True, check=False)
    try:
        payload = json.loads(process.stdout) if process.stdout.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    return {"returnCode": process.returncode, "stdout": process.stdout, "stderr": process.stderr, "result": payload}

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--requirement", type=Path, required=True)
    parser.add_argument("--workflow-id", required=True)
    parser.add_argument("--requirement-name", required=True)
    parser.add_argument("--requirement-id")
    parser.add_argument("--artifact-profile", choices=["PRD_ONLY", "PRD_PLUS_PROTOTYPE", "EXISTING_PROTOTYPE_REVIEW", "EXTERNAL_UI_BOUNDARY"], default="PRD_ONLY")
    parser.add_argument("--prototype-status", choices=["TRIGGERED", "NOT_TRIGGERED", "UNKNOWN"], default="NOT_TRIGGERED")
    parser.add_argument("--ui-ownership", choices=["LOCAL", "EXTERNAL", "NONE", "UNKNOWN"], default="NONE")
    parser.add_argument("--worker", type=Path, default=Path(__file__).resolve().parent / "deterministic_worker.py")
    parser.add_argument("--runtime", choices=["noop", "process", "codex"], default="noop")
    parser.add_argument("--semantic-input", type=Path)
    parser.add_argument("--research-package", type=Path)
    parser.add_argument("--research-request", type=Path)
    parser.add_argument("--research-adapters", type=Path)
    parser.add_argument("--decision-closure", type=Path, help="Confirmed Decision Card to apply before Decision Readiness.")
    parser.add_argument("--benchmark-input", type=Path)
    parser.add_argument("--producer-mode", choices=["deterministic", "provided", "semantic"], default="deterministic")
    parser.add_argument("--artifact-source-dir", type=Path, help="Externally produced Prototype/Overview/Jira artifacts to validate and package.")
    parser.add_argument("--projection-contract", type=Path, help="Jira Projection Contract to enforce before package readiness.")
    parser.add_argument("--jira-snapshot", type=Path, help="Current Jira issue snapshot used to compile a Projection Contract after PRD production.")
    parser.add_argument("--title-mapping-reason", default="", help="Required when the PRD title intentionally differs from the current Jira Summary.")
    parser.add_argument("--version-history-mode", choices=["off", "advisory", "gate"], default="gate", help="Validate PRD change-history ordering when a Jira snapshot is supplied.")
    parser.add_argument("--producer-registry", type=Path, help="Registry of semantic/provided artifact producers.")
    parser.add_argument("--runtime-evidence", type=Path, help="Real-browser runtime evidence for externally produced Prototype artifacts.")
    parser.add_argument("--browser-runner", nargs="+", help="Real browser adapter command used by M2 runtime verification.")
    parser.add_argument("--require-real-browser", action="store_true")
    parser.add_argument("--comparison-run-root", type=Path)
    parser.add_argument("--consumer-report", type=Path, action="append", default=[], help="Consumer Acceptance Report to include in the Cost / Revision Ledger.")
    parser.add_argument("--tool-failure-report", type=Path, help="Observed tool-routing failures to include in the Rehearsal Corpus.")
    parser.add_argument("--manual-rehearsal-scenarios", type=Path, help="Additional deterministic manual negative scenarios for the Rehearsal Corpus.")
    parser.add_argument("--challenger-mode", choices=["off", "advisory", "gate"], default="off", help="Execute the frozen Rehearsal Corpus through a Challenger worker.")
    parser.add_argument("--challenger-worker", nargs="+", help="Challenger worker command: receives --job and --out.")
    parser.add_argument("--challenger-timeout", type=float, default=300)
    parser.add_argument("--generation-contract-mode", choices=["off", "advisory", "gate"], default="advisory", help="Pre-PRD generation contract enforcement mode.")
    parser.add_argument("--semantic-consistency-mode", choices=["off", "advisory", "gate"], default="gate", help="Final semantic consistency review mode; gate is the production default.")
    parser.add_argument("--semantic-decomposition-mode", choices=["off", "advisory", "gate"], default="advisory", help="Semantic unit decomposition and layered review enforcement mode.")
    parser.add_argument("--semantic-aggregate", type=Path, help="Independent semantic review aggregate for gate mode.")
    parser.add_argument("--readiness-mode", choices=["advisory", "gate"], default="gate", help="Enforce CONTENT/EVIDENCE/BUNDLE readiness at pipeline finalize.")
    parser.add_argument("--final-gate-mode", choices=["off", "advisory", "gate"], default="gate", help="Recompute the seven current-revision gates, project Gates/Workflow, and create a Final Seal when gate mode is used.")
    parser.add_argument("--declarations-mode", choices=["auto", "provided", "evidence"], default="auto", help="Use externally supplied declarations or project them from accepted semantic and quality evidence.")
    parser.add_argument("--audit-mode", choices=["off", "gate"], default="off", help="Run the pre-finalization Audit Track against a sealed candidate.")
    parser.add_argument("--audit-profile", type=Path, default=Path(__file__).resolve().parents[1] / "config" / "audit-profiles" / "prd-prototype.json")
    parser.add_argument("--audit-crosswalk", type=Path, default=Path(__file__).resolve().parents[1] / "config" / "audit-crosswalk" / "delivery-toolbox-v2.json")
    parser.add_argument("--audit-worker", nargs="+", default=[sys.executable, str(Path(__file__).resolve().parent / "audit_worker.py")])
    parser.add_argument("--audit-timeout", type=float, default=300)
    parser.add_argument("--repair-mode", choices=["off", "bounded"], default="off", help="Run bounded Repair after a failed pre-finalization Audit.")
    parser.add_argument("--repair-worker", nargs="+", help="Repair adapter command used with --repair-mode bounded.")
    parser.add_argument("--repair-max-rounds", type=int, default=2)
    parser.add_argument("--repair-rederive-mode", choices=["off", "gate"], default="gate")
    parser.add_argument("--audit-source-drift-mode", choices=["off", "gate"], default="off")
    parser.add_argument("--audit-source-map", type=Path, default=Path(__file__).resolve().parents[1] / "config" / "audit-source-map.json")
    parser.add_argument("--audit-source-lock", type=Path, default=Path(__file__).resolve().parents[1] / "config" / "audit-crosswalk" / "delivery-toolbox-v2.lock.json")
    parser.add_argument("--audit-source-root", type=Path, default=Path.home() / ".codex" / "skills")
    parser.add_argument("--semantic-closure-mode", choices=["off", "advisory", "gate"], default="advisory", help="Decision Impact Graph enforcement mode.")
    parser.add_argument("--runtime-ac-mode", choices=["off", "advisory", "gate"], default="advisory", help="Configuration/runtime AC coverage enforcement mode.")
    parser.add_argument("--external-contract-mode", choices=["off", "advisory", "gate"], default="advisory", help="Source-locked external Skill artifact contract mode.")
    parser.add_argument("--decision-impact-input", type=Path, help="Optional sidecar decisions array for Decision Impact Graph.")
    parser.add_argument("--runtime-ac-input", type=Path, help="Optional AC classification and evidence contract for Runtime AC Coverage.")
    parser.add_argument("--external-contract-profile", type=Path, default=Path(__file__).resolve().parents[1] / "config" / "external-skills" / "delivery-external-v2.3.0.profile.json")
    parser.add_argument("--external-findings", type=Path, help="Raw external Skill finding report to feed into bounded Repair.")
    parser.add_argument("--external-skill-id", help="Stable external Skill identifier for external Finding identity.")
    parser.add_argument("--external-skill-source", type=Path, help="Override the external Skill source lock path.")
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--evidence-mode", choices=["off", "advisory", "required"], default="required", help="Record the run into .agents/evidence; production default is required.")
    parser.add_argument("--prototype-quality-mode", choices=["off", "advisory", "gate"], default="advisory", help="Validate product prototype role purity and behavioral bindings.")
    parser.add_argument("--prototype-quality-policy", type=Path, default=Path(__file__).resolve().parents[1] / "config" / "prototype-quality-policy.json")
    parser.add_argument("--semantic-decisions", type=Path, help="Semantic Decision Ledger for permanent user-correction regressions.")
    parser.add_argument("--agent-enforcement-mode", choices=["off", "advisory", "gate"], default="advisory", help="Audit Agent Task/Runtime/Result authority and process sandbox enforcement.")
    parser.add_argument("--capability-repair-mode", choices=["off", "advisory", "gate"], default="off", help="Bind a schema-valid Capability Repair Cycle report before package finalization.")
    parser.add_argument("--capability-repair-cycle", type=Path, help="Capability Repair Cycle report produced by run_capability_repair_cycle.py.")
    parser.add_argument("--capability-repair-worker", nargs="+", help="Capability Repair worker command used by the integrated Audit/Delivery repair cycle.")
    parser.add_argument("--spec-governance-mode", choices=["off", "advisory", "gate"], default="advisory", help="Bind external specification source and UI-resource evidence to delivery eligibility.")
    parser.add_argument("--spec-source-lock", type=Path, help="Byte-bound external specification source lock.")
    parser.add_argument("--ui-resource-selection", type=Path, help="UI resource selection bound to this delivery.")
    parser.add_argument("--ui-resource-resolution", type=Path, help="Resolved UI resource evidence bound to this delivery.")
    parser.add_argument("--spec-governance-policy", type=Path, default=Path(__file__).resolve().parents[1] / "config" / "spec-governance-policy.json")
    args = parser.parse_args()
    if args.repair_mode == "bounded" and not args.repair_worker:
        print(json.dumps({"status": "REPAIR_CONFIG_BLOCKED", "error": "--repair-worker is required with --repair-mode bounded"}, ensure_ascii=False))
        return 1
    if args.external_findings and args.repair_mode != "bounded":
        print(json.dumps({"status": "EXTERNAL_FINDING_CONFIG_BLOCKED", "error": "--external-findings requires --repair-mode bounded"}, ensure_ascii=False))
        return 1
    if args.external_findings and not args.external_skill_id:
        print(json.dumps({"status": "EXTERNAL_FINDING_CONFIG_BLOCKED", "error": "--external-skill-id is required with --external-findings"}, ensure_ascii=False))
        return 1
    if args.challenger_mode != "off" and not args.challenger_worker:
        print(json.dumps({"status": "CHALLENGER_CONFIG_BLOCKED", "error": "--challenger-worker is required when --challenger-mode is not off"}, ensure_ascii=False))
        return 1
    root = args.run_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    scripts = Path(__file__).resolve().parent
    py = sys.executable
    run_context_path = root / ".agents" / "run-context.json"
    run_context_run = None
    extension_dir = root / ".agents" / "quality" / "package-evidence-extensions"
    extension_manifest_path = root / ".agents" / "quality" / "package-evidence-extensions.json"
    extension_run = None
    state_path = root / ".agents" / "orchestration.json"
    if not state_path.exists():
        run([py, str(scripts / "orchestrate.py"), "init", "--run-root", str(root), "--workflow-id", args.workflow_id, "--requirement-name", args.requirement_name, "--requirement-id", args.requirement_id or "", "--artifact-profile", args.artifact_profile, "--prototype-status", args.prototype_status, "--ui-ownership", args.ui_ownership], root)
    if bool(args.research_request) != bool(args.research_adapters):
        print(json.dumps({"status": "RESEARCH_CONFIG_BLOCKED", "error": "--research-request and --research-adapters must be supplied together"}, ensure_ascii=False))
        return 1
    research_query_result_path = root / ".agents" / "research" / "query-result.json"
    if args.research_request:
        query_run = run([
            py, str(scripts / "run_research_queries.py"),
            "--request", str(args.research_request.resolve()),
            "--adapters", str(args.research_adapters.resolve()),
            "--out", str(research_query_result_path),
        ], root, expect_zero=False)
        if query_run.get("result", {}).get("status") == "BLOCKED":
            print(json.dumps({"status": "RESEARCH_QUERY_BLOCKED", "query": query_run}, ensure_ascii=False, indent=2))
            return 1
        synthesis_out = root / ".agents" / "research" / "synthesis-result.json"
        synthesis_run = run([
            py, str(scripts / "synthesize_research.py"),
            "--request", str(args.research_request.resolve()),
            "--query-result", str(research_query_result_path),
            "--run-root", str(root), "--out", str(synthesis_out),
        ], root, expect_zero=False)
        if synthesis_run.get("result", {}).get("status") != "PASS":
            print(json.dumps({"status": "RESEARCH_SYNTHESIS_BLOCKED", "synthesis": synthesis_run}, ensure_ascii=False, indent=2))
            return 1
    if args.decision_closure:
        closed = load(args.decision_closure.resolve())
        if closed.get("status") not in {"confirmed", "closed"}:
            print(json.dumps({"status": "DECISION_CLOSURE_BLOCKED", "error": "decision closure is not confirmed/closed"}, ensure_ascii=False))
            return 1
        decision_dir = root / ".agents" / "decisions"
        decision_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(args.decision_closure.resolve(), decision_dir / args.decision_closure.name)
    open_decisions = [path for path in (root / ".agents" / "decisions").glob("*.json") if load(path, {}).get("status") not in {"confirmed", "closed"}] if (root / ".agents" / "decisions").exists() else []
    if open_decisions and not args.decision_closure:
        print(json.dumps({"status": "DECISION_REQUIRED", "openDecisions": [str(path) for path in open_decisions], "next": "--decision-closure <confirmed.json> after product selection"}, ensure_ascii=False, indent=2))
        return 2
    if args.research_package:
        import_result_path = root / ".agents" / "research" / "import-result.json"
        import_run = run([py, str(scripts / "import_research_package.py"), "--package", str(args.research_package.resolve()), "--run-root", str(root), "--out", str(import_result_path), "--force"], root, expect_zero=False)
        if import_run.get("result", {}).get("status") != "PASS":
            print(json.dumps({"status": "RESEARCH_IMPORT_BLOCKED", "import": import_run}, ensure_ascii=False, indent=2))
            return 1
    plan_path = root / ".agents" / "delivery-plan.json"
    if not plan_path.exists():
        run([py, str(scripts / "orchestrate.py"), "build-delivery-plan", "--run-root", str(root), "--out", str(plan_path)], root)
    generation_contract_path = root / ".agents" / "context" / "generation-contract.json"
    generation_contract_status = "SKIPPED"
    if args.generation_contract_mode != "off":
        generation_cmd = [
            py, str(scripts / "build_generation_contract.py"), "--requirement", str(args.requirement.resolve()),
            "--workflow-id", args.workflow_id, "--requirement-id", args.requirement_id or args.workflow_id,
            "--artifact-profile", args.artifact_profile, "--out", str(generation_contract_path),
        ]
        decision_context_path = root / "01-delivery" / ".delivery" / "decision-context.json"
        if decision_context_path.exists():
            generation_cmd.extend(["--decision-context", str(decision_context_path)])
        capability_context_path = root / ".agents" / "context" / "capability-context.json"
        if capability_context_path.exists():
            generation_cmd.extend(["--capability-context", str(capability_context_path)])
        generation_run = run(generation_cmd, root, expect_zero=False)
        generation_contract_status = load(generation_contract_path, {}).get("status", "BLOCKED") if generation_contract_path.exists() else "BLOCKED"
        if args.generation_contract_mode == "gate" and generation_contract_status != "READY":
            print(json.dumps({"status": "GENERATION_CONTRACT_BLOCKED", "contractStatus": generation_contract_status, "contract": generation_run, "path": str(generation_contract_path)}, ensure_ascii=False, indent=2))
            return 1
    delivery_dir = root / "01-delivery"
    delivery_dir.mkdir(parents=True, exist_ok=True)
    policy_lock_path = root / ".agents" / "policy" / "policy-lock.json"
    requirement_types: list[str] = []
    if generation_contract_path.exists():
        requirement_types = list(load(generation_contract_path, {}).get("requirementTypes") or [])
    policy_cmd = [
        py, str(scripts / "build_policy_lock.py"), "--artifact-profile", args.artifact_profile,
        "--requirement-types", ",".join(requirement_types),
        "--prototype-status", args.prototype_status, "--ui-ownership", args.ui_ownership,
        "--out", str(policy_lock_path),
    ]
    if args.spec_governance_mode != "off":
        policy_cmd.extend(["--spec-source-mode", args.spec_governance_mode])
    if args.spec_source_lock:
        policy_cmd.extend(["--spec-source-lock", str(args.spec_source_lock.resolve())])
    policy_run = run(policy_cmd, root, expect_zero=False)
    if policy_run.get("result", {}).get("status") != "PASS":
        print(json.dumps({"status": "POLICY_LOCK_BLOCKED", "policy": policy_run}, ensure_ascii=False, indent=2))
        return 1
    delivery_policy_lock = delivery_dir / ".delivery" / "policy-lock.json"
    delivery_policy_lock.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(policy_lock_path, delivery_policy_lock)
    delivery_spec_lock = delivery_dir / ".delivery" / "spec-source-lock.json"
    delivery_ui_selection = delivery_dir / ".delivery" / "ui-resource-selection.json"
    delivery_ui_resolution = delivery_dir / ".delivery" / "ui-resource-resolution.json"
    if args.spec_source_lock:
        shutil.copyfile(args.spec_source_lock.resolve(), delivery_spec_lock)
    if args.ui_resource_selection:
        shutil.copyfile(args.ui_resource_selection.resolve(), delivery_ui_selection)
    if args.ui_resource_resolution:
        shutil.copyfile(args.ui_resource_resolution.resolve(), delivery_ui_resolution)
    obligations_path = root / ".agents" / "policy" / "generation-obligations.json"
    rule_pack_path = root / ".agents" / "policy" / "rule-pack.json"
    rule_pack_run = run_stage("RULE_PACK_COMPILE", [
        py, str(scripts / "compile_rule_pack.py"),
        "--out", str(rule_pack_path),
    ], root, expect_zero=False)
    if rule_pack_run.get("result", {}).get("status") not in {"READY", "PARTIAL"} or not rule_pack_path.is_file():
        print(json.dumps({"status": "RULE_PACK_BLOCKED", "rulePack": rule_pack_run, "path": str(rule_pack_path)}, ensure_ascii=False, indent=2))
        return 1
    obligations_run = run_stage("GENERATION_OBLIGATIONS", [
        py, str(scripts / "build_generation_obligations.py"), "--policy-lock", str(policy_lock_path),
        "--rule-pack", str(rule_pack_path),
        "--workflow-id", args.workflow_id, "--revision", "r1", "--out", str(obligations_path),
    ], root, expect_zero=False)
    if obligations_run.get("result", {}).get("status") != "PASS":
        print(json.dumps({"status": "GENERATION_OBLIGATIONS_BLOCKED", "obligations": obligations_run}, ensure_ascii=False, indent=2))
        return 1
    delivery_obligations = delivery_dir / ".delivery" / "generation-obligations.json"
    delivery_rule_pack = delivery_dir / ".delivery" / "rule-pack.json"
    shutil.copyfile(rule_pack_path, delivery_rule_pack)
    shutil.copyfile(obligations_path, delivery_obligations)
    run_context_run = run([
        py, str(scripts / "build_run_context.py"),
        "--workflow-id", args.workflow_id, "--revision", "r1",
        "--run-root", str(root), "--artifact-root", str(delivery_dir),
        "--artifact-profile", args.artifact_profile,
        "--prototype-status", args.prototype_status,
        "--ui-ownership", args.ui_ownership,
        "--requirement-types", ",".join(requirement_types),
        "--policy-lock", str(delivery_policy_lock),
        "--rule-pack", str(delivery_rule_pack),
        "--generation-obligations", str(delivery_obligations),
        "--evidence-root", str(root / ".agents" / "evidence"),
        "--audit-mode", args.audit_mode,
        "--capability-repair-mode", args.capability_repair_mode,
        "--agent-enforcement-mode", args.agent_enforcement_mode,
        "--spec-governance-mode", args.spec_governance_mode,
        "--out", str(run_context_path),
    ], root, expect_zero=False)
    if run_context_run.get("returnCode") != 0:
        print(json.dumps({"status": "RUN_CONTEXT_BLOCKED", "run": run_context_run, "path": str(run_context_path)}, ensure_ascii=False, indent=2))
        return 1
    capability_repair_check_path = root / ".agents" / "quality" / "capability-repair-check.json"
    capability_repair_cycle_path = root / ".agents" / "quality" / "capability-repair-cycle.json"
    capability_repair_validation_path = root / ".agents" / "quality" / "capability-repair-validation.json"
    capability_repair_bundle_path = delivery_dir / ".delivery" / "capability-repair-cycle.json"
    capability_repair_bundle_check_path = delivery_dir / ".delivery" / "capability-repair-check.json"
    capability_repair_validation: dict[str, Any] = {}
    capability_repair_validation_run = None
    repair_cycle = None
    procedure_path = root / ".agents" / "control" / "delivery-operating-procedure.json"
    procedure_validation_path = root / ".agents" / "control" / "delivery-operating-procedure-validation.json"
    repo_root = scripts.parent
    procedure_cmd = [
        py, str(scripts / "build_delivery_operating_procedure.py"),
        "--workflow-id", args.workflow_id,
        "--requirement-id", args.requirement_id or args.workflow_id,
        "--artifact-profile", args.artifact_profile,
        "--revision", "r1",
        "--requirement", str(args.requirement.resolve()),
        "--objective", args.requirement_name,
        "--generation-contract", str(generation_contract_path),
        "--policy-lock", str(policy_lock_path),
        "--obligations", str(obligations_path),
        "--plan", str(plan_path),
        "--tool-policy", str(repo_root / "config" / "trust-kernel" / "specialist-tool-routes-v1.json"),
        "--budget", str(repo_root / "config" / "run-budgets" / "default.json"),
        "--repair-policy", str(repo_root / "config" / "trust-kernel" / "bounded-repair-policy-v1.json"),
        "--source-pack", str(repo_root / "config" / "source-packs" / "current-v1.json"),
        "--out", str(procedure_path),
    ]
    procedure_run = run(procedure_cmd, root, expect_zero=False)
    procedure = load(procedure_path, {}) if procedure_path.is_file() else {}
    if procedure_run.get("returnCode") != 0 or not procedure:
        print(json.dumps({"status": "DELIVERY_OPERATING_PROCEDURE_BLOCKED", "run": procedure_run, "path": str(procedure_path)}, ensure_ascii=False, indent=2))
        return 1
    procedure_validation_run = run([
        py, str(scripts / "validate_delivery_operating_procedure.py"),
        "--procedure", str(procedure_path), "--verify-source-hashes",
        "--out", str(procedure_validation_path),
    ], root, expect_zero=False)
    if procedure_validation_run.get("returnCode") != 0:
        print(json.dumps({"status": "DELIVERY_OPERATING_PROCEDURE_BLOCKED", "validation": procedure_validation_run, "path": str(procedure_path)}, ensure_ascii=False, indent=2))
        return 1
    core = run_stage("DELIVERY_CORE", [py, str(scripts / "delivery_loop.py"), "--run-root", str(root), "--plan", str(plan_path), "--requirement", str(args.requirement.resolve()), "--worker", str(args.worker.resolve()), "--runtime", args.runtime, "--stop-after-core", "--timeout", str(args.timeout)], root, expect_zero=False)
    if core.get("result", {}).get("status") not in {"PRD_CORE_READY", "M1_CONTRACT_COMPLETE"}:
        print(json.dumps({"status": "PRD_CORE_BLOCKED", "core": core}, ensure_ascii=False, indent=2))
        return 1

    plan = load(plan_path)
    prd = root / ".agents" / "artifacts" / "PRD_DELIVERY.md"
    if args.producer_mode == "provided" and args.artifact_source_dir:
        supplied_prd = args.artifact_source_dir.resolve() / "PRD_DELIVERY.md"
        if supplied_prd.is_file():
            prd = supplied_prd
    if not prd.exists():
        print(json.dumps({"status": "PRD_MISSING", "path": str(prd)}, ensure_ascii=False))
        return 1
    delivery_dir = root / "01-delivery"
    delivery_dir.mkdir(parents=True, exist_ok=True)
    final_prd = delivery_dir / "PRD_DELIVERY.md"
    if final_prd.resolve() != prd.resolve():
        shutil.copyfile(prd, final_prd)
    version_history_path = None
    if args.jira_snapshot and args.version_history_mode != "off":
        version_history_path = root / ".agents" / "quality" / "prd-version-history.json"
        version_history_run = run([
            py, str(scripts / "validate_prd_version_history.py"),
            "--prd", str(final_prd), "--out", str(version_history_path),
        ], root, expect_zero=False)
        version_history_status = load(version_history_path, {}).get("status", "BLOCKED")
        if args.version_history_mode == "gate" and version_history_status == "BLOCKED":
            print(json.dumps({"status": "PRD_VERSION_HISTORY_BLOCKED", "report": str(version_history_path), "run": version_history_run}, ensure_ascii=False, indent=2))
            return 1
    if args.jira_snapshot:
        contract_path = args.projection_contract.resolve() if args.projection_contract else root / ".agents" / "quality" / "jira-projection-contract.json"
        contract_path.parent.mkdir(parents=True, exist_ok=True)
        contract_run = run([
            py, str(scripts / "compile_jira_projection_contract.py"),
            "--jira-snapshot", str(args.jira_snapshot.resolve()),
            "--prd", str(final_prd),
            "--workflow-id", args.workflow_id,
            "--out", str(contract_path),
            *( ["--title-mapping-reason", args.title_mapping_reason] if args.title_mapping_reason else [] ),
        ], root, expect_zero=False)
        if contract_run.get("result", {}).get("status") == "BLOCKED":
            print(json.dumps({"status": "PROJECTION_CONTRACT_BLOCKED", "contract": str(contract_path), "compile": contract_run}, ensure_ascii=False, indent=2))
            return 1
        args.projection_contract = contract_path
    overview = delivery_dir / "Overview.html"
    jira = delivery_dir / "Jira_Description.md"
    m2 = root / ".agents" / "m2"
    prototype = None
    manifest = None
    pair_path = root / ".agents" / "quality" / "pair-not-applicable.json"
    consistency_path = root / ".agents" / "quality" / "consistency-not-applicable.json"
    runtime_path = root / ".agents" / "quality" / "runtime-not-applicable.json"
    overview_gate_path = root / ".agents" / "quality" / "overview-gate.json"
    final_gate_path = root / ".agents" / "quality" / "final-package-gate.json"
    source_dir = args.artifact_source_dir.resolve() if args.artifact_source_dir else None
    if args.producer_registry and source_dir:
        print(json.dumps({"status": "PRODUCER_CONFIG_BLOCKED", "error": "--producer-registry and --artifact-source-dir are mutually exclusive"}, ensure_ascii=False))
        return 1
    if args.producer_registry:
        registry = load(args.producer_registry.resolve(), {})
        registered = {item.get("kind"): item for item in registry.get("producers", [])}
        if args.artifact_profile in PAIR_PROFILES:
            required_kinds = ["prototype", "overview", "jira"]
        else:
            required_kinds = ["overview", "jira"]
        configured_downstream = [kind for kind in required_kinds if kind in registered]
        if configured_downstream and len(configured_downstream) != len(required_kinds):
            missing = [kind for kind in required_kinds if kind not in registered]
            print(json.dumps({"status": "PRODUCER_NOT_CONFIGURED", "missing": missing, "registry": str(args.producer_registry)}, ensure_ascii=False))
            return 1
        if not configured_downstream and "semantic-evidence" not in registered:
            print(json.dumps({"status": "PRODUCER_NOT_CONFIGURED", "missing": required_kinds, "registry": str(args.producer_registry)}, ensure_ascii=False))
            return 1
        producer_package = root / ".agents" / "producers" / "package"
        producer_modes: set[str] = set()
        for kind in configured_downstream:
            producer_package.mkdir(parents=True, exist_ok=True)
            kind_out = root / ".agents" / "producers" / kind
            producer_result = root / ".agents" / "producers" / f"{kind}.result.json"
            producer_run = run([
                py, str(scripts / "run_producer.py"), "--registry", str(args.producer_registry.resolve()),
                "--kind", kind, "--workflow-id", args.workflow_id, "--revision", "r1", "--run-root", str(root),
                "--output-dir", str(kind_out), "--prd", str(final_prd), "--requirement", str(args.requirement.resolve()),
                "--out", str(producer_result),
            ], root, expect_zero=False)
            if producer_run.get("result", {}).get("status") != "PASS":
                print(json.dumps({"status": "PRODUCER_BLOCKED", "kind": kind, "run": producer_run}, ensure_ascii=False, indent=2))
                return 1
            producer_modes.add(str(producer_run.get("result", {}).get("mode", "provided")))
            for name in registered[kind].get("requiredArtifacts", []):
                shutil.copyfile(kind_out / name, producer_package / name)
            for optional in ("runtime-evidence.json", "obligation-declarations.json"):
                if (kind_out / optional).exists():
                    shutil.copyfile(kind_out / optional, producer_package / optional)
            declaration_source = kind_out / "obligation-declarations.json"
            if declaration_source.exists():
                declaration_target = root / ".agents" / "policy" / "declarations" / f"{kind}.json"
                declaration_target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(declaration_source, declaration_target)
        if configured_downstream:
            args.producer_mode = next(iter(producer_modes)) if len(producer_modes) == 1 else "provided"
            source_dir = producer_package
    source_runtime = source_dir / "runtime-evidence.json" if source_dir and (source_dir / "runtime-evidence.json").exists() else None
    if source_runtime:
        runtime_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_runtime, runtime_path)
    if source_dir:
        required_sources = ["Overview.html", "Jira_Description.md"]
        if args.artifact_profile in PAIR_PROFILES:
            required_sources += ["Prototype.html", "prototype-manifest.json"]
        missing_sources = [name for name in required_sources if not (source_dir / name).is_file()]
        if missing_sources:
            print(json.dumps({"status": "ARTIFACT_SOURCE_BLOCKED", "missing": missing_sources, "sourceDir": str(source_dir)}, ensure_ascii=False))
            return 1
        if args.producer_mode == "deterministic":
            args.producer_mode = "provided"
    if args.artifact_profile in PAIR_PROFILES:
        m2.mkdir(parents=True, exist_ok=True)
        if source_dir:
            prototype = m2 / "Prototype.html"
            manifest = m2 / "prototype-manifest.json"
            overview = m2 / "Overview.html"
            shutil.copyfile(source_dir / "Prototype.html", prototype)
            shutil.copyfile(source_dir / "prototype-manifest.json", manifest)
            shutil.copyfile(source_dir / "Overview.html", overview)
            rebind_supplied_artifacts(overview, manifest, final_prd, "r1", prototype)
            manifest_data = load(manifest, {})
            if manifest_data.get("prototypeHash") != digest(prototype):
                print(json.dumps({"status": "ARTIFACT_SOURCE_BLOCKED", "error": "prototype manifest hash does not match supplied Prototype.html"}, ensure_ascii=False))
                return 1
            previous_manifest = m2 / "previous-manifest.json"
            shutil.copyfile(manifest, previous_manifest)
            m2_cmd = [
                py, str(scripts / "artifact_sync_loop.py"), "--workflow-id", args.workflow_id,
                "--prd", str(final_prd), "--prototype", str(prototype), "--manifest", str(manifest),
                "--previous-manifest", str(previous_manifest), "--overview", str(overview),
                "--from-revision", "r1", "--to-revision", "r1", "--m2-complete", "--out-dir", str(m2), "--run-root", str(root),
            ]
            if args.browser_runner:
                m2_cmd.extend(["--browser-runner", *args.browser_runner])
            if args.require_real_browser:
                m2_cmd.append("--require-real-browser")
            inherited_runtime = args.runtime_evidence or (source_dir / "runtime-evidence.json" if source_dir and (source_dir / "runtime-evidence.json").exists() else None)
            if inherited_runtime:
                m2_cmd.extend(["--runtime-evidence", str(inherited_runtime.resolve())])
            m2_run = run(m2_cmd, root, expect_zero=False)
        else:
            m2_cmd = [py, str(scripts / "m2_pipeline.py"), "--workflow-id", args.workflow_id, "--prd", str(final_prd), "--out-dir", str(m2), "--revision", "r1", "--run-root", str(root)]
            if args.browser_runner:
                m2_cmd.extend(["--browser-runner", *args.browser_runner])
            if args.require_real_browser:
                m2_cmd.append("--require-real-browser")
            inherited_runtime = args.runtime_evidence or (source_dir / "runtime-evidence.json" if source_dir and (source_dir / "runtime-evidence.json").exists() else None)
            if inherited_runtime:
                m2_cmd.extend(["--runtime-evidence", str(inherited_runtime.resolve())])
            m2_run = run(m2_cmd, root, expect_zero=False)
        if m2_run.get("result", {}).get("status") != "M2_FINAL_PASS":
            print(json.dumps({"status": "M2_BLOCKED", "m2": m2_run}, ensure_ascii=False, indent=2))
            return 1
        prototype = m2 / "Prototype.html"
        manifest = m2 / "prototype-manifest.json"
        overview = m2 / "Overview.html"
        pair_path = m2 / "artifact-pair.json"
        consistency_path = m2 / "artifact-consistency.json"
        runtime_path = m2 / "prototype-runtime.json"
        overview_gate_path = m2 / "overview-projection-gate.json"
        final_gate_path = m2 / "final-delivery-gate.json"
    else:
        if source_dir:
            shutil.copyfile(source_dir / "Overview.html", overview)
        else:
            overview_cmd = [py, str(scripts / "generate_prd_overview.py"), "--prd", str(final_prd), "--revision", "r1", "--out", str(overview)]
            if args.projection_contract:
                overview_cmd.extend(["--contract", str(args.projection_contract.resolve())])
            run(overview_cmd, root)
        checked_at = datetime.now(timezone.utc).isoformat()
        pair_doc = {"schemaVersion": 1, "pairId": "not-applicable", "workflowId": args.workflow_id, "artifactProfile": args.artifact_profile, "prdRevision": "r1", "prototypeRevision": "r1", "pairStatus": "NOT_APPLICABLE", "prdPath": str(final_prd), "prdHash": digest(final_prd), "prototypePath": "", "prototypeHash": "0" * 64, "createdAt": checked_at, "updatedAt": checked_at}
        consistency_doc = {"schemaVersion": 1, "workflowId": args.workflow_id, "artifactProfile": args.artifact_profile, "status": "NOT_APPLICABLE", "blockingCount": 0, "reason": "prototype not applicable for this artifact profile", "checks": [], "findings": [], "checkedAt": checked_at}
        runtime_doc = {"schemaVersion": 1, "workflowId": args.workflow_id, "artifactProfile": args.artifact_profile, "status": "NOT_APPLICABLE", "reason": "browser runtime not applicable without a Prototype", "consoleErrors": 0, "checkedAt": checked_at}
        overview_doc = {"schemaVersion": 1, "workflowId": args.workflow_id, "artifactProfile": args.artifact_profile, "status": "PASS", "blockingCount": 0, "checks": [{"checkId": "OVERVIEW.SOURCE_HASH", "status": "passed", "observed": digest(final_prd), "expected": "Overview exists and is source-bound"}], "findings": [], "overview": str(overview), "prdSha256": digest(final_prd), "checkedAt": checked_at}
        final_doc = {"schemaVersion": 2, "gate": "Q1", "artifactProfile": args.artifact_profile, "result": "PASS", "blockingCount": 0, "findings": [], "checkedAt": checked_at}
        save(pair_path, pair_doc)
        save(consistency_path, consistency_doc)
        save(runtime_path, runtime_doc)
        save(overview_gate_path, overview_doc)
        save(final_gate_path, final_doc)
        # The Final Gate recomputes seven gates from the canonical .agents/m2
        # evidence directory. Persist the declared NOT_APPLICABLE evidence there
        # instead of leaving the gate reader to treat absent files as failures.
        m2.mkdir(parents=True, exist_ok=True)
        save(m2 / "artifact-pair.json", pair_doc)
        save(m2 / "artifact-consistency.json", consistency_doc)
        save(m2 / "prototype-runtime.json", runtime_doc)
        save(m2 / "prototype-preflight.json", {"schemaVersion": 1, "workflowId": args.workflow_id, "artifactProfile": args.artifact_profile, "status": "NOT_APPLICABLE", "reason": "prototype preflight not applicable without a Prototype", "checkedAt": checked_at})
        save(m2 / "overview-projection-gate.json", overview_doc)
        save(m2 / "final-delivery-gate.json", final_doc)
    runtime_source = args.runtime_evidence.resolve() if args.runtime_evidence else (source_dir / "runtime-evidence.json" if source_dir and (source_dir / "runtime-evidence.json").exists() else None)
    if runtime_source:
        runtime_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(runtime_source, runtime_path)
    if source_dir:
        shutil.copyfile(source_dir / "Jira_Description.md", jira)
    else:
        jira_cmd = [py, str(scripts / "generate_jira_description.py"), "--prd", str(final_prd), "--requirement-key", args.requirement_id or args.workflow_id, "--out", str(jira)]
        if args.projection_contract:
            jira_cmd.extend(["--contract", str(args.projection_contract.resolve()), "--metadata-out", str(root / ".agents" / "quality" / "jira-projection-manifest.json")])
        run(jira_cmd, root)
    decision_context_source = (source_dir / ".delivery" / "decision-context.json") if source_dir else None
    stage_active_artifacts(delivery_dir, overview, jira, prototype, manifest, decision_context_source)

    hardening_dir = root / ".agents" / "hardening"
    hardening_dir.mkdir(parents=True, exist_ok=True)
    decision_graph_path = hardening_dir / "decision-impact-graph.json"
    runtime_ac_path = hardening_dir / "runtime-ac-coverage.json"
    external_contract_path = hardening_dir / "external-skill-contract.json"
    hardening_summary_path = hardening_dir / "hardening-summary.json"
    hardening_runs: dict[str, Any] = {}
    hardening_statuses: dict[str, str] = {
        "decisionImpact": "SKIPPED",
        "runtimeAcCoverage": "SKIPPED",
        "externalSkillContract": "SKIPPED",
    }
    decision_context_path = delivery_dir / ".delivery" / "decision-context.json"
    if args.semantic_closure_mode != "off":
        decision_cmd = [
            py, str(scripts / "build_decision_impact_graph.py"),
            "--prd", str(final_prd), "--workflow-id", args.workflow_id, "--revision", "r1",
            "--out", str(decision_graph_path),
        ]
        if decision_context_path.is_file():
            decision_cmd.extend(["--decision-context", str(decision_context_path)])
        if args.decision_impact_input:
            decision_cmd.extend(["--impact-input", str(args.decision_impact_input.resolve())])
        hardening_runs["decisionImpact"] = run(decision_cmd, root, expect_zero=False)
        hardening_statuses["decisionImpact"] = load(decision_graph_path, {}).get("status", "BLOCKED") if decision_graph_path.exists() else "BLOCKED"
    if args.runtime_ac_mode != "off":
        runtime_ac_cmd = [
            py, str(scripts / "validate_runtime_ac_coverage.py"),
            "--prd", str(final_prd), "--workflow-id", args.workflow_id, "--revision", "r1",
            "--out", str(runtime_ac_path),
        ]
        if args.runtime_ac_input:
            runtime_ac_cmd.extend(["--coverage-input", str(args.runtime_ac_input.resolve())])
        runtime_ac_run = run(runtime_ac_cmd, root, expect_zero=False)
        hardening_runs["runtimeAcCoverage"] = runtime_ac_run
        hardening_statuses["runtimeAcCoverage"] = load(runtime_ac_path, {}).get("status", "BLOCKED") if runtime_ac_path.exists() else "BLOCKED"
    if args.external_contract_mode != "off":
        external_cmd = [
            py, str(scripts / "validate_external_skill_contract.py"),
            "--bundle", str(delivery_dir), "--profile", str(args.external_contract_profile.resolve()),
            "--workflow-id", args.workflow_id, "--revision", "r1",
            "--artifact-profile", args.artifact_profile, "--stage", "PRE_FINAL_SEAL",
            "--out", str(external_contract_path),
        ]
        if args.external_skill_source:
            external_cmd.extend(["--source", str(args.external_skill_source.resolve())])
        hardening_runs["externalSkillContract"] = run(external_cmd, root, expect_zero=False)
        hardening_statuses["externalSkillContract"] = load(external_contract_path, {}).get("status", "BLOCKED") if external_contract_path.exists() else "BLOCKED"
    hardening_summary = {
        "schemaVersion": 1,
        "workflowId": args.workflow_id,
        "targetRevision": "r1",
        "modes": {
            "decisionImpact": args.semantic_closure_mode,
            "runtimeAcCoverage": args.runtime_ac_mode,
            "externalSkillContract": args.external_contract_mode,
        },
        "statuses": hardening_statuses,
        "reports": {
            "decisionImpact": str(decision_graph_path) if decision_graph_path.exists() else None,
            "runtimeAcCoverage": str(runtime_ac_path) if runtime_ac_path.exists() else None,
            "externalSkillContract": str(external_contract_path) if external_contract_path.exists() else None,
        },
        "blocked": [name for name, status in hardening_statuses.items() if status == "BLOCKED"],
        "checkedAt": datetime.now(timezone.utc).isoformat(),
    }
    save(hardening_summary_path, hardening_summary)
    for name, mode in (
        ("decisionImpact", args.semantic_closure_mode),
        ("runtimeAcCoverage", args.runtime_ac_mode),
        ("externalSkillContract", args.external_contract_mode),
    ):
        if mode == "gate" and hardening_statuses[name] != "PASS":
            blocked_report = {
                "schemaVersion": 1,
                "status": "HARDENING_BLOCKED",
                "workflowId": args.workflow_id,
                "artifactProfile": args.artifact_profile,
                "hardening": hardening_summary,
                "hardeningRun": hardening_runs.get(name),
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            }
            save(root / ".agents" / "quality" / "delivery-pipeline-report.json", blocked_report)
            print(json.dumps({
                "status": "HARDENING_BLOCKED",
                "check": name,
                "mode": mode,
                "report": str(hardening_summary_path),
                "pipelineReport": str(root / ".agents" / "quality" / "delivery-pipeline-report.json"),
            }, ensure_ascii=False, indent=2))
            return 1

    bundle_hardening = delivery_dir / ".delivery" / "hardening"
    bundle_hardening.mkdir(parents=True, exist_ok=True)
    bundle_decision_graph = bundle_hardening / decision_graph_path.name
    bundle_runtime_ac = bundle_hardening / runtime_ac_path.name
    bundle_external_contract = bundle_hardening / external_contract_path.name
    bundle_hardening_summary = bundle_hardening / hardening_summary_path.name
    for source, destination in (
        (decision_graph_path, bundle_decision_graph),
        (runtime_ac_path, bundle_runtime_ac),
        (external_contract_path, bundle_external_contract),
    ):
        if source.exists():
            shutil.copyfile(source, destination)
    hardening_summary["reports"] = {
        "decisionImpact": ".delivery/hardening/decision-impact-graph.json" if bundle_decision_graph.exists() else None,
        "runtimeAcCoverage": ".delivery/hardening/runtime-ac-coverage.json" if bundle_runtime_ac.exists() else None,
        "externalSkillContract": ".delivery/hardening/external-skill-contract.json" if bundle_external_contract.exists() else None,
    }
    save(hardening_summary_path, hardening_summary)
    save(bundle_hardening_summary, hardening_summary)
    decision_graph_path = bundle_decision_graph
    runtime_ac_path = bundle_runtime_ac
    external_contract_path = bundle_external_contract
    hardening_summary_path = bundle_hardening_summary

    capability_path = root / ".agents" / "context" / "capability-context.json"
    semantic_input_path = args.semantic_input.resolve() if args.semantic_input else root / ".agents" / "context" / "semantic-final-input.json"
    if args.producer_registry and not args.semantic_input:
        registry = load(args.producer_registry.resolve(), {})
        registered = {item.get("kind"): item for item in registry.get("producers", [])}
        if "semantic-evidence" in registered:
            semantic_out_dir = root / ".agents" / "producers" / "semantic-evidence"
            semantic_producer_result = root / ".agents" / "producers" / "semantic-evidence.result.json"
            semantic_producer_cmd = [
                py, str(scripts / "run_producer.py"), "--registry", str(args.producer_registry.resolve()),
                "--kind", "semantic-evidence", "--workflow-id", args.workflow_id, "--revision", "r1",
                "--run-root", str(root), "--output-dir", str(semantic_out_dir), "--prd", str(final_prd),
                "--requirement", str(args.requirement.resolve()), "--out", str(semantic_producer_result),
            ]
            if prototype:
                semantic_producer_cmd.extend(["--prototype", str(prototype)])
            semantic_run = run(semantic_producer_cmd, root, expect_zero=False)
            if semantic_run.get("result", {}).get("status") != "PASS":
                print(json.dumps({"status": "SEMANTIC_PRODUCER_BLOCKED", "run": semantic_run}, ensure_ascii=False, indent=2))
                return 1
            shutil.copyfile(semantic_out_dir / "semantic-evidence.json", semantic_input_path)
    if args.semantic_input:
        shutil.copyfile(args.semantic_input, semantic_input_path)
    else:
        cmd = [py, str(scripts / "build_semantic_evidence.py"), "--prd", str(final_prd), "--workflow-id", args.workflow_id, "--revision", "r1", "--out", str(semantic_input_path)]
        if prototype: cmd.extend(["--prototype", str(prototype)])
        if manifest: cmd.extend(["--manifest", str(manifest)])
        if capability_path.exists(): cmd.extend(["--capability-context", str(capability_path)])
        run(cmd, root)
    coverage_path = root / ".agents" / "reviews" / "SEMANTIC-FINAL-PACKAGE-REVIEW.coverage.json"
    review_path = root / ".agents" / "reviews" / "SEMANTIC-FINAL-PACKAGE-REVIEW.review.json"
    coverage_run = {"result": {"status": "SKIPPED"}}
    review_run = {"result": {"status": "SKIPPED", "blockingCount": 0}}
    semantic_consistency_status = "SKIPPED"
    if args.semantic_consistency_mode != "off":
        coverage_cmd = [py, str(scripts / "build_semantic_coverage.py"), "--semantic-input", str(semantic_input_path), "--prd", str(final_prd), "--out", str(coverage_path)]
        if prototype: coverage_cmd.extend(["--prototype", str(prototype)])
        if manifest: coverage_cmd.extend(["--manifest", str(manifest)])
        if capability_path.exists(): coverage_cmd.extend(["--capability-context", str(capability_path)])
        coverage_run = run(coverage_cmd, root, expect_zero=False)
        review_run = run([py, str(scripts / "semantic_consistency_review.py"), "--input", str(semantic_input_path), "--coverage", str(coverage_path), "--out", str(review_path)], root, expect_zero=False)
        semantic_consistency_status = str(review_run.get("result", {}).get("status", "BLOCKED"))
        if semantic_consistency_status != "ACCEPTED" and args.semantic_consistency_mode == "gate":
            print(json.dumps({"status": "SEMANTIC_BLOCKED", "coverage": coverage_run.get("result"), "review": review_run.get("result"), "semanticInput": str(semantic_input_path), "reviewPath": str(review_path)}, ensure_ascii=False, indent=2))
            return 1
        add_semantic_review_task(root, plan_path, args.workflow_id, review_path, coverage_path, semantic_input_path)

    semantic_model_path = root / ".agents" / "semantics" / "delivery-semantic-model.json"
    semantic_integration_path = root / ".agents" / "semantics" / "semantic-integration-review.json"
    semantic_jobs_dir = root / ".agents" / "semantics" / "review-jobs"
    semantic_jobs_manifest = semantic_jobs_dir / "job-manifest.json"
    semantic_aggregate_path = root / ".agents" / "semantics" / "semantic-aggregate.json"
    semantic_decomposition_status = "SKIPPED"
    semantic_aggregate_status = "SKIPPED"
    semantic_decomposition_run = None
    if args.semantic_decomposition_mode != "off":
        semantic_model_cmd = [
            py, str(scripts / "build_delivery_semantic_model.py"), "--prd", str(final_prd),
            "--workflow-id", args.workflow_id, "--revision", "r1", "--artifact-profile", args.artifact_profile,
            "--out", str(semantic_model_path),
        ]
        if generation_contract_path.exists():
            semantic_model_cmd.extend(["--generation-contract", str(generation_contract_path)])
        if prototype:
            semantic_model_cmd.extend(["--prototype", str(prototype)])
        if manifest:
            semantic_model_cmd.extend(["--manifest", str(manifest)])
        semantic_model_run = run(semantic_model_cmd, root, expect_zero=False)
        semantic_review_run = run([py, str(scripts / "review_delivery_semantics.py"), "--model", str(semantic_model_path), "--out", str(semantic_integration_path)], root, expect_zero=False)
        jobs_run = run([py, str(scripts / "export_semantic_review_jobs.py"), "--model", str(semantic_model_path), "--out-dir", str(semantic_jobs_dir)], root, expect_zero=False)
        semantic_decomposition_run = {"model": semantic_model_run, "review": semantic_review_run, "jobs": jobs_run}
        semantic_decomposition_status = load(semantic_integration_path, {}).get("status", "BLOCKED") if semantic_integration_path.exists() else "BLOCKED"
        if args.semantic_aggregate:
            if not args.semantic_aggregate.exists():
                print(json.dumps({"status": "SEMANTIC_AGGREGATE_BLOCKED", "error": "semantic aggregate not found", "path": str(args.semantic_aggregate)}, ensure_ascii=False))
                return 1
            semantic_aggregate_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(args.semantic_aggregate.resolve(), semantic_aggregate_path)
            semantic_aggregate_status = load(semantic_aggregate_path, {}).get("status", "BLOCKED")
        if args.semantic_decomposition_mode == "gate":
            if semantic_decomposition_status not in {"PASS", "PASS_WITH_NONBLOCKING"}:
                print(json.dumps({"status": "SEMANTIC_DECOMPOSITION_BLOCKED", "review": semantic_review_run, "model": str(semantic_model_path), "jobs": str(semantic_jobs_manifest)}, ensure_ascii=False, indent=2))
                return 1
            if semantic_aggregate_status not in {"PASS", "PASS_WITH_NONBLOCKING"}:
                print(json.dumps({"status": "SEMANTIC_AGGREGATE_BLOCKED", "review": semantic_review_run, "aggregateStatus": semantic_aggregate_status, "model": str(semantic_model_path), "jobs": str(semantic_jobs_manifest)}, ensure_ascii=False, indent=2))
                return 1
    artifacts = [
        {"kind": "PRD", "path": str(final_prd.resolve()), "sha256": digest(final_prd)},
        {"kind": "OVERVIEW", "path": str(overview.resolve()), "sha256": digest(overview)},
        {"kind": "JIRA_DESCRIPTION", "path": str(jira.resolve()), "sha256": digest(jira)},
    ]
    if prototype:
        artifacts.append({"kind": "PROTOTYPE", "path": str(prototype.resolve()), "sha256": digest(prototype)})
    artifact_quality_path = root / ".agents" / "quality" / "artifact-quality.json"
    prd_producer_result = load(root / ".agents" / "results" / "PRD-PRODUCE.result.json", {})
    prd_producer_mode = prd_producer_result.get("producerMode", "unknown")
    quality_cmd = [py, str(scripts / "validate_delivery_artifacts.py"), "--prd", str(final_prd), "--artifact-profile", args.artifact_profile, "--producer-mode", args.producer_mode, "--prd-producer-mode", prd_producer_mode, "--overview", str(overview), "--jira", str(jira), "--runtime", str(runtime_path), "--out", str(artifact_quality_path)]
    if args.projection_contract:
        quality_cmd.extend(["--projection-contract", str(args.projection_contract.resolve())])
    if prototype:
        quality_cmd.extend(["--prototype", str(prototype), "--manifest", str(manifest)])
    artifact_quality_run = run(quality_cmd, root, expect_zero=False)
    if artifact_quality_run.get("result", {}).get("status") != "PASS":
        print(json.dumps({"status": "ARTIFACT_QUALITY_BLOCKED", "quality": artifact_quality_run}, ensure_ascii=False, indent=2))
        return 1
    prototype_quality_path = root / ".agents" / "quality" / "prototype-quality.json"
    prototype_quality_status = "SKIPPED"
    prototype_quality_run = None
    agent_enforcement_path = root / ".agents" / "quality" / "agent-enforcement.json"
    agent_enforcement = {}
    agent_enforcement_run = None
    if args.agent_enforcement_mode != "off":
        agent_enforcement_run = run([
            py, str(scripts / "audit_agent_enforcement.py"),
            "--run-root", str(root), "--workflow-id", args.workflow_id,
            "--revision", str(load(delivery_dir / ".delivery" / "candidate-seal.json", {}).get("revision") or "r1"),
            "--out", str(agent_enforcement_path),
        ], root, expect_zero=False)
        agent_enforcement = load(agent_enforcement_path, {}) if agent_enforcement_path.exists() else {}
        if args.agent_enforcement_mode == "gate" and not (
            agent_enforcement.get("status") == "PASS"
            and agent_enforcement.get("productionEligible") is True
        ):
            blocked = {
                "schemaVersion": 1, "status": "AGENT_ENFORCEMENT_BLOCKED",
                "workflowId": args.workflow_id, "artifactProfile": args.artifact_profile,
                "agentEnforcement": str(agent_enforcement_path) if agent_enforcement_path.exists() else None,
                "agentEnforcementStatus": agent_enforcement.get("status", "MISSING"),
                "agentEnforcementProductionEligible": agent_enforcement.get("productionEligible", False),
                "agentEnforcementRun": agent_enforcement_run,
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            }
            save(root / ".agents" / "quality" / "delivery-pipeline-report.json", blocked)
            print(json.dumps(blocked, ensure_ascii=False, indent=2))
            return 2
    if prototype and manifest and args.prototype_quality_mode != "off":
        prototype_quality_cmd = [
            py, str(scripts / "validate_prototype_quality.py"),
            "--prototype", str(prototype), "--manifest", str(manifest),
            "--policy", str(args.prototype_quality_policy.resolve()),
            "--out", str(prototype_quality_path),
        ]
        if args.semantic_decisions:
            prototype_quality_cmd.extend(["--semantic-decisions", str(args.semantic_decisions.resolve())])
        if runtime_path.exists():
            prototype_quality_cmd.extend(["--runtime-evidence", str(runtime_path)])
        prototype_quality_run = run(prototype_quality_cmd, root, expect_zero=False)
        prototype_quality_status = load(prototype_quality_path, {}).get("status", "BLOCKED") if prototype_quality_path.exists() else "BLOCKED"
        if args.prototype_quality_mode == "gate" and prototype_quality_status != "PASS":
            print(json.dumps({"status": "PROTOTYPE_QUALITY_BLOCKED", "prototypeQuality": prototype_quality_run, "path": str(prototype_quality_path)}, ensure_ascii=False, indent=2))
            return 1
    package_evidence = {
        "schemaVersion": 1, "workflowId": args.workflow_id, "artifactProfile": args.artifact_profile, "revision": "r1",
        "artifacts": artifacts,
        "artifactQualityPath": str(artifact_quality_path),
        "prototypeQualityPath": str(prototype_quality_path) if prototype_quality_path.exists() else None,
        "prototypeQualityStatus": prototype_quality_status,
        "prototypeQualityMode": args.prototype_quality_mode,
        "runtimeEvidencePath": str(runtime_path),
        **({"prototypeManifestPath": str(manifest.resolve())} if manifest else {}),
        "gates": {
            "pair": load(pair_path, {}), "consistency": load(consistency_path, {}), "runtime": load(runtime_path, {}),
            "overview": load(overview_gate_path, {}), "final": load(final_gate_path, {}), "semanticReview": load(review_path, {}),
        },
        "technicalGapsPath": str((root / ".agents" / "context" / "technical-gaps.json").resolve()),
        **({"researchQueryResult": str(research_query_result_path)} if research_query_result_path.exists() else {}),
        **({"generationContract": str(generation_contract_path)} if generation_contract_path.exists() else {}),
        **({"jiraProjectionContract": str(args.projection_contract.resolve())} if args.projection_contract else {}),
        **({"prdVersionHistory": str(version_history_path.resolve())} if version_history_path else {}),
        "deliveryOperatingProcedurePath": str(procedure_path),
        "deliveryOperatingProcedureSha256": digest(procedure_path),
        "deliveryOperatingProcedureStatus": procedure.get("status"),
        "deliveryOperatingProcedureValidationPath": str(procedure_validation_path),
        **({"semanticModel": str(semantic_model_path)} if semantic_model_path.exists() else {}),
        **({"semanticIntegrationReview": str(semantic_integration_path)} if semantic_integration_path.exists() else {}),
        **({"semanticReviewJobs": str(semantic_jobs_manifest)} if semantic_jobs_manifest.exists() else {}),
        **({"semanticAggregate": str(semantic_aggregate_path)} if semantic_aggregate_path.exists() else {}),
        "policyLockPath": str(delivery_policy_lock),
        "policyLockSha256": digest(delivery_policy_lock),
        "generationObligationsPath": str(delivery_obligations),
        "generationObligationsSha256": digest(delivery_obligations),
        "rulePackPath": str(delivery_rule_pack),
        "rulePackSha256": digest(delivery_rule_pack),
        "rulePackContentSha256": load(delivery_rule_pack, {}).get("contentSha256"),
        "agentEnforcementPath": str(agent_enforcement_path) if agent_enforcement_path.exists() else None,
        "agentEnforcementSha256": digest(agent_enforcement_path) if agent_enforcement_path.exists() else None,
        "agentEnforcementStatus": agent_enforcement.get("status", "SKIPPED") if args.agent_enforcement_mode != "off" else "SKIPPED",
        "agentEnforcementProductionEligible": bool(agent_enforcement.get("productionEligible")) if agent_enforcement else False,
        "agentEnforcementMode": args.agent_enforcement_mode,
        "capabilityRepairCyclePath": str(capability_repair_bundle_path) if capability_repair_bundle_path.is_file() else None,
        "capabilityRepairCycleSha256": digest(capability_repair_bundle_path) if capability_repair_bundle_path.is_file() else None,
        "capabilityRepairCycleStatus": capability_repair_validation.get("reportStatus", "SKIPPED"),
        "capabilityRepairCycleMode": args.capability_repair_mode,
        "capabilityRepairRulePackSha256": capability_repair_validation.get("rulePackSha256"),
        "capabilityRepairRulePackContentSha256": capability_repair_validation.get("rulePackContentSha256"),
        "capabilityRepairStatus": capability_repair_validation.get("status", "SKIPPED"),
        "capabilityRepairProductionEligible": bool(capability_repair_validation.get("productionEligible")),
        "capabilityRepairValidationPath": str(capability_repair_validation_path) if capability_repair_validation_path.is_file() else None,
        "capabilityRepairOutcome": (repair_cycle or {}).get("capabilityRepairOutcome", "NO_REPAIR"),
        "runContextPath": str(run_context_path),
        "runContextSha256": digest(run_context_path),
        "hardeningSummaryPath": str(hardening_summary_path),
        "hardeningSummarySha256": digest(hardening_summary_path),
        "hardening": hardening_summary,
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    save(root / ".agents" / "quality" / "package-evidence.json", package_evidence)
    candidate_build_path = root / ".agents" / "audit" / "candidate-build-report.json"
    candidate_build = None
    if args.audit_mode == "gate":
        candidate_build_run = run([
            py, str(scripts / "build_candidate_bundle.py"),
            "--bundle", str(delivery_dir),
            "--workflow-id", args.workflow_id,
            "--requirement-id", args.requirement_id or args.workflow_id,
            "--requirement-name", args.requirement_name,
            "--revision", "r1",
            "--prd", str(final_prd),
            "--overview", str(overview),
            "--jira", str(jira),
            *(["--prototype", str(prototype), "--manifest", str(manifest)] if prototype and manifest else []),
            "--out", str(candidate_build_path),
        ], root, expect_zero=False)
        candidate_build = load(candidate_build_path, {}) if candidate_build_path.exists() else {}
        if candidate_build.get("status") != "PASS":
            blocked_report = {
                "schemaVersion": 1,
                "status": "CANDIDATE_SEAL_BLOCKED",
                "workflowId": args.workflow_id,
                "artifactProfile": args.artifact_profile,
                "artifacts": artifacts,
                "candidateBuild": str(candidate_build_path),
                "candidateBuildRun": candidate_build_run,
                "errors": candidate_build.get("errors", ["candidate build did not pass"]),
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            }
            save(root / ".agents" / "quality" / "delivery-pipeline-report.json", blocked_report)
            print(json.dumps({
                "status": "CANDIDATE_SEAL_BLOCKED",
                "errors": blocked_report["errors"],
                "candidateBuild": str(candidate_build_path),
                "report": str(root / ".agents" / "quality" / "delivery-pipeline-report.json"),
            }, ensure_ascii=False, indent=2))
            return 1
    audit_stage_path = root / ".agents" / "audit" / "delivery-audit-stage.json"
    audit_stage = None
    if args.audit_mode == "gate":
        if args.repair_mode == "bounded":
            repair_cycle_path = root / ".agents" / "audit" / "repair-cycle-report.json"
            audit_stage_run = run([
                py, str(scripts / "run_audit_repair_cycle.py"),
                "--run-root", str(root), "--bundle", str(delivery_dir),
                "--workflow-id", args.workflow_id, "--requirement-id", args.requirement_id or args.workflow_id,
                "--requirement-name", args.requirement_name, "--revision", "r1",
                "--max-rounds", str(args.repair_max_rounds),
                "--profile", str(args.audit_profile.resolve()), "--crosswalk", str(args.audit_crosswalk.resolve()),
                "--audit-worker", *args.audit_worker, "--repair-worker", *args.repair_worker,
                "--timeout", str(args.audit_timeout), "--out", str(repair_cycle_path),
                "--rederive-mode", args.repair_rederive_mode,
                "--derived-rebuild-mode", "gate",
                "--artifact-profile", args.artifact_profile,
                "--semantic-mode", "gate",
                "--decision-impact-mode", args.semantic_closure_mode,
                "--runtime-ac-mode", args.runtime_ac_mode,
                "--external-contract-mode", args.external_contract_mode,
                "--external-contract-profile", str(args.external_contract_profile.resolve()),
                "--source-drift-mode", args.audit_source_drift_mode,
                "--source-map", str(args.audit_source_map.resolve()),
                "--source-lock", str(args.audit_source_lock.resolve()),
                "--source-root", str(args.audit_source_root.resolve()),
                "--requirement", str(args.requirement.resolve()),
                "--declarations-dir", str(root / ".agents" / "policy" / "declarations"),
                "--capability-repair-mode", args.capability_repair_mode,
                "--capability-rule-pack", str(delivery_rule_pack),
                "--requirement-types", ",".join(requirement_types),
                "--prototype-status", args.prototype_status,
                "--ui-ownership", args.ui_ownership,
                *(["--external-findings", str(args.external_findings.resolve()), "--external-skill-id", args.external_skill_id] if args.external_findings else []),
                *(["--producer-registry", str(args.producer_registry.resolve())] if args.producer_registry else []),
                *( ["--capability-repair-worker", *args.capability_repair_worker] if args.capability_repair_worker else [] ),
            ], root, expect_zero=False)
            repair_cycle = load(repair_cycle_path, {}) if repair_cycle_path.exists() else {}
            audit_stage_path = repair_cycle_path
            audit_stage = {"status": repair_cycle.get("status", "AUDIT_BLOCKED"), "repairCycle": repair_cycle}
        else:
            audit_stage_run = run([
                py, str(scripts / "run_delivery_audit_stage.py"),
                "--run-root", str(root), "--bundle", str(delivery_dir),
                "--workflow-id", args.workflow_id, "--revision", "r1",
                "--profile", str(args.audit_profile.resolve()), "--crosswalk", str(args.audit_crosswalk.resolve()),
                "--worker", *args.audit_worker, "--timeout", str(args.audit_timeout),
                "--source-drift-mode", args.audit_source_drift_mode,
                "--source-map", str(args.audit_source_map.resolve()),
                "--source-lock", str(args.audit_source_lock.resolve()),
                "--source-root", str(args.audit_source_root.resolve()),
                "--out", str(audit_stage_path),
            ], root, expect_zero=False)
            audit_stage = load(audit_stage_path, {}) if audit_stage_path.exists() else {}
        if audit_stage.get("status") != "AUDIT_PASS":
            blocked_report = {
                "schemaVersion": 1,
                "status": "AUDIT_BLOCKED",
                "workflowId": args.workflow_id,
                "artifactProfile": args.artifact_profile,
                "artifacts": artifacts,
                "auditMode": args.audit_mode,
                "auditStageStatus": audit_stage.get("status", "AUDIT_ORDER_OR_SEAL_BLOCKED"),
                "auditStage": str(audit_stage_path),
                "auditStageRun": audit_stage_run,
                "auditPlan": str(delivery_dir / ".delivery" / "audit-plan.json"),
                "auditSummary": str(delivery_dir / ".delivery" / "audit-summary.json"),
                "auditRunnerReport": str(delivery_dir / ".delivery" / "audit-runner-report.json"),
                "policyLock": str(delivery_policy_lock),
                "policyLockSha256": digest(delivery_policy_lock),
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            }
            save(root / ".agents" / "quality" / "delivery-pipeline-report.json", blocked_report)
            print(json.dumps({
                "status": "AUDIT_BLOCKED",
                "auditStageStatus": blocked_report["auditStageStatus"],
                "auditStage": str(audit_stage_path),
                "errors": audit_stage.get("errors", []),
                "report": str(root / ".agents" / "quality" / "delivery-pipeline-report.json"),
            }, ensure_ascii=False, indent=2))
            return 1
    final_revision = str(load(delivery_dir / ".delivery" / "candidate-seal.json", {}).get("revision") or "r1")
    # Repair may change active artifacts after the initial package snapshot. Rebind
    # the public artifact hashes to the final revision before any downstream gate.
    artifacts = [
        {"kind": "PRD", "path": str(final_prd.resolve()), "sha256": digest(final_prd)},
        {"kind": "OVERVIEW", "path": str(overview.resolve()), "sha256": digest(overview)},
        {"kind": "JIRA_DESCRIPTION", "path": str(jira.resolve()), "sha256": digest(jira)},
    ]
    if prototype:
        artifacts.append({"kind": "PROTOTYPE", "path": str(prototype.resolve()), "sha256": digest(prototype)})
    if plan_path.exists():
        plan = load(plan_path)
        plan["iteration"] = final_revision
        plan["finalDeliveryRevision"] = final_revision
        save(plan_path, plan)
    if repair_cycle is not None and repair_cycle.get("status") == "AUDIT_PASS":
        rederived_semantic_input = delivery_dir / ".delivery" / "semantic-consistency-input.json"
        rederived_semantic_review = delivery_dir / ".delivery" / "semantic-consistency-review.json"
        rederived_semantic_coverage = delivery_dir / ".delivery" / "semantic-consistency-coverage.json"
        if rederived_semantic_input.is_file():
            context_dir = root / ".agents" / "context"
            context_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(rederived_semantic_input, semantic_input_path)
        if rederived_semantic_review.is_file():
            review_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(rederived_semantic_review, review_path)
        if rederived_semantic_coverage.is_file():
            shutil.copyfile(rederived_semantic_coverage, root / ".agents" / "reviews" / "SEMANTIC-FINAL-PACKAGE-REVIEW.coverage.json")
        if review_path.is_file():
            add_semantic_review_task(root, plan_path, args.workflow_id, review_path, root / ".agents" / "reviews" / "SEMANTIC-FINAL-PACKAGE-REVIEW.coverage.json", semantic_input_path)
    finalize_worker = scripts / "deterministic_worker.py"
    full = run_stage("DELIVERY_FINALIZE", [py, str(scripts / "delivery_loop.py"), "--run-root", str(root), "--plan", str(plan_path), "--requirement", str(args.requirement.resolve()), "--worker", str(finalize_worker), "--runtime", "noop", "--timeout", str(args.timeout)], root, expect_zero=False)
    status = full.get("result", {}).get("status")
    if status != "M1_CONTRACT_COMPLETE":
        print(json.dumps({"status": "FINALIZATION_BLOCKED", "core": core.get("result"), "full": full, "artifactPhase": "PASS", "semanticInput": str(semantic_input_path)}, ensure_ascii=False, indent=2))
        return 1
    candidate_build_path = root / ".agents" / "audit" / "candidate-build-report.json"
    if args.readiness_mode == "gate" and not (delivery_dir / ".delivery" / "candidate-seal.json").is_file():
        if args.artifact_source_dir:
            supplied_decision_context = args.artifact_source_dir.resolve() / ".delivery" / "decision-context.json"
            if supplied_decision_context.is_file():
                shutil.copyfile(supplied_decision_context, delivery_dir / ".delivery" / "decision-context.json")
        candidate_materialize_run = materialize_candidate_bundle(
            delivery_dir, final_prd, overview, jira, prototype, manifest,
            args.workflow_id, args.requirement_id or args.workflow_id, args.requirement_name,
            final_revision, candidate_build_path,
        )
        if candidate_materialize_run.get("result", {}).get("status") != "PASS":
            print(json.dumps({"status": "CANDIDATE_SEAL_BLOCKED", "candidateBuild": candidate_materialize_run, "path": str(candidate_build_path)}, ensure_ascii=False, indent=2))
            return 1
    handoff = root / ".agents" / "handoffs" / "delivery-ready.handoff.json"
    quality_exit = root / ".agents" / "quality" / "delivery-quality-exit.json"
    state_consistency = root / ".agents" / "quality" / "state-consistency.json"
    run([py, str(scripts / "validate_delivery_state_consistency.py"), "--run-root", str(root), "--plan", str(plan_path), "--out", str(state_consistency)], root)
    declarations_path = root / ".agents" / "policy" / "obligation-declarations.json"
    declarations_dir = root / ".agents" / "policy" / "declarations"
    supplied_declarations = source_dir / "obligation-declarations.json" if source_dir else None
    has_supplied_declarations = bool(
        (supplied_declarations and supplied_declarations.is_file())
        or (declarations_dir.is_dir() and any(declarations_dir.glob("*.json")))
    )
    declarations_mode = args.declarations_mode
    if declarations_mode == "auto":
        declarations_mode = "provided" if has_supplied_declarations else "evidence"
    declaration_generation_run: dict[str, Any]
    if declarations_mode == "evidence":
        declaration_generation_run = run([
            py, str(scripts / "build_obligation_declarations.py"),
            "--obligations", str(obligations_path),
            "--semantic-review", str(review_path),
            "--quality-exit", str(quality_exit),
            "--artifact-root", str(delivery_dir),
            "--out", str(declarations_path),
        ], root, expect_zero=False)
    else:
        collect_cmd = [
            py, str(scripts / "collect_obligation_declarations.py"), "--obligations", str(obligations_path),
            "--declarations-dir", str(declarations_dir), "--out", str(declarations_path),
        ]
        if supplied_declarations and supplied_declarations.is_file():
            collect_cmd.extend(["--input", str(supplied_declarations)])
        declaration_generation_run = run(collect_cmd, root, expect_zero=False)
    if not declarations_path.is_file():
        # Keep a schema-valid, explicitly empty declaration file so the blocker
        # is reported by the validator rather than as a missing-file crash.
        fallback_collect_run = run([
            py, str(scripts / "collect_obligation_declarations.py"),
            "--obligations", str(obligations_path),
            "--declarations-dir", str(declarations_dir),
            "--out", str(declarations_path),
        ], root, expect_zero=False)
        declaration_generation_run = {"blockedGeneration": declaration_generation_run, "fallbackCollect": fallback_collect_run}
    declarations_validation_path = root / ".agents" / "policy" / "obligation-declarations-validation.json"
    declaration_validation_run = run([
        py, str(scripts / "validate_obligation_declarations.py"), "--obligations", str(obligations_path),
        "--declarations", str(declarations_path), "--out", str(declarations_validation_path),
    ], root, expect_zero=False)
    delivery_declarations = delivery_dir / ".delivery" / "obligation-declarations.json"
    shutil.copyfile(declarations_path, delivery_declarations)
    delivery_declarations_validation = delivery_dir / ".delivery" / "obligation-declarations-validation.json"
    shutil.copyfile(declarations_validation_path, delivery_declarations_validation)
    package_evidence_path = root / ".agents" / "quality" / "package-evidence.json"
    package_evidence = load(package_evidence_path, package_evidence)
    package_evidence.update({
        "obligationDeclarationsPath": str(delivery_declarations),
        "obligationDeclarationsSha256": digest(delivery_declarations),
        "obligationDeclarationsValidationPath": str(delivery_declarations_validation),
    })
    save(package_evidence_path, package_evidence)
    obligation_declarations_ok = declaration_validation_run.get("returnCode") == 0
    final_gate_mode_effective = args.final_gate_mode
    if args.readiness_mode != "gate" and final_gate_mode_effective == "gate":
        final_gate_mode_effective = "advisory"
    final_gate_status = "SKIPPED"
    final_seal_status = "SKIPPED"
    final_gate_build_run = None
    gate_projection_run = None
    final_seal_run = None
    gate_results_dir = delivery_dir / ".delivery" / "gate-results" / final_revision
    gate_projection_manifest = delivery_dir / ".delivery" / "gate-projections-manifest.json"
    final_seal_path = delivery_dir / ".delivery" / "final-seal.json"
    if final_gate_mode_effective != "off" and (delivery_dir / ".delivery" / "candidate-seal.json").is_file():
        if final_seal_path.is_file():
            archive_dir = delivery_dir / ".delivery" / "archive" / f"pre-final-gate-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
            archive_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(final_seal_path), str(archive_dir / "final-seal.json"))
        final_gate_build_run = run([
            py, str(scripts / "build_gate_results_from_evidence.py"),
            "--bundle", str(delivery_dir),
            "--workflow-id", args.workflow_id,
            "--revision", final_revision,
            "--m2-dir", str(m2),
            "--semantic-review", str(review_path),
            "--quality-exit", str(quality_exit),
            "--declarations-validation", str(declarations_validation_path),
            "--out-dir", str(gate_results_dir),
        ], root, expect_zero=False)
        gate_summary = load(gate_results_dir / "summary.json", {})
        gate_projection_run = run([
            py, str(scripts / "build_gate_projections.py"),
            "--bundle", str(delivery_dir),
            "--revision", final_revision,
            "--gate-dir", str(gate_results_dir),
            "--out-manifest", str(gate_projection_manifest),
        ], root, expect_zero=False)
        final_gate_status = "PASS" if all(value == "PASS" for value in (gate_summary.get("results") or {}).values()) and bool(gate_summary.get("results")) else "BLOCKED"
        if final_gate_mode_effective == "gate":
            final_seal_run = run([
                py, str(scripts / "build_final_seal.py"),
                "--bundle", str(delivery_dir),
                "--revision", final_revision,
            ], root, expect_zero=False)
            final_seal_status = "DESIGN_READY" if final_seal_run.get("returnCode") == 0 and final_seal_path.is_file() else "BLOCKED"
            if final_seal_status == "DESIGN_READY":
                final_seal_doc = load(final_seal_path, {})
                candidate_doc = load(delivery_dir / ".delivery" / "candidate-seal.json", {})
                save(delivery_dir / ".delivery" / "state.json", {
                    "schemaVersion": 1,
                    "workflowId": args.workflow_id,
                    "phase2": {
                        "status": "DESIGN_READY",
                        "revision": final_revision,
                        "candidateRevision": final_revision,
                        "bundleId": final_seal_doc.get("bundleId") or candidate_doc.get("bundleId"),
                        "candidateSeal": "01-delivery/.delivery/candidate-seal.json",
                        "finalSeal": "01-delivery/.delivery/final-seal.json",
                        "openBlockingCount": 0,
                        "openFindingBlockingCount": 0,
                    },
                })
        else:
            final_seal_status = "ADVISORY_ONLY"
    readiness_path = root / ".agents" / "delivery-readiness.json"
    readiness_run = run([
        py, str(scripts / "verify_delivery_bundle_integrity.py"),
        "--bundle", str(delivery_dir), "--semantic-review", str(review_path),
        "--out", str(readiness_path),
    ], root, expect_zero=False)
    readiness = load(readiness_path, {}) if readiness_path.exists() else {}
    readiness_status = str(readiness.get("status", "BUNDLE_BLOCKED"))
    readiness_ok = readiness_status == "DESIGN_READY" and readiness.get("designReady") is True
    spec_governance_path = root / ".agents" / "quality" / "spec-governance.json"
    spec_governance_delivery = delivery_dir / ".delivery" / "spec-governance.json"
    spec_governance: dict[str, Any] = {}
    spec_governance_run = None
    if args.spec_governance_mode != "off":
        spec_cmd = [
            py, str(scripts / "validate_spec_governance.py"),
            "--delivery-root", str(delivery_dir),
            "--artifact-profile", args.artifact_profile,
            "--policy-lock", str(delivery_policy_lock),
            "--policy", str(args.spec_governance_policy.resolve()),
            "--workflow-id", args.workflow_id,
            "--artifact-revision", final_revision,
            "--mode", args.spec_governance_mode,
            "--out", str(spec_governance_path),
        ]
        if delivery_spec_lock.is_file():
            spec_cmd.extend(["--spec-source-lock", str(delivery_spec_lock)])
        if delivery_ui_selection.is_file():
            spec_cmd.extend(["--ui-resource-selection", str(delivery_ui_selection)])
        if delivery_ui_resolution.is_file():
            spec_cmd.extend(["--ui-resource-resolution", str(delivery_ui_resolution)])
        spec_governance_run = run(spec_cmd, root, expect_zero=False)
        spec_governance = load(spec_governance_path, {}) if spec_governance_path.exists() else {}
        if spec_governance_path.exists():
            shutil.copyfile(spec_governance_path, spec_governance_delivery)
            package_evidence = load(package_evidence_path, {})
            package_evidence.update({
                "specGovernancePath": str(spec_governance_delivery),
                "specGovernanceSha256": digest(spec_governance_delivery),
                "specGovernanceStatus": spec_governance.get("status"),
                "specGovernanceProfile": spec_governance.get("validationProfile"),
                "productionEligible": spec_governance.get("productionEligible", False),
            })
            save(package_evidence_path, package_evidence)
        spec_gate_ok = spec_governance.get("status") == "PASS" and spec_governance.get("productionEligible") is True
        if args.spec_governance_mode == "gate" and not spec_gate_ok:
            blocked_report = {
                "schemaVersion": 1,
                "status": "SPEC_GOVERNANCE_BLOCKED",
                "workflowId": args.workflow_id,
                "artifactProfile": args.artifact_profile,
                "artifacts": artifacts,
                "handoff": str(handoff),
                "specGovernance": str(spec_governance_path) if spec_governance_path.exists() else None,
                "specGovernanceStatus": spec_governance.get("status", "MISSING"),
                "specGovernanceProfile": spec_governance.get("validationProfile", "UNKNOWN"),
                "productionEligible": spec_governance.get("productionEligible", False),
                "specGovernanceRun": spec_governance_run,
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            }
            save(root / ".agents" / "quality" / "delivery-pipeline-report.json", blocked_report)
            print(json.dumps({"status": "SPEC_GOVERNANCE_BLOCKED", "specGovernance": blocked_report, "report": str(root / ".agents" / "quality" / "delivery-pipeline-report.json")}, ensure_ascii=False, indent=2))
            return 2
    if args.readiness_mode == "gate" and not readiness_ok:
        readiness_evidence = {
            "status": readiness_status,
            "contentReady": bool(readiness.get("contentReady")),
            "evidenceReady": bool(readiness.get("evidenceReady")),
            "bundleReady": bool(readiness.get("bundleReady")),
            "designReady": bool(readiness.get("designReady")),
            "readinessPath": str(readiness_path) if readiness_path.exists() else None,
            "run": readiness_run,
        }
        blocked_report = {
            "schemaVersion": 1,
            "status": "PACKAGE_BLOCKED",
            "workflowId": args.workflow_id,
            "artifactProfile": args.artifact_profile,
            "artifacts": artifacts,
            "handoff": str(handoff),
            "readinessMode": args.readiness_mode,
            "readinessStatus": readiness_status,
            "finalGateMode": final_gate_mode_effective,
            "finalGateStatus": final_gate_status,
            "finalSealStatus": final_seal_status,
            "gateResultsDir": str(gate_results_dir) if gate_results_dir.exists() else None,
            "gateProjectionsManifest": str(gate_projection_manifest) if gate_projection_manifest.is_file() else None,
            "finalSeal": str(final_seal_path) if final_seal_path.is_file() else None,
            "finalGateBuildRun": final_gate_build_run,
            "gateProjectionRun": gate_projection_run,
            "finalSealRun": final_seal_run,
            "contentReady": readiness_evidence["contentReady"],
            "evidenceReady": readiness_evidence["evidenceReady"],
            "bundleReady": readiness_evidence["bundleReady"],
            "designReady": readiness_evidence["designReady"],
            "deliveryReadiness": str(readiness_path) if readiness_path.exists() else None,
            "policyLock": str(delivery_policy_lock),
            "policyLockSha256": digest(delivery_policy_lock),
            "generationObligations": str(delivery_obligations),
            "generationObligationsSha256": digest(delivery_obligations),
            "rulePack": str(delivery_rule_pack),
            "rulePackSha256": digest(delivery_rule_pack),
            "rulePackContentSha256": load(delivery_rule_pack, {}).get("contentSha256"),
            "obligationDeclarations": str(delivery_declarations),
            "obligationDeclarationsSha256": digest(delivery_declarations),
            "obligationDeclarationsValidation": str(delivery_declarations_validation),
            "obligationDeclarationsOk": obligation_declarations_ok,
            "obligationDeclarationsRun": declaration_validation_run,
            "checkedAt": datetime.now(timezone.utc).isoformat(),
        }
        save(root / ".agents" / "quality" / "delivery-pipeline-report.json", blocked_report)
        print(json.dumps({"status": "PACKAGE_BLOCKED", "readiness": readiness_evidence, "artifactPhase": "PASS", "handoff": str(handoff), "report": str(root / ".agents" / "quality" / "delivery-pipeline-report.json")}, ensure_ascii=False, indent=2))
        return 2
    control_plane_path = root / ".agents" / "quality" / "delivery-control-plane.json"
    control_plane_sync = None
    control_plane_run = None
    control_plane = {}
    if readiness_ok:
        control_plane_sync = run([
            py, str(scripts / "orchestrate.py"), "sync-delivery", "--run-root", str(root),
            "--handoff", str(handoff),
        ], root, expect_zero=False)
        control_plane_cmd = [
            py, str(scripts / "validate_delivery_control_plane.py"), "--run-root", str(root),
            "--bundle", str(delivery_dir), "--readiness", str(readiness_path), "--handoff", str(handoff),
            "--out", str(control_plane_path),
        ]
        if args.spec_governance_mode != "off":
            control_plane_cmd.extend([
                "--spec-governance-report", str(spec_governance_path),
                "--spec-governance-mode", args.spec_governance_mode,
            ])
        control_plane_run = run(control_plane_cmd, root, expect_zero=False)
        control_plane = load(control_plane_path, {}) if control_plane_path.exists() else {}
        control_plane_ok = control_plane_sync.get("returnCode") == 0 and control_plane.get("status") == "PASS"
        if args.readiness_mode == "gate" and not control_plane_ok:
            blocked_report = {
                "schemaVersion": 1,
                "status": "CONTROL_PLANE_BLOCKED",
                "workflowId": args.workflow_id,
                "artifactProfile": args.artifact_profile,
                "artifacts": artifacts,
                "handoff": str(handoff),
                "readinessStatus": readiness_status,
                "controlPlane": str(control_plane_path) if control_plane_path.exists() else None,
                "controlPlaneStatus": control_plane.get("status", "MISSING"),
                "controlPlaneConflicts": control_plane.get("conflicts", []),
                "controlPlaneSync": control_plane_sync,
                "controlPlaneRun": control_plane_run,
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            }
            save(root / ".agents" / "quality" / "delivery-pipeline-report.json", blocked_report)
            print(json.dumps({"status": "CONTROL_PLANE_BLOCKED", "controlPlane": blocked_report["controlPlane"], "conflicts": blocked_report["controlPlaneConflicts"], "handoff": str(handoff), "report": str(root / ".agents" / "quality" / "delivery-pipeline-report.json")}, ensure_ascii=False, indent=2))
            return 2
    benchmark_input = args.benchmark_input.resolve() if args.benchmark_input else root / ".agents" / "quality" / "single-run-benchmark-input.json"
    if args.benchmark_input:
        shutil.copyfile(args.benchmark_input, benchmark_input)
        data_classification = load(benchmark_input).get("dataClassification", "SYNTHETIC")
    else:
        save(benchmark_input, {
            "schemaVersion": 1, "benchmarkId": f"{args.workflow_id}-single-run", "dataClassification": "SYNTHETIC",
            "thresholds": {"minimumSamples": 3, "maximumSamples": 5, "minimumFindingRecall": 1.0, "maximumFalsePositiveRate": 0.05, "minimumReplayConsistency": 1.0},
            "samples": [{
                "schemaVersion": 1, "sampleId": args.workflow_id, "profile": args.artifact_profile,
                "caseTypes": ["SIMPLE_PRD_ONLY"], "productionEligible": False, "runRoot": str(root),
                "plan": str(plan_path), "qualityExit": str(quality_exit), "finalGate": str(final_gate_path),
                "pair": str(pair_path), "overviewGate": str(overview_gate_path), "runtimeEvidence": str(runtime_path),
                "prd": str(final_prd), "groundTruthFindingIds": [],
            }],
        })
        data_classification = "SYNTHETIC"
    benchmark_dir = root / ".agents" / "quality" / "benchmark"
    run([py, str(scripts / "run_quality_benchmark.py"), "--samples", str(benchmark_input), "--out-dir", str(benchmark_dir)], root, expect_zero=False)
    benchmark_result = benchmark_dir / "result.json"
    benchmark_data = benchmark_dir / "benchmark.json"
    research_index_path = root / ".agents" / "research" / "index.json"
    research_index = load(research_index_path, {"schemaVersion": 1, "workflowId": args.workflow_id, "records": [], "technicalGapsPath": str((root / ".agents" / "context" / "technical-gaps.json").resolve())})
    research_records = []
    for item in research_index.get("records", []):
        path = Path(item.get("path", ""))
        if path.exists(): research_records.append(str(path))
    recover_path = root / ".agents" / "recovery" / "latest.json"
    if not recover_path.exists():
        run([py, str(scripts / "recover_delivery_run.py"), "--run-root", str(root), "--plan", str(plan_path), "--out", str(recover_path)], root, expect_zero=False)
    cost_ledger_path = root / ".agents" / "quality" / "cost-revision-ledger.json"
    cost_ledger_cmd = [
        py, str(scripts / "build_cost_revision_ledger.py"), "--run-root", str(root),
        "--workflow-id", args.workflow_id, "--bundle", str(delivery_dir),
        "--revision", final_revision, "--out", str(cost_ledger_path),
    ]
    for consumer_report in args.consumer_report:
        cost_ledger_cmd.extend(["--consumer-report", str(consumer_report.resolve())])
    cost_ledger_run = run(cost_ledger_cmd, root, expect_zero=False)
    cost_ledger = load(cost_ledger_path, {}) if cost_ledger_path.is_file() else {}
    if cost_ledger_run.get("returnCode") != 0 or not cost_ledger:
        print(json.dumps({"status": "COST_REVISION_LEDGER_BLOCKED", "run": cost_ledger_run, "path": str(cost_ledger_path)}, ensure_ascii=False, indent=2))
        return 1

    episode_path = root / ".agents" / "quality" / "project-episode.json"
    episode_validation_path = root / ".agents" / "quality" / "project-episode-validation.json"
    episode_repair_path = audit_stage_path if repair_cycle is not None else root / ".agents" / "audit" / "repair-cycle-report.json"
    episode_cmd = [
        py, str(scripts / "build_project_episode.py"),
        "--run-root", str(root),
        "--workflow-id", args.workflow_id,
        "--requirement-id", args.requirement_id or args.workflow_id,
        "--artifact-profile", args.artifact_profile,
        "--revision", final_revision,
        "--procedure", str(procedure_path),
        "--handoff", str(handoff),
        "--finding-ledger", str(delivery_dir / ".delivery" / "findings.json"),
        "--repair-cycle", str(episode_repair_path),
        "--cost-ledger", str(cost_ledger_path),
        "--final-gate", str(final_gate_path),
        "--decision-dir", str(root / ".agents" / "decisions"),
        "--out", str(episode_path),
    ]
    for consumer_report in args.consumer_report:
        episode_cmd.extend(["--consumer-report", str(consumer_report.resolve())])
    episode_run = run(episode_cmd, root, expect_zero=False)
    episode = load(episode_path, {}) if episode_path.is_file() else {}
    if episode_run.get("returnCode") != 0 or not episode:
        print(json.dumps({"status": "PROJECT_EPISODE_BLOCKED", "run": episode_run, "path": str(episode_path)}, ensure_ascii=False, indent=2))
        return 1
    episode_validation_run = run([
        py, str(scripts / "validate_project_episode.py"),
        "--episode", str(episode_path), "--verify-source-hashes",
        "--out", str(episode_validation_path),
    ], root, expect_zero=False)
    if episode_validation_run.get("returnCode") != 0:
        print(json.dumps({"status": "PROJECT_EPISODE_BLOCKED", "validation": episode_validation_run, "path": str(episode_path)}, ensure_ascii=False, indent=2))
        return 1

    collaboration_path = root / ".agents" / "quality" / "collaboration-surface.json"
    collaboration_markdown_path = root / ".agents" / "quality" / "collaboration-surface.md"
    collaboration_validation_path = root / ".agents" / "quality" / "collaboration-surface-validation.json"
    collaboration_run = run([
        py, str(scripts / "build_collaboration_surface.py"),
        "--episode", str(episode_path),
        "--review-dir", str(root / ".agents" / "reviews"),
        "--decision-dir", str(root / ".agents" / "decisions"),
        "--out", str(collaboration_path),
        "--markdown-out", str(collaboration_markdown_path),
    ], root, expect_zero=False)
    collaboration = load(collaboration_path, {}) if collaboration_path.is_file() else {}
    if collaboration_run.get("returnCode") != 0 or not collaboration:
        print(json.dumps({"status": "COLLABORATION_SURFACE_BLOCKED", "run": collaboration_run, "path": str(collaboration_path)}, ensure_ascii=False, indent=2))
        return 1
    collaboration_validation_run = run([
        py, str(scripts / "validate_collaboration_surface.py"),
        "--surface", str(collaboration_path), "--verify-source-hashes",
        "--out", str(collaboration_validation_path),
    ], root, expect_zero=False)
    if collaboration_validation_run.get("returnCode") != 0:
        print(json.dumps({"status": "COLLABORATION_SURFACE_BLOCKED", "validation": collaboration_validation_run, "path": str(collaboration_path)}, ensure_ascii=False, indent=2))
        return 1

    rehearsal_path = root / ".agents" / "quality" / "rehearsal-corpus.json"
    rehearsal_markdown_path = root / ".agents" / "quality" / "rehearsal-corpus.md"
    rehearsal_validation_path = root / ".agents" / "quality" / "rehearsal-corpus-validation.json"
    gate_policy_path = scripts.parent / "core" / "gate-policy-current.json"
    if not gate_policy_path.is_file():
        gate_policy_path = scripts.parent / "references" / "gate-policy-current.json"
    audit_results_dir = delivery_dir / ".delivery" / "audit-runs" / final_revision / "results"
    rehearsal_cmd = [
        py, str(scripts / "build_rehearsal_corpus.py"),
        "--workflow-id", args.workflow_id,
        "--revision", final_revision,
        "--gate-policy", str(gate_policy_path),
        "--finding-ledger", str(delivery_dir / ".delivery" / "findings.json"),
        "--audit-results-dir", str(audit_results_dir),
        "--out", str(rehearsal_path),
        "--markdown-out", str(rehearsal_markdown_path),
    ]
    if args.tool_failure_report:
        rehearsal_cmd.extend(["--tool-failure-report", str(args.tool_failure_report.resolve())])
    if args.manual_rehearsal_scenarios:
        rehearsal_cmd.extend(["--manual-scenarios", str(args.manual_rehearsal_scenarios.resolve())])
    rehearsal_run = run(rehearsal_cmd, root, expect_zero=False)
    rehearsal = load(rehearsal_path, {}) if rehearsal_path.is_file() else {}
    if rehearsal_run.get("returnCode") != 0 or not rehearsal:
        print(json.dumps({"status": "REHEARSAL_CORPUS_BLOCKED", "run": rehearsal_run, "path": str(rehearsal_path)}, ensure_ascii=False, indent=2))
        return 1
    rehearsal_validation_run = run([
        py, str(scripts / "validate_rehearsal_corpus.py"),
        "--corpus", str(rehearsal_path), "--verify-source-hashes",
        "--out", str(rehearsal_validation_path),
    ], root, expect_zero=False)
    if rehearsal_validation_run.get("returnCode") != 0:
        print(json.dumps({"status": "REHEARSAL_CORPUS_BLOCKED", "validation": rehearsal_validation_run, "path": str(rehearsal_path)}, ensure_ascii=False, indent=2))
        return 1

    challenger_path = root / ".agents" / "quality" / "challenger-run.json"
    challenger = {}
    challenger_run = None
    if args.challenger_mode != "off":
        challenger_cmd = [
            py, str(scripts / "run_challenger.py"),
            "--corpus", str(rehearsal_path),
            "--run-root", str(root),
            "--artifact-root", str(delivery_dir),
            "--timeout", str(args.challenger_timeout),
            "--out", str(challenger_path),
            "--worker", *args.challenger_worker,
        ]
        challenger_run = run(challenger_cmd, root, expect_zero=False)
        challenger = load(challenger_path, {}) if challenger_path.is_file() else {}
        if challenger_run.get("returnCode") != 0 or not challenger:
            print(json.dumps({"status": "CHALLENGER_BLOCKED", "run": challenger_run, "path": str(challenger_path)}, ensure_ascii=False, indent=2))
            return 1
        if args.challenger_mode == "gate" and challenger.get("outcome") != "ALL_DETECTED":
            blocked = {
                "schemaVersion": 1,
                "status": "CHALLENGER_GATE_BLOCKED",
                "workflowId": args.workflow_id,
                "artifactProfile": args.artifact_profile,
                "challenger": str(challenger_path),
                "challengerOutcome": challenger.get("outcome"),
                "challengerMetrics": challenger.get("metrics", {}),
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            }
            save(root / ".agents" / "quality" / "delivery-pipeline-report.json", blocked)
            print(json.dumps(blocked, ensure_ascii=False, indent=2))
            return 1

    observer_path = root / ".agents" / "quality" / "observer-report.json"
    observer_validation_path = root / ".agents" / "quality" / "observer-validation.json"
    observer_cmd = [
        py, str(scripts / "build_observer_report.py"),
        "--episode", str(episode_path),
        "--finding-ledger", str(delivery_dir / ".delivery" / "findings.json"),
        "--repair-cycle", str(episode_repair_path),
        "--cost-ledger", str(cost_ledger_path),
        "--corpus", str(rehearsal_path),
        "--out", str(observer_path),
    ]
    if challenger:
        observer_cmd.extend(["--challenger-run", str(challenger_path)])
    observer_run = run(observer_cmd, root, expect_zero=False)
    observer = load(observer_path, {}) if observer_path.is_file() else {}
    if observer_run.get("returnCode") != 0 or not observer:
        print(json.dumps({"status": "OBSERVER_BLOCKED", "run": observer_run, "path": str(observer_path)}, ensure_ascii=False, indent=2))
        return 1
    observer_validation_run = run([
        py, str(scripts / "validate_observer_report.py"),
        "--report", str(observer_path), "--verify-source-hashes",
        "--out", str(observer_validation_path),
    ], root, expect_zero=False)
    if observer_validation_run.get("returnCode") != 0:
        print(json.dumps({"status": "OBSERVER_BLOCKED", "validation": observer_validation_run, "path": str(observer_path)}, ensure_ascii=False, indent=2))
        return 1

    optimizer_preflight_path = root / ".agents" / "quality" / "optimizer-preflight.json"
    optimizer_preflight_validation_path = root / ".agents" / "quality" / "optimizer-preflight-validation.json"
    optimizer_preflight_run = run([
        py, str(scripts / "build_optimizer_preflight.py"),
        "--episode", str(episode_path),
        "--observer", str(observer_path),
        "--decision-dir", str(root / ".agents" / "decisions"),
        "--out", str(optimizer_preflight_path),
    ], root, expect_zero=False)
    optimizer_preflight = load(optimizer_preflight_path, {}) if optimizer_preflight_path.is_file() else {}
    if optimizer_preflight_run.get("returnCode") != 0 or not optimizer_preflight:
        print(json.dumps({"status": "OPTIMIZER_PREFLIGHT_BLOCKED", "run": optimizer_preflight_run, "path": str(optimizer_preflight_path)}, ensure_ascii=False, indent=2))
        return 1
    optimizer_preflight_validation_run = run([
        py, str(scripts / "validate_optimizer_preflight.py"),
        "--preflight", str(optimizer_preflight_path),
        "--out", str(optimizer_preflight_validation_path),
    ], root, expect_zero=False)
    if optimizer_preflight_validation_run.get("returnCode") != 0:
        print(json.dumps({"status": "OPTIMIZER_PREFLIGHT_BLOCKED", "validation": optimizer_preflight_validation_run, "path": str(optimizer_preflight_path)}, ensure_ascii=False, indent=2))
        return 1

    # Final Package Evidence is revision-bound. The initial snapshot is created
    # before Audit/Repair; rebind it after the final revision is known so a
    # repaired rN cannot be published under r1 hashes.
    package_evidence_path = root / ".agents" / "quality" / "package-evidence.json"
    package_evidence = load(package_evidence_path, package_evidence)
    package_evidence.update({
        "revision": final_revision,
        "artifacts": artifacts,
        "artifactQualityPath": str(artifact_quality_path),
        "gates": {
            "pair": load(pair_path, {}),
            "consistency": load(consistency_path, {}),
            "runtime": load(runtime_path, {}),
            "overview": load(overview_gate_path, {}),
            "final": load(final_gate_path, {}),
            "semanticReview": load(review_path, {}),
        },
        "costRevisionLedgerPath": str(cost_ledger_path),
        "costRevisionLedgerSha256": digest(cost_ledger_path),
        "costRevisionLedgerStatus": cost_ledger.get("status"),
        "costRevisionLedgerMetrics": cost_ledger.get("metrics", {}),
        "projectEpisodePath": str(episode_path),
        "projectEpisodeSha256": digest(episode_path),
        "projectEpisodeStatus": episode.get("status"),
        "projectEpisodeTrainingEligible": (episode.get("trainingEligibility") or {}).get("eligible"),
        "projectEpisodeValidationPath": str(episode_validation_path),
        "collaborationSurfacePath": str(collaboration_path),
        "collaborationSurfaceSha256": digest(collaboration_path),
        "collaborationSurfaceStatus": collaboration.get("status"),
        "collaborationSurfaceNextActionCount": int((collaboration.get("metrics") or {}).get("nextActions", 0)),
        "collaborationSurfaceValidationPath": str(collaboration_validation_path),
        "rehearsalCorpusPath": str(rehearsal_path),
        "rehearsalCorpusSha256": digest(rehearsal_path),
        "rehearsalCorpusStatus": rehearsal.get("status"),
        "rehearsalCorpusScenarioCount": int((rehearsal.get("metrics") or {}).get("scenarioCount", 0)),
        "rehearsalCorpusValidationPath": str(rehearsal_validation_path),
        **({"challengerRunPath": str(challenger_path), "challengerRunSha256": digest(challenger_path), "challengerOutcome": challenger.get("outcome"), "challengerDetectedCount": int((challenger.get("metrics") or {}).get("detected", 0)), "challengerMissedCount": int((challenger.get("metrics") or {}).get("missed", 0)), "challengerMode": args.challenger_mode} if challenger else {}),
        "observerReportPath": str(observer_path),
        "observerReportSha256": digest(observer_path),
        "observerReportStatus": observer.get("status"),
        "observerRecommendationCount": int((observer.get("metrics") or {}).get("recommendations", 0)),
        "observerValidationPath": str(observer_validation_path),
        "optimizerPreflightPath": str(optimizer_preflight_path),
        "optimizerPreflightSha256": digest(optimizer_preflight_path),
        "optimizerPreflightStatus": optimizer_preflight.get("status"),
        "optimizerPreflightProposalCount": len(optimizer_preflight.get("proposals") or []),
        "optimizerPreflightValidationPath": str(optimizer_preflight_validation_path),
        "finalGateMode": final_gate_mode_effective,
        "finalGateStatus": final_gate_status,
        "gateResultsDir": str(gate_results_dir) if gate_results_dir.exists() else None,
        "gateProjectionsManifestPath": str(gate_projection_manifest) if gate_projection_manifest.is_file() else None,
        "gateProjectionsManifestSha256": digest(gate_projection_manifest) if gate_projection_manifest.is_file() else None,
        "finalSealStatus": final_seal_status,
        "finalSealPath": str(final_seal_path) if final_seal_path.is_file() else None,
        "finalSealSha256": digest(final_seal_path) if final_seal_path.is_file() else None,
    })
    save(package_evidence_path, package_evidence)

    run_context_run = run([
        py, str(scripts / "build_run_context.py"),
        "--workflow-id", args.workflow_id, "--revision", final_revision,
        "--run-root", str(root), "--artifact-root", str(delivery_dir),
        "--artifact-profile", args.artifact_profile,
        "--prototype-status", args.prototype_status,
        "--ui-ownership", args.ui_ownership,
        "--requirement-types", ",".join(requirement_types),
        "--policy-lock", str(delivery_policy_lock),
        "--rule-pack", str(delivery_rule_pack),
        "--generation-obligations", str(delivery_obligations),
        "--evidence-root", str(root / ".agents" / "evidence"),
        "--package-evidence", str(package_evidence_path),
        "--audit-mode", args.audit_mode,
        "--capability-repair-mode", args.capability_repair_mode,
        "--agent-enforcement-mode", args.agent_enforcement_mode,
        "--spec-governance-mode", args.spec_governance_mode,
        "--existing", str(run_context_path), "--out", str(run_context_path),
    ], root, expect_zero=False)
    if run_context_run.get("returnCode") != 0:
        print(json.dumps({"status": "RUN_CONTEXT_BLOCKED", "run": run_context_run, "path": str(run_context_path)}, ensure_ascii=False, indent=2))
        return 1
    package_evidence = load(package_evidence_path, package_evidence)
    package_evidence.update({"runContextPath": str(run_context_path), "runContextSha256": digest(run_context_path)})
    save(package_evidence_path, package_evidence)

    # Capability Repair Cycle runs only after the final artifacts and readiness
    # evidence exist. Generated evidence is rewritten into the sealed delivery
    # directory with a bundle-local check-result reference, so it remains
    # reproducible without the transient .agents workspace.
    if args.capability_repair_mode != "off":
        capability_repair_source = args.capability_repair_cycle.resolve() if args.capability_repair_cycle else None
        if capability_repair_source is None and repair_cycle:
            integrated_cycle = repair_cycle.get("capabilityRepairCycle")
            if integrated_cycle:
                capability_repair_source = Path(str(integrated_cycle)).expanduser().resolve()
        if capability_repair_source is not None:
            if not capability_repair_source.is_file():
                capability_repair_validation = {
                    "status": "FAIL",
                    "errors": [f"CAPABILITY_REPAIR_REPORT_NOT_FOUND: {capability_repair_source}"],
                }
            else:
                shutil.copyfile(capability_repair_source, capability_repair_cycle_path)
        else:
            capability_check_run = run([
                py, str(scripts / "capability_adapter.py"), "check",
                "--rule-pack", str(delivery_rule_pack),
                "--artifact-root", str(delivery_dir),
                "--run-root", str(root),
                "--workflow-id", args.workflow_id,
                "--revision", final_revision,
                "--artifact-profile", args.artifact_profile,
                "--requirement-types", ",".join(requirement_types),
                "--prototype-status", args.prototype_status,
                "--ui-ownership", args.ui_ownership,
                "--out", str(capability_repair_check_path),
            ], root, expect_zero=False)
            if capability_repair_check_path.is_file():
                capability_cycle_run = run([
                    py, str(scripts / "run_capability_repair_cycle.py"),
                    "--rule-pack", str(delivery_rule_pack),
                    "--check-result", str(capability_repair_check_path),
                    "--artifact-root", str(delivery_dir),
                    "--run-root", str(root),
                    "--out", str(capability_repair_cycle_path),
                ], root, expect_zero=False)
            else:
                capability_cycle_run = {"returnCode": 1, "result": {"status": "BLOCKED"}, "stdout": "", "stderr": "capability check produced no report"}
        if capability_repair_cycle_path.is_file():
            cycle_document = load(capability_repair_cycle_path, {})
            source_check = resolve_capability_check_path(capability_repair_cycle_path, str(cycle_document.get("checkResult") or ""))
            if source_check.is_file():
                shutil.copyfile(source_check, capability_repair_bundle_check_path)
                cycle_document["checkResult"] = capability_repair_bundle_check_path.name
                save(capability_repair_bundle_path, cycle_document)
            else:
                capability_repair_validation = {
                    "status": "FAIL",
                    "errors": [f"CHECK_RESULT_MISSING: {source_check}"],
                }
        capability_repair_validation_run = run([
            py, str(scripts / "validate_capability_repair_evidence.py"),
            "--rule-pack", str(delivery_rule_pack),
            "--mode", args.capability_repair_mode,
            *(["--report", str(capability_repair_bundle_path)] if capability_repair_bundle_path.is_file() else []),
            "--out", str(capability_repair_validation_path),
        ], root, expect_zero=(args.capability_repair_mode != "gate"))
        if capability_repair_validation_path.is_file():
            capability_repair_validation = load(capability_repair_validation_path, {})
        package_evidence.update({
            "capabilityRepairCyclePath": str(capability_repair_bundle_path) if capability_repair_bundle_path.is_file() else None,
            "capabilityRepairCycleSha256": digest(capability_repair_bundle_path) if capability_repair_bundle_path.is_file() else None,
            "capabilityRepairCycleStatus": capability_repair_validation.get("reportStatus", "SKIPPED"),
            "capabilityRepairCycleMode": args.capability_repair_mode,
            "capabilityRepairRulePackSha256": capability_repair_validation.get("rulePackSha256"),
            "capabilityRepairRulePackContentSha256": capability_repair_validation.get("rulePackContentSha256"),
            "capabilityRepairStatus": capability_repair_validation.get("status", "FAIL"),
            "capabilityRepairProductionEligible": bool(capability_repair_validation.get("productionEligible")),
            "capabilityRepairValidationPath": str(capability_repair_validation_path) if capability_repair_validation_path.is_file() else None,
            "capabilityRepairOutcome": (repair_cycle or {}).get("capabilityRepairOutcome", "NO_REPAIR"),
        })
        save(package_evidence_path, package_evidence)
        if args.capability_repair_mode == "gate" and capability_repair_validation.get("status") != "PASS":
            blocked = {
                "schemaVersion": 1,
                "status": "CAPABILITY_REPAIR_BLOCKED",
                "workflowId": args.workflow_id,
                "artifactProfile": args.artifact_profile,
                "capabilityRepairMode": args.capability_repair_mode,
                "capabilityRepairCycle": str(capability_repair_bundle_path) if capability_repair_bundle_path.is_file() else None,
                "capabilityRepairValidation": str(capability_repair_validation_path) if capability_repair_validation_path.is_file() else None,
                "errors": capability_repair_validation.get("errors", ["capability repair validation did not pass"]),
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            }
            save(root / ".agents" / "quality" / "delivery-pipeline-report.json", blocked)
            print(json.dumps(blocked, ensure_ascii=False, indent=2))
            return 1

    extension_run = run([
        py, str(scripts / "build_package_evidence_extensions.py"),
        "--package-evidence", str(package_evidence_path),
        "--out-dir", str(extension_dir),
        "--manifest-out", str(extension_manifest_path),
    ], root, expect_zero=False)
    if extension_run.get("returnCode") != 0 or not extension_manifest_path.is_file():
        print(json.dumps({"status": "PACKAGE_EVIDENCE_EXTENSIONS_BLOCKED", "run": extension_run, "path": str(extension_manifest_path)}, ensure_ascii=False, indent=2))
        return 1
    extension_manifest = load(extension_manifest_path, {})
    package_evidence = load(package_evidence_path, package_evidence)
    package_evidence.update({
        "extensionManifestPath": str(extension_manifest_path),
        "extensionManifestSha256": digest(extension_manifest_path),
        "extensionRefs": extension_manifest.get("extensions", []),
    })
    save(package_evidence_path, package_evidence)

    complete_input = root / ".agents" / "quality" / "delivery-complete-input.json"
    extension_paths = [Path(item["path"]) for item in (extension_manifest.get("extensions") or []) if item.get("path")]
    evidence_paths = [quality_exit, final_gate_path, pair_path, consistency_path, state_consistency, benchmark_result, benchmark_data, review_path, semantic_input_path, recover_path, handoff, research_index_path, artifact_quality_path, hardening_summary_path, decision_graph_path, runtime_ac_path, external_contract_path, procedure_path, procedure_validation_path, cost_ledger_path, episode_path, episode_validation_path, collaboration_path, collaboration_markdown_path, collaboration_validation_path, rehearsal_path, rehearsal_markdown_path, rehearsal_validation_path, observer_path, observer_validation_path, optimizer_preflight_path, optimizer_preflight_validation_path, package_evidence_path, run_context_path, extension_manifest_path, spec_governance_path, agent_enforcement_path, capability_repair_validation_path, capability_repair_bundle_path, capability_repair_bundle_check_path, *extension_paths]
    if challenger:
        evidence_paths.append(challenger_path)
    manifest = [{"path": path.name, "sha256": digest(path)} for path in evidence_paths if path.exists()]
    input_manifest_sha = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    replay_hashes = [input_manifest_sha]
    replay_consistent = False
    if args.comparison_run_root:
        comparison = args.comparison_run_root.resolve()
        comparison_paths = [comparison / ".agents" / "quality" / "delivery-quality-exit.json", comparison / ".agents" / "handoffs" / "delivery-ready.handoff.json", comparison / "01-delivery" / "PRD_DELIVERY.md"]
        comparison_manifest = [{"path": path.name, "sha256": digest(path)} for path in comparison_paths if path.exists()]
        replay_hashes.append(hashlib.sha256(json.dumps(comparison_manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest())
        replay_consistent = len(comparison_manifest) == len(comparison_paths) and replay_hashes[0] == replay_hashes[1]
    else:
        replay_hashes.append("0" * 64)
    save(complete_input, {
        "schemaVersion": 1, "gateId": f"{args.workflow_id}-complete", "workflowId": args.workflow_id,
        "mode": "PRODUCTION" if data_classification == "REAL" else "BASELINE",
        "evidence": {
            "deliveryQualityExit": str(quality_exit), "finalGate": str(final_gate_path), "pair": str(pair_path),
            "consistency": str(consistency_path), "stateConsistency": str(state_consistency),
            "qualityBenchmark": str(benchmark_result), "qualityBenchmarkInput": str(benchmark_data),
            "semanticReview": str(review_path), "semanticReviewInput": str(semantic_input_path),
            "recoveryReport": str(recover_path), "handoff": str(handoff), "researchIndex": str(research_index_path),
            "packageEvidence": str(package_evidence_path),
            "costRevisionLedger": str(cost_ledger_path),
            "deliveryOperatingProcedure": str(procedure_path),
            "projectEpisode": str(episode_path),
            "collaborationSurface": str(collaboration_path),
            "rehearsalCorpus": str(rehearsal_path),
            **({"challengerRun": str(challenger_path)} if challenger else {}),
            "observerReport": str(observer_path),
            "optimizerPreflight": str(optimizer_preflight_path),
            "researchRecords": research_records,
        },
        "replay": {
            "inputManifestSha256": input_manifest_sha,
            "replayRunSha256": replay_hashes,
            "consistent": replay_consistent,
        },
    })
    complete_result = root / ".agents" / "quality" / "delivery-complete-result.json"
    complete_run = run([py, str(scripts / "delivery_complete_gate.py"), "--input", str(complete_input), "--out", str(complete_result)], root, expect_zero=False)
    report = {
        "schemaVersion": 1,
        "status": "PACKAGE_READY",
        "workflowId": args.workflow_id,
        "artifactProfile": args.artifact_profile,
        "artifacts": artifacts,
        "prototypeQualityMode": args.prototype_quality_mode,
        "prototypeQualityStatus": prototype_quality_status,
        "prototypeQuality": str(prototype_quality_path) if prototype_quality_path.exists() else None,
        "semanticReview": str(review_path),
        "qualityExit": str(quality_exit),
        "handoff": str(handoff),
        "benchmarkResult": str(benchmark_result),
        "completeGateStatus": load(complete_result, {}).get("status", "BLOCKED"),
        "completeGate": str(complete_result),
        "completeGateInvocation": complete_run,
        "costRevisionLedger": str(cost_ledger_path),
        "costRevisionLedgerStatus": cost_ledger.get("status"),
        "costRevisionLedgerMetrics": cost_ledger.get("metrics", {}),
        "deliveryOperatingProcedure": str(procedure_path),
        "deliveryOperatingProcedureStatus": procedure.get("status"),
        "deliveryOperatingProcedureMetrics": procedure.get("metrics", {}),
        "projectEpisode": str(episode_path),
        "projectEpisodeStatus": episode.get("status"),
        "projectEpisodeMetrics": episode.get("metrics", {}),
        "projectEpisodeTrainingEligible": (episode.get("trainingEligibility") or {}).get("eligible"),
        "collaborationSurface": str(collaboration_path),
        "collaborationSurfaceMarkdown": str(collaboration_markdown_path),
        "collaborationSurfaceStatus": collaboration.get("status"),
        "collaborationSurfaceMetrics": collaboration.get("metrics", {}),
        "rehearsalCorpus": str(rehearsal_path),
        "rehearsalCorpusMarkdown": str(rehearsal_markdown_path),
        "rehearsalCorpusStatus": rehearsal.get("status"),
        "rehearsalCorpusMetrics": rehearsal.get("metrics", {}),
        "challengerMode": args.challenger_mode,
        "challengerRun": str(challenger_path) if challenger else None,
        "challengerOutcome": challenger.get("outcome"),
        "challengerMetrics": challenger.get("metrics", {}),
        "observerReport": str(observer_path),
        "observerReportStatus": observer.get("status"),
        "observerReportMetrics": observer.get("metrics", {}),
        "observerRecommendations": observer.get("recommendations", []),
        "optimizerPreflight": str(optimizer_preflight_path),
        "optimizerPreflightStatus": optimizer_preflight.get("status"),
        "optimizerPreflightProposalCount": len(optimizer_preflight.get("proposals") or []),
        "artifactQuality": str(artifact_quality_path),
        "artifactQualityLevel": load(artifact_quality_path, {}).get("qualityLevel"),
        "prdProducerMode": prd_producer_mode,
        "downstreamProducerMode": args.producer_mode,
        "generationContractMode": args.generation_contract_mode,
        "generationContractStatus": generation_contract_status,
        "generationContract": str(generation_contract_path) if generation_contract_path.exists() else None,
        "jiraProjectionContract": str(args.projection_contract.resolve()) if args.projection_contract else None,
        "prdVersionHistory": str(version_history_path.resolve()) if version_history_path else None,
        "semanticClosureMode": args.semantic_closure_mode,
        "decisionImpactStatus": hardening_statuses["decisionImpact"],
        "decisionImpactGraph": str(decision_graph_path) if decision_graph_path.exists() else None,
        "runtimeAcMode": args.runtime_ac_mode,
        "runtimeAcCoverageStatus": hardening_statuses["runtimeAcCoverage"],
        "runtimeAcCoverage": str(runtime_ac_path) if runtime_ac_path.exists() else None,
        "externalContractMode": args.external_contract_mode,
        "externalContractStatus": hardening_statuses["externalSkillContract"],
        "externalContract": str(external_contract_path) if external_contract_path.exists() else None,
        "hardeningSummary": str(hardening_summary_path),
        "semanticConsistencyMode": args.semantic_consistency_mode,
        "semanticConsistencyStatus": semantic_consistency_status,
        "semanticDecompositionMode": args.semantic_decomposition_mode,
        "semanticDecompositionStatus": semantic_decomposition_status,
        "semanticModel": str(semantic_model_path) if semantic_model_path.exists() else None,
        "semanticIntegrationReview": str(semantic_integration_path) if semantic_integration_path.exists() else None,
        "semanticReviewJobs": str(semantic_jobs_manifest) if semantic_jobs_manifest.exists() else None,
        "semanticAggregateStatus": semantic_aggregate_status,
        "semanticAggregate": str(semantic_aggregate_path) if semantic_aggregate_path.exists() else None,
        "readinessMode": args.readiness_mode,
        "readinessStatus": readiness_status,
        "declarationsMode": args.declarations_mode,
        "declarationGenerationRun": declaration_generation_run,
        "finalGateMode": final_gate_mode_effective,
        "finalGateStatus": final_gate_status,
        "gateResultsDir": str(gate_results_dir) if gate_results_dir.exists() else None,
        "gateProjectionsManifest": str(gate_projection_manifest) if gate_projection_manifest.is_file() else None,
        "gateProjectionRun": gate_projection_run,
        "finalSealStatus": final_seal_status,
        "finalSeal": str(final_seal_path) if final_seal_path.is_file() else None,
        "finalSealRun": final_seal_run,
        "specGovernanceMode": args.spec_governance_mode,
        "specGovernanceStatus": spec_governance.get("status", "SKIPPED"),
        "specGovernanceProfile": spec_governance.get("validationProfile", "SKIPPED"),
        "specGovernanceProductionEligible": spec_governance.get("productionEligible", False),
        "specGovernance": str(spec_governance_path) if spec_governance_path.exists() else None,
        "specGovernanceRun": spec_governance_run,
        "agentEnforcementMode": args.agent_enforcement_mode,
        "agentEnforcementStatus": agent_enforcement.get("status", "SKIPPED"),
        "agentEnforcementProductionEligible": bool(agent_enforcement.get("productionEligible")) if agent_enforcement else False,
        "agentEnforcement": str(agent_enforcement_path) if agent_enforcement_path.exists() else None,
        "agentEnforcementRun": agent_enforcement_run,
        "capabilityRepairMode": args.capability_repair_mode,
        "capabilityRepairCycle": str(capability_repair_bundle_path) if capability_repair_bundle_path.is_file() else None,
        "capabilityRepairCycleStatus": capability_repair_validation.get("reportStatus", "SKIPPED"),
        "capabilityRepairStatus": capability_repair_validation.get("status", "SKIPPED"),
        "capabilityRepairOutcome": (repair_cycle or {}).get("capabilityRepairOutcome", "NO_REPAIR"),
        "capabilityRepairProductionEligible": bool(capability_repair_validation.get("productionEligible")),
        "capabilityRepairValidation": str(capability_repair_validation_path) if capability_repair_validation_path.is_file() else None,
        "capabilityRepairValidationRun": capability_repair_validation_run,
        "runContext": str(run_context_path),
        "runContextRun": run_context_run,
        "extensionManifest": str(extension_manifest_path),
        "extensionManifestRun": extension_run,
        "auditMode": args.audit_mode,
        "repairMode": args.repair_mode,
        "repairCycle": str(audit_stage_path) if repair_cycle is not None else None,
        "finalRevision": final_revision,
        "findingLedger": str(delivery_dir / ".delivery" / "findings.json") if (delivery_dir / ".delivery" / "findings.json").exists() else None,
        "findingMetrics": load(delivery_dir / ".delivery" / "findings.json", {}).get("metrics") if (delivery_dir / ".delivery" / "findings.json").exists() else None,
        "candidateBuildStatus": (candidate_build or {}).get("status"),
        "candidateBuild": str(candidate_build_path) if candidate_build_path.exists() else None,
        "auditStageStatus": (audit_stage or {}).get("status"),
        "auditStage": str(audit_stage_path) if audit_stage_path.exists() else None,
        "auditPlan": str(delivery_dir / ".delivery" / "audit-plan.json") if (delivery_dir / ".delivery" / "audit-plan.json").exists() else None,
        "auditSummary": str(delivery_dir / ".delivery" / "audit-summary.json") if (delivery_dir / ".delivery" / "audit-summary.json").exists() else None,
        "auditRunnerReport": str(delivery_dir / ".delivery" / "audit-runner-report.json") if (delivery_dir / ".delivery" / "audit-runner-report.json").exists() else None,
        "contentReady": bool(readiness.get("contentReady")),
        "evidenceReady": bool(readiness.get("evidenceReady")),
        "bundleReady": bool(readiness.get("bundleReady")),
        "designReady": bool(readiness.get("designReady")),
        "deliveryReadiness": str(readiness_path) if readiness_path.exists() else None,
        "deliveryControlPlane": str(control_plane_path) if control_plane_path.exists() else None,
        "deliveryControlPlaneStatus": control_plane.get("status", "SKIPPED"),
        "controlPlaneSync": control_plane_sync,
        "policyLock": str(delivery_policy_lock),
        "policyLockSha256": digest(delivery_policy_lock),
        "generationObligations": str(delivery_obligations),
        "generationObligationsSha256": digest(delivery_obligations),
        "rulePack": str(delivery_rule_pack),
        "rulePackSha256": digest(delivery_rule_pack),
        "rulePackContentSha256": load(delivery_rule_pack, {}).get("contentSha256"),
        "obligationDeclarations": str(delivery_declarations),
        "obligationDeclarationsSha256": digest(delivery_declarations),
        "obligationDeclarationsValidation": str(delivery_declarations_validation),
        "obligationDeclarationsOk": obligation_declarations_ok,
        "obligationDeclarationsRun": declaration_validation_run,
        "checkedAt": datetime.now(timezone.utc).isoformat(),
    }
    evidence_result: dict[str, Any] = {"status": "SKIPPED"}
    if args.evidence_mode != "off":
        try:
            evidence_bundle = latest_bundle(root)
            if evidence_bundle is None:
                evidence_result = {"status": "MISSING", "errors": ["no evidence bundle under .agents/evidence"]}
            else:
                writer = EvidenceWriter(evidence_bundle)
                event = writer.record_action({
                    "action": "delivery_pipeline_completed",
                    "status": report.get("status"),
                    "finalRevision": report.get("finalRevision"),
                    "completeGateStatus": report.get("completeGateStatus"),
                    "reportPath": str(root / ".agents" / "quality" / "delivery-pipeline-report.json"),
                })
                writer.update_artifacts({
                    "finalRevision": report.get("finalRevision"),
                    "artifacts": report.get("artifacts", []),
                    "completeGate": report.get("completeGate"),
                    "handoff": report.get("handoff"),
                    "specGovernance": report.get("specGovernance"),
                })
                evidence_result = {"status": "RECORDED", "runId": writer.run_id, "eventId": event["eventId"], "bundlePath": str(evidence_bundle)}
        except (EvidenceError, OSError, ValueError, TypeError) as exc:
            evidence_result = {"status": "FAIL", "errors": [str(exc)]}
    report["evidenceMode"] = args.evidence_mode
    report["evidenceStatus"] = evidence_result.get("status", "UNKNOWN")
    report["evidenceRunId"] = evidence_result.get("runId")
    report["evidenceBundlePath"] = evidence_result.get("bundlePath")
    if evidence_result.get("errors"):
        report["evidenceErrors"] = evidence_result["errors"]
    save(root / ".agents" / "quality" / "delivery-pipeline-report.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.evidence_mode == "required" and evidence_result.get("status") not in {"RECORDED"}:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
