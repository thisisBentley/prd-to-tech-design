#!/usr/bin/env python3
"""Prepare and execute process-level write isolation for Agent tasks."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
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


def resolve_under(root: Path, value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def ensure_within_root(root: Path, path: Path) -> bool:
    try:
        path.relative_to(root.resolve())
        return True
    except ValueError:
        return False


def sandbox_profile(root: Path, task: dict[str, Any]) -> str:
    policy = task["processSandbox"]
    result_path = Path(task["_sandboxResultPath"]).resolve()
    allowed: set[Path] = {result_path}
    for value in policy.get("allowedWritePaths") or []:
        candidate = resolve_under(root, str(value))
        if ensure_within_root(root, candidate):
            allowed.add(candidate)
    temp_dir = root / ".agents" / "runtime" / "sandboxes" / str(task["taskId"]) / "tmp"
    allowed.add(temp_dir)
    lines = [
        "(version 1)",
        "(deny default)",
        "(allow process*)",
        "(allow file-read*)",
        "(allow sysctl-read)",
        "(allow mach-lookup)",
        "(allow network*)",
        '(allow file-write* (literal "/dev/null"))',
        '(allow file-write* (literal "/dev/zero"))',
    ]
    for path in sorted(allowed):
        escaped = str(path).replace("\\", "\\\\").replace('"', '\\"')
        if path == result_path:
            lines.append(f'(allow file-write* (literal "{escaped}"))')
        else:
            lines.append(f'(allow file-write* (subpath "{escaped}"))')
    return "\n".join(lines) + "\n"


def probe(provider: str) -> tuple[bool, str]:
    if provider == "SANDBOX_EXEC":
        binary = shutil.which("sandbox-exec")
        if not binary:
            return False, "sandbox-exec not found"
        try:
            proc = subprocess.run([binary, "-p", "(version 1)(allow default)", "/usr/bin/true"], text=True, capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, str(exc)
        if proc.returncode != 0:
            return False, (proc.stderr or proc.stdout or f"probe exit {proc.returncode}").strip()
        return True, binary
    if provider == "BWRAP":
        binary = shutil.which("bwrap")
        if not binary:
            return False, "bwrap not found"
        try:
            proc = subprocess.run([binary, "--ro-bind", "/", "/", "--dev", "/dev", "/usr/bin/true"], text=True, capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, str(exc)
        if proc.returncode != 0:
            return False, (proc.stderr or proc.stdout or f"probe exit {proc.returncode}").strip()
        return True, binary
    return False, f"unknown provider: {provider}"


def select_provider(preference: str) -> tuple[str, bool, str]:
    candidates = [preference] if preference != "AUTO" else (["SANDBOX_EXEC"] if platform.system() == "Darwin" else ["BWRAP"])
    reasons = []
    for candidate in candidates:
        ok, detail = probe(candidate)
        if ok:
            return candidate, True, detail
        reasons.append(f"{candidate}: {detail}")
    return "NONE", False, "; ".join(reasons) or "no sandbox provider available"


def prepare(task: dict[str, Any], root: Path, result_path: Path) -> tuple[dict[str, Any], list[str] | None]:
    policy = task.get("processSandbox")
    if not policy:
        return {
            "schemaVersion": 1, "taskId": str(task["taskId"]), "runtime": str(task.get("runtime", "noop")),
            "mode": "READ_ONLY", "provider": "NONE", "status": "UNSUPPORTED", "enforced": False,
            "allowedWritePaths": [], "deniedWritePaths": [], "profilePath": None, "profileSha256": None,
            "reason": "task has no processSandbox policy", "checkedAt": now(),
        }, None
    task["_sandboxResultPath"] = str(result_path.resolve())
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.touch(exist_ok=True)
    for value in policy.get("allowedWritePaths") or []:
        candidate = resolve_under(root, str(value))
        if ensure_within_root(root, candidate):
            try:
                candidate.mkdir(parents=True, exist_ok=True)
            except OSError:
                candidate.parent.mkdir(parents=True, exist_ok=True)
    provider, available, detail = select_provider(str(policy.get("providerPreference", "AUTO")))
    if not available:
        report = {
            "schemaVersion": 1, "taskId": str(task["taskId"]), "runtime": str(task.get("runtime", "noop")),
            "mode": policy["mode"], "provider": provider, "status": "UNAVAILABLE", "enforced": False,
            "allowedWritePaths": [str(result_path.resolve())] + [str(resolve_under(root, p)) for p in policy.get("allowedWritePaths") or []],
            "deniedWritePaths": [str(Path(item["path"]).resolve() if Path(item["path"]).is_absolute() else (root / item["path"]).resolve()) for item in task.get("inputs", [])],
            "profilePath": None, "profileSha256": None,
            "reason": f"required process sandbox unavailable: {detail}", "checkedAt": now(),
        }
        return report, [f"SANDBOX_PROVIDER_UNAVAILABLE: {detail}"]
    profile_dir = root / ".agents" / "runtime" / "sandboxes" / str(task["taskId"])
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "tmp").mkdir(parents=True, exist_ok=True)
    profile_path = profile_dir / ("profile.sb" if provider == "SANDBOX_EXEC" else "bwrap.json")
    if provider == "SANDBOX_EXEC":
        content = sandbox_profile(root, task)
        profile_path.write_text(content, encoding="utf-8")
    else:
        allowed = [str(result_path.resolve())] + [str(resolve_under(root, item)) for item in policy.get("allowedWritePaths") or []]
        profile_path.write_text(json.dumps({"provider": provider, "allowedWritePaths": sorted(set(allowed))}, indent=2) + "\n", encoding="utf-8")
    report = {
        "schemaVersion": 1, "taskId": str(task["taskId"]), "runtime": str(task.get("runtime", "noop")),
        "mode": policy["mode"], "provider": provider, "status": "READY", "enforced": True,
        "allowedWritePaths": [str(result_path.resolve())] + [str(resolve_under(root, p)) for p in policy.get("allowedWritePaths") or []],
        "deniedWritePaths": [str(Path(item["path"]).resolve() if Path(item["path"]).is_absolute() else (root / item["path"]).resolve()) for item in task.get("inputs", [])],
        "profilePath": str(profile_path.resolve()), "profileSha256": sha256(profile_path),
        "reason": detail, "checkedAt": now(),
    }
    return report, None


def wrap_command(task: dict[str, Any], root: Path, argv: list[str], result_path: Path) -> tuple[list[str], dict[str, Any], list[str] | None, dict[str, str]]:
    report, errors = prepare(task, root, result_path)
    schema = schema_load(SCHEMA_DIR / "process-sandbox-report.schema.json")
    schema_errors = schema_validate(report, schema, schema)
    if schema_errors:
        return argv, report, [f"PROCESS_SANDBOX_REPORT_SCHEMA: {item}" for item in schema_errors], {}
    policy = task.get("processSandbox") or {}
    if errors and policy.get("requireEnforcement", False):
        return argv, report, errors, {}
    env = {}
    if report["status"] == "READY" and report["provider"] == "SANDBOX_EXEC":
        wrapped = [shutil.which("sandbox-exec") or "sandbox-exec", "-f", str(report["profilePath"]), *argv]
        env["TMPDIR"] = str((root / ".agents" / "runtime" / "sandboxes" / str(task["taskId"]) / "tmp").resolve())
        return wrapped, report, [], env
    if report["status"] == "READY" and report["provider"] == "BWRAP":
        binary = shutil.which("bwrap") or "bwrap"
        writable = report["allowedWritePaths"]
        args = [binary, "--die-with-parent", "--unshare-pid", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
        for path in writable:
            candidate = Path(path)
            bind_source = candidate.parent if candidate.is_file() else candidate
            args.extend(["--bind", str(bind_source), str(bind_source)])
        args.extend(["--", *argv])
        env["TMPDIR"] = str((root / ".agents" / "runtime" / "sandboxes" / str(task["taskId"]) / "tmp").resolve())
        return args, report, [], env
    return argv, report, errors or [], env


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", type=Path, required=True)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--result-path", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--execute", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    task = json.loads(args.task.read_text(encoding="utf-8"))
    root = args.run_root.resolve()
    argv = list(args.execute or [])
    if argv and argv[0] == "--":
        argv = argv[1:]
    wrapped, report, errors, env = wrap_command(task, root, argv, args.result_path.resolve())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if errors:
        print(json.dumps({"status": "BLOCKED", "errors": errors, "report": str(args.out)}, ensure_ascii=False))
        return 1
    if not argv:
        print(json.dumps({"status": "READY", "command": wrapped, "report": str(args.out)}, ensure_ascii=False))
        return 0
    proc = subprocess.run(wrapped, cwd=root, env={**os.environ, **env}, text=True, capture_output=True)
    print(json.dumps({"status": "PASS" if proc.returncode == 0 else "FAIL", "exitCode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr, "command": wrapped, "report": str(args.out)}, ensure_ascii=False))
    return 0 if proc.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
