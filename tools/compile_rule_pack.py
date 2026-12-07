#!/usr/bin/env python3
"""Compile Delivery policy and UI capability rules into one content-addressed Rule Pack."""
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
DEFAULT_POLICY = ROOT / "core" / "gate-policy-current.json"
if not DEFAULT_POLICY.exists():
    DEFAULT_POLICY = ROOT / "references" / "gate-policy-current.json"
DEFAULT_CROSSWALK = ROOT / "config" / "audit-crosswalk" / "delivery-toolbox-v2.json"
DEFAULT_UI_PACK = ROOT / "config" / "ui-capability-pack" / "pack.json"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return path.name


def schema_errors(value: Any, name: str) -> list[str]:
    schema = schema_load(SCHEMA_DIR / name)
    return schema_validate(value, schema, schema)


def execution_intent(rule_id: str) -> tuple[str, str | None, dict[str, Any]]:
    builtins: dict[str, tuple[str, dict[str, Any]]] = {
        "R0.ARTIFACT_SET": ("FILE_PRESENT", {"files": [".delivery/candidate-seal.json", "requirements.json"], "match": "all"}),
        "R0.REVISION_HASH": ("CANDIDATE_HASHES", {"seal": ".delivery/candidate-seal.json"}),
        "G1.DECISION_READINESS": ("JSON_EQUALS", {"paths": ["{runRoot}/.agents/delivery-readiness.json", "{artifactRoot}/.delivery/delivery-readiness.json"], "match": "any", "field": "status", "values": ["DESIGN_READY"]}),
        "O1.SIX_TABS": ("HTML_CONTAINS_ALL", {"patterns": ["*Overview.html"], "textSets": [["背景与总览", "目标与范围", "方案与流程", "功能与规则", "原型与交互", "验收与保障"], ["方案摘要", "背景与现状", "目标与范围", "功能与规则", "流程与状态", "验收与风险"]]}),
        "O1.OFFLINE_RENDER": ("HTML_NO_REMOTE_RESOURCES", {"patterns": ["*Overview.html"]}),
        "U1.MANIFEST_BINDING": ("MANIFEST_BINDING", {"prototypePatterns": ["*_Prototype.html", "Prototype.html"], "manifestPatterns": ["prototype-manifest.json"]}),
        "U1.RUNTIME": ("RUNTIME_EVIDENCE", {"paths": ["{runRoot}/.agents/quality/prototype-runtime.json", ".delivery/runtime-evidence.json"]}),
        "U2.CONSISTENCY": ("JSON_EQUALS", {"paths": [".delivery/artifact-consistency.json"], "field": "status", "values": ["PASS", "SYNCED"]}),
        "U2.UI_PACK": ("UI_EVIDENCE_PRESENT", {"paths": [".delivery/ui-resource-resolution.json", ".delivery/ui-pack.lock.json"], "match": "any"}),
        "Q1.UPSTREAM": ("UPSTREAM_GATES_PASS", {"gateResults": ".delivery/gate-results"}),
        "Q1.BLOCKING": ("GATE_RESULTS_NO_BLOCKING", {"gateResults": ".delivery/gate-results"}),
    }
    predicate, params = builtins.get(rule_id, (None, {}))
    if predicate:
        return "DETERMINISTIC", predicate, params
    return "SEMANTIC_REVIEW_REQUIRED", None, {}


def profile_conditions(artifact_profiles: list[str] | None = None) -> dict[str, list[str]]:
    return {
        "artifactProfiles": artifact_profiles or ["*"],
        "requirementTypes": ["*"],
        "prototypeStatuses": ["*"],
        "uiOwnerships": ["*"],
    }


def compile_pack(policy_path: Path, crosswalk_path: Path, ui_pack_path: Path) -> dict[str, Any]:
    policy_path = policy_path.resolve()
    crosswalk_path = crosswalk_path.resolve()
    ui_pack_path = ui_pack_path.resolve()
    policy = load(policy_path)
    crosswalk = load(crosswalk_path)
    ui_pack = load(ui_pack_path)
    policy_source_id = str(policy.get("policyPackId", "delivery-policy"))
    policy_locator = f"policy-pack://{policy_source_id}"
    sources: list[dict[str, Any]] = [
        {"sourceId": policy_source_id, "kind": "POLICY", "path": policy_locator, "sha256": sha256(policy_path), "licenseStatus": "INTERNAL_APPROVED"},
        {"sourceId": crosswalk.get("crosswalkId", "delivery-crosswalk"), "kind": "CROSSWALK", "path": display_path(crosswalk_path), "sha256": sha256(crosswalk_path), "licenseStatus": "INTERNAL_APPROVED"},
    ]
    rules: list[dict[str, Any]] = []
    for source_rule in policy.get("rules", []):
        kind, predicate, params = execution_intent(source_rule["ruleId"])
        rules.append({
            "ruleId": source_rule["ruleId"],
            "title": source_rule["title"],
            "sourceKind": "DELIVERY_POLICY",
            "sourceSetId": str(policy.get("policyPackId", "delivery-policy")),
            "gate": source_rule["gate"],
            "layer": "DELIVERY_GATE",
            "severity": source_rule.get("severity", "BLOCKING"),
            "checkType": source_rule.get("checkType", "SEMANTIC"),
            "appliesWhen": {
                "artifactProfiles": list((source_rule.get("appliesWhen") or {}).get("artifactProfiles") or ["*"]),
                "requirementTypes": list((source_rule.get("appliesWhen") or {}).get("requirementTypes") or ["*"]),
                "prototypeStatuses": list((source_rule.get("appliesWhen") or {}).get("prototypeStatuses") or ["*"]),
                "uiOwnerships": list((source_rule.get("appliesWhen") or {}).get("uiOwnerships") or ["*"]),
            },
            "requiredEvidence": list(source_rule.get("requiredEvidence") or ["rule evidence"]),
            "passCondition": source_rule.get("passCondition", "rule is satisfied"),
            "blockCondition": f"failureAction={source_rule.get('failureAction', 'BLOCK')} when passCondition is not met",
            "closeCondition": f"{source_rule.get('passCondition', 'rule is satisfied')}; required evidence is hash-bound",
            "owner": source_rule.get("owner", "delivery-reviewer"),
            "failureAction": source_rule.get("failureAction", "BLOCK"),
            "source": {
                "locator": f"{policy_locator}#rules/{source_rule['ruleId']}",
                "sha256": sha256(policy_path),
                "licenseStatus": "INTERNAL_APPROVED",
                "licenseEvidence": "Repository-owned delivery policy.",
            },
            "productionStatus": "ACTIVE",
            "execution": {"kind": kind, "predicate": predicate, "params": params},
        })

    ui_provenance_path = (ui_pack_path.parent / ui_pack.get("provenance", "provenance/upstream-sources.json")).resolve()
    ui_provenance = load(ui_provenance_path)
    provenance_by_repo = {item["repo"]: item for item in ui_provenance.get("sources", [])}
    sources.extend([
        {"sourceId": ui_pack.get("packId", "ui-capability-pack"), "kind": "UI_RULE_SET", "path": display_path(ui_pack_path), "sha256": sha256(ui_pack_path), "licenseStatus": ui_pack.get("licenseStatus", "UNKNOWN")},
        {"sourceId": "ui-capability-provenance", "kind": "UI_PROVENANCE", "path": display_path(ui_provenance_path), "sha256": sha256(ui_provenance_path), "licenseStatus": ui_pack.get("licenseStatus", "UNKNOWN")},
    ])
    blocked_sets = set(ui_pack.get("blockedRuleSets") or [])
    for set_id, relative in sorted((ui_pack.get("profiles") or {}).items()):
        rule_path = (ui_pack_path.parent / relative).resolve()
        rule_set = load(rule_path)
        sources.append({"sourceId": f"{ui_pack.get('packId')}-{set_id}", "kind": "UI_RULE_SET", "path": display_path(rule_path), "sha256": sha256(rule_path), "licenseStatus": "NO_LICENSE_FOUND" if set_id in blocked_sets else "VERIFIED"})
        for source_rule in rule_set.get("rules", []):
            source_meta = source_rule.get("source") or {}
            provenance = provenance_by_repo.get(str(source_meta.get("repo") or ""), {})
            license_status = str(provenance.get("licenseStatus") or "UNKNOWN")
            license_blocked = set_id in blocked_sets or license_status != "VERIFIED" or str(rule_set.get("status") or "").endswith("LICENSE_BLOCKED")
            rules.append({
                "ruleId": source_rule["ruleId"],
                "title": source_rule["check"],
                "sourceKind": "UI_CAPABILITY",
                "sourceSetId": set_id,
                "gate": str(rule_set.get("gate") or "UI"),
                "layer": str(rule_set.get("layer") or "UI"),
                "severity": source_rule.get("severity", "NON_BLOCKING"),
                "checkType": "SEMANTIC",
                "appliesWhen": {
                    "artifactProfiles": ["PRD_PLUS_PROTOTYPE", "EXISTING_PROTOTYPE_REVIEW"],
                    "requirementTypes": ["UI", "*"],
                    "prototypeStatuses": ["TRIGGERED"],
                    "uiOwnerships": ["LOCAL", "EXTERNAL"],
                },
                "requiredEvidence": ["Prototype", "runtime evidence", "UI Resource Resolution"],
                "passCondition": source_rule["check"],
                "blockCondition": "rule is applicable and observed prototype behavior violates the check",
                "closeCondition": source_rule["check"] + "; evidence is bound to the current revision",
                "owner": "delivery-reviewer",
                "failureAction": "REPAIR_PROTOTYPE",
                "source": {
                    "locator": f"{display_path(rule_path)}#rules/{source_rule['ruleId']}",
                    "sha256": sha256(rule_path),
                    "licenseStatus": license_status,
                    "licenseEvidence": str(provenance.get("licenseEvidence") or "No verified license evidence."),
                },
                "productionStatus": "NOT_APPLICABLE_LICENSE_BLOCKED" if license_blocked else "ACTIVE",
                "execution": {
                    "kind": "LICENSE_BLOCKED" if license_blocked else "SEMANTIC_REVIEW_REQUIRED",
                    "predicate": None,
                    "params": {"reason": "LICENSE_BLOCKED" if license_blocked else "SEMANTIC_REVIEW_REQUIRED"},
                },
            })
    rules.sort(key=lambda item: item["ruleId"])
    identities = [(item["ruleId"], item["sourceKind"]) for item in rules]
    if len(identities) != len(set(identities)):
        raise ValueError("duplicate rule identity")
    pack = {
        "schemaVersion": 1,
        "packId": "delivery-capability-rule-pack",
        "version": "1.0.0",
        "status": "READY",
        "contentSha256": "0" * 64,
        "sources": sorted(sources, key=lambda item: item["sourceId"]),
        "rules": rules,
        "metrics": {
            "ruleCount": len(rules),
            "activeCount": 0,
            "licenseBlockedCount": 0,
            "deterministicCount": 0,
            "semanticCount": 0,
            "blockingCount": 0,
        },
        "compiledAt": now(),
    }
    pack["metrics"] = {
        "ruleCount": len(rules),
        "activeCount": sum(1 for item in rules if item["productionStatus"] == "ACTIVE"),
        "licenseBlockedCount": sum(1 for item in rules if item["productionStatus"] != "ACTIVE"),
        "deterministicCount": sum(1 for item in rules if item["execution"]["kind"] == "DETERMINISTIC"),
        "semanticCount": sum(1 for item in rules if item["execution"]["kind"] == "SEMANTIC_REVIEW_REQUIRED"),
        "blockingCount": sum(1 for item in rules if item["severity"] == "BLOCKING" and item["productionStatus"] == "ACTIVE"),
    }
    content = {key: value for key, value in pack.items() if key not in {"contentSha256", "compiledAt"}}
    pack["contentSha256"] = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    errors = schema_errors(pack, "rule-pack.schema.json")
    if errors:
        raise ValueError("; ".join(errors))
    return pack


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy-pack", type=Path, default=DEFAULT_POLICY)
    parser.add_argument("--crosswalk", type=Path, default=DEFAULT_CROSSWALK)
    parser.add_argument("--ui-pack", type=Path, default=DEFAULT_UI_PACK)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        pack = compile_pack(args.policy_pack, args.crosswalk, args.ui_pack)
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCKED", "errors": [str(exc)]}, ensure_ascii=False))
        return 1
    save(args.out, pack)
    result = {"status": pack["status"], "contentSha256": pack["contentSha256"], "metrics": pack["metrics"], "out": str(args.out.resolve())}
    print(json.dumps({**result, "document": pack} if args.json else result, ensure_ascii=False, indent=2 if args.json else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
