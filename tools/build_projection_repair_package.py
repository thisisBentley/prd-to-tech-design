#!/usr/bin/env python3
"""Build an approval-gated package from a verified projection repair shadow."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from semantic_convergence import validate_schema_value


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--repair-report", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    contract = load(args.contract)
    contract_errors = validate_schema_value(contract, "jira-projection-contract.schema.json")
    if contract_errors:
        raise SystemExit("invalid Jira Projection Contract: " + "; ".join(contract_errors))
    repair = load(args.repair_report)
    checks: list[dict[str, str]] = []

    def add(check_id: str, passed: bool) -> None:
        checks.append({"checkId": check_id, "status": "PASS" if passed else "BLOCKED"})

    add("REPAIR.STATUS", repair.get("status") == "PASS")
    add("REPAIR.NON_SEMANTIC", repair.get("nonSemantic") is True)
    add("REPAIR.CONTRACT", repair.get("contractId") == contract.get("contractId"))
    add("REPAIR.PROJECTION", (repair.get("validationReport") or {}).get("status") == "PASS")
    add("REPAIR.VERSION_HISTORY", (repair.get("versionHistoryReport") or {}).get("status") in {"PASS", "NOT_APPLICABLE"})

    artifact_paths: dict[str, str] = repair.get("artifactPaths") or {}
    repaired_hashes: dict[str, str] = repair.get("repairedHashes") or {}
    artifacts = []
    for role in sorted(repair.get("changedArtifacts") or []):
        raw_path = artifact_paths.get(role)
        path = Path(raw_path).resolve() if raw_path else None
        present = bool(path and path.is_file())
        add(f"ARTIFACT.{role.upper()}.PRESENT", present)
        if not present:
            continue
        actual = digest(path)
        expected = repaired_hashes.get(role)
        add(f"ARTIFACT.{role.upper()}.HASH", actual == expected)
        artifacts.append({"role": role, "path": str(path), "sha256": actual})
    add("ARTIFACT.PRD.REQUIRED", any(item["role"] == "prd" for item in artifacts))
    add("ARTIFACT.JIRA_DESCRIPTION.REQUIRED", any(item["role"] == "jiraDescription" for item in artifacts))

    ready = all(item["status"] == "PASS" for item in checks)
    package = {
        "schemaVersion": 1,
        "packageId": "PROJECTION-REPAIR-PACKAGE-" + hashlib.sha256((contract["contractId"] + str(repair.get("repairId", ""))).encode()).hexdigest()[:16],
        "contractId": contract["contractId"],
        "status": "READY_FOR_HUMAN_APPROVAL" if ready else "BLOCKED",
        "scope": "PROJECTION_ONLY",
        "target": {
            "issueKey": contract["target"]["issueKey"],
            "jiraSummary": contract["target"]["jiraSummary"],
        },
        "artifacts": artifacts,
        "checks": checks,
        "approvalRequired": True,
        "remoteWriteAllowed": False,
        "nextAction": "HUMAN_REVIEW",
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    errors = validate_schema_value(package, "projection-repair-package.schema.json")
    if errors:
        raise SystemExit("invalid projection repair package: " + "; ".join(errors))
    save(args.out, package)
    print(json.dumps({"status": package["status"], "packageId": package["packageId"], "artifacts": len(artifacts), "remoteWriteAllowed": False, "out": str(args.out.resolve())}, ensure_ascii=False))
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
