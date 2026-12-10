#!/usr/bin/env python3
"""Build and seal the immutable candidate bundle used by pre-finalization audit."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FR_RE = re.compile(r"\bFR-\d{3}\b")
AC_RE = re.compile(r"\bAC-\d{3}\b")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def extract_requirements(prd: str) -> list[dict[str, Any]]:
    """Extract one canonical requirement record per FR definition.

    FR IDs also appear in traceability references, AC associations and tables.
    Treating every occurrence as a new requirement creates dozens of empty
    records. This parser only opens a record at an FR definition (table row,
    FR heading or bullet) and then attaches ACs found in that FR section or in
    AC sections whose ``关联功能`` line names the FR.
    """
    lines = prd.splitlines()
    records: dict[str, dict[str, Any]] = {}
    table_re = re.compile(r"^\|\s*(FR-\d{3})\s*\|\s*([^|]*)\|\s*([^|]*)\|\s*([^|]*)\|")
    heading_re = re.compile(r"^(#{1,6})\s+.*?\b(FR-\d{3})\b\s*[：:]\s*(.*)$")
    bullet_re = re.compile(r"^[-*]\s*(FR-\d{3})\s*[:：-]\s*(.*)$")
    ac_heading_re = re.compile(r"^(#{1,6})\s+.*?\b(AC-\d{3})\b")
    association_re = re.compile(r"关联功能[：:]\s*(.*)")

    def ensure(fr_id: str, title: str, normative: str, source_ref: str) -> dict[str, Any]:
        record = records.setdefault(fr_id, {
            "id": fr_id,
            "title": title.strip() or fr_id,
            "normative": normative.strip(),
            "acceptanceCriteria": [],
            "sourceRef": source_ref,
        })
        if title.strip() and (record["title"] == fr_id or not record["title"]):
            record["title"] = title.strip()
        priority = re.search(r"\bP[012]\b", normative)
        if priority:
            record["priority"] = priority.group(0)
        return record

    # Canonical FR tables.
    for index, line in enumerate(lines, start=1):
        match = table_re.match(line)
        if match:
            fr_id, title, priority, normative = match.groups()
            record = ensure(fr_id, title, line, f"PRD_DELIVERY.md:{index}")
            if priority.strip():
                record["priority"] = priority.strip()

    # FR headings define the best semantic section and usually carry AC links.
    heading_starts: list[tuple[int, int, str]] = []
    for index, line in enumerate(lines):
        match = heading_re.match(line)
        if match:
            level = len(match.group(1))
            fr_id = match.group(2)
            title = match.group(3).strip()
            heading_starts.append((index, level, fr_id))
            ensure(fr_id, title, line, f"PRD_DELIVERY.md:{index + 1}")
    for start, level, fr_id in heading_starts:
        end = len(lines)
        for next_index in range(start + 1, len(lines)):
            next_heading = re.match(r"^(#{1,6})\s+", lines[next_index])
            if next_heading and len(next_heading.group(1)) <= level:
                end = next_index
                break
        section = "\n".join(lines[start:end])
        records[fr_id]["acceptanceCriteria"] = sorted(set(records[fr_id]["acceptanceCriteria"] + AC_RE.findall(section)))

    # AC sections can reference one or multiple FRs explicitly.
    for index, line in enumerate(lines):
        match = ac_heading_re.match(line)
        if not match:
            continue
        ac_id = match.group(2)
        end = len(lines)
        for next_index in range(index + 1, len(lines)):
            if re.match(r"^#{1,6}\s+", lines[next_index]):
                end = next_index
                break
        block = lines[index:end]
        associated: set[str] = set()
        for item in block:
            assoc = association_re.search(item)
            if assoc:
                associated.update(FR_RE.findall(assoc.group(1)))
        for fr_id in associated:
            if fr_id in records:
                records[fr_id]["acceptanceCriteria"] = sorted(set(records[fr_id]["acceptanceCriteria"] + [ac_id]))

    # Fallback for simple bullet-style PRDs used by examples and unit fixtures.
    bullet_starts: list[tuple[int, str, str]] = []
    for index, line in enumerate(lines):
        match = bullet_re.match(line)
        if match:
            bullet_starts.append((index, match.group(1), match.group(2)))
            ensure(match.group(1), match.group(2), line, f"PRD_DELIVERY.md:{index + 1}")
    for position, (start, fr_id, _) in enumerate(bullet_starts):
        end = bullet_starts[position + 1][0] if position + 1 < len(bullet_starts) else len(lines)
        section = "\n".join(lines[start:end])
        records[fr_id]["acceptanceCriteria"] = sorted(set(records[fr_id]["acceptanceCriteria"] + AC_RE.findall(section)))

    return [records[fr_id] for fr_id in sorted(records)]


def write_requirements(path: Path, prd_path: Path, workflow_id: str, requirement_id: str, revision: str) -> None:
    save(path, {
        "schemaVersion": 1,
        "workflowId": workflow_id,
        "requirementId": requirement_id or workflow_id,
        "revision": revision,
        "sourcePrd": prd_path.name,
        "sourcePrdSha256": sha256(prd_path),
        "requirements": extract_requirements(prd_path.read_text(encoding="utf-8")),
        "generatedAt": now(),
    })


def write_issue_description(path: Path, prd_path: Path, requirement_name: str, requirement_id: str) -> None:
    lines = [line.strip() for line in prd_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    summary = next((line for line in lines if not line.startswith("#") and not FR_RE.search(line)), requirement_name)
    functional = [line for line in lines if FR_RE.search(line)]
    body = [
        f"# {requirement_name}", "", "## 1. 需求背景", summary, "",
        "## 2. 需求目标",
        f"按当前 PRD 完成需求 {requirement_id or requirement_name} 的定义、评审和交付准备。",
        "", "## 3. 涉及功能",
    ]
    body.extend(f"- {line}" for line in functional[:8] or ["见 PRD_DELIVERY.md。"])
    path.write_text("\n".join(body) + "\n", encoding="utf-8")


def write_candidate_reports(gates_path: Path, workflow_path: Path, revision: str, workflow_id: str) -> None:
    gates = ["R0", "G1", "O1", "U1", "U2", "QA", "Q1"]
    rows = "\n".join(f"| {gate} | NOT_EXECUTED | Candidate audit pending |" for gate in gates)
    gates_path.write_text(
        f"# Candidate Gates\n\nWorkflow: `{workflow_id}`  \nRevision: `{revision}`\n\n| Gate | Result | Note |\n|---|---|---|\n{rows}\n",
        encoding="utf-8",
    )
    workflow_path.write_text(
        f"# Candidate Workflow\n\n- Workflow: `{workflow_id}`\n- Candidate revision: `{revision}`\n- Status: `CANDIDATE_SEALED`\n- Finalization: pending independent gates and Audit Track\n\n| Gate | Result |\n|---|---|\n" +
        "\n".join(f"| {gate} | NOT_EXECUTED |" for gate in gates) + "\n",
        encoding="utf-8",
    )


def collect_evidence_sidecars(bundle: Path) -> dict[str, Path]:
    """Freeze audit-consumable evidence sidecars beside the content artifacts.

    Audit input scopes refer to evidence under ``.delivery/``. Those files must
    be part of the immutable candidate snapshot, otherwise an independent
    auditor cannot inspect the evidence that the formal gates consume later.
    The allowlist is intentionally explicit to avoid sealing mutable seals,
    audit outputs or future gate results.
    """
    bundle = bundle.resolve()
    dd = bundle / ".delivery"
    run_root = bundle.parent
    m2 = run_root / ".agents" / "m2"
    reviews = run_root / ".agents" / "reviews"
    context = run_root / ".agents" / "context"
    candidates = {
        ".delivery/decision-context.json": dd / "decision-context.json",
        ".delivery/hardening/decision-impact-graph.json": dd / "hardening" / "decision-impact-graph.json",
        ".delivery/hardening/runtime-ac-coverage.json": dd / "hardening" / "runtime-ac-coverage.json",
        ".delivery/hardening/external-skill-contract.json": dd / "hardening" / "external-skill-contract.json",
        ".delivery/hardening/hardening-summary.json": dd / "hardening" / "hardening-summary.json",
        ".delivery/generation-obligations.json": dd / "generation-obligations.json",
        ".delivery/obligation-declarations.json": dd / "obligation-declarations.json",
        ".delivery/source-provenance.json": dd / "source-provenance.json",
        ".delivery/ui-pack.lock.json": dd / "ui-pack.lock.json",
        ".delivery/runtime-evidence.json": run_root / "runtime-evidence.json",
        ".delivery/overview-runtime-evidence.json": run_root / ".agents" / "overview-runtime-evidence" / "result.json",
        ".delivery/prototype-runtime.json": m2 / "prototype-runtime.json",
        ".delivery/prototype-preflight.json": m2 / "prototype-preflight.json",
        ".delivery/artifact-pair.json": m2 / "artifact-pair.json",
        ".delivery/artifact-consistency.json": m2 / "artifact-consistency.json",
        ".delivery/overview-projection-gate.json": m2 / "overview-projection-gate.json",
        ".delivery/m2-final-review.json": m2 / "m2-final-review.json",
        ".delivery/semantic-consistency-input.json": context / "semantic-final-input.json",
        ".delivery/semantic-consistency-review.json": reviews / "SEMANTIC-FINAL-PACKAGE-REVIEW.review.json",
        ".delivery/semantic-consistency-coverage.json": reviews / "SEMANTIC-FINAL-PACKAGE-REVIEW.coverage.json",
        ".delivery/semantic-review-transcript.log": reviews / "SEMANTIC-FINAL-PACKAGE-REVIEW.review.log",
    }
    return {target: source for target, source in candidates.items() if source.is_file()}


def collect_artifacts(bundle: Path, prd: Path, overview: Path, jira: Path, prototype: Path | None, manifest: Path | None, workflow_id: str, requirement_id: str, requirement_name: str, revision: str, refresh_projections: bool = False) -> dict[str, Path]:
    for path in (prd, overview, jira):
        if not path.is_file():
            raise FileNotFoundError(f"required candidate artifact missing: {path}")
    if prototype and not manifest:
        raise ValueError("Prototype candidate requires prototype-manifest.json")
    if manifest and not prototype:
        raise ValueError("prototype-manifest.json requires Prototype.html")
    requirements = bundle / "requirements.json"
    if refresh_projections or not requirements.is_file():
        write_requirements(requirements, prd, workflow_id, requirement_id, revision)
    issue = bundle / "Issue_Description.md"
    if refresh_projections or not issue.is_file():
        write_issue_description(issue, prd, requirement_name, requirement_id)
    gates = bundle / "Gates.md"
    workflow = bundle / "Workflow.md"
    if refresh_projections or not gates.is_file() or not workflow.is_file():
        write_candidate_reports(gates, workflow, revision, workflow_id)
    artifacts = {
        "Issue_Description.md": issue,
        "Overview.html": overview,
        "PRD_DELIVERY.md": prd,
        "Jira_Description.md": jira,
        "Gates.md": gates,
        "Workflow.md": workflow,
        "requirements.json": requirements,
    }
    if prototype:
        artifacts["Prototype.html"] = prototype
        artifacts["prototype-manifest.json"] = manifest  # type: ignore[assignment]
    # Preserve content artifacts that are directly linked from the Overview or
    # otherwise required by the delivery package. These are content, not
    # mutable generated evidence, and therefore belong in the candidate hash
    # ledger when present.
    for name in ("LLM_PROMPTS.md", "runtime-scenarios.json"):
        path = bundle / name
        if path.is_file():
            artifacts[name] = path
    for path in sorted(bundle.glob("*_Diagram.md")):
        if path.is_file():
            artifacts[path.name] = path
    artifacts.update(collect_evidence_sidecars(bundle))
    return artifacts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--workflow-id", required=True)
    parser.add_argument("--requirement-id", default="")
    parser.add_argument("--requirement-name", required=True)
    parser.add_argument("--revision", default="r1")
    parser.add_argument("--prd", type=Path, required=True)
    parser.add_argument("--overview", type=Path, required=True)
    parser.add_argument("--jira", type=Path, required=True)
    parser.add_argument("--prototype", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--refresh-projections", action="store_true", help="Regenerate deterministic candidate projections for a new revision.")
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    dd = bundle / ".delivery"
    seal_path = dd / "candidate-seal.json"
    final_path = dd / "final-seal.json"
    report_path = args.out.resolve() if args.out else dd / "candidate-build-report.json"
    errors: list[str] = []
    if final_path.exists():
        errors.append("final-seal.json already exists; cannot rebuild candidate seal")
    try:
        artifacts = collect_artifacts(
            bundle, args.prd.resolve(), args.overview.resolve(), args.jira.resolve(),
            args.prototype.resolve() if args.prototype else None,
            args.manifest.resolve() if args.manifest else None,
            args.workflow_id, args.requirement_id, args.requirement_name, args.revision,
            refresh_projections=args.refresh_projections,
        )
    except (OSError, ValueError, FileNotFoundError) as exc:
        errors.append(str(exc))
        save(report_path, {"schemaVersion": 1, "status": "BLOCKED", "workflowId": args.workflow_id, "revision": args.revision, "frozenCopy": None, "artifactHashes": {}, "errors": errors, "createdAt": now()})
        print(json.dumps({"status": "BLOCKED", "errors": errors, "report": str(report_path)}, ensure_ascii=False))
        return 1
    frozen = dd / "candidate-revisions" / args.revision
    computed: dict[str, str] = {}
    if not errors:
        dd.joinpath("candidate-revisions").mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{args.revision}-candidate-", dir=str(dd / "candidate-revisions")))
        try:
            for name, source in sorted(artifacts.items()):
                if not source.is_file():
                    errors.append(f"candidate source is not a file: {source}")
                    continue
                destination = staging / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                computed[name] = sha256(destination)
            if not errors:
                if frozen.exists():
                    existing = {
                        path.relative_to(frozen).as_posix(): sha256(path)
                        for path in frozen.rglob("*")
                        if path.is_file() and path.relative_to(frozen).as_posix() != ".delivery/candidate-seal.json"
                    }
                    if existing != computed:
                        errors.append("candidate frozen copy already exists with different artifact hashes")
                else:
                    staging.rename(frozen)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
    existing_seal: dict[str, Any] | None = None
    if seal_path.exists():
        try:
            existing_seal = load(seal_path)
        except Exception as exc:
            errors.append(f"existing candidate-seal.json is invalid: {exc}")
    expected_seal = {"bundleId": f"{args.workflow_id}-{args.revision}", "workflowId": args.workflow_id, "revision": args.revision, "status": "CANDIDATE_SEALED", "frozenCopy": f".delivery/candidate-revisions/{args.revision}", "artifactHashes": computed, "createdAt": now()}
    if existing_seal and existing_seal.get("revision") == args.revision:
        if existing_seal.get("frozenCopy") != expected_seal["frozenCopy"] or existing_seal.get("artifactHashes") != computed:
            errors.append("existing candidate seal does not match current candidate artifacts")
        else:
            expected_seal = existing_seal
    if not errors:
        save(seal_path, expected_seal)
        frozen_projection = frozen / ".delivery" / "candidate-seal.json"
        frozen_projection.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(seal_path, frozen_projection)
    report = {"schemaVersion": 1, "status": "PASS" if not errors else "BLOCKED", "workflowId": args.workflow_id, "revision": args.revision, "frozenCopy": str(frozen), "candidateSeal": str(seal_path), "artifactHashes": computed, "reused": existing_seal is not None and not errors, "errors": errors, "createdAt": now()}
    save(report_path, report)
    print(json.dumps({"status": report["status"], "frozenCopy": str(frozen), "candidateSeal": str(seal_path), "artifacts": len(computed), "errors": errors, "report": str(report_path)}, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
