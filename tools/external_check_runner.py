#!/usr/bin/env python3
"""Run an external gate command and bind its immutable raw output to evidence.

This is a generic runner. A concrete GitLab/G1/G2/G3 adapter supplies the command
and metadata; the runner only captures execution facts and does not interpret
business meaning.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from execution_evidence import EvidenceError, EvidenceWriter, latest_bundle, sha256_file


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_adapter(path: Path, adapter_id: str) -> dict[str, Any]:
    registry = json.loads(path.read_text(encoding="utf-8"))
    for adapter in registry.get("adapters") or []:
        if adapter.get("adapterId") == adapter_id:
            return adapter
    raise ValueError(f"external adapter not found: {adapter_id}")


def resolve_placeholders(command: list[str], candidate: Path, run_root: Path) -> list[str]:
    replacements = {
        "{candidate}": str(candidate),
        "{runRoot}": str(run_root),
        "{run_root}": str(run_root),
    }
    resolved = []
    for part in command:
        value = part
        for placeholder, replacement in replacements.items():
            value = value.replace(placeholder, replacement)
        resolved.append(value)
    return resolved


def parse_output(stdout: str) -> Any:
    text = stdout.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--adapter-config", type=Path)
    parser.add_argument("--adapter-id")
    parser.add_argument("--tool-id")
    parser.add_argument("--tool-version")
    parser.add_argument("--tool-commit")
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--check-id")
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("command", nargs=argparse.REMAINDER, help="External command after --")
    args = parser.parse_args()
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    adapter: dict[str, Any] | None = None
    if args.adapter_id or args.adapter_config:
        if not args.adapter_id or not args.adapter_config:
            print(json.dumps({"status": "FAIL", "errors": ["adapter-id and adapter-config must be supplied together"]}, ensure_ascii=False))
            return 1
        try:
            adapter = load_adapter(args.adapter_config.expanduser().resolve(), args.adapter_id)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"status": "FAIL", "errors": [str(exc)]}, ensure_ascii=False))
            return 1
        if not adapter.get("enabled") or adapter.get("status") != "CONFIGURED" or not adapter.get("command"):
            print(json.dumps({
                "status": "UNCONFIGURED",
                "adapterId": args.adapter_id,
                "toolVersion": adapter.get("toolVersion"),
                "errors": ["external adapter is not configured; do not claim external parity"],
            }, ensure_ascii=False))
            return 1
        command = resolve_placeholders(list(adapter["command"]), args.candidate.expanduser().resolve(), args.run_root.expanduser().resolve())
        args.tool_id = str(adapter.get("adapterId"))
        args.tool_version = str(adapter.get("toolVersion"))
        args.tool_commit = adapter.get("toolCommit")
        if args.timeout == 300 and adapter.get("timeoutSeconds"):
            args.timeout = float(adapter["timeoutSeconds"])
    if not command:
        print(json.dumps({"status": "FAIL", "errors": ["external command is required after -- or via adapter"]}, ensure_ascii=False))
        return 1
    if not args.tool_id or not args.tool_version:
        print(json.dumps({"status": "FAIL", "errors": ["tool-id and tool-version are required for direct commands"]}, ensure_ascii=False))
        return 1
    bundle = args.bundle.expanduser().resolve() if args.bundle else latest_bundle(args.run_root)
    if bundle is None:
        print(json.dumps({"status": "FAIL", "errors": ["no evidence bundle found"]}, ensure_ascii=False))
        return 1
    candidate = args.candidate.expanduser().resolve()
    if not candidate.is_file():
        print(json.dumps({"status": "FAIL", "errors": [f"candidate not found: {candidate}"]}, ensure_ascii=False))
        return 1
    try:
        writer = EvidenceWriter(bundle)
        check_id = args.check_id or f"external-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        proc = subprocess.run(command, text=True, capture_output=True, timeout=args.timeout)
        parsed = parse_output(proc.stdout)
        parsed_status = str(parsed.get("status") or "") if isinstance(parsed, dict) else ""
        status = "PASS" if proc.returncode == 0 and (not parsed_status or parsed_status in {"PASS", "READY", "SUCCESS", "NOT_APPLICABLE"}) else "FAIL"
        stdout_ref = writer.store_external_artifact(check_id, "stdout.raw", proc.stdout.encode("utf-8"))
        stderr_ref = writer.store_external_artifact(check_id, "stderr.raw", proc.stderr.encode("utf-8"))
        record = {
            "checkId": check_id,
            "toolId": args.tool_id,
            "toolVersion": args.tool_version,
            "toolCommit": args.tool_commit,
            "adapterId": adapter.get("adapterId") if adapter else None,
            "adapterStatus": adapter.get("status") if adapter else "DIRECT",
            "command": command,
            "candidatePath": str(candidate),
            "candidateHash": sha256_file(candidate),
            "exitCode": proc.returncode,
            "status": status,
            "parsedStatus": parsed_status or None,
            "parsedResult": parsed,
            "stdout": stdout_ref,
            "stderr": stderr_ref,
            "checkedAt": now(),
        }
        event = writer.record_external_check(record)
        result = {"status": status, "eventId": event["eventId"], "bundlePath": str(bundle), "checkId": check_id, "candidateHash": record["candidateHash"], "rawStdout": stdout_ref, "rawStderr": stderr_ref}
    except (OSError, ValueError, EvidenceError, subprocess.TimeoutExpired) as exc:
        result = {"status": "FAIL", "errors": [str(exc)]}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
