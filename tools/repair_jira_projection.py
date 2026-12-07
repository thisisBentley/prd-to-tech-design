#!/usr/bin/env python3
"""Apply a bounded, non-semantic repair to Jira projection metadata and regenerate Jira Description."""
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

from jira_projection import validate_projection
from prd_version_history import normalize_version_history, validate_version_history
from semantic_convergence import validate_schema_value


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def patch_prd_identity(text: str, issue_key: str) -> str:
    frontmatter = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
    if frontmatter:
        block = frontmatter.group(1)
        if re.search(r"^\s*issue_key\s*:", block, re.M):
            block = re.sub(r"^\s*issue_key\s*:.*$", f"issue_key: {issue_key}", block, count=1, flags=re.M)
        else:
            block = f"issue_key: {issue_key}\n" + block
        return f"---\n{block}\n---\n" + text[frontmatter.end():]
    return f"---\nissue_key: {issue_key}\n---\n\n{text}"


def patch_html_identity(text: str, issue_key: str) -> str:
    tag = f'<meta name="issue-key" content="{issue_key}">'
    pattern = re.compile(r'<meta\s+name=["\']issue-key["\']\s+content=["\'][^"\']*["\']\s*/?>', re.I)
    if pattern.search(text):
        return pattern.sub(tag, text, count=1)
    head = re.search(r"<head[^>]*>", text, re.I)
    if not head:
        return text
    return text[:head.end()] + "\n" + tag + text[head.end():]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--prd", type=Path, required=True)
    parser.add_argument("--jira-description", type=Path, required=True)
    parser.add_argument("--overview", type=Path)
    parser.add_argument("--prototype", type=Path)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--normalize-version-history", action="store_true", help="Also normalize PRD change-history row order in the shadow output.")
    args = parser.parse_args()

    contract = load(args.contract)
    errors = validate_schema_value(contract, "jira-projection-contract.schema.json")
    if errors:
        raise SystemExit("invalid Jira Projection Contract: " + "; ".join(errors))
    issue_key = contract["target"]["issueKey"]
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, Path] = {}
    originals: dict[str, str] = {}

    prd_out = out_dir / args.prd.name
    originals["prd"] = sha256(args.prd)
    prd_text = patch_prd_identity(args.prd.read_text(encoding="utf-8"), issue_key)
    version_history = validate_version_history(prd_text)
    if args.normalize_version_history:
        prd_text, version_history = normalize_version_history(prd_text)
    prd_out.write_text(prd_text, encoding="utf-8")
    outputs["prd"] = prd_out

    for kind, path in (("overview", args.overview), ("prototype", args.prototype)):
        if not path:
            continue
        originals[kind] = sha256(path)
        output = out_dir / path.name
        output.write_text(patch_html_identity(path.read_text(encoding="utf-8"), issue_key), encoding="utf-8")
        outputs[kind] = output

    jira_out = out_dir / args.jira_description.name
    originals["jiraDescription"] = sha256(args.jira_description)
    manifest_out = out_dir / "jira-projection-manifest.json"
    command = [
        sys.executable,
        str(Path(__file__).resolve().parent / "generate_jira_description.py"),
        "--prd", str(prd_out),
        "--requirement-key", issue_key,
        "--contract", str(args.contract.resolve()),
        "--metadata-out", str(manifest_out),
        "--out", str(jira_out),
    ]
    generated = subprocess.run(command, text=True, capture_output=True, check=False)
    if generated.returncode != 0:
        raise SystemExit(generated.stdout + generated.stderr)
    outputs["jiraDescription"] = jira_out

    validation_paths = {"prd": prd_out, "jiraDescription": jira_out}
    if "overview" in outputs:
        validation_paths["overview"] = outputs["overview"]
    if "prototype" in outputs:
        validation_paths["prototype"] = outputs["prototype"]
    report = validate_projection(contract, validation_paths)
    repaired_hashes = {name: sha256(path) for name, path in outputs.items()}
    result = {
        "schemaVersion": 1,
        "repairId": "JIRA-PROJECTION-REPAIR-" + hashlib.sha256((contract["contractId"] + issue_key).encode()).hexdigest()[:16],
        "contractId": contract["contractId"],
        "status": "PASS" if report["status"] == "PASS" else "BLOCKED",
        "nonSemantic": True,
        "changedArtifacts": sorted(outputs),
        "originalHashes": originals,
        "artifactPaths": {name: str(path.resolve()) for name, path in outputs.items()},
        "repairedHashes": repaired_hashes,
        "validationReport": report,
        "versionHistoryReport": version_history,
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    if args.normalize_version_history and version_history["status"] not in {"PASS", "NOT_APPLICABLE"}:
        result["status"] = "BLOCKED"
    save(args.out, result)
    print(json.dumps({"status": result["status"], "changedArtifacts": result["changedArtifacts"], "failedChecks": [item["checkId"] for item in report["checks"] if item["status"] == "failed"], "out": str(args.out.resolve())}, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
