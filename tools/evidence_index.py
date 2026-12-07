#!/usr/bin/env python3
"""Query, export, inspect retention and archive execution evidence bundles.

This tool is the controlled access surface for the Execution Evidence Plane. It
does not modify sealed evidence except for an approved archive move.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from execution_evidence import (
    EvidenceError,
    list_bundles,
    load_evidence_policy,
    read_json,
    read_jsonl,
    sha256_file,
    verify_bundle,
)

SCHEMA_VERSION = 1


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def require_role(policy: dict[str, Any], role: str, key: str) -> list[str]:
    allowed = (policy.get("access") or {}).get(key) or []
    if role not in allowed:
        return [f"role {role!r} is not allowed for {key}; allowed={allowed}"]
    return []


def resolve_bundle(run_root: Path, bundle: Path | None) -> Path | None:
    if bundle:
        return bundle.expanduser().resolve()
    pointer = run_root.expanduser().resolve() / ".agents" / "evidence" / "current.json"
    if not pointer.exists():
        return None
    try:
        data = load_json(pointer)
    except Exception:
        return None
    candidate = run_root.expanduser().resolve() / ".agents" / "evidence" / str(data.get("bundlePath", ""))
    return candidate.resolve() if candidate.exists() else None


def inspect_bundle(bundle: Path) -> tuple[dict[str, Any] | None, list[str]]:
    manifest_path = bundle / "run-manifest.json"
    if not manifest_path.exists():
        return None, [f"missing run-manifest.json: {bundle}"]
    try:
        manifest = read_json(manifest_path)
    except Exception as exc:
        return None, [f"invalid run-manifest.json: {exc}"]
    if manifest.get("status") == "SEALED":
        verification = verify_bundle(bundle)
        return manifest, [] if verification.get("status") == "PASS" else verification.get("errors", ["evidence verification failed"])
    return manifest, []


def query(args: argparse.Namespace) -> dict[str, Any]:
    policy = load_evidence_policy(args.policy)
    errors = require_role(policy, args.role, "readerRoles")
    if errors:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": errors}
    bundle = resolve_bundle(args.run_root, args.bundle)
    if bundle is None:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": ["no evidence bundle found"]}
    manifest, errors = inspect_bundle(bundle)
    if errors:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "bundlePath": str(bundle), "errors": errors}
    events = read_jsonl(bundle / "events.jsonl")
    if args.event_type:
        events = [event for event in events if event.get("type") == args.event_type]
    if args.executor_id:
        events = [event for event in events if (event.get("actor") or {}).get("executorId") == args.executor_id]
    if args.finding_id:
        events = [event for event in events if args.finding_id in json.dumps(event.get("payload"), ensure_ascii=False)]
    if args.rule_id:
        events = [event for event in events if args.rule_id in json.dumps(event.get("payload"), ensure_ascii=False)]
    total = len(events)
    events = events[-args.limit:] if args.limit else events
    return {
        "schemaVersion": SCHEMA_VERSION,
        "status": "PASS",
        "bundlePath": str(bundle),
        "runId": manifest.get("runId"),
        "workflowId": manifest.get("workflowId"),
        "manifestStatus": manifest.get("status"),
        "accessRole": args.role,
        "totalMatched": total,
        "returned": len(events),
        "events": events,
    }


def export(args: argparse.Namespace) -> dict[str, Any]:
    policy = load_evidence_policy(args.policy)
    errors = require_role(policy, args.role, "exporterRoles")
    if errors:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": errors}
    bundle = resolve_bundle(args.run_root, args.bundle)
    if bundle is None:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": ["no evidence bundle found"]}
    manifest, errors = inspect_bundle(bundle)
    if errors:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "bundlePath": str(bundle), "errors": errors}
    if manifest.get("status") != "SEALED" and (policy.get("export") or {}).get("requireSealed", True):
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "bundlePath": str(bundle), "errors": ["export requires a SEALED evidence bundle"]}
    out = args.out.expanduser().resolve()
    if out.exists() and any(out.iterdir()):
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": [f"export directory is not empty: {out}"]}
    out.mkdir(parents=True, exist_ok=True)
    copied: dict[str, str] = {}
    include_raw = bool((policy.get("export") or {}).get("includeRawFiles", True))
    for source in sorted(bundle.rglob("*")):
        if not source.is_file():
            continue
        rel = source.relative_to(bundle)
        if not include_raw and rel.name.endswith(".jsonl"):
            continue
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied[str(rel)] = sha256_file(target)
    export_manifest = {
        "schemaVersion": SCHEMA_VERSION,
        "status": "EXPORTED",
        "runId": manifest.get("runId"),
        "workflowId": manifest.get("workflowId"),
        "sourceBundle": str(bundle),
        "exportedAt": now(),
        "exportedByRole": args.role,
        "evidencePolicyId": manifest.get("evidencePolicyId") or policy.get("policyId"),
        "classification": manifest.get("classification") or policy.get("classification"),
        "trainingEligible": False,
        "files": copied,
    }
    write_json(out / "evidence-export-manifest.json", export_manifest)
    return {"schemaVersion": SCHEMA_VERSION, "status": "EXPORTED", "out": str(out), "fileCount": len(copied), "exportManifest": str(out / "evidence-export-manifest.json")}


def retention(args: argparse.Namespace) -> dict[str, Any]:
    policy = load_evidence_policy(args.policy)
    errors = require_role(policy, args.role, "readerRoles")
    if errors:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": errors}
    now_dt = datetime.now(timezone.utc)
    items = []
    for bundle in list_bundles(args.run_root):
        manifest_path = bundle / "run-manifest.json"
        if not manifest_path.exists():
            items.append({"bundlePath": str(bundle), "status": "INVALID", "errors": ["missing manifest"]})
            continue
        try:
            manifest = read_json(manifest_path)
        except Exception as exc:
            items.append({"bundlePath": str(bundle), "status": "INVALID", "errors": [str(exc)]})
            continue
        retain_until = manifest.get("retainUntil")
        expired = False
        if retain_until:
            try:
                expired = datetime.fromisoformat(str(retain_until).replace("Z", "+00:00")) <= now_dt
            except ValueError:
                expired = False
        items.append({
            "runId": manifest.get("runId"),
            "bundlePath": str(bundle),
            "status": manifest.get("status"),
            "classification": manifest.get("classification"),
            "retentionDays": manifest.get("retentionDays"),
            "retainUntil": retain_until,
            "expired": expired,
            "trainingEligible": manifest.get("trainingEligible", False),
        })
    return {"schemaVersion": SCHEMA_VERSION, "status": "PASS", "policyId": policy.get("policyId"), "bundles": items}


def archive(args: argparse.Namespace) -> dict[str, Any]:
    policy = load_evidence_policy(args.policy)
    errors = require_role(policy, args.role, "archiverRoles")
    if errors:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": errors}
    bundle = resolve_bundle(args.run_root, args.bundle)
    if bundle is None:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": ["no evidence bundle found"]}
    manifest, errors = inspect_bundle(bundle)
    if errors:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "bundlePath": str(bundle), "errors": errors}
    if not args.approval:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": ["archive requires an approval file"]}
    approval = load_json(args.approval.expanduser().resolve())
    approval_errors = []
    if approval.get("schemaVersion") != 1:
        approval_errors.append("approval schemaVersion must be 1")
    if approval.get("runId") != manifest.get("runId"):
        approval_errors.append("approval runId does not match bundle")
    for key in ("approvalId", "approvedBy", "approvedAt", "reason"):
        if not approval.get(key):
            approval_errors.append(f"approval missing {key}")
    if approval_errors:
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": approval_errors}
    archive_root = args.run_root.expanduser().resolve() / ".agents" / "evidence" / "archive"
    archive_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = archive_root / f"{manifest.get('runId')}-{stamp}"
    if target.exists():
        return {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": [f"archive target exists: {target}"]}
    shutil.move(str(bundle), str(target))
    log_path = archive_root / "archive-log.jsonl"
    log_record = approval | {"archivedAt": now(), "sourceBundle": str(bundle), "targetBundle": str(target), "archivedByRole": args.role}
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(log_record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
    return {"schemaVersion": SCHEMA_VERSION, "status": "ARCHIVED", "runId": manifest.get("runId"), "target": str(target), "approvalId": approval.get("approvalId")}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("query", "query redacted evidence events"), ("export", "export a sealed evidence bundle")):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("--run-root", type=Path, required=True)
        command.add_argument("--bundle", type=Path)
        command.add_argument("--role", required=True)
        command.add_argument("--policy", type=Path)
        if name == "query":
            command.add_argument("--event-type")
            command.add_argument("--executor-id")
            command.add_argument("--finding-id")
            command.add_argument("--rule-id")
            command.add_argument("--limit", type=int, default=100)
        else:
            command.add_argument("--out", type=Path, required=True)
    retention_parser = sub.add_parser("retention", help="list retention state")
    retention_parser.add_argument("--run-root", type=Path, required=True)
    retention_parser.add_argument("--role", required=True)
    retention_parser.add_argument("--policy", type=Path)
    archive_parser = sub.add_parser("archive", help="archive a bundle with explicit approval")
    archive_parser.add_argument("--run-root", type=Path, required=True)
    archive_parser.add_argument("--bundle", type=Path)
    archive_parser.add_argument("--role", required=True)
    archive_parser.add_argument("--approval", type=Path, required=True)
    archive_parser.add_argument("--policy", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "query":
            result = query(args)
        elif args.command == "export":
            result = export(args)
        elif args.command == "retention":
            result = retention(args)
        else:
            result = archive(args)
    except (OSError, ValueError, EvidenceError, json.JSONDecodeError) as exc:
        result = {"schemaVersion": SCHEMA_VERSION, "status": "FAIL", "errors": [str(exc)]}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") not in {"FAIL"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
