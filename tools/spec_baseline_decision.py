#!/usr/bin/env python3
"""Create and approve an evidence-bound specification baseline decision."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from spec_source_lock import build_lock, sha256
from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_schema_value(value: Any, schema_name: str) -> list[str]:
    schema = schema_load(SCHEMA_DIR / schema_name)
    return schema_validate(value, schema, schema)


def git(repository: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repository), *args],
        capture_output=True,
        check=False,
    )


def git_show(repository: Path, revision: str, path: str) -> bytes | None:
    result = git(repository, "show", f"{revision}:{path}")
    return result.stdout if result.returncode == 0 else None


def scope_relative(repository: Path, scope: Path) -> str:
    try:
        return scope.resolve().relative_to(repository.resolve()).as_posix()
    except ValueError as exc:
        raise ValueError("scope must be inside the repository") from exc


def committed_files(repository: Path, scope: Path, required_files: list[str], head: str) -> list[dict[str, Any]]:
    scope_rel = scope_relative(repository, scope)
    values: list[dict[str, Any]] = []
    for relative in sorted(required_files):
        repo_path = f"{scope_rel}/{relative}" if scope_rel not in {"", "."} else relative
        content = git_show(repository, head, repo_path)
        if content is None:
            raise ValueError(f"required file is absent from HEAD: {relative}")
        values.append({
            "path": relative,
            "sha256": hashlib.sha256(content).hexdigest(),
            "sizeBytes": len(content),
        })
    return values


def candidate_files(scope: Path, required_files: list[str]) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    for relative in sorted(required_files):
        path = (scope / relative).resolve()
        if not path.is_file():
            raise ValueError(f"required candidate file is missing: {relative}")
        values.append({
            "path": relative,
            "sha256": sha256(path),
            "sizeBytes": path.stat().st_size,
        })
    return values


def dirty_snapshot(repository: Path, scope: Path) -> list[dict[str, Any]]:
    scope_rel = scope_relative(repository, scope)
    result = git(repository, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", scope_rel)
    if result.returncode != 0:
        raise ValueError(result.stderr.decode("utf-8", errors="replace"))
    records = [record for record in result.stdout.decode("utf-8", errors="replace").split("\0") if record]
    values: list[dict[str, Any]] = []
    for record in records:
        if len(record) < 4:
            continue
        status = record[:2]
        raw_path = record[3:]
        path = (repository / raw_path).resolve()
        if status == "??":
            kind = "UNTRACKED_FILE"
        elif "D" in status or not path.exists():
            kind = "DELETED_FILE"
        elif status.strip():
            kind = "TRACKED_CHANGE"
        else:
            kind = "UNKNOWN"
        digest = sha256(path) if path.is_file() else None
        values.append({"status": status, "path": raw_path, "kind": kind, "sha256": digest})
    return values


def diff_snapshot(repository: Path, scope: Path, snapshot: list[dict[str, Any]]) -> tuple[str, dict[str, int]]:
    scope_rel = scope_relative(repository, scope)
    diff = git(repository, "diff", "--binary", "--no-ext-diff", "HEAD", "--", scope_rel)
    if diff.returncode != 0:
        raise ValueError(diff.stderr.decode("utf-8", errors="replace"))
    payload = bytearray(diff.stdout)
    files_changed = 0
    insertions = 0
    deletions = 0
    numstat = git(repository, "diff", "--numstat", "HEAD", "--", scope_rel)
    for line in numstat.stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        files_changed += 1
        insertions += int(parts[0]) if parts[0].isdigit() else 0
        deletions += int(parts[1]) if parts[1].isdigit() else 0
    for item in snapshot:
        if item["kind"] == "UNTRACKED_FILE" and item["sha256"]:
            payload.extend(f"\0{item['path']}\0{item['sha256']}".encode("utf-8"))
    return hashlib.sha256(bytes(payload)).hexdigest(), {
        "filesChanged": files_changed,
        "insertions": insertions,
        "deletions": deletions,
    }


def options() -> list[dict[str, Any]]:
    return [
        {
            "optionId": "ADOPT_COMMITTED_BASELINE",
            "label": "Adopt the committed Git baseline",
            "effect": "Discard the uncommitted local rule change as the canonical baseline and regenerate from HEAD.",
            "immediateActions": [
                "Create a clean checkout at the approved commit or revert scoped local changes.",
                "Generate a new source lock from the clean worktree.",
                "Regenerate affected artifacts in a new revision.",
            ],
            "blockedUntil": [
                "SOURCE_SCOPE_CLEAN",
                "SOURCE_LOCK_VERIFIED",
                "NEW_ARTIFACT_REVISION",
            ],
            "productionEligibility": "AFTER_CLEAN_SOURCE_LOCK",
        },
        {
            "optionId": "COMMIT_LOCAL_CHANGE",
            "label": "Commit the local specification change",
            "effect": "Promote the current local UI Resource rule change to a committed, approved Git baseline.",
            "immediateActions": [
                "Review and commit the scoped specification changes.",
                "Record the resulting commit as the approved baseline.",
                "Generate a new source lock from the clean commit.",
                "Regenerate affected artifacts in a new revision.",
            ],
            "blockedUntil": [
                "SOURCE_SCOPE_COMMITTED",
                "SOURCE_LOCK_VERIFIED",
                "NEW_ARTIFACT_REVISION",
            ],
            "productionEligibility": "AFTER_COMMIT_AND_NEW_SOURCE_LOCK",
        },
    ]


def evidence_fingerprint(source: dict[str, Any]) -> str:
    material = {
        "repository": source["repository"],
        "scope": source["scope"],
        "head": source["head"],
        "sourceState": source["sourceState"],
        "verificationStatus": source["verificationStatus"],
        "dirtyFiles": source["dirtyFiles"],
        "committedFiles": source["committedFiles"],
        "candidateFiles": source["candidateFiles"],
        "dirtySnapshot": source["dirtySnapshot"],
        "diffSha256": source["diffSha256"],
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def create_decision(
    repository: Path,
    scope: Path,
    source_id: str,
    required_files: list[str],
    decision_owner: str,
) -> dict[str, Any]:
    repository = repository.expanduser().absolute()
    scope = scope.expanduser().absolute()
    lock, lock_errors = build_lock(
        repository,
        scope,
        source_id,
        required_files,
        decision_owner,
        expected_commit=(git(repository, "rev-parse", "HEAD").stdout.decode().strip() or None),
    )
    if lock_errors:
        raise ValueError("; ".join(lock_errors))
    head = (lock.get("repository") or {}).get("head")
    if not head:
        raise ValueError("source has no HEAD commit")
    committed = committed_files(repository, scope, required_files, str(head))
    candidate = candidate_files(scope, required_files)
    snapshot = dirty_snapshot(repository, scope)
    diff_hash, diff_stat = diff_snapshot(repository, scope, snapshot)
    source = {
        "repository": (lock.get("repository") or {}).get("resolvedRoot") or str(repository.resolve()),
        "scope": str(scope.resolve()),
        "head": head,
        "branch": (lock.get("repository") or {}).get("branch"),
        "remote": (lock.get("repository") or {}).get("remote"),
        "sourceState": lock["sourceState"],
        "verificationStatus": lock["verificationStatus"],
        "dirtyFiles": list((lock.get("scope") or {}).get("dirtyFiles") or []),
        "committedFiles": committed,
        "candidateFiles": candidate,
        "dirtySnapshot": snapshot,
        "diffSha256": diff_hash,
        "diffStat": diff_stat,
    }
    source["evidenceFingerprint"] = evidence_fingerprint(source)
    identity = {
        "sourceId": source_id,
        "repository": source["repository"],
        "scope": source["scope"],
        "head": head,
        "dirtyFiles": source["dirtyFiles"],
        "diffSha256": diff_hash,
    }
    decision_id = "SBD-" + hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()[:16].upper()
    value = {
        "schemaVersion": 1,
        "decisionId": decision_id,
        "sourceId": source_id,
        "status": "PENDING",
        "createdAt": now(),
        "updatedAt": now(),
        "decisionOwner": decision_owner,
        "source": source,
        "options": options(),
        "approval": None,
        "invariants": {
            "humanDecisionRequired": True,
            "automaticApproval": False,
            "externalGateInherited": False,
            "oldRevisionRole": "HISTORICAL_ONLY",
        },
    }
    errors = validate_schema_value(value, "spec-baseline-decision.schema.json")
    if errors:
        raise ValueError("; ".join(errors))
    return value


def validate_decision(value: dict[str, Any]) -> list[str]:
    errors = validate_schema_value(value, "spec-baseline-decision.schema.json")
    option_ids = [item.get("optionId") for item in value.get("options", [])]
    if sorted(option_ids) != ["ADOPT_COMMITTED_BASELINE", "COMMIT_LOCAL_CHANGE"]:
        errors.append("decision must contain exactly the two supported options")
    if value.get("status") == "APPROVED":
        approval = value.get("approval") or {}
        if approval.get("selectedOption") not in option_ids:
            errors.append("approved option is not declared")
    return errors


def decide(
    decision_path: Path,
    selected_option: str,
    approved_by: str,
    approval_ref: str,
    rationale: str,
    out_path: Path,
) -> dict[str, Any]:
    data = json.loads(decision_path.read_text(encoding="utf-8"))
    errors = validate_decision(data)
    if errors:
        raise ValueError("; ".join(errors))
    if data.get("status") != "PENDING":
        raise ValueError(f"decision is not PENDING: {data.get('status')}")
    if selected_option not in {item["optionId"] for item in data["options"]}:
        raise ValueError(f"unsupported selected option: {selected_option}")
    source = data.get("source") or {}
    required_files = [item["path"] for item in source.get("committedFiles", [])]
    fresh = create_decision(
        Path(str(source.get("repository") or "")),
        Path(str(source.get("scope") or "")),
        str(data.get("sourceId") or ""),
        required_files,
        str(data.get("decisionOwner") or ""),
    )
    if fresh["source"]["evidenceFingerprint"] != source.get("evidenceFingerprint"):
        raise ValueError("decision evidence is stale; regenerate the baseline decision before approval")
    data["status"] = "APPROVED"
    data["updatedAt"] = now()
    data["approval"] = {
        "selectedOption": selected_option,
        "approvedBy": approved_by,
        "approvedAt": now(),
        "approvalRef": approval_ref,
        "rationale": rationale,
    }
    errors = validate_decision(data)
    if errors:
        raise ValueError("; ".join(errors))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data



def render_markdown(value: dict[str, Any]) -> str:
    source = value["source"]
    approval = value.get("approval") or {}
    lines = [
        f"# Specification Baseline Decision — {value['decisionId']}",
        "",
        f"- Status: `{value['status']}`",
        f"- Source: `{value['sourceId']}`",
        f"- Repository: `{source['repository']}`",
        f"- Scope: `{source['scope']}`",
        f"- HEAD: `{source['head']}`",
        f"- Source state: `{source['sourceState']}`",
        f"- Verification: `{source['verificationStatus']}`",
        f"- Evidence fingerprint: `{source['evidenceFingerprint']}`",
        f"- Diff SHA-256: `{source['diffSha256']}`",
        f"- Diff stat: {source['diffStat']['filesChanged']} files, +{source['diffStat']['insertions']} / -{source['diffStat']['deletions']}",
        "",
        "## Dirty files",
        "",
    ]
    lines.extend(f"- `{item}`" for item in source["dirtyFiles"]) if source["dirtyFiles"] else lines.append("- none")
    lines.extend(["", "## Options", ""])
    for option in value["options"]:
        lines.extend([
            f"### `{option['optionId']}`",
            "",
            option["effect"],
            "",
            "Immediate actions:",
        ])
        lines.extend(f"- {item}" for item in option["immediateActions"])
        lines.extend(["", "Blocked until:"])
        lines.extend(f"- `{item}`" for item in option["blockedUntil"])
        lines.append("")
    lines.extend(["## Approval", ""])
    if value["status"] == "APPROVED":
        lines.extend([
            f"- Selected: `{approval['selectedOption']}`",
            f"- Approved by: `{approval['approvedBy']}`",
            f"- Approval ref: `{approval['approvalRef']}`",
            f"- Rationale: {approval['rationale']}",
        ])
    else:
        lines.append("Pending explicit human decision. Automatic approval is disabled.")
    lines.extend([
        "",
        "## Invariants",
        "",
        "- Human decision required: `true`",
        "- Automatic approval: `false`",
        "- External gate inherited: `false`",
        "- Old revision role: `HISTORICAL_ONLY`",
    ])
    return "\n".join(lines) + "\n"

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create", help="Create a pending baseline decision from committed and local evidence.")
    create.add_argument("--repository", type=Path, required=True)
    create.add_argument("--scope", type=Path, required=True)
    create.add_argument("--source-id", required=True)
    create.add_argument("--required-file", action="append", required=True)
    create.add_argument("--decision-owner", required=True)
    create.add_argument("--out", type=Path, required=True)
    create.add_argument("--markdown-out", type=Path)
    create.add_argument("--json", action="store_true")

    approve = sub.add_parser("decide", help="Record an explicit human approval for one option.")
    approve.add_argument("--decision", type=Path, required=True)
    approve.add_argument("--select", required=True, choices=["ADOPT_COMMITTED_BASELINE", "COMMIT_LOCAL_CHANGE"])
    approve.add_argument("--approved-by", required=True)
    approve.add_argument("--approval-ref", required=True)
    approve.add_argument("--rationale", required=True)
    approve.add_argument("--out", type=Path, required=True)
    approve.add_argument("--markdown-out", type=Path)
    approve.add_argument("--json", action="store_true")

    verify = sub.add_parser("verify", help="Validate a decision document and its approval structure.")
    verify.add_argument("--decision", type=Path, required=True)
    verify.add_argument("--json", action="store_true")

    args = parser.parse_args()
    if args.command == "create":
        value = create_decision(args.repository, args.scope, args.source_id, args.required_file, args.decision_owner)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        markdown_out = args.markdown_out or args.out.with_suffix(".md")
        markdown_out.parent.mkdir(parents=True, exist_ok=True)
        markdown_out.write_text(render_markdown(value), encoding="utf-8")
        result = {"status": "PASS", "decisionStatus": value["status"], "decisionId": value["decisionId"], "sourceState": value["source"]["sourceState"], "dirtyFiles": value["source"]["dirtyFiles"], "diffSha256": value["source"]["diffSha256"], "out": str(args.out.resolve()), "markdown": str(markdown_out.resolve())}
        print(json.dumps({**result, "document": value} if args.json else result, ensure_ascii=False, indent=2 if args.json else None))
        return 0
    if args.command == "decide":
        value = decide(args.decision, args.select, args.approved_by, args.approval_ref, args.rationale, args.out)
        markdown_out = args.markdown_out or args.out.with_suffix(".md")
        markdown_out.parent.mkdir(parents=True, exist_ok=True)
        markdown_out.write_text(render_markdown(value), encoding="utf-8")
        result = {"status": "PASS", "decisionStatus": value["status"], "selectedOption": value["approval"]["selectedOption"], "out": str(args.out.resolve()), "markdown": str(markdown_out.resolve())}
        print(json.dumps({**result, "document": value} if args.json else result, ensure_ascii=False, indent=2 if args.json else None))
        return 0
    value = json.loads(args.decision.read_text(encoding="utf-8"))
    errors = validate_decision(value)
    result = {"status": "PASS" if not errors else "FAIL", "decisionStatus": value.get("status"), "errors": errors, "decision": str(args.decision.resolve())}
    print(json.dumps(result, ensure_ascii=False, indent=2 if args.json else None))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
