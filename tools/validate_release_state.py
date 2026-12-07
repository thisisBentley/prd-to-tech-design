#!/usr/bin/env python3
"""Validate one release-state source across build, install, roadmap and status projections."""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def git(root: Path, *args: str) -> str | None:
    proc = subprocess.run(["git", "-C", str(root), *args], text=True, capture_output=True, check=False)
    value = proc.stdout.strip()
    return value or None


def validate(root: Path, project_status: Path | None = None) -> list[str]:
    root = root.resolve()
    state_path = root / "config" / "release-state.json"
    source_mode = state_path.is_file()
    if not source_mode:
        # Installed Skills carry the generated state inside version-manifest.
        version_path = root / "config" / "versioning" / "version-manifest.json"
        release_path = root / "config" / "versioning" / "local-release-manifest.json"
        if not version_path.is_file() or not release_path.is_file():
            return ["release state is missing"]
        version = load(version_path)
        release = load(release_path)
        state = {
            "version": release.get("version"),
            "baselineId": release.get("baselineId"),
            "releaseEligible": release.get("releaseEligible"),
            "currentMilestone": version.get("currentMilestone") or {},
        }
    else:
        state = load(state_path)
        version_path = root / "config" / "versioning" / "version-manifest.json"
        release_path = root / "config" / "versioning" / "local-release-manifest.json"
        version = load(version_path) if version_path.is_file() else {}
        release = load(release_path) if release_path.is_file() else {}

    errors: list[str] = []
    expected_version = state.get("version")
    expected_baseline = state.get("baselineId")
    expected_milestone = state.get("currentMilestone") or {}
    for label, value in (("release manifest version", release.get("version")), ("version manifest version", (version.get("localSkill") or {}).get("version"))):
        if value and value != expected_version:
            errors.append(f"{label} {value!r} != release-state {expected_version!r}")
    for label, value in (("release manifest baseline", release.get("baselineId")), ("version manifest baseline", version.get("baselineId"))):
        if value and value != expected_baseline:
            errors.append(f"{label} {value!r} != release-state {expected_baseline!r}")
    current = version.get("currentMilestone") or {}
    if version:
        for key in ("id", "status", "slice", "runId"):
            if current.get(key) != expected_milestone.get(key):
                errors.append(f"currentMilestone.{key} {current.get(key)!r} != release-state {expected_milestone.get(key)!r}")
    if release and release.get("releaseEligible") != state.get("releaseEligible"):
        errors.append("releaseEligible differs between release manifest and release-state")

    if release.get("source", {}).get("head") and (root / ".git").exists():
        head = git(root, "rev-parse", "HEAD")
        if head and head != release["source"]["head"]:
            errors.append(f"release source head {release['source']['head']} != checkout {head}")
        status = git(root, "status", "--porcelain=v1", "--untracked-files=all")
        observed = "DIRTY_WORKTREE" if status else "COMMITTED_CLEAN"
        if release["source"].get("sourceState") != observed:
            errors.append(f"release sourceState {release['source'].get('sourceState')} != observed {observed}")

    sync_path = root / "config" / "versioning" / "shared-sync-report.json"
    if sync_path.is_file():
        sync = load(sync_path)
        if sync.get("baselineId") != expected_baseline:
            errors.append(f"shared-sync baseline {sync.get('baselineId')!r} != {expected_baseline!r}")
        if release.get("source", {}).get("head") and sync.get("expectedOpenSourceCommit") != release["source"]["head"]:
            errors.append("shared-sync expectedOpenSourceCommit does not match release source head")
        if sync.get("status") != "PASS" or sync.get("errors"):
            errors.append("shared-sync report is not PASS")

    if project_status:
        project = load(project_status)
        for key, value in (("version", expected_version), ("baselineId", expected_baseline)):
            if project.get(key) not in (None, value):
                errors.append(f"project status {key} {project.get(key)!r} != {value!r}")
        milestone = project.get("milestone") or project.get("currentMilestone") or {}
        if isinstance(milestone, dict) and milestone.get("status") and milestone.get("status") != expected_milestone.get("status"):
            errors.append("project status milestone differs from release-state")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--project-status", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    errors = validate(args.root, args.project_status)
    result = {"status": "PASS" if not errors else "FAIL", "root": str(args.root.resolve()), "errors": errors}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
