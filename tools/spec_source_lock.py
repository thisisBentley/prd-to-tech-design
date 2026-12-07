#!/usr/bin/env python3
"""Create and verify a byte-bound lock for an external specification source."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(repository: Path, *args: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repository), *args],
        text=True,
        capture_output=True,
        check=False,
        timeout=timeout,
    )


def git_value(repository: Path, *args: str) -> str | None:
    result = git(repository, *args)
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value or None


def parse_status(output: str) -> list[str]:
    return [line for line in output.splitlines() if line.strip()]


def repository_state(repository: Path, scope: Path) -> tuple[dict[str, Any], list[str], list[str]]:
    errors: list[str] = []
    git_root = git_value(repository, "rev-parse", "--show-toplevel")
    if not git_root:
        return {
            "root": str(repository),
            "resolvedRoot": str(repository),
            "gitRoot": None,
            "branch": None,
            "head": None,
            "headSubject": None,
            "remote": None,
            "worktreeDirty": False,
        }, [], ["SOURCE_NOT_GIT_REPOSITORY"]

    git_root_path = Path(git_root).resolve()
    head = git_value(git_root_path, "rev-parse", "HEAD")
    branch = git_value(git_root_path, "branch", "--show-current")
    subject = git_value(git_root_path, "show", "-s", "--format=%s", "HEAD")
    remote = git_value(git_root_path, "config", "--get", "remote.origin.url")
    all_status = git(git_root_path, "status", "--porcelain=v1", "--untracked-files=all")
    if all_status.returncode != 0:
        errors.append(f"GIT_STATUS_FAILED: {all_status.stderr.strip()}")
    try:
        scope_rel = scope.resolve().relative_to(git_root_path).as_posix()
    except ValueError:
        errors.append("SCOPE_OUTSIDE_REPOSITORY")
        scope_rel = "."
    scoped_status = git(git_root_path, "status", "--porcelain=v1", "--untracked-files=all", "--", scope_rel)
    if scoped_status.returncode != 0:
        errors.append(f"GIT_SCOPE_STATUS_FAILED: {scoped_status.stderr.strip()}")
    dirty_files = parse_status(scoped_status.stdout)
    return {
        "root": str(repository),
        "resolvedRoot": str(repository),
        "gitRoot": str(git_root_path),
        "branch": branch,
        "head": head,
        "headSubject": subject,
        "remote": remote,
        "worktreeDirty": bool(parse_status(all_status.stdout)),
    }, dirty_files, errors


def collect_files(scope: Path, required_files: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    scope = scope.resolve()
    files: list[dict[str, Any]] = []
    errors: list[str] = []
    for value in required_files:
        candidate = Path(value)
        path = (candidate if candidate.is_absolute() else scope / candidate).resolve()
        try:
            relative = path.relative_to(scope).as_posix()
        except ValueError:
            errors.append(f"REQUIRED_FILE_OUTSIDE_SCOPE: {value}")
            continue
        if not path.is_file():
            errors.append(f"REQUIRED_FILE_MISSING: {relative}")
            continue
        files.append({"path": relative, "sha256": sha256(path), "sizeBytes": path.stat().st_size})
    return sorted(files, key=lambda item: item["path"]), errors


def commit_matches(observed: str | None, expected: str | None) -> bool:
    if not observed or not expected:
        return False
    return observed.lower().startswith(expected.lower()) or expected.lower().startswith(observed.lower())


def remote_check(repository: Path, remote: str | None, ref: str | None) -> dict[str, Any]:
    checked_at = now()
    if not remote:
        return {
            "status": "UNREACHABLE",
            "method": "LS_REMOTE",
            "expectedCommitStatus": "ABSENT",
            "expectedCommit": None,
            "remote": None,
            "ref": ref,
            "observedCommit": None,
            "checkedAt": checked_at,
            "reason": "no remote supplied",
        }
    selected_ref = ref or "HEAD"
    try:
        result = git(repository, "ls-remote", remote, selected_ref, timeout=45)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {
            "status": "UNREACHABLE",
            "method": "LS_REMOTE",
            "expectedCommitStatus": "ABSENT",
            "expectedCommit": None,
            "remote": remote,
            "ref": selected_ref,
            "observedCommit": None,
            "checkedAt": checked_at,
            "reason": str(exc),
        }
    if result.returncode != 0:
        return {
            "status": "UNREACHABLE",
            "method": "LS_REMOTE",
            "expectedCommitStatus": "ABSENT",
            "expectedCommit": None,
            "remote": remote,
            "ref": selected_ref,
            "observedCommit": None,
            "checkedAt": checked_at,
            "reason": result.stderr.strip() or result.stdout.strip() or "git ls-remote failed",
        }
    first = next((line for line in result.stdout.splitlines() if line.strip()), "")
    observed = first.split()[0] if first else None
    return {
        "status": "MATCH" if observed else "MISMATCH",
        "method": "LS_REMOTE",
        "expectedCommitStatus": "ABSENT",
        "expectedCommit": None,
        "remote": remote,
        "ref": selected_ref,
        "observedCommit": observed,
        "checkedAt": checked_at,
        "reason": None if observed else "remote ref returned no commit",
    }


def derive_verification(
    head: str | None,
    expected_commit: str | None,
    verify_remote: bool,
    remote_result: dict[str, Any] | None,
) -> tuple[str, str, dict[str, Any]]:
    if expected_commit:
        commit_ok = commit_matches(head, expected_commit)
        expected_status = "MATCH" if commit_ok else "MISMATCH"
    else:
        commit_ok = True
        expected_status = "ABSENT"

    if verify_remote and remote_result is not None:
        observed = remote_result.get("observedCommit")
        remote_status = remote_result.get("status")
        if remote_status == "UNREACHABLE":
            verification = "UNREACHABLE"
        elif not observed:
            verification = "MISMATCH"
        elif expected_commit and not commit_matches(str(observed), expected_commit):
            verification = "MISMATCH"
        elif head and str(observed).lower() != head.lower():
            verification = "MISMATCH"
        else:
            verification = "VERIFIED_REMOTE"
        remote_result["expectedCommit"] = expected_commit
        remote_result["expectedCommitStatus"] = expected_status
        remote_result["status"] = "MATCH" if verification == "VERIFIED_REMOTE" else remote_status if remote_status == "UNREACHABLE" else "MISMATCH"
        return verification, expected_status, remote_result

    if expected_commit:
        verification = "VERIFIED_PINNED" if commit_ok else "MISMATCH"
    else:
        verification = "UNVERIFIED"
    return verification, expected_status, {
        "status": "NOT_CHECKED",
        "method": "EXPECTED_COMMIT" if expected_commit else "NOT_CHECKED",
        "expectedCommitStatus": expected_status,
        "expectedCommit": expected_commit,
        "remote": None,
        "ref": None,
        "observedCommit": head,
        "checkedAt": now(),
        "reason": None if expected_commit else "no expected commit or remote verification supplied",
    }


def overall_status(source_state: str, verification_status: str, file_errors: list[str]) -> str:
    if source_state == "MISSING":
        return "MISSING"
    if source_state == "NON_GIT":
        return "NON_GIT"
    if file_errors:
        return "UNVERIFIED"
    if source_state == "DIRTY_WORKTREE":
        return "DIRTY"
    if source_state == "NO_COMMIT":
        return "UNVERIFIED"
    if verification_status == "VERIFIED_PINNED" or verification_status == "VERIFIED_REMOTE":
        return "VERIFIED"
    if verification_status == "MISMATCH":
        return "MISMATCH"
    if verification_status == "UNREACHABLE":
        return "UNREACHABLE"
    return "UNVERIFIED"


def build_lock(
    repository: Path,
    scope: Path,
    source_id: str,
    required_files: list[str],
    locked_by: str,
    expected_commit: str | None = None,
    verify_remote: bool = False,
    remote: str | None = None,
    remote_ref: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    repository_root = repository.expanduser().absolute()
    scope_root = scope.expanduser().absolute()
    repository = repository_root.resolve()
    scope = scope_root.resolve()
    errors: list[str] = []
    if not repository.exists() or not repository.is_dir():
        errors.append("REPOSITORY_MISSING")
    if not scope.exists():
        errors.append("SCOPE_MISSING")

    if errors:
        source_state = "MISSING"
        repository_info = {
            "root": str(repository),
            "resolvedRoot": str(repository),
            "gitRoot": None,
            "branch": None,
            "head": None,
            "headSubject": None,
            "remote": None,
            "worktreeDirty": False,
        }
        dirty_files: list[str] = []
        files: list[dict[str, Any]] = []
    else:
        repository_info, dirty_files, repo_errors = repository_state(repository, scope)
        repository_info["root"] = str(repository_root)
        errors.extend(repo_errors)
        files, file_errors = collect_files(scope, required_files)
        errors.extend(file_errors)
        if repository_info["gitRoot"] is None:
            source_state = "NON_GIT"
        elif not repository_info["head"]:
            source_state = "NO_COMMIT"
        elif dirty_files:
            source_state = "DIRTY_WORKTREE"
        else:
            source_state = "COMMITTED_CLEAN"

    head = repository_info["head"]
    remote_result = remote_check(repository, remote, remote_ref) if verify_remote and repository_info["gitRoot"] else None
    verification_status, expected_status, verification = derive_verification(
        head, expected_commit, verify_remote and repository_info["gitRoot"] is not None, remote_result
    )
    if source_state == "DIRTY_WORKTREE" and verification_status.startswith("VERIFIED"):
        # The commit may be verified while the working copy used for generation is not.
        pass
    status = overall_status(source_state, verification_status, [item for item in errors if item.startswith("REQUIRED_FILE")])

    identity = {
        "sourceId": source_id,
        "head": head,
        "scope": str(scope),
        "requiredFiles": sorted(required_files),
        "files": files,
        "verificationStatus": verification_status,
    }
    lock_id = "SPEC-" + hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()[:12].upper()
    lock = {
        "schemaVersion": 1,
        "lockId": lock_id,
        "sourceId": source_id,
        "sourceState": source_state,
        "verificationStatus": verification_status,
        "status": status,
        "repository": repository_info,
        "scope": {
            "root": str(scope_root),
            "resolvedRoot": str(scope),
            "requiredFiles": sorted(required_files),
            "dirty": bool(dirty_files),
            "dirtyFiles": dirty_files,
        },
        "files": files,
        "remoteVerification": verification,
        "lockedAt": now(),
        "lockedBy": locked_by,
    }
    schema_errors = validate_schema_value(lock, "spec-source-lock.schema.json")
    errors.extend(schema_errors)
    return lock, errors


def validate_schema_value(value: Any, schema_name: str) -> list[str]:
    schema = schema_load(SCHEMA_DIR / schema_name)
    return schema_validate(value, schema, schema)


def verify_lock(lock_path: Path) -> dict[str, Any]:
    lock_path = lock_path.expanduser().resolve()
    checked_at = now()
    if not lock_path.is_file():
        return {
            "schemaVersion": 1,
            "status": "FAIL",
            "lockPath": str(lock_path),
            "lockSha256": "0" * 64,
            "sourceState": "MISSING",
            "verificationStatus": "UNVERIFIED",
            "fileDrift": True,
            "errors": ["LOCK_MISSING"],
            "observed": {"head": None, "scopeDirty": False, "dirtyFiles": [], "missingFiles": [], "changedFiles": []},
            "checkedAt": checked_at,
        }
    lock_digest = sha256(lock_path)
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {
            "schemaVersion": 1,
            "status": "FAIL",
            "lockPath": str(lock_path),
            "lockSha256": lock_digest,
            "sourceState": "UNKNOWN",
            "verificationStatus": "UNKNOWN",
            "fileDrift": True,
            "errors": [f"LOCK_INVALID: {exc}"],
            "observed": {"head": None, "scopeDirty": False, "dirtyFiles": [], "missingFiles": [], "changedFiles": []},
            "checkedAt": checked_at,
        }

    errors: list[str] = []
    errors.extend(validate_schema_value(lock, "spec-source-lock.schema.json"))
    repository = Path(str((lock.get("repository") or {}).get("resolvedRoot") or ""))
    scope = Path(str((lock.get("scope") or {}).get("resolvedRoot") or ""))
    required = list((lock.get("scope") or {}).get("requiredFiles") or [])
    observed_state, dirty_files, repo_errors = repository_state(repository, scope) if repository.is_dir() and scope.exists() else ({}, [], ["SOURCE_MISSING"])
    errors.extend(repo_errors)

    locked_head = (lock.get("repository") or {}).get("head")
    observed_head = observed_state.get("head") if observed_state else None
    if locked_head != observed_head:
        errors.append("SOURCE_HEAD_DRIFT")
    if dirty_files:
        errors.append("SOURCE_SCOPE_DIRTY")
    if lock.get("sourceState") == "DIRTY_WORKTREE":
        errors.append("LOCK_RECORDS_DIRTY_WORKTREE")
    if lock.get("verificationStatus") not in {"VERIFIED_PINNED", "VERIFIED_REMOTE"}:
        errors.append(f"SOURCE_NOT_VERIFIED: {lock.get('verificationStatus')}")

    locked_files = {str(item.get("path")): str(item.get("sha256")) for item in lock.get("files", [])}
    current_files, file_errors = collect_files(scope, required) if scope.exists() else ([], ["SCOPE_MISSING"])
    errors.extend(file_errors)
    current_by_path = {str(item["path"]): str(item["sha256"]) for item in current_files}
    missing = sorted(path for path in locked_files if path not in current_by_path)
    changed = sorted(path for path in locked_files if path in current_by_path and locked_files[path] != current_by_path[path])
    if missing:
        errors.append("SOURCE_FILES_MISSING")
    if changed:
        errors.append("SOURCE_FILE_DRIFT")

    # Deduplicate while preserving order.
    errors = list(dict.fromkeys(errors))
    file_drift = bool(missing or changed or file_errors)
    return {
        "schemaVersion": 1,
        "status": "PASS" if not errors else "FAIL",
        "lockPath": str(lock_path),
        "lockSha256": lock_digest,
        "sourceState": lock.get("sourceState", "UNKNOWN"),
        "verificationStatus": lock.get("verificationStatus", "UNKNOWN"),
        "fileDrift": file_drift,
        "errors": errors,
        "observed": {
            "head": observed_head,
            "scopeDirty": bool(dirty_files),
            "dirtyFiles": dirty_files,
            "missingFiles": missing,
            "changedFiles": changed,
        },
        "checkedAt": checked_at,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create", help="Create a source lock from the current working tree.")
    create.add_argument("--repository", type=Path, required=True)
    create.add_argument("--scope", type=Path, required=True)
    create.add_argument("--source-id", required=True)
    create.add_argument("--required-file", action="append", required=True)
    create.add_argument("--out", type=Path, required=True)
    create.add_argument("--locked-by", required=True)
    create.add_argument("--expected-commit")
    create.add_argument("--verify-remote", action="store_true")
    create.add_argument("--remote")
    create.add_argument("--remote-ref")
    create.add_argument("--json", action="store_true")

    verify = sub.add_parser("verify", help="Verify a source lock against current bytes and Git state.")
    verify.add_argument("--lock", type=Path, required=True)
    verify.add_argument("--out", type=Path)
    verify.add_argument("--json", action="store_true")

    args = parser.parse_args()
    if args.command == "create":
        lock, errors = build_lock(
            args.repository,
            args.scope,
            args.source_id,
            args.required_file,
            args.locked_by,
            args.expected_commit,
            args.verify_remote,
            args.remote,
            args.remote_ref,
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result = {"status": "PASS" if not errors and lock["status"] == "VERIFIED" else "FAIL", "lockStatus": lock["status"], "sourceState": lock["sourceState"], "verificationStatus": lock["verificationStatus"], "lock": str(args.out.resolve()), "errors": errors}
        if args.json:
            print(json.dumps({**result, "document": lock}, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(result, ensure_ascii=False))
        return 0 if result["status"] == "PASS" else 1

    result = verify_lock(args.lock)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"status": result["status"], "errors": result["errors"], "lock": result["lockPath"]}, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
