#!/usr/bin/env python3
"""Deterministic evidence signing and verification helpers.

The default implementation uses HMAC-SHA256 with a secret supplied through an
environment variable. Secrets are never written into the repository or evidence
bundle. Key metadata is stored in config/evidence-signing-keys.json.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1


class SigningError(ValueError):
    pass


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def repository_root() -> Path:
    return Path(__file__).resolve().parents[1]


def load_key_registry(path: Path | None = None) -> dict[str, Any]:
    candidate = path.expanduser().resolve() if path else repository_root() / "config" / "evidence-signing-keys.json"
    if not candidate.exists():
        return {"schemaVersion": SCHEMA_VERSION, "keys": []}
    try:
        registry = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SigningError(f"cannot load signing registry {candidate}: {exc}") from exc
    if registry.get("schemaVersion") != SCHEMA_VERSION or not isinstance(registry.get("keys"), list):
        raise SigningError(f"invalid signing registry: {candidate}")
    return registry


def select_key(registry: dict[str, Any], key_id: str | None = None) -> dict[str, Any]:
    keys = [item for item in registry.get("keys") or [] if isinstance(item, dict) and item.get("enabled", True)]
    if key_id:
        for item in keys:
            if item.get("keyId") == key_id:
                return item
        raise SigningError(f"signing key not found: {key_id}")
    if len(keys) == 1:
        return keys[0]
    if not keys:
        raise SigningError("no enabled evidence signing keys")
    raise SigningError("multiple signing keys configured; keyId is required")


def _secret_for_key(key: dict[str, Any]) -> bytes:
    if key.get("algorithm") != "hmac-sha256":
        raise SigningError(f"unsupported signing algorithm: {key.get('algorithm')!r}")
    env_name = str(key.get("secretEnv") or "")
    if not env_name:
        raise SigningError("signing key missing secretEnv")
    secret = os.environ.get(env_name)
    if not secret:
        raise SigningError(f"missing signing secret environment variable: {env_name}")
    return secret.encode("utf-8")


def sign_document(document: dict[str, Any], signer_id: str, authority_id: str, key_id: str | None = None, registry_path: Path | None = None) -> dict[str, Any]:
    registry = load_key_registry(registry_path)
    key = select_key(registry, key_id)
    signer_ids = key.get("signerIds") or []
    authority_ids = key.get("authorityIds") or []
    if signer_ids and signer_id not in signer_ids:
        raise SigningError(f"signer {signer_id!r} is not allowed to use key {key.get('keyId')!r}")
    if authority_ids and authority_id not in authority_ids:
        raise SigningError(f"authority {authority_id!r} is not allowed to use key {key.get('keyId')!r}")
    body = {**document}
    body.pop("signature", None)
    digest = hmac.new(_secret_for_key(key), canonical_json(body).encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "algorithm": key["algorithm"],
        "keyId": key["keyId"],
        "signerId": signer_id,
        "authorityId": authority_id,
        "signedAt": document.get("sealedAt") or document.get("checkedAt"),
        "digest": digest,
    }


def verify_document_signature(document: dict[str, Any], registry_path: Path | None = None) -> list[str]:
    signature = document.get("signature")
    if not isinstance(signature, dict):
        return ["missing signature"]
    try:
        registry = load_key_registry(registry_path)
        key = select_key(registry, signature.get("keyId"))
        signer_ids = key.get("signerIds") or []
        authority_ids = key.get("authorityIds") or []
        if signer_ids and signature.get("signerId") not in signer_ids:
            return [f"signer {signature.get('signerId')!r} is not allowed for key"]
        if authority_ids and signature.get("authorityId") not in authority_ids:
            return [f"authority {signature.get('authorityId')!r} is not allowed for key"]
        body = {key_: value for key_, value in document.items() if key_ != "signature"}
        expected = hmac.new(_secret_for_key(key), canonical_json(body).encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, str(signature.get("digest") or "")):
            return ["signature digest mismatch"]
    except SigningError as exc:
        return [str(exc)]
    return []


def key_id_for_env(registry_path: Path | None = None) -> str | None:
    registry = load_key_registry(registry_path)
    keys = [item for item in registry.get("keys") or [] if item.get("enabled", True)]
    if len(keys) == 1 and os.environ.get(str(keys[0].get("secretEnv") or "")):
        return str(keys[0].get("keyId"))
    return None
