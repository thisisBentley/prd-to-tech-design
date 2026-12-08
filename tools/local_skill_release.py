#!/usr/bin/env python3
"""Build, install, verify and roll back a local ai-native-delivery Skill release."""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate
from check_shared_sync import build_baseline, check_baseline, check_local_baseline

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"
DEFAULT_CONFIG = ROOT / "config" / "local-skill-release.json"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def deterministic_timestamp(repository: Path) -> str:
    """Use the source commit time so clean rebuilds are byte-stable."""
    if (repository / ".git").exists():
        value = git_value(repository, "show", "-s", "--format=%cI", "HEAD")
        if value:
            return value
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch and epoch.isdigit():
        return datetime.fromtimestamp(int(epoch), tz=timezone.utc).isoformat()
    return now()


def release_state(source_root: Path) -> dict[str, Any]:
    return load(source_root / "config" / "release-state.json", {}) or {}


def load(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_manifest(value: Any) -> list[str]:
    schema = schema_load(SCHEMA_DIR / "local-skill-release-manifest.schema.json")
    return schema_validate(value, schema, schema)


def git(repository: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repository), *args], text=True, capture_output=True, check=False)


def git_value(repository: Path, *args: str) -> str | None:
    result = git(repository, *args)
    value = result.stdout.strip()
    return value or None


def matched(relative: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if pattern in {"**/*", "*"}:
            return True
        if not any(char in pattern for char in "*?["):
            if relative == pattern:
                return True
            continue
        variants = {pattern, pattern[3:] if pattern.startswith("**/") else pattern}
        if "/**/" in pattern:
            variants.add(pattern.replace("/**/", "/"))
        if any(Path(relative).match(candidate) or fnmatch.fnmatch(relative, candidate) for candidate in variants):
            return True
    return False


def kind_for(source_relative: str) -> str:
    if source_relative.startswith("local-skill-overrides/"):
        source_relative = source_relative[len("local-skill-overrides/"):]
    if source_relative.startswith("tools/"):
        return "tool"
    if source_relative.startswith("schemas/"):
        return "schema"
    if source_relative.startswith("config/"):
        return "config"
    if source_relative.startswith("templates/"):
        return "template"
    if source_relative.startswith("docs/") or source_relative == "README.md":
        return "docs"
    if source_relative.startswith("examples/"):
        return "example"
    if source_relative.startswith("tests/"):
        return "test"
    return "version"


def collect_files(source_root: Path, config: dict[str, Any]) -> list[dict[str, Any]]:
    selected: dict[str, dict[str, Any]] = {}
    exclusions = set(config.get("excludeSegments") or [])
    for mapping in config.get("mappings", []):
        source_base = source_root / mapping["source"]
        if not source_base.exists():
            continue
        includes = list(mapping.get("include") or ["**/*"])
        candidates = [source_base] if source_base.is_file() else sorted(source_base.rglob("*"))
        for path in candidates:
            if not path.is_file():
                continue
            relative_to_mapping = path.relative_to(source_base).as_posix()
            if not matched(relative_to_mapping, includes):
                continue
            source_relative = path.relative_to(source_root).as_posix()
            if any(segment in exclusions for segment in Path(source_relative).parts):
                continue
            target_relative = (Path(mapping["target"]) / relative_to_mapping).as_posix()
            selected[target_relative] = {
                "sourcePath": str(path.resolve()),
                "targetPath": target_relative,
                "sourceRelative": source_relative,
                "sha256": digest(path),
                "sizeBytes": path.stat().st_size,
                "kind": kind_for(source_relative),
                "origin": "overlay" if source_relative.startswith("local-skill-overrides/") else "source",
            }
    return [selected[key] for key in sorted(selected)]


def replace_skill_section(text: str, section: str, marker: str) -> str:
    begin = marker
    end = "<!-- END LOCAL-SKILL-SPEC-GOVERNANCE -->"
    if begin in text and end in text:
        before, rest = text.split(begin, 1)
        _, after = rest.split(end, 1)
        return before.rstrip() + "\n\n" + section.strip() + "\n" + after.lstrip()
    return text.rstrip() + "\n\n" + section.strip() + "\n"


def frontmatter_version(text: str, version: str) -> str:
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for index in range(1, min(len(lines), 30)):
            if lines[index].strip() == "---":
                break
            if lines[index].strip().startswith("version:"):
                lines[index] = f'  version: "{version}"'
                return "\n".join(lines) + "\n"
    return text


def source_state(source_root: Path) -> tuple[str, bool, str | None, str | None]:
    if not (source_root / ".git").exists():
        return "DIRTY_WORKTREE", True, None, None
    status = git(source_root, "status", "--porcelain=v1", "--untracked-files=all")
    dirty = bool(status.stdout.strip())
    head = git_value(source_root, "rev-parse", "HEAD")
    subject = git_value(source_root, "show", "-s", "--format=%s", "HEAD")
    return ("DIRTY_WORKTREE" if dirty else "COMMITTED_CLEAN"), dirty, head, subject


def portability_errors(source_root: Path) -> list[str]:
    errors: list[str] = []
    pattern = re.compile(r"ROOT\s*/\s*[\"']tools[\"']")
    tests_root = source_root / "tests"
    if tests_root.is_dir():
        for path in sorted(tests_root.glob("*.py")):
            text = path.read_text(encoding="utf-8", errors="replace")
            if pattern.search(text):
                errors.append(f"non-portable test path: {path.relative_to(source_root).as_posix()} uses ROOT / 'tools'")
    return errors


def source_fingerprint(files: list[dict[str, Any]], head: str | None, branch: str | None, tag: str | None) -> str:
    material = {
        "head": head,
        "branch": branch,
        "tag": tag,
        "files": [(item["targetPath"], item["sha256"]) for item in files],
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode("utf-8")).hexdigest()


def build_stage(source_root: Path, target_root: Path, config_path: Path, stage: Path, force: bool) -> dict[str, Any]:
    source_root = source_root.resolve()
    target_root = target_root.resolve()
    stage = stage.resolve()
    if stage.exists():
        if not force:
            raise ValueError(f"stage already exists: {stage}")
        shutil.rmtree(stage)
    config = load(config_path.resolve(), {}) or {}
    state_data = release_state(source_root)
    if state_data:
        for key in ("releaseId", "version", "baselineId", "channel", "releaseEligible", "datasetMilestone"):
            if key in state_data:
                config[key] = state_data[key]
        if state_data.get("currentMilestone"):
            config["currentMilestone"] = state_data["currentMilestone"]["id"]
    portability = portability_errors(source_root)
    if portability:
        raise ValueError("; ".join(portability))
    files = collect_files(source_root, config)
    source_state_value, dirty, head, subject = source_state(source_root)
    if not head:
        raise ValueError("source repository has no HEAD")
    source_branch = git_value(source_root, "branch", "--show-current")
    source_tag = git_value(source_root, "describe", "--tags", "--exact-match", "HEAD")
    section_path = source_root / config["skillSection"]["source"]
    section = section_path.read_text(encoding="utf-8")
    marker = config["skillSection"]["marker"]

    old_manifest = load(target_root / "config" / "versioning" / "version-manifest.json", {}) or {}
    previous_version = state_data.get("previousVersion") if state_data else (old_manifest.get("localSkill") or {}).get("version")
    previous_baseline = state_data.get("previousBaselineId") if state_data else old_manifest.get("baselineId")
    build_time = deterministic_timestamp(source_root)

    stage.mkdir(parents=True, exist_ok=True)
    for item in files:
        destination = stage / item["targetPath"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item["sourcePath"], destination)

    skill_source = source_root / "SKILL.md"
    if not skill_source.is_file():
        skill_source = target_root / "SKILL.md"
    skill_text = skill_source.read_text(encoding="utf-8")
    skill_text = frontmatter_version(skill_text, config["version"])
    skill_text = replace_skill_section(skill_text, section, marker)
    (stage / "SKILL.md").parent.mkdir(parents=True, exist_ok=True)
    (stage / "SKILL.md").write_text(skill_text, encoding="utf-8")

    version_manifest = dict(old_manifest) if not state_data else {}
    version_manifest.update({
        "schemaVersion": 1,
        "documentVersion": "V1",
        "baselineId": config["baselineId"],
        "generatedAt": build_time,
        "updatedAt": build_time,
    })
    version_manifest["localSkill"] = {
        **(old_manifest.get("localSkill") or {}),
        "name": config["targetSkill"],
        "version": config["version"],
        "root": ".",
        "entry": "SKILL.md",
        "phases": (old_manifest.get("localSkill") or {}).get("phases", ["discovery", "delivery", "tech-solution"]),
    }
    if state_data.get("currentMilestone"):
        version_manifest["currentMilestone"] = dict(state_data["currentMilestone"])
    elif config.get("currentMilestone"):
        version_manifest["currentMilestone"] = {
            "id": config["currentMilestone"],
            "status": (old_manifest.get("currentMilestone") or {}).get("status", "IN_PROGRESS"),
            "slice": (old_manifest.get("currentMilestone") or {}).get("slice"),
            "runId": (old_manifest.get("currentMilestone") or {}).get("runId"),
        }
    if config.get("datasetMilestone"):
        version_manifest["datasetMilestone"] = config["datasetMilestone"]
    version_manifest["localOnlyCapabilities"] = state_data.get("localOnlyCapabilities", old_manifest.get("localOnlyCapabilities", []))
    version_manifest["sharedCapabilities"] = state_data.get("sharedCapabilities", old_manifest.get("sharedCapabilities", []))
    version_manifest["openSource"] = {
        **(old_manifest.get("openSource") or {}),
        "root": ".",
        "branch": source_branch,
        "tag": source_tag,
        "commit": head,
        "subject": subject,
        "pushStatus": "LOCAL_CANDIDATE_NOT_RELEASED",
        "pushNote": "Local Skill release is bound to the source commit/worktree fingerprint; releaseEligible remains false until an explicit release decision.",
    }
    version_manifest["sharedBaseline"] = {
        **(old_manifest.get("sharedBaseline") or {}),
        "baselineId": config["baselineId"],
        "path": "config/versioning/shared-file-hashes.json",
        "checker": "scripts/check_shared_sync.py",
        "expectedFileCount": len(files),
    }
    version_manifest["verification"] = {
        "status": "SEE_LOCAL_RELEASE_MANIFEST",
        "releaseManifest": "config/versioning/local-release-manifest.json",
        "note": "Historical counts are not reused. The installed release manifest binds the actual build, install and post-install verification.",
    }
    save(stage / "config" / "versioning" / "version-manifest.json", version_manifest)
    shared_baseline = build_baseline(stage, source_root, version_manifest)
    shared_baseline["generatedAt"] = build_time
    shared_path = stage / "config" / "versioning" / "shared-file-hashes.json"
    save(shared_path, shared_baseline)
    sync_report = check_baseline(stage, source_root, version_manifest, shared_baseline)
    sync_report["checkedAt"] = build_time
    sync_path = stage / "config" / "versioning" / "shared-sync-report.json"
    save(sync_path, sync_report)
    files.extend([
        {"targetPath": "SKILL.md", "sha256": digest(stage / "SKILL.md"), "sizeBytes": (stage / "SKILL.md").stat().st_size, "kind": "skill", "origin": "source"},
        {"targetPath": "config/versioning/version-manifest.json", "sha256": digest(stage / "config" / "versioning" / "version-manifest.json"), "sizeBytes": (stage / "config" / "versioning" / "version-manifest.json").stat().st_size, "kind": "version", "origin": "source"},
        {"targetPath": "config/versioning/shared-file-hashes.json", "sha256": digest(shared_path), "sizeBytes": shared_path.stat().st_size, "kind": "version", "origin": "source"},
        {"targetPath": "config/versioning/shared-sync-report.json", "sha256": digest(sync_path), "sizeBytes": sync_path.stat().st_size, "kind": "version", "origin": "source"},
    ])
    files = sorted({item["targetPath"]: item for item in files}.values(), key=lambda item: item["targetPath"])
    version_manifest["sharedBaseline"]["expectedFileCount"] = len(files)
    save(stage / "config" / "versioning" / "version-manifest.json", version_manifest)
    for item in files:
        if item["targetPath"] == "config/versioning/version-manifest.json":
            item["sha256"] = digest(stage / "config" / "versioning" / "version-manifest.json")
            item["sizeBytes"] = (stage / "config" / "versioning" / "version-manifest.json").stat().st_size
    manifest = {
        "schemaVersion": 1,
        "releaseId": config["releaseId"],
        "version": config["version"],
        "baselineId": config["baselineId"],
        "channel": config["channel"],
        "status": "BUILT",
        "releaseEligible": bool(state_data.get("releaseEligible", False)),
        "source": {
            "root": ".",
            "head": head,
            "branch": source_branch,
            "tag": source_tag,
            "sourceState": source_state_value,
            "worktreeDirty": dirty,
            "sourceFingerprint": source_fingerprint(files, head, source_branch, source_tag),
        },
        "overlay": {
            "root": "local-skill-overrides",
            "fileCount": sum(1 for item in files if item.get("origin") == "overlay"),
            "fingerprint": hashlib.sha256(json.dumps(
                [(item["targetPath"], item["sha256"]) for item in files if item.get("origin") == "overlay"],
                sort_keys=True,
            ).encode("utf-8")).hexdigest(),
            "files": [item["targetPath"] for item in files if item.get("origin") == "overlay"],
        },
        "target": {
            "root": ".",
            "skill": config["targetSkill"],
            "previousVersion": previous_version,
            "previousBaselineId": previous_baseline,
        },
        "fileCount": len(files),
        "files": [
            {
                "path": item["targetPath"],
                "sha256": item["sha256"],
                "sizeBytes": item["sizeBytes"],
                "kind": item["kind"],
                "origin": item.get("origin", "source"),
            }
            for item in files
        ],
        "skillSection": {"marker": marker, "applied": marker in skill_text, "sha256": hashlib.sha256(section.encode("utf-8")).hexdigest()},
        "verification": {"schemaStatus": "SKIPPED", "unitTestStatus": "SKIPPED", "sharedSyncStatus": "SKIPPED", "referenceStatus": "SKIPPED", "stateStatus": "SKIPPED", "errors": []},
        "createdAt": build_time,
        "installedAt": None,
    }
    errors = validate_manifest(manifest)
    if errors:
        raise ValueError("; ".join(errors))
    save(stage / "config" / "versioning" / "local-release-manifest.json", manifest)
    save(stage / "RELEASE_MANIFEST.json", manifest)
    return manifest


def backup_target(target_root: Path, backup_root: Path) -> Path:
    backup_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = backup_root / f"{target_root.name}-{stamp}"
    if destination.exists():
        destination = backup_root / f"{target_root.name}-{stamp}-{os.getpid()}"
    shutil.copytree(target_root, destination, symlinks=True)
    return destination


def atomic_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=str(destination.parent))
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        shutil.copy2(source, temp_path)
        os.replace(temp_path, destination)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def run_checked(argv: list[str], cwd: Path, timeout: int = 900) -> tuple[bool, str]:
    process = subprocess.run(argv, cwd=str(cwd), text=True, capture_output=True, timeout=timeout, check=False)
    output = (process.stdout + "\n" + process.stderr).strip()
    return process.returncode == 0, output[-12000:]


def install_stage(stage: Path, target_root: Path, backup_root: Path, skip_schema: bool, skip_tests: bool, skip_shared_sync: bool, strict: bool = False, source_root: Path | None = None) -> tuple[dict[str, Any], Path, dict[str, Any]]:
    stage = stage.resolve()
    target_root = target_root.resolve()
    manifest = load(stage / "config" / "versioning" / "local-release-manifest.json", {}) or {}
    errors = validate_manifest(manifest)
    if errors:
        raise ValueError("; ".join(errors))
    for item in manifest["files"]:
        source = stage / item["path"]
        if not source.is_file() or digest(source) != item["sha256"]:
            raise ValueError(f"stage file drift: {item['path']}")
    backup = backup_target(target_root, backup_root.resolve())
    for item in manifest["files"]:
        atomic_copy(stage / item["path"], target_root / item["path"])
    atomic_copy(stage / "config" / "versioning" / "local-release-manifest.json", target_root / "config" / "versioning" / "local-release-manifest.json")

    verification = {"schemaStatus": "SKIPPED", "unitTestStatus": "SKIPPED", "sharedSyncStatus": "SKIPPED", "referenceStatus": "SKIPPED", "stateStatus": "SKIPPED", "errors": []}
    expected = {item["path"] for item in manifest["files"]} | {"config/versioning/local-release-manifest.json"}
    actual = {
        path.relative_to(target_root).as_posix()
        for path in target_root.rglob("*")
        if path.is_file() and path.name != ".DS_Store"
    }
    unknown = sorted(actual - expected)
    if strict and unknown:
        verification["errors"].append("unmanifested target files: " + ", ".join(unknown[:50]))
    try:
        if not skip_schema:
            ok, output = run_checked([sys.executable, "scripts/validate_json_schemas.py", "--root", str(target_root)], target_root)
            (stage / "post-install-schema-validation.log").write_text(output, encoding="utf-8")
            verification["schemaStatus"] = "PASS" if ok else "FAIL"
            if not ok:
                verification["errors"].append("schema: " + output[-12000:])
        if not skip_shared_sync:
            baseline = load(target_root / "config" / "versioning" / "shared-file-hashes.json", {}) or {}
            report = check_local_baseline(target_root, baseline)
            verify_ok = report.get("status") == "PASS"
            verification["sharedSyncStatus"] = "PASS" if verify_ok else "FAIL"
            if not verify_ok:
                verification["errors"].append("shared-sync: " + json.dumps(report, ensure_ascii=False))
        if (target_root / "scripts" / "validate_skill_references.py").is_file():
            reference_ok, reference_output = run_checked([
                sys.executable, "scripts/validate_skill_references.py", "--root", str(target_root)
            ], target_root)
            verification["referenceStatus"] = "PASS" if reference_ok else "FAIL"
            if not reference_ok:
                verification["errors"].append("skill-references: " + reference_output[-12000:])
        if (target_root / "scripts" / "validate_release_state.py").is_file():
            state_command = [sys.executable, "scripts/validate_release_state.py", "--root", str(target_root)]
            if source_root:
                state_command.extend(["--source-root", str(source_root.resolve())])
            state_ok, state_output = run_checked(state_command, target_root)
            verification["stateStatus"] = "PASS" if state_ok else "FAIL"
            if not state_ok:
                verification["errors"].append("release-state: " + state_output[-12000:])
        if not skip_tests:
            test_proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"],
                cwd=str(target_root), text=True, capture_output=True, timeout=1800, check=False,
            )
            full_test_output = (test_proc.stdout or "") + ("\n" + test_proc.stderr if test_proc.stderr else "")
            (stage / "post-install-unit-tests.log").write_text(full_test_output, encoding="utf-8")
            ok = test_proc.returncode == 0
            output = full_test_output
            verification["unitTestStatus"] = "PASS" if ok else "FAIL"
            if not ok:
                verification["errors"].append("tests: " + output[-12000:])
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        verification["errors"].append(str(exc))

    successful = all(verification[key] in {"PASS", "SKIPPED"} for key in ("schemaStatus", "unitTestStatus", "sharedSyncStatus", "referenceStatus", "stateStatus")) and not verification["errors"]
    if not successful:
        restore_backup(backup, target_root)
        manifest["status"] = "ROLLED_BACK"
        manifest["verification"] = verification
        save(stage / "config" / "versioning" / "local-release-manifest.json", manifest)
        save(target_root / "config" / "versioning" / "local-release-manifest.json", manifest)
        return manifest, backup, verification

    manifest["status"] = "VERIFIED"
    manifest["channel"] = "LOCAL_VERIFIED"
    manifest["verification"] = verification
    manifest["installedAt"] = now()
    save(target_root / "config" / "versioning" / "local-release-manifest.json", manifest)
    save(stage / "config" / "versioning" / "local-release-manifest.json", manifest)
    save(stage / "RELEASE_MANIFEST.json", manifest)
    return manifest, backup, verification


def _entries(root: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for path in root.rglob("*"):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            values[relative] = "symlink"
        elif path.is_dir():
            values[relative] = "dir"
        elif path.is_file():
            values[relative] = "file"
    return values


def restore_backup(backup: Path, target_root: Path) -> None:
    """Restore in place; the Skill parent directory is not writable by policy."""
    if not backup.is_dir():
        raise ValueError(f"backup missing: {backup}")
    target_root.mkdir(parents=True, exist_ok=True)
    expected = _entries(backup)
    current = _entries(target_root)
    # Remove files and symlinks not present in the backup.
    for relative, kind in sorted(current.items(), key=lambda item: item[0].count("/"), reverse=True):
        if relative in expected:
            continue
        path = target_root / relative
        if kind == "dir":
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()
    # Recreate directories first.
    for relative, kind in sorted(expected.items(), key=lambda item: item[0].count("/")):
        if kind == "dir":
            (target_root / relative).mkdir(parents=True, exist_ok=True)
    # Restore files and symlinks in place.
    for relative, kind in sorted(expected.items(), key=lambda item: item[0].count("/")):
        source = backup / relative
        destination = target_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() or destination.is_symlink():
            if destination.is_dir() and not destination.is_symlink():
                shutil.rmtree(destination)
            else:
                destination.unlink()
        if kind == "symlink":
            os.symlink(os.readlink(source), destination)
        elif kind == "file":
            shutil.copy2(source, destination)


def verify_installed(target_root: Path, source_root: Path, run_tests: bool, strict: bool = False) -> dict[str, Any]:
    target_root = target_root.resolve()
    manifest = load(target_root / "config" / "versioning" / "local-release-manifest.json", {}) or {}
    errors = validate_manifest(manifest)
    drift = []
    for item in manifest.get("files", []):
        path = target_root / item["path"]
        if not path.is_file():
            drift.append(f"missing: {item['path']}")
        elif digest(path) != item["sha256"]:
            drift.append(f"hash drift: {item['path']}")
    expected = {item["path"] for item in manifest.get("files", [])} | {"config/versioning/local-release-manifest.json"}
    actual = {path.relative_to(target_root).as_posix() for path in target_root.rglob("*") if path.is_file() and path.name != ".DS_Store"}
    if strict:
        unknown = sorted(actual - expected)
        if unknown:
            errors.append("unmanifested target files: " + ", ".join(unknown[:50]))
    schema_ok, schema_output = run_checked([sys.executable, "scripts/validate_json_schemas.py", "--root", str(target_root)], target_root)
    reference_ok, reference_output = (True, "SKIPPED")
    state_ok, state_output = (True, "SKIPPED")
    if (target_root / "scripts" / "validate_skill_references.py").is_file():
        reference_ok, reference_output = run_checked([sys.executable, "scripts/validate_skill_references.py", "--root", str(target_root)], target_root)
    if (target_root / "scripts" / "validate_release_state.py").is_file():
        state_command = [sys.executable, "scripts/validate_release_state.py", "--root", str(target_root)]
        if source_root:
            state_command.extend(["--source-root", str(source_root.resolve())])
        state_ok, state_output = run_checked(state_command, target_root)
    baseline = load(target_root / "config" / "versioning" / "shared-file-hashes.json", {}) or {}
    shared_report = check_local_baseline(target_root, baseline)
    shared_ok = shared_report.get("status") == "PASS"
    shared_output = json.dumps(shared_report, ensure_ascii=False)
    tests_ok = None
    tests_output = "SKIPPED"
    if run_tests:
        tests_ok, tests_output = run_checked([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"], target_root, timeout=1800)
    if drift:
        errors.extend(drift)
    if not schema_ok:
        errors.append("schema: " + schema_output)
    if not shared_ok:
        errors.append("shared-sync: " + shared_output)
    if not reference_ok:
        errors.append("skill-references: " + reference_output)
    if not state_ok:
        errors.append("release-state: " + state_output)
    if tests_ok is False:
        errors.append("tests: " + tests_output)
    status = "PASS" if not errors else "FAIL"
    return {
        "status": status,
        "version": manifest.get("version"),
        "baselineId": manifest.get("baselineId"),
        "releaseManifest": str(target_root / "config" / "versioning" / "local-release-manifest.json"),
        "fileCount": len(manifest.get("files", [])),
        "schemaStatus": "PASS" if schema_ok else "FAIL",
        "sharedSyncStatus": "PASS" if shared_ok else "FAIL",
        "referenceStatus": "PASS" if reference_ok else "FAIL",
        "stateStatus": "PASS" if state_ok else "FAIL",
        "unitTestStatus": "PASS" if tests_ok else ("FAIL" if tests_ok is False else "SKIPPED"),
        "errors": errors,
        "outputs": {"schema": schema_output[-3000:], "sharedSync": shared_output[-3000:], "references": reference_output[-3000:], "state": state_output[-3000:], "tests": tests_output[-3000:]},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build")
    build.add_argument("--source-root", type=Path, default=ROOT)
    build.add_argument("--target-root", type=Path, required=True)
    build.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    build.add_argument("--stage", type=Path, required=True)
    build.add_argument("--force", action="store_true")
    build.add_argument("--json", action="store_true")

    install = sub.add_parser("install")
    install.add_argument("--stage", type=Path, required=True)
    install.add_argument("--target-root", type=Path, required=True)
    install.add_argument("--backup-root", type=Path, required=True)
    install.add_argument("--source-root", type=Path)
    install.add_argument("--skip-schema", action="store_true")
    install.add_argument("--skip-tests", action="store_true")
    install.add_argument("--skip-shared-sync", action="store_true")
    install.add_argument("--strict", action="store_true", help="Reject any file not present in the release manifest.")
    install.add_argument("--json", action="store_true")

    verify = sub.add_parser("verify")
    verify.add_argument("--target-root", type=Path, required=True)
    verify.add_argument("--source-root", type=Path, required=True)
    verify.add_argument("--skip-tests", action="store_true")
    verify.add_argument("--strict", action="store_true", help="Reject any file not present in the release manifest.")
    verify.add_argument("--json", action="store_true")

    rollback = sub.add_parser("rollback")
    rollback.add_argument("--backup", type=Path, required=True)
    rollback.add_argument("--target-root", type=Path, required=True)
    rollback.add_argument("--json", action="store_true")

    args = parser.parse_args()
    if args.command == "build":
        try:
            manifest = build_stage(args.source_root, args.target_root, args.config, args.stage, args.force)
        except (OSError, ValueError) as exc:
            print(json.dumps({"status": "BLOCKED", "error": str(exc)}, ensure_ascii=False))
            return 1
        result = {"status": "BUILT", "version": manifest["version"], "baselineId": manifest["baselineId"], "fileCount": manifest["fileCount"], "sourceState": manifest["source"]["sourceState"], "releaseEligible": manifest["releaseEligible"], "stage": str(args.stage.resolve())}
        print(json.dumps({**result, "document": manifest} if args.json else result, ensure_ascii=False, indent=2 if args.json else None))
        return 0
    if args.command == "install":
        try:
            manifest, backup, verification = install_stage(args.stage, args.target_root, args.backup_root, args.skip_schema, args.skip_tests, args.skip_shared_sync, args.strict, args.source_root)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            print(json.dumps({"status": "BLOCKED", "error": str(exc)}, ensure_ascii=False))
            return 1
        result = {"status": manifest["status"], "version": manifest["version"], "baselineId": manifest["baselineId"], "backup": str(backup), "verification": verification}
        print(json.dumps({**result, "document": manifest} if args.json else result, ensure_ascii=False, indent=2 if args.json else None))
        return 0 if manifest["status"] == "VERIFIED" else 1
    if args.command == "verify":
        result = verify_installed(args.target_root, args.source_root, not args.skip_tests, args.strict)
        print(json.dumps(result, ensure_ascii=False, indent=2 if args.json else None))
        return 0 if result["status"] == "PASS" else 1
    try:
        restore_backup(args.backup.resolve(), args.target_root.resolve())
        result = {"status": "ROLLED_BACK", "backup": str(args.backup.resolve()), "target": str(args.target_root.resolve())}
        print(json.dumps(result, ensure_ascii=False, indent=2 if args.json else None))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
