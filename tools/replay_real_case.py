#!/usr/bin/env python3
"""Replay a declared real-case repair package through the mainline orchestrator.

The manifest supplies real candidate artifacts, Findings, human decisions,
Patch records and a reverify report. The tool does not synthesize missing
evidence. It initializes a run, registers the delivery handoff, records the
imported evidence and invokes the mainline reentry command.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from execution_evidence import EvidenceWriter, latest_bundle


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def records(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise ValueError(f"missing input: {path}")
    text = path.read_text(encoding="utf-8")
    try:
        value = json.loads(text)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if isinstance(value, dict):
            return [value]
    except json.JSONDecodeError:
        pass
    out = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if line.strip():
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"{path}:{line_no}: expected JSON object")
            out.append(value)
    return out


def run(command: list[str], cwd: Path) -> dict[str, Any]:
    proc = subprocess.run(command, cwd=cwd, text=True, capture_output=True)
    try:
        parsed = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except json.JSONDecodeError:
        parsed = {}
    return {"returnCode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr, "result": parsed}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    root = args.run_root.expanduser().resolve()
    output = args.out.expanduser().resolve() if args.out else root / ".agents" / "reviews" / "real-case-replay.json"
    report: dict[str, Any] = {
        "schemaVersion": 1,
        "status": "FAIL",
        "caseId": None,
        "workflowId": None,
        "finalRevision": None,
        "reentryStatus": "NOT_RUN",
        "evidenceBundlePath": None,
        "finalGateStatus": "NOT_RUN",
        "errors": [],
        "checkedAt": now(),
    }
    try:
        manifest = load_json(args.manifest.expanduser().resolve())
        case_id = str(manifest.get("caseId") or "").strip()
        workflow_id = str(manifest.get("workflowId") or "").strip()
        requirement_name = str(manifest.get("requirementName") or case_id).strip()
        revision = str(manifest.get("revision") or "").strip()
        to_stage = str(manifest.get("toStage") or "DELIVERY_REVIEW")
        artifacts = manifest.get("artifacts") or []
        required = {
            "caseId": case_id,
            "workflowId": workflow_id,
            "revision": revision,
            "findingsPath": manifest.get("findingsPath"),
            "decisionsPath": manifest.get("decisionsPath"),
            "patchesPath": manifest.get("patchesPath"),
            "reverifyPath": manifest.get("reverifyPath"),
        }
        missing = [key for key, value in required.items() if not value]
        if missing:
            raise ValueError(f"manifest missing required fields: {missing}")
        if not isinstance(artifacts, list) or not artifacts:
            raise ValueError("manifest artifacts must be a non-empty array")
        resolved_artifacts = []
        for item in artifacts:
            path = Path(str(item.get("path", "")))
            path = path.resolve() if path.is_absolute() else (args.manifest.parent / path).resolve()
            if not path.is_file():
                raise ValueError(f"artifact missing: {path}")
            resolved_artifacts.append({"kind": str(item.get("kind") or "ARTIFACT"), "path": str(path), "sha256": sha256(path)})
        findings_path = Path(str(manifest["findingsPath"]))
        decisions_path = Path(str(manifest["decisionsPath"]))
        patches_path = Path(str(manifest["patchesPath"]))
        reverify_path = Path(str(manifest["reverifyPath"]))
        for path in (findings_path, decisions_path, patches_path, reverify_path):
            if not path.is_absolute():
                path = (args.manifest.parent / path).resolve()
        findings_path = findings_path if findings_path.is_absolute() else (args.manifest.parent / findings_path).resolve()
        decisions_path = decisions_path if decisions_path.is_absolute() else (args.manifest.parent / decisions_path).resolve()
        patches_path = patches_path if patches_path.is_absolute() else (args.manifest.parent / patches_path).resolve()
        reverify_path = reverify_path if reverify_path.is_absolute() else (args.manifest.parent / reverify_path).resolve()
        finding_records = records(findings_path)
        decision_records = records(decisions_path)
        patch_records = records(patches_path)
        reverify = load_json(reverify_path)
        if root.exists() and any(root.iterdir()):
            raise ValueError(f"replay run-root must be empty: {root}")
        root.mkdir(parents=True, exist_ok=True)
        safe_case = re.sub(r"[^A-Za-z0-9._-]+", "-", case_id)
        evidence_run_id = str(manifest.get("evidenceRunId") or f"replay-{safe_case}-{revision}")
        init = run([sys.executable, "-B", str(Path(__file__).resolve().parent / "orchestrate.py"), "init", "--run-root", str(root), "--workflow-id", workflow_id, "--requirement-name", requirement_name, "--case-id", case_id, "--evidence-run-id", evidence_run_id, "--rule-pack-id", str(manifest.get("rulePackId") or "REAL_CASE_REPLAY"), "--rule-pack-hash", str(manifest.get("rulePackHash") or "")], root)
        if init["returnCode"] != 0 or init["result"].get("status") != "READY":
            raise ValueError(f"orchestrate init failed: {init}")
        handoff_path = root / ".agents" / "handoffs" / "real-case-delivery.handoff.json"
        handoff = {
            "schemaVersion": 1,
            "handoffId": f"HO-REPLAY-{safe_case}-{revision}",
            "workflowId": workflow_id,
            "fromAgent": "delivery-producer",
            "toAgents": ["delivery-reviewer"],
            "phase": "delivery",
            "revision": revision,
            "artifacts": resolved_artifacts,
            "decisions": [str(item.get("decisionId")) for item in decision_records if item.get("decisionId")],
            "openFindings": [],
            "unknowns": [],
            "requestedReviews": ["prd-completeness", "delivery-bundle"],
            "createdAt": now(),
            "producerContextId": f"replay-producer-{safe_case}",
            "artifactProfile": str(manifest.get("artifactProfile") or "PRD_PLUS_PROTOTYPE"),
            "prototypeStatus": str(manifest.get("prototypeStatus") or "TRIGGERED"),
            "uiOwnership": str(manifest.get("uiOwnership") or "LOCAL"),
        }
        handoff_path.parent.mkdir(parents=True, exist_ok=True)
        handoff_path.write_text(json.dumps(handoff, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        register = run([sys.executable, "-B", str(Path(__file__).resolve().parent / "orchestrate.py"), "register-handoff", "--run-root", str(root), "--file", str(handoff_path)], root)
        if register["returnCode"] != 0 or register["result"].get("status") not in {"REGISTERED"}:
            raise ValueError(f"handoff registration failed: {register}")
        writer = EvidenceWriter.open_latest(root)
        for item in finding_records:
            writer.record_finding(item)
        for item in decision_records:
            writer.record_decision(item)
        for item in patch_records:
            writer.record_patch(item)
        writer.update_artifacts({"finalRevision": revision, "artifacts": resolved_artifacts})
        writer.record_reverify(reverify)
        finding_ids = [str(item.get("findingId")) for item in finding_records if item.get("findingId")]
        reentry_cmd = [
            sys.executable, "-B", str(Path(__file__).resolve().parent / "orchestrate.py"), "reentry",
            "--run-root", str(root), "--handoff", str(handoff_path), "--revision", revision,
            "--reverify", str(reverify_path), "--to-stage", to_stage,
        ]
        if finding_ids:
            reentry_cmd.extend(["--finding-ids", *finding_ids])
        reentry = run(reentry_cmd, root)
        report.update({
            "caseId": case_id,
            "workflowId": workflow_id,
            "finalRevision": revision,
            "reentryStatus": reentry["result"].get("status", "FAIL"),
            "evidenceBundlePath": str(writer.bundle_dir),
            "reentryResult": reentry["result"],
            "findingCount": len(finding_records),
            "decisionCount": len(decision_records),
            "patchCount": len(patch_records),
            "artifactCount": len(resolved_artifacts),
            "status": "PASS" if reentry["result"].get("status") == "ACCEPTED" else "FAIL",
        })
        if report["status"] != "PASS":
            report["errors"].append("mainline reentry was not accepted")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        report["status"] = "FAIL"
        report["errors"].append(str(exc))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
