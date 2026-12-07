#!/usr/bin/env python3
"""Generate a source-bound four-part Jira description projection from PRD."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

FR_RE = re.compile(r"\bFR-[0-9]{3}\b")
AC_RE = re.compile(r"\bAC-[0-9]{3}\b")


def extract_section(text: str, names: list[str]) -> str:
    lines = text.splitlines()
    collecting = False
    result = []
    for line in lines:
        if line.startswith("#"):
            title = line.lstrip("#").strip().lower()
            collecting = any(name.lower() in title for name in names)
            continue
        if collecting and line.strip():
            result.append(line.strip())
    return "\n".join(result)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prd", type=Path, required=True)
    parser.add_argument("--requirement-key", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--contract", type=Path, help="Jira Projection Contract. When supplied, the external description is sanitized and bound to the contract target.")
    parser.add_argument("--metadata-out", type=Path, help="Internal provenance sidecar; never mixed into the external Jira description.")
    args = parser.parse_args()
    text = args.prd.read_text(encoding="utf-8")
    digest = hashlib.sha256(args.prd.read_bytes()).hexdigest()
    contract = json.loads(args.contract.read_text(encoding="utf-8")) if args.contract else None
    target = contract.get("target", {}) if contract else {}
    title_projection = contract.get("titleProjection", {}) if contract else {}
    requirement_key = target.get("issueKey") or args.requirement_key
    requirement_title = title_projection.get("issueDescriptionTitle") or target.get("jiraSummary") or None
    if not requirement_title:
        requirement_title = next((line.lstrip("#").strip() for line in text.splitlines() if line.startswith("#")), "Requirement")
    background = extract_section(text, ["background", "背景"])
    current = extract_section(text, ["current", "现状"])
    goal = extract_section(text, ["goal", "目标", "requirement summary"])
    frs = [line.strip() for line in text.splitlines() if FR_RE.search(line)]
    acs = [line.strip() for line in text.splitlines() if AC_RE.search(line)]
    if not background:
        background = "见 PRD 需求背景与方案摘要。"
    if not current:
        current = "见 PRD 当前状态、影响范围与已有能力说明。"
    if not goal:
        goal = "按 PRD 功能需求与验收标准完成本期范围。"
    external_title = f"# {requirement_title}\n\n" if contract else ""
    body = f"""{external_title}
## 1. 背景

{background}

## 2. 现状

{current}

## 3. 目标

{goal}

## 4. 功能点

{chr(10).join('- ' + line.removeprefix('- ').strip() for line in frs) if frs else '- 见 PRD 功能需求。'}

### 验收摘要

{chr(10).join('- ' + line.removeprefix('- ').strip() for line in acs) if acs else '- 见 PRD 验收标准。'}

---
需求编号：{requirement_key}
PRD 为唯一业务事实源；本描述仅为派生投影。
"""
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(body, encoding="utf-8")
    if args.metadata_out:
        args.metadata_out.parent.mkdir(parents=True, exist_ok=True)
        args.metadata_out.write_text(json.dumps({
            "schemaVersion": 1,
            "projectionVersion": 1,
            "contractId": contract.get("contractId") if contract else None,
            "issueKey": requirement_key,
            "sourcePrd": args.prd.name,
            "sourcePrdSha256": digest,
            "createdAt": datetime.now(timezone.utc).isoformat(),
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "out": str(args.out), "prdSha256": digest, "functionalPoints": len(frs), "checkedAt": datetime.now(timezone.utc).isoformat()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
