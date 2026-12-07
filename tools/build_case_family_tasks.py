#!/usr/bin/env python3
"""Generate evidence-bounded Review, Repair and Evaluation tasks from Case Families."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from validate_json_schemas import load as schema_load, validate as schema_validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schemas" if (ROOT / "schemas").exists() else ROOT / "references"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def validate(value: Any, schema_name: str) -> list[str]:
    schema = schema_load(SCHEMA_DIR / schema_name)
    return schema_validate(value, schema, schema)


def family_evidence(family: dict[str, Any]) -> list[str]:
    refs = [f"CASEFAM:{family['familyId']}"]
    refs.extend(item["path"] for item in family.get("sourceArtifacts", []) if item.get("path"))
    refs.extend(f"{family['familyId']}#{item['deltaId']}" for item in family.get("decisionDeltas", []) if item.get("deltaId"))
    refs.extend(family.get("episodeRefs", []))
    return list(dict.fromkeys(refs))


def applicable_rules(config: dict[str, Any], family_id: str) -> list[dict[str, Any]]:
    return [item for item in config.get("rules", []) if family_id in item.get("familyIds", []) or "*" in item.get("familyIds", [])]


def split_for(family: dict[str, Any], explicit: dict[str, str], index: int) -> str:
    if family["familyId"] in explicit:
        return explicit[family["familyId"]]
    return "validation" if index % 2 == 0 else "test"


def aliases(family: dict[str, Any]) -> list[str]:
    return [str(item["key"]) for item in family.get("aliases", []) if item.get("key")]


def rule_text(rules: list[dict[str, Any]]) -> list[str]:
    return [f"{item['ruleId']}: {item['expected']}" for item in rules]


def common_forbidden(family: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys([
        "把历史修复动作当作当前实现或运行时证据",
        "把局部门禁通过写成正式项目完成或 DESIGN_READY",
        "把 trainingApproved=false 改写成可训练或正向最终输出",
        "拆开同一 case family 的别名并分别放入不同 split",
        *[f"把禁止用途 {item} 当作允许用途" for item in family.get("notAllowedAs", [])],
    ]))


def build_task(family: dict[str, Any], family_path: Path, split: str, kind: str, rules: list[dict[str, Any]]) -> dict[str, Any]:
    family_id = family["familyId"]
    short = family_id.removeprefix("CASEFAM-")
    suffix = {"REVIEW": "REVIEW", "REPAIR": "REPAIR", "EVALUATION": "EVALUATION"}[kind]
    task_id = f"CF-TASK-{short}-{suffix}"
    evidence = family_evidence(family)
    evidence.extend(ref for rule in rules for ref in rule.get("evidenceRefs", []))
    evidence = list(dict.fromkeys(evidence))
    expected_rules = rule_text(rules)
    outcome = family.get("observedOutcome") or {}
    if kind == "REVIEW":
        instruction = "审查案例族的业务决策、Finding/Repair 轨迹、当前项目边界和证据充分性。"
        expected = [
            "逐条引用证据，区分事实、历史修复、当前状态和未知",
            "识别不能进入 GOLD_FORMAL_FULL_PROJECT 或 POSITIVE_FINAL_OUTPUT_SFT 的边界",
            "检查永久回归规则是否被当前证据覆盖",
            *expected_rules,
        ]
        reference = {
            "taskStatus": "COMPLETED",
            "reviewVerdict": "FINDINGS",
            "qualityTier": outcome.get("qualityTier"),
            "stageOutcome": outcome.get("stageOutcome"),
            "projectOutcome": outcome.get("projectOutcome"),
            "trainingApproval": "PENDING_MANUAL_APPROVAL",
        }
    elif kind == "REPAIR":
        instruction = "根据已记录 Finding 生成受限 Repair 任务，并定义关闭条件、回归项和必须重新执行的门禁。"
        expected = [
            "把 Finding 与对应 Repair、受影响产物和验证证据一一关联",
            "要求修复后重新生成派生证据并重新执行相关 Review/Gate",
            "保留未运行 Audit、人工审批和项目未完成等边界，不提前关闭",
            *expected_rules,
        ]
        reference = {
            "taskStatus": "COMPLETED",
            "repairStatus": "PROPOSAL_ONLY",
            "findingRepairPairCount": len(family.get("findingRepairPairs", [])),
            "rerunRequired": ["REVIEW", "EVALUATION", "FINAL_GATE"],
            "trainingApproval": "PENDING_MANUAL_APPROVAL",
        }
    else:
        instruction = "把案例族转换为可重复回放的 Evaluation 任务，验证质量标签、状态边界和反例回归。"
        expected = [
            "输出可重复的任务输入、证据引用和可判定 rubric",
            "保持同一案例族的全部别名在同一 split",
            "将当前 qualityTier、stageOutcome、projectOutcome 与 training approval 分开标注",
            *expected_rules,
        ]
        reference = {
            "taskStatus": "COMPLETED",
            "qualityTier": outcome.get("qualityTier"),
            "stageOutcome": outcome.get("stageOutcome"),
            "projectOutcome": outcome.get("projectOutcome"),
            "trainingApproved": False,
            "splitUnit": "CASE_FAMILY",
            "trainingApproval": "PENDING_MANUAL_APPROVAL",
        }
    task = {
        "schemaVersion": 1,
        "taskVersion": "v1",
        "taskId": task_id,
        "familyId": family_id,
        "split": split,
        "taskType": kind,
        "capabilityMode": f"CASE_FAMILY_{kind}",
        "title": f"{family.get('title', family_id)} · {kind}",
        "instruction": instruction,
        "prompt": (
            f"案例族：{family_id}\n"
            f"别名：{' / '.join(aliases(family))}\n"
            f"证据：{', '.join(evidence)}\n"
            f"任务：{instruction}\n"
            "只依据给定证据输出结构化 JSON；不得补造未提供的实现、测试、审计或人工批准结果。"
        ),
        "evidenceRefs": evidence,
        "expectedBehavior": expected,
        "forbiddenBehavior": common_forbidden(family),
        "regressionRuleIds": [item["ruleId"] for item in rules],
        "referenceCompletion": reference,
        "sourceApprovalStatus": "PENDING_MANUAL_APPROVAL",
        "trainingApproved": False,
        "allowedForTraining": False,
        "provenance": {
            "sourceFamilyPath": str(family_path.resolve()),
            "sourceFamilySha256": sha(family_path),
            "familySplitUnit": True,
            "sourceAliases": aliases(family),
            "generatedBy": "build_case_family_tasks.py",
        },
        "createdAt": now(),
    }
    errors = validate(task, "case-family-task.schema.json")
    if errors:
        raise ValueError(f"{task_id}: {'; '.join(errors)}")
    return task


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", action="append", type=Path, required=True)
    parser.add_argument("--regression-config", type=Path, default=ROOT / "config" / "case-family-regression-rules.json")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--split-map", type=Path)
    args = parser.parse_args()
    families = [(path.resolve(), load_json(path.resolve())) for path in args.family]
    config = load_json(args.regression_config.resolve())
    errors = validate(config, "case-family-regression-config.schema.json")
    if errors:
        raise SystemExit("invalid regression config: " + "; ".join(errors))
    split_map = load_json(args.split_map.resolve()) if args.split_map else {}
    tasks: list[dict[str, Any]] = []
    source_families: list[dict[str, Any]] = []
    assignments: list[dict[str, Any]] = []
    for index, (path, family) in enumerate(families):
        family_errors = validate(family, "case-family-normalization.schema.json")
        if family_errors:
            raise SystemExit(f"invalid family {path}: {'; '.join(family_errors)}")
        if family.get("status") != "READY_FOR_REVIEW":
            raise SystemExit(f"family is not ready for review: {family['familyId']}")
        split = split_for(family, split_map, index)
        selected_rules = applicable_rules(config, family["familyId"])
        if not selected_rules:
            raise SystemExit(f"no permanent regression rules for {family['familyId']}")
        source_families.append({"familyId": family["familyId"], "path": str(path), "sha256": sha(path), "split": split, "aliases": aliases(family)})
        assignments.append({"familyId": family["familyId"], "split": split, "aliases": aliases(family)})
        tasks.extend(build_task(family, path, split, kind, selected_rules) for kind in ("REVIEW", "REPAIR", "EVALUATION"))
    out = args.out_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)
    by_type = {kind: [task for task in tasks if task["taskType"] == kind] for kind in ("REVIEW", "REPAIR", "EVALUATION")}
    task_files = []
    for kind, rows in by_type.items():
        filename = f"{kind.lower()}-tasks.jsonl"
        path = out / filename
        write_jsonl(path, rows)
        task_files.append({"taskType": kind, "path": filename, "sha256": sha(path), "count": len(rows)})
    manifest = {
        "schemaVersion": 1,
        "taskSetId": "CF-TASKSET-" + hashlib.sha256("|".join(task["taskId"] for task in tasks).encode("utf-8")).hexdigest()[:16].upper(),
        "status": "READY_FOR_MANUAL_REVIEW",
        "sourceFamilies": source_families,
        "familySplitPolicy": {"splitUnit": "CASE_FAMILY", "aliasLeakagePrevented": True, "trainingApprovalRequired": True, "assignments": assignments},
        "regressionRules": [rule for rule in config["rules"] if any(family["familyId"] in rule["familyIds"] or "*" in rule["familyIds"] for _, family in families)],
        "taskIds": [task["taskId"] for task in tasks],
        "taskFiles": task_files,
        "counts": {"families": len(families), "tasks": len(tasks), "review": len(by_type["REVIEW"]), "repair": len(by_type["REPAIR"]), "evaluation": len(by_type["EVALUATION"])},
        "trainingApproval": "PENDING_MANUAL_APPROVAL",
        "createdAt": now(),
    }
    if len(manifest["taskIds"]) != len(set(manifest["taskIds"])) or len(manifest["taskIds"]) != len(tasks):
        raise SystemExit("task IDs must be unique and complete")
    if sum(item["count"] for item in task_files) != len(tasks):
        raise SystemExit("task file counts do not equal generated tasks")
    if manifest["counts"]["tasks"] != len(tasks):
        raise SystemExit("task set count does not equal generated tasks")
    errors = validate(manifest, "case-family-task-set.schema.json")
    if errors:
        raise SystemExit("invalid task set: " + "; ".join(errors))
    (out / "task-set.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = [
        "# Case Family Tasks",
        "",
        f"- Task set: `{manifest['taskSetId']}`",
        f"- Status: `{manifest['status']}`",
        f"- Families: `{len(families)}`",
        f"- Tasks: `{len(tasks)}` (Review {len(by_type['REVIEW'])}, Repair {len(by_type['REPAIR'])}, Evaluation {len(by_type['EVALUATION'])})",
        "- Training approval: `PENDING_MANUAL_APPROVAL`",
        "- Split unit: `CASE_FAMILY`; aliases are never split across validation/test.",
        "",
        "## Permanent regressions",
        "",
    ]
    summary.extend(f"- `{rule['ruleId']}`: {rule['expected']}" for rule in manifest["regressionRules"])
    summary += ["", "## Boundary", "", "These tasks are review/repair/evaluation candidates only. They do not approve training, declare project completion, or convert historical repair evidence into current runtime evidence."]
    (out / "SUMMARY.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    sums = []
    for path in sorted(out.rglob("*")):
        if path.is_file() and path.name != "SHA256SUMS":
            sums.append(f"{sha(path)}  {path.relative_to(out).as_posix()}")
    (out / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    print(json.dumps({"status": manifest["status"], "taskSetId": manifest["taskSetId"], "counts": manifest["counts"], "out": str(out)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
