#!/usr/bin/env python3
"""Create, append to, seal, and verify a requirement run evidence bundle.

The evidence bundle is the machine-readable execution record for one run. It is
not a replacement for product artifacts. Its purpose is to make the run
diagnosable and independently reviewable:

    Finding -> Decision -> Patch -> Reverify -> Reentry -> Final Gate

Evidence is written by the executor that produced the result. Agents must not
hand-write a bundle after the fact.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from evidence_signing import SigningError, key_id_for_env, sign_document, verify_document_signature

SCHEMA_VERSION = 1
GENESIS_HASH = "0" * 64
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

REQUIRED_BUNDLE_FILES = (
    "run-manifest.json",
    "events.jsonl",
    "stage-events.jsonl",
    "findings.json",
    "decisions.jsonl",
    "actions.jsonl",
    "artifacts.json",
    "patches.jsonl",
    "reverify.jsonl",
    "reentry.jsonl",
    "final-gate.json",
    "external-check.jsonl",
)

DEFAULT_EVIDENCE_POLICY = {
    "schemaVersion": 1,
    "policyId": "M7.7-EVIDENCE-POLICY-DEFAULT",
    "status": "ACTIVE",
    "classification": "INTERNAL",
    "retention": {
        "defaultDays": 180,
        "deletionRequiresApproval": True,
        "trainingEligible": False,
    },
    "access": {
        "readerRoles": ["mainline", "audit", "security", "admin"],
        "exporterRoles": ["audit", "security", "admin"],
        "archiverRoles": ["security", "admin"],
        "defaultRole": "mainline",
    },
    "redaction": {
        "enabled": True,
        "replacement": "[REDACTED]",
        "sensitiveKeys": [
            "password", "passwd", "secret", "token", "api_key", "apikey",
            "authorization", "cookie", "credential", "private_key", "access_key",
        ],
        "secretPatterns": [
            r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+",
            r"\bsk-[A-Za-z0-9_-]{8,}\b",
            r"\bghp_[A-Za-z0-9]{8,}\b",
            r"\bAKIA[A-Z0-9]{12,}\b",
        ],
    },
    "export": {"includeRawFiles": True, "requireSealed": True},
    "signing": {
        "required": False,
        "keyRegistry": "config/evidence-signing-keys.json",
        "signedArtifacts": ["evidence-index", "independent-review-report"],
    },
}


def repository_root() -> Path:
    return Path(__file__).resolve().parents[1]


def resolve_policy_path(path_text: str | None) -> Path | None:
    if not path_text:
        return None
    path = Path(path_text)
    return path if path.is_absolute() else repository_root() / path


def load_evidence_policy(path: Path | None = None) -> dict[str, Any]:
    candidate = path.expanduser().resolve() if path else repository_root() / "config" / "evidence-policy.json"
    if not candidate.exists():
        return DEFAULT_EVIDENCE_POLICY
    try:
        policy = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"cannot load evidence policy {candidate}: {exc}") from exc
    if not isinstance(policy, dict) or policy.get("status") not in {"ACTIVE", "INACTIVE"}:
        raise EvidenceError(f"invalid evidence policy: {candidate}")
    if policy.get("status") != "ACTIVE":
        raise EvidenceError(f"evidence policy is not active: {candidate}")
    retention = policy.get("retention") or {}
    if not isinstance(retention.get("defaultDays"), int) or retention["defaultDays"] < 1:
        raise EvidenceError("evidence policy retention.defaultDays must be a positive integer")
    for key in ("readerRoles", "exporterRoles", "archiverRoles"):
        if not isinstance((policy.get("access") or {}).get(key), list) or not policy["access"][key]:
            raise EvidenceError(f"evidence policy access.{key} must be a non-empty array")
    signing = policy.get("signing") or {}
    if not isinstance(signing.get("required"), bool):
        raise EvidenceError("evidence policy signing.required must be boolean")
    if not isinstance(signing.get("keyRegistry"), str) or not signing["keyRegistry"]:
        raise EvidenceError("evidence policy signing.keyRegistry must be a non-empty string")
    return policy


def _normalized_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _is_sensitive_key(key: str, policy: dict[str, Any]) -> bool:
    normalized = _normalized_key(key)
    for candidate in (policy.get("redaction") or {}).get("sensitiveKeys", []):
        if _normalized_key(str(candidate)) in normalized:
            return True
    return False


def _redact_string(value: str, policy: dict[str, Any]) -> tuple[str, int]:
    replacement = str((policy.get("redaction") or {}).get("replacement", "[REDACTED]"))
    count = 0
    result = value
    for pattern in (policy.get("redaction") or {}).get("secretPatterns", []):
        try:
            result, hits = re.subn(str(pattern), replacement, result)
        except re.error as exc:
            raise EvidenceError(f"invalid evidence redaction pattern {pattern!r}: {exc}") from exc
        count += hits
    return result, count


def redact_value(value: Any, policy: dict[str, Any]) -> tuple[Any, int]:
    if not (policy.get("redaction") or {}).get("enabled", True):
        return value, 0
    replacement = str((policy.get("redaction") or {}).get("replacement", "[REDACTED]"))
    if isinstance(value, dict):
        output: dict[str, Any] = {}
        count = 0
        for key, item in value.items():
            if _is_sensitive_key(str(key), policy):
                output[str(key)] = replacement
                count += 1
            else:
                redacted, hits = redact_value(item, policy)
                output[str(key)] = redacted
                count += hits
        return output, count
    if isinstance(value, list):
        output_list = []
        count = 0
        for item in value:
            redacted, hits = redact_value(item, policy)
            output_list.append(redacted)
            count += hits
        return output_list, count
    if isinstance(value, str):
        return _redact_string(value, policy)
    return value, 0


class EvidenceError(ValueError):
    """Raised when an evidence bundle operation is invalid."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_value(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _atomic_write_json(path: Path, value: Any) -> None:
    _atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _append_jsonl(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(canonical_json(value) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EvidenceError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
        if not isinstance(value, dict):
            raise EvidenceError(f"{path}:{line_no}: expected JSON object")
        out.append(value)
    return out


def new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"run-{stamp}-{secrets.token_hex(4)}"


def evidence_root(run_root: Path) -> Path:
    return run_root.expanduser().resolve() / ".agents" / "evidence"


def current_pointer_path(run_root: Path) -> Path:
    return evidence_root(run_root) / "current.json"


def list_bundles(run_root: Path) -> list[Path]:
    runs = evidence_root(run_root) / "runs"
    if not runs.exists():
        return []
    return sorted((path for path in runs.iterdir() if path.is_dir()), key=lambda p: p.stat().st_mtime)


def latest_bundle(run_root: Path) -> Path | None:
    pointer = current_pointer_path(run_root)
    if pointer.exists():
        try:
            data = read_json(pointer)
            candidate = evidence_root(run_root) / str(data.get("bundlePath", ""))
            if candidate.is_dir():
                return candidate
        except Exception:
            pass
    bundles = list_bundles(run_root)
    return bundles[-1] if bundles else None


def _event_hash(event: dict[str, Any]) -> str:
    material = {key: value for key, value in event.items() if key != "eventHash"}
    return sha256_value(material)


class EvidenceWriter:
    def __init__(self, bundle_dir: Path):
        self.bundle_dir = bundle_dir.expanduser().resolve()
        self.manifest_path = self.bundle_dir / "run-manifest.json"
        if not self.manifest_path.exists():
            raise EvidenceError(f"missing evidence manifest: {self.manifest_path}")
        self.manifest = read_json(self.manifest_path)
        policy_path = self.manifest.get("policyPath")
        self.policy = load_evidence_policy(Path(policy_path) if policy_path else None)

    @classmethod
    def create(
        cls,
        run_root: Path,
        workflow_id: str,
        case_id: str | None = None,
        parent_run_id: str | None = None,
        executor_id: str = "orchestrator",
        authority_id: str = "mainline",
        rule_pack_id: str | None = None,
        rule_pack_hash: str | None = None,
        run_id: str | None = None,
        input_artifact_hashes: dict[str, str] | None = None,
        policy_path: Path | None = None,
    ) -> "EvidenceWriter":
        run_id = run_id or new_run_id()
        if not RUN_ID_RE.match(run_id):
            raise EvidenceError(f"invalid runId: {run_id!r}")
        root = evidence_root(run_root)
        bundle = root / "runs" / run_id
        if bundle.exists():
            raise EvidenceError(f"evidence bundle already exists: {bundle}")
        bundle.mkdir(parents=True)
        stamp = now()
        policy_candidate = policy_path.expanduser().resolve() if policy_path else repository_root() / "config" / "evidence-policy.json"
        policy = load_evidence_policy(policy_candidate)
        retention = policy.get("retention") or {}
        retain_until = (datetime.now(timezone.utc) + timedelta(days=int(retention.get("defaultDays", 180)))).isoformat()
        manifest = {
            "schemaVersion": SCHEMA_VERSION,
            "runId": run_id,
            "workflowId": workflow_id,
            "caseId": case_id,
            "parentRunId": parent_run_id,
            "status": "RUNNING",
            "executorId": executor_id,
            "executorContextId": executor_id,
            "authorityId": authority_id,
            "evidencePolicyId": policy.get("policyId"),
            "policyPath": str(policy_candidate) if policy_candidate.exists() else None,
            "classification": policy.get("classification", "INTERNAL"),
            "retentionDays": int(retention.get("defaultDays", 180)),
            "retainUntil": retain_until,
            "trainingEligible": bool(retention.get("trainingEligible", False)),
            "accessRole": (policy.get("access") or {}).get("defaultRole", "mainline"),
            "rulePackId": rule_pack_id,
            "rulePackHash": rule_pack_hash,
            "signingKeyId": key_id_for_env(resolve_policy_path(policy.get("signing", {}).get("keyRegistry"))),
            "inputArtifactHashes": input_artifact_hashes or {},
            "createdAt": stamp,
            "updatedAt": stamp,
            "sealedAt": None,
            "lastEventHash": GENESIS_HASH,
            "bundlePath": str(bundle.relative_to(root)),
        }
        _atomic_write_json(bundle / "run-manifest.json", manifest)
        for name in (
            "events.jsonl",
            "stage-events.jsonl",
            "decisions.jsonl",
            "actions.jsonl",
            "patches.jsonl",
            "reverify.jsonl",
            "reentry.jsonl",
            "external-check.jsonl",
        ):
            _atomic_write_text(bundle / name, "")
        _atomic_write_json(bundle / "findings.json", [])
        _atomic_write_json(bundle / "artifacts.json", {})
        _atomic_write_json(bundle / "final-gate.json", {"status": "NOT_RUN"})
        _atomic_write_json(root / "current.json", {"runId": run_id, "bundlePath": manifest["bundlePath"], "updatedAt": stamp})
        writer = cls(bundle)
        writer.record_stage_transition(None, "INITIALIZED", "RUNNING", payload={"reason": "workflow_initialized"})
        return writer

    @classmethod
    def open_latest(cls, run_root: Path) -> "EvidenceWriter":
        bundle = latest_bundle(run_root)
        if bundle is None:
            raise EvidenceError(f"no evidence bundle under {evidence_root(run_root)}")
        return cls(bundle)

    @property
    def run_id(self) -> str:
        return str(self.manifest["runId"])

    def _refresh_manifest(self) -> None:
        self.manifest["updatedAt"] = now()
        _atomic_write_json(self.manifest_path, self.manifest)

    def _append_event(self, event_type: str, payload: dict[str, Any], stage: str | None = None) -> dict[str, Any]:
        if self.manifest.get("status") == "SEALED":
            raise EvidenceError("cannot append to a sealed evidence bundle")
        events = read_jsonl(self.bundle_dir / "events.jsonl")
        previous = events[-1]["eventHash"] if events else GENESIS_HASH
        seq = len(events) + 1
        redacted_payload, redaction_count = redact_value(payload, self.policy)
        event = {
            "schemaVersion": SCHEMA_VERSION,
            "eventId": f"evt-{seq:06d}",
            "seq": seq,
            "runId": self.run_id,
            "workflowId": self.manifest.get("workflowId"),
            "type": event_type,
            "stage": stage,
            "timestamp": now(),
            "actor": {
                "executorId": self.manifest.get("executorId", "orchestrator"),
                "authorityId": self.manifest.get("authorityId", "mainline"),
            },
            "payload": redacted_payload,
            "redaction": {"applied": redaction_count > 0, "fieldCount": redaction_count},
            "prevHash": previous,
            "payloadHash": sha256_value(redacted_payload),
        }
        event["eventHash"] = _event_hash(event)
        _append_jsonl(self.bundle_dir / "events.jsonl", event)
        self.manifest["lastEventHash"] = event["eventHash"]
        self._refresh_manifest()
        return event

    def _append_domain(self, filename: str, value: dict[str, Any]) -> None:
        redacted, _ = redact_value(value, self.policy)
        _append_jsonl(self.bundle_dir / filename, redacted)

    def record_stage_transition(self, from_stage: str | None, to_stage: str, status: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = {"fromStage": from_stage, "toStage": to_stage, "status": status, **(payload or {})}
        event = self._append_event("STAGE_TRANSITION", data, stage=to_stage)
        self._append_domain("stage-events.jsonl", {"eventId": event["eventId"], "timestamp": event["timestamp"], **data})
        return event

    def record_finding(self, finding: dict[str, Any]) -> dict[str, Any]:
        event = self._append_event("FINDING_RECORDED", finding)
        findings = read_json(self.bundle_dir / "findings.json")
        if not isinstance(findings, list):
            raise EvidenceError("findings.json must contain an array")
        safe_finding, _ = redact_value(finding, self.policy)
        findings.append({**safe_finding, "eventId": event["eventId"], "recordedAt": event["timestamp"]})
        _atomic_write_json(self.bundle_dir / "findings.json", findings)
        return event

    def record_decision(self, decision: dict[str, Any]) -> dict[str, Any]:
        event = self._append_event("HUMAN_DECISION_RECORDED", decision)
        safe_decision, _ = redact_value(decision, self.policy)
        self._append_domain("decisions.jsonl", {**safe_decision, "eventId": event["eventId"], "recordedAt": event["timestamp"]})
        return event

    def record_action(self, action: dict[str, Any]) -> dict[str, Any]:
        event = self._append_event("ACTION_RECORDED", action)
        safe_action, _ = redact_value(action, self.policy)
        self._append_domain("actions.jsonl", {**safe_action, "eventId": event["eventId"], "recordedAt": event["timestamp"]})
        return event

    def update_artifacts(self, artifacts: dict[str, Any]) -> None:
        event = self._append_event("ARTIFACTS_UPDATED", {"artifacts": artifacts})
        safe_artifacts, _ = redact_value(artifacts, self.policy)
        _atomic_write_json(self.bundle_dir / "artifacts.json", {**safe_artifacts, "_eventId": event["eventId"]})

    def record_patch(self, patch: dict[str, Any]) -> dict[str, Any]:
        event = self._append_event("PATCH_RECORDED", patch)
        safe_patch, _ = redact_value(patch, self.policy)
        self._append_domain("patches.jsonl", {**safe_patch, "eventId": event["eventId"], "recordedAt": event["timestamp"]})
        return event

    def record_reverify(self, report: dict[str, Any]) -> dict[str, Any]:
        event = self._append_event("CAPABILITY_REVERIFY_RECORDED", report)
        safe_report, _ = redact_value(report, self.policy)
        self._append_domain("reverify.jsonl", {**safe_report, "eventId": event["eventId"], "recordedAt": event["timestamp"]})
        return event

    def record_reentry(self, record: dict[str, Any]) -> dict[str, Any]:
        event = self._append_event("MAINLINE_REENTRY_RECORDED", record)
        safe_record, _ = redact_value(record, self.policy)
        self._append_domain("reentry.jsonl", {**safe_record, "eventId": event["eventId"], "recordedAt": event["timestamp"]})
        return event

    def record_external_check(self, record: dict[str, Any]) -> dict[str, Any]:
        event = self._append_event("EXTERNAL_CHECK_RECORDED", record)
        safe_record, _ = redact_value(record, self.policy)
        self._append_domain("external-check.jsonl", {**safe_record, "eventId": event["eventId"], "recordedAt": event["timestamp"]})
        return event

    def record_final_gate(self, gate: dict[str, Any]) -> dict[str, Any]:
        event = self._append_event("FINAL_GATE_RECORDED", gate)
        safe_gate, _ = redact_value(gate, self.policy)
        _atomic_write_json(self.bundle_dir / "final-gate.json", {**safe_gate, "eventId": event["eventId"], "recordedAt": event["timestamp"]})
        return event

    def store_external_artifact(self, check_id: str, filename: str, content: bytes) -> dict[str, Any]:
        if self.manifest.get("status") == "SEALED":
            raise EvidenceError("cannot store external evidence in a sealed bundle")
        safe_check = re.sub(r"[^A-Za-z0-9._-]+", "-", check_id).strip("-")
        safe_name = Path(filename).name
        if not safe_check or not safe_name:
            raise EvidenceError("external artifact requires a safe checkId and filename")
        path = self.bundle_dir / "external-checks" / safe_check / safe_name
        _atomic_write_bytes(path, content)
        return {
            "path": str(path.relative_to(self.bundle_dir)),
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
        }

    def seal(self, review_binding: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.manifest.get("status") == "SEALED":
            return verify_bundle(self.bundle_dir)
        final_gate = read_json(self.bundle_dir / "final-gate.json")
        if final_gate.get("status") not in {"PASS", "READY", "EVIDENCE_ONLY_READY"}:
            raise EvidenceError("cannot seal before final-gate.json has status PASS, READY, or EVIDENCE_ONLY_READY")
        seal_event = self._append_event("BUNDLE_SEALED", {"manifestStatus": "SEALED"})
        self.manifest["status"] = "SEALED"
        self.manifest["sealedAt"] = seal_event["timestamp"]
        self._refresh_manifest()
        files: dict[str, str] = {}
        for path in sorted(self.bundle_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = str(path.relative_to(self.bundle_dir))
            if rel == "evidence-index.json":
                continue
            files[rel] = sha256_file(path)
        index = {
            "schemaVersion": SCHEMA_VERSION,
            "runId": self.run_id,
            "workflowId": self.manifest.get("workflowId"),
            "status": "SEALED",
            "eventCount": len(read_jsonl(self.bundle_dir / "events.jsonl")),
            "chainRoot": seal_event["eventHash"],
            "reviewedChainRoot": (review_binding or {}).get("reviewedChainRoot"),
            "reviewReportSha256": (review_binding or {}).get("reviewReportSha256"),
            "files": files,
            "sealedAt": seal_event["timestamp"],
        }
        signing = self.policy.get("signing") or {}
        if signing.get("required") or index.get("signature") is None:
            try:
                registry_path = resolve_policy_path(signing.get("keyRegistry"))
                index["signature"] = sign_document(
                    index,
                    signer_id=str(self.manifest.get("executorId") or "orchestrator"),
                    authority_id=str(self.manifest.get("authorityId") or "mainline"),
                    key_id=self.manifest.get("signingKeyId"),
                    registry_path=registry_path,
                )
            except SigningError as exc:
                if signing.get("required"):
                    raise EvidenceError(f"evidence signing required but failed: {exc}") from exc
        _atomic_write_json(self.bundle_dir / "evidence-index.json", index)
        return verify_bundle(self.bundle_dir)


def _safe_bundle_file(bundle_dir: Path, rel: str) -> Path | None:
    candidate = (bundle_dir / rel).resolve()
    try:
        candidate.relative_to(bundle_dir.resolve())
    except ValueError:
        return None
    return candidate


def verify_bundle(bundle_dir: Path, require_sealed: bool = True) -> dict[str, Any]:
    bundle = bundle_dir.expanduser().resolve()
    errors: list[str] = []
    manifest_path = bundle / "run-manifest.json"
    index_path = bundle / "evidence-index.json"
    if not manifest_path.exists():
        return {"status": "FAIL", "runId": None, "eventCount": 0, "chainRoot": None, "errors": [f"missing {manifest_path}"]}
    try:
        manifest = read_json(manifest_path)
    except Exception as exc:
        return {"status": "FAIL", "runId": None, "eventCount": 0, "chainRoot": None, "errors": [f"invalid manifest: {exc}"]}
    run_id = manifest.get("runId")
    bundle_status = manifest.get("status")
    if require_sealed and bundle_status != "SEALED":
        errors.append(f"bundle status is {bundle_status!r}, expected SEALED")
    events = read_jsonl(bundle / "events.jsonl")
    previous = GENESIS_HASH
    for expected_seq, event in enumerate(events, 1):
        if event.get("seq") != expected_seq:
            errors.append(f"event {expected_seq}: seq mismatch ({event.get('seq')!r})")
        if event.get("eventId") != f"evt-{expected_seq:06d}":
            errors.append(f"event {expected_seq}: eventId mismatch")
        if event.get("runId") != run_id:
            errors.append(f"event {expected_seq}: runId mismatch")
        if event.get("prevHash") != previous:
            errors.append(f"event {expected_seq}: prevHash does not match prior event")
        if event.get("payloadHash") != sha256_value(event.get("payload")):
            errors.append(f"event {expected_seq}: payloadHash mismatch")
        if event.get("eventHash") != _event_hash(event):
            errors.append(f"event {expected_seq}: eventHash mismatch")
        previous = str(event.get("eventHash"))
    chain_root = events[-1].get("eventHash") if events else GENESIS_HASH
    if manifest.get("lastEventHash") != chain_root:
        errors.append("manifest lastEventHash does not match events.jsonl")
    if require_sealed:
        if not index_path.exists():
            errors.append("missing evidence-index.json")
            index = {}
        else:
            try:
                index = read_json(index_path)
            except Exception as exc:
                errors.append(f"invalid evidence-index.json: {exc}")
                index = {}
        if index:
            try:
                policy = load_evidence_policy()
                signing = policy.get("signing") or {}
                if index.get("signature"):
                    signature_errors = verify_document_signature(index, resolve_policy_path(signing.get("keyRegistry")))
                    errors.extend(f"evidence index signature: {item}" for item in signature_errors)
                elif signing.get("required"):
                    errors.append("evidence index signature is required but missing")
            except (EvidenceError, SigningError) as exc:
                errors.append(f"cannot load evidence signing policy: {exc}")
            if index.get("chainRoot") != chain_root:
                errors.append("index chainRoot does not match final event")
            if index.get("eventCount") != len(events):
                errors.append("index eventCount does not match events.jsonl")
            if index.get("reviewedChainRoot") and index.get("reviewedChainRoot") not in {event.get("eventHash") for event in events}:
                errors.append("index reviewedChainRoot is not present in the event chain")
            files = index.get("files")
            if not isinstance(files, dict):
                errors.append("index files must be an object")
                files = {}
            for required in REQUIRED_BUNDLE_FILES:
                if required not in files:
                    errors.append(f"required file not indexed: {required}")
                if not (bundle / required).exists():
                    errors.append(f"required file missing: {required}")
            for rel, expected_hash in files.items():
                if not isinstance(rel, str) or not isinstance(expected_hash, str):
                    errors.append("index contains invalid file entry")
                    continue
                path = _safe_bundle_file(bundle, rel)
                if path is None:
                    errors.append(f"unsafe indexed path: {rel}")
                elif not path.is_file():
                    errors.append(f"indexed file missing: {rel}")
                elif sha256_file(path) != expected_hash:
                    errors.append(f"indexed file hash mismatch: {rel}")
    else:
        for required in REQUIRED_BUNDLE_FILES:
            if not (bundle / required).exists():
                errors.append(f"required file missing: {required}")
    return {
        "status": "PASS" if not errors else "FAIL",
        "bundleStatus": bundle_status,
        "runId": run_id,
        "workflowId": manifest.get("workflowId"),
        "eventCount": len(events),
        "chainRoot": chain_root,
        "checkedAt": now(),
        "errors": errors,
    }


def bundle_status(run_root: Path) -> dict[str, Any]:
    bundle = latest_bundle(run_root)
    if bundle is None:
        return {"status": "MISSING", "errors": [f"no evidence bundle under {evidence_root(run_root)}"]}
    try:
        manifest = read_json(bundle / "run-manifest.json")
    except Exception as exc:
        return {"status": "FAIL", "bundlePath": str(bundle), "errors": [str(exc)]}
    result = {
        "status": manifest.get("status", "UNKNOWN"),
        "bundlePath": str(bundle),
        "runId": manifest.get("runId"),
        "workflowId": manifest.get("workflowId"),
        "eventCount": len(read_jsonl(bundle / "events.jsonl")),
        "lastEventHash": manifest.get("lastEventHash"),
    }
    if manifest.get("status") == "SEALED":
        result["verification"] = verify_bundle(bundle)
    return result


def _payload_arg(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    if value == "-":
        return json.loads(sys.stdin.read())
    path = Path(value)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return json.loads(value)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="create a run evidence bundle")
    init.add_argument("--run-root", type=Path, required=True)
    init.add_argument("--workflow-id", required=True)
    init.add_argument("--case-id")
    init.add_argument("--parent-run-id")
    init.add_argument("--run-id")
    init.add_argument("--executor-id", default="orchestrator")
    init.add_argument("--authority-id", default="mainline")
    init.add_argument("--rule-pack-id")
    init.add_argument("--rule-pack-hash")
    init.add_argument("--policy", type=Path)

    stage = sub.add_parser("record-stage", help="record a stage transition")
    stage.add_argument("--run-root", type=Path, required=True)
    stage.add_argument("--from-stage")
    stage.add_argument("--to-stage", required=True)
    stage.add_argument("--status", required=True)
    stage.add_argument("--payload")
    stage.add_argument("--bundle", type=Path)

    for command, method in (
        ("record-finding", "record_finding"),
        ("record-decision", "record_decision"),
        ("record-action", "record_action"),
        ("record-patch", "record_patch"),
        ("record-reverify", "record_reverify"),
        ("record-reentry", "record_reentry"),
        ("record-external-check", "record_external_check"),
        ("record-final-gate", "record_final_gate"),
    ):
        rec = sub.add_parser(command, help=f"record {command.removeprefix('record-')} evidence")
        rec.add_argument("--run-root", type=Path, required=True)
        rec.add_argument("--payload", required=True)
        rec.add_argument("--bundle", type=Path)

    seal = sub.add_parser("seal", help="seal a bundle and write evidence-index.json")
    seal.add_argument("--run-root", type=Path, required=True)
    seal.add_argument("--bundle", type=Path)

    verify = sub.add_parser("verify", help="verify a sealed bundle")
    verify.add_argument("--run-root", type=Path, required=True)
    verify.add_argument("--bundle", type=Path)
    verify.add_argument("--allow-candidate", action="store_true", help="Verify a RUNNING candidate chain before final seal.")

    status = sub.add_parser("status", help="show current bundle status")
    status.add_argument("--run-root", type=Path, required=True)

    args = parser.parse_args()
    if args.command == "init":
        writer = EvidenceWriter.create(
            args.run_root,
            workflow_id=args.workflow_id,
            case_id=args.case_id,
            parent_run_id=args.parent_run_id,
            run_id=args.run_id,
            executor_id=args.executor_id,
            authority_id=args.authority_id,
            rule_pack_id=args.rule_pack_id,
            rule_pack_hash=args.rule_pack_hash,
            policy_path=args.policy,
        )
        result = {"status": "READY", "runId": writer.run_id, "bundlePath": str(writer.bundle_dir)}
    elif args.command == "status":
        result = bundle_status(args.run_root)
    else:
        bundle = args.bundle.expanduser().resolve() if getattr(args, "bundle", None) else latest_bundle(args.run_root)
        if bundle is None:
            result = {"status": "FAIL", "errors": [f"no evidence bundle under {evidence_root(args.run_root)}"]}
        else:
            writer = EvidenceWriter(bundle)
            if args.command == "record-stage":
                result = writer.record_stage_transition(args.from_stage, args.to_stage, args.status, _payload_arg(args.payload))
            elif args.command == "seal":
                try:
                    result = writer.seal()
                except EvidenceError as exc:
                    result = {"status": "FAIL", "errors": [str(exc)]}
            elif args.command == "verify":
                result = verify_bundle(bundle, require_sealed=not args.allow_candidate)
            else:
                payload = _payload_arg(args.payload)
                method = {
                    "record-finding": writer.record_finding,
                    "record-decision": writer.record_decision,
                    "record-action": writer.record_action,
                    "record-patch": writer.record_patch,
                    "record-reverify": writer.record_reverify,
                    "record-reentry": writer.record_reentry,
                    "record-external-check": writer.record_external_check,
                    "record-final-gate": writer.record_final_gate,
                }[args.command]
                event = method(payload)
                result = {"status": "RECORDED", "eventId": event["eventId"], "bundlePath": str(bundle)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") not in {"FAIL"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
