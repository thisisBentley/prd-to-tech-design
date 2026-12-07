#!/usr/bin/env python3
"""Resolve and verify requirement-level UI resource selection evidence."""
from __future__ import annotations

import hashlib
import html
import json
import re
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


def resolve_path(value: str | Path, base: Path) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (base / path).resolve()


def load_structured(path: Path) -> Any:
    """Load JSON, or YAML when the optional PyYAML dependency is available."""
    suffix = path.suffix.lower()
    if suffix == ".json":
        return json.loads(path.read_text(encoding="utf-8"))
    if suffix in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise ValueError("YAML registry requires PyYAML; use JSON or install PyYAML") from exc
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"unsupported structured file format: {path}") from exc


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def validate_schema_value(value: Any, schema_name: str) -> list[str]:
    schema = schema_load(SCHEMA_DIR / schema_name)
    return schema_validate(value, schema, schema)


def blocked(
    mode: str,
    quality: str,
    errors: list[str],
    reason: str,
    registry: Path,
    selection: Path | None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "schemaVersion": 1,
        "status": "BLOCKED",
        "mode": mode,
        "qualityProfile": quality,
        "reason": reason,
        "errors": errors,
        "registryPath": str(registry.resolve()),
        "resolvedAt": now(),
    }
    if registry.is_file():
        result["registrySha256"] = sha256(registry)
    if selection is not None:
        result["selectionPath"] = str(selection.resolve())
        if selection.is_file():
            result["selectionSha256"] = sha256(selection)
    return result


def unconfigured(registry: Path) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "status": "UNCONFIGURED",
        "mode": "UNCONFIGURED",
        "qualityProfile": "INTERACTION_ONLY",
        "reason": "UI resource registry is not configured; no implicit fallback is allowed.",
        "errors": [],
        "registryPath": str(registry.resolve()),
        "registrySha256": sha256(registry),
        "resolvedAt": now(),
    }


def resolve_resource(registry_path: Path, selection_path: Path | None) -> dict[str, Any]:
    registry_path = registry_path.resolve()
    if not registry_path.is_file():
        return blocked(
            "UNCONFIGURED",
            "INTERACTION_ONLY",
            ["RESOURCE_REGISTRY_MISSING"],
            "UI resource registry does not exist.",
            registry_path,
            selection_path,
        )

    try:
        registry = load_structured(registry_path)
    except Exception as exc:
        return blocked(
            "UNCONFIGURED",
            "INTERACTION_ONLY",
            [f"RESOURCE_REGISTRY_INVALID: {exc}"],
            "UI resource registry cannot be parsed.",
            registry_path,
            selection_path,
        )

    registry_errors = validate_schema_value(registry, "ui-resources.schema.json")
    if registry_errors:
        return blocked(
            "UNCONFIGURED",
            "INTERACTION_ONLY",
            [f"RESOURCE_REGISTRY_SCHEMA: {item}" for item in registry_errors],
            "UI resource registry does not satisfy its schema.",
            registry_path,
            selection_path,
        )

    if registry.get("status") == "UNCONFIGURED":
        return unconfigured(registry_path)

    if selection_path is None:
        return blocked(
            "UNCONFIGURED",
            "INTERACTION_ONLY",
            ["RESOURCE_SELECTION_MISSING"],
            "A UI resource selection is required after deployment configuration.",
            registry_path,
            None,
        )

    selection_path = selection_path.resolve()
    if not selection_path.is_file():
        return blocked(
            "UNCONFIGURED",
            "INTERACTION_ONLY",
            ["RESOURCE_SELECTION_MISSING"],
            "UI resource selection file does not exist.",
            registry_path,
            selection_path,
        )

    try:
        selection = load_structured(selection_path)
    except Exception as exc:
        return blocked(
            "UNCONFIGURED",
            "INTERACTION_ONLY",
            [f"RESOURCE_SELECTION_INVALID: {exc}"],
            "UI resource selection cannot be parsed.",
            registry_path,
            selection_path,
        )

    selection_errors = validate_schema_value(selection, "ui-resource-selection.schema.json")
    if selection_errors:
        mode = str(selection.get("mode") or "UNCONFIGURED") if isinstance(selection, dict) else "UNCONFIGURED"
        quality = str(selection.get("qualityProfile") or "INTERACTION_ONLY") if isinstance(selection, dict) else "INTERACTION_ONLY"
        return blocked(
            mode,
            quality,
            [f"RESOURCE_SELECTION_SCHEMA: {item}" for item in selection_errors],
            "UI resource selection does not satisfy its schema.",
            registry_path,
            selection_path,
        )

    mode = str(selection["mode"])
    quality = str(selection["qualityProfile"])
    registry_digest = sha256(registry_path)
    selection_digest = sha256(selection_path)

    if mode == "CUSTOM":
        direction_path = resolve_path(str(selection["designDirectionPath"]), selection_path.parent)
        if not direction_path.is_file():
            return blocked(
                mode,
                quality,
                ["DESIGN_DIRECTION_MISSING"],
                "CUSTOM mode requires an existing Design Direction file.",
                registry_path,
                selection_path,
            )
        result = {
            "schemaVersion": 1,
            "status": "RESOLVED",
            "mode": "CUSTOM",
            "qualityProfile": quality,
            "reason": "CUSTOM mode resolves without a preset resource pack.",
            "errors": [],
            "generator": {"skill": "generic-prototype", "version": "1"},
            "designDirectionPath": str(direction_path),
            "designDirectionSha256": sha256(direction_path),
            "registryPath": str(registry_path),
            "registrySha256": registry_digest,
            "selectionPath": str(selection_path),
            "selectionSha256": selection_digest,
            "resolvedAt": now(),
        }
        schema_errors = validate_schema_value(result, "ui-resource-resolution.schema.json")
        if schema_errors:
            return blocked(mode, quality, schema_errors, "Resolved CUSTOM result is invalid.", registry_path, selection_path)
        return result

    resource_id = str(selection["resourceId"])
    resource = next((item for item in registry.get("resources", []) if item.get("id") == resource_id), None)
    if resource is None:
        return blocked(
            mode,
            quality,
            ["RESOURCE_NOT_FOUND"],
            f"Selected UI resource {resource_id!r} is not registered.",
            registry_path,
            selection_path,
        )
    if not resource.get("enabled"):
        return blocked(
            mode,
            quality,
            ["RESOURCE_DISABLED"],
            f"Selected UI resource {resource_id!r} is disabled.",
            registry_path,
            selection_path,
        )

    generator = resource.get("generator")
    if not generator or not generator.get("skill") or not generator.get("version") or not generator.get("entry"):
        return blocked(
            mode,
            quality,
            ["RESOURCE_GENERATOR_INCOMPLETE"],
            f"Selected UI resource {resource_id!r} must bind generator skill, version and entry.",
            registry_path,
            selection_path,
        )

    resource_path = resolve_path(str(resource["path"]), registry_path.parent)
    if not resource_path.exists():
        return blocked(
            mode,
            quality,
            ["RESOURCE_PATH_MISSING"],
            f"Selected UI resource path does not exist: {resource_path}",
            registry_path,
            selection_path,
        )
    generator_path = resolve_path(str(generator["entry"]), resource_path)
    if not generator_path.is_file():
        return blocked(
            mode,
            quality,
            ["RESOURCE_GENERATOR_ENTRY_MISSING"],
            f"Selected UI resource generator entry does not exist: {generator_path}",
            registry_path,
            selection_path,
        )

    result = {
        "schemaVersion": 1,
        "status": "RESOLVED",
        "mode": "PACK",
        "qualityProfile": quality,
        "reason": f"Selected UI resource {resource_id!r} resolved from the deployment registry.",
        "errors": [],
        "resource": {
            "id": resource["id"],
            "type": resource["type"],
            "name": resource["name"],
            "version": resource["version"],
            "path": str(resource_path),
        },
        "generator": dict(generator),
        "generatorSourceSha256": sha256(generator_path),
        "registryPath": str(registry_path),
        "registrySha256": registry_digest,
        "selectionPath": str(selection_path),
        "selectionSha256": selection_digest,
        "resolvedAt": now(),
    }
    standards_entry = resource.get("standards", {}).get("entry")
    if standards_entry:
        standards_path = resolve_path(str(standards_entry), resource_path)
        if not standards_path.is_file():
            return blocked(
                mode,
                quality,
                ["RESOURCE_STANDARDS_ENTRY_MISSING"],
                f"Selected UI resource standards entry does not exist: {standards_path}",
                registry_path,
                selection_path,
            )
        result["standardsEntry"] = str(standards_entry)
        result["standardsSourceSha256"] = sha256(standards_path)
    schema_errors = validate_schema_value(result, "ui-resource-resolution.schema.json")
    if schema_errors:
        return blocked(mode, quality, schema_errors, "Resolved PACK result is invalid.", registry_path, selection_path)
    return result


def verify_resolution(
    resolution_path: Path,
    selection_path: Path | None = None,
    registry_path: Path | None = None,
) -> dict[str, Any]:
    """Verify a resolution is schema-valid and still bound to its source bytes."""
    resolution_path = resolution_path.resolve()
    errors: list[str] = []
    if not resolution_path.is_file():
        return {"status": "FAIL", "errors": ["RESOLUTION_MISSING"], "mode": "MISSING", "canonicalEvidence": False}
    try:
        resolution = load_structured(resolution_path)
    except Exception as exc:
        return {"status": "FAIL", "errors": [f"RESOLUTION_INVALID: {exc}"], "mode": "MISSING", "canonicalEvidence": False}

    errors.extend(validate_schema_value(resolution, "ui-resource-resolution.schema.json"))
    if resolution.get("status") != "RESOLVED":
        errors.append(f"RESOLUTION_NOT_RESOLVED: {resolution.get('status')}")

    resolved_selection = resolve_path(str(resolution.get("selectionPath") or ""), resolution_path.parent) if resolution.get("selectionPath") else None
    resolved_registry = resolve_path(str(resolution.get("registryPath") or ""), resolution_path.parent) if resolution.get("registryPath") else None
    if selection_path is not None:
        selection_path = selection_path.resolve()
        if resolved_selection != selection_path:
            if selection_path.is_file() and resolution.get("selectionSha256") and sha256(selection_path) == resolution.get("selectionSha256"):
                resolved_selection = selection_path
            else:
                errors.append("RESOLUTION_SELECTION_PATH_MISMATCH")
    if registry_path is not None:
        registry_path = registry_path.resolve()
        if resolved_registry != registry_path:
            if registry_path.is_file() and resolution.get("registrySha256") and sha256(registry_path) == resolution.get("registrySha256"):
                resolved_registry = registry_path
            else:
                errors.append("RESOLUTION_REGISTRY_PATH_MISMATCH")

    if resolved_selection is None or not resolved_selection.is_file():
        errors.append("SELECTION_MISSING")
    elif not resolution.get("selectionSha256"):
        errors.append("SELECTION_HASH_MISSING")
    elif sha256(resolved_selection) != resolution.get("selectionSha256"):
        errors.append("SELECTION_HASH_DRIFT")

    if resolved_registry is None or not resolved_registry.is_file():
        errors.append("REGISTRY_MISSING")
    elif not resolution.get("registrySha256"):
        errors.append("REGISTRY_HASH_MISSING")
    elif sha256(resolved_registry) != resolution.get("registrySha256"):
        errors.append("REGISTRY_HASH_DRIFT")

    mode = str(resolution.get("mode") or "MISSING")
    if mode == "PACK":
        resource = resolution.get("resource") or {}
        resource_path = resolve_path(str(resource.get("path") or ""), resolution_path.parent) if resource.get("path") else None
        if resource_path is None or not resource_path.exists():
            errors.append("RESOURCE_PATH_MISSING")
        generator = resolution.get("generator") or {}
        if not generator.get("skill") or not generator.get("version"):
            errors.append("GENERATOR_BINDING_INCOMPLETE")
        if resource_path and generator.get("entry"):
            generator_path = resolve_path(str(generator["entry"]), resource_path)
            if not generator_path.is_file():
                errors.append("GENERATOR_ENTRY_MISSING")
            elif not resolution.get("generatorSourceSha256"):
                errors.append("GENERATOR_HASH_MISSING")
            elif sha256(generator_path) != resolution.get("generatorSourceSha256"):
                errors.append("GENERATOR_HASH_DRIFT")
        if resource_path and resolution.get("standardsEntry"):
            standards_path = resolve_path(str(resolution["standardsEntry"]), resource_path)
            if not standards_path.is_file():
                errors.append("STANDARDS_ENTRY_MISSING")
            elif not resolution.get("standardsSourceSha256"):
                errors.append("STANDARDS_HASH_MISSING")
            elif sha256(standards_path) != resolution.get("standardsSourceSha256"):
                errors.append("STANDARDS_HASH_DRIFT")
    elif mode == "CUSTOM":
        direction = resolution.get("designDirectionPath")
        if not direction:
            errors.append("DESIGN_DIRECTION_MISSING")
        else:
            direction_path = resolve_path(str(direction), resolution_path.parent)
            if not direction_path.is_file():
                errors.append("DESIGN_DIRECTION_MISSING")
            elif not resolution.get("designDirectionSha256"):
                errors.append("DESIGN_DIRECTION_HASH_MISSING")
            elif sha256(direction_path) != resolution.get("designDirectionSha256"):
                errors.append("DESIGN_DIRECTION_HASH_DRIFT")

    return {
        "status": "PASS" if not errors else "FAIL",
        "errors": errors,
        "mode": mode,
        "canonicalEvidence": not errors,
        "selectionPath": str(resolved_selection) if resolved_selection else None,
        "selectionSha256": resolution.get("selectionSha256"),
        "resolutionPath": str(resolution_path),
        "resolutionSha256": sha256(resolution_path),
        "registryPath": str(resolved_registry) if resolved_registry else None,
        "registrySha256": resolution.get("registrySha256"),
    }


def verify_prototype_binding(prototype_path: Path, resolution_path: Path) -> dict[str, Any]:
    """Verify that the generated Prototype explicitly binds the resolution digest."""
    prototype_path = prototype_path.resolve()
    resolution_path = resolution_path.resolve()
    errors: list[str] = []
    if not prototype_path.is_file():
        return {"status": "FAIL", "errors": ["PROTOTYPE_MISSING"], "bound": False}
    if not resolution_path.is_file():
        return {"status": "FAIL", "errors": ["RESOLUTION_MISSING"], "bound": False}
    try:
        resolution = load_structured(resolution_path)
    except Exception as exc:
        return {"status": "FAIL", "errors": [f"RESOLUTION_INVALID: {exc}"], "bound": False}
    text = prototype_path.read_text(encoding="utf-8", errors="replace")

    def meta(name: str) -> str | None:
        pattern = rf'<meta\s+[^>]*name=["\']{re.escape(name)}["\'][^>]*content=["\']([^"\']*)["\']'
        match = re.search(pattern, text, re.I)
        if match:
            return html.unescape(match.group(1))
        reverse = rf'<meta\s+[^>]*content=["\']([^"\']*)["\'][^>]*name=["\']{re.escape(name)}["\']'
        match = re.search(reverse, text, re.I)
        return html.unescape(match.group(1)) if match else None

    bound_digest = meta("ui-resource-resolution-sha256")
    if not bound_digest:
        errors.append("PROTOTYPE_RESOLUTION_BINDING_MISSING")
    elif bound_digest != sha256(resolution_path):
        errors.append("PROTOTYPE_RESOLUTION_BINDING_DRIFT")

    declared_mode = meta("ui-resource-mode")
    if not declared_mode:
        errors.append("PROTOTYPE_RESOURCE_MODE_MISSING")
    elif declared_mode != resolution.get("mode"):
        errors.append("PROTOTYPE_RESOURCE_MODE_MISMATCH")

    if resolution.get("mode") == "PACK":
        generator = resolution.get("generator") or {}
        if meta("ui-resource-generator") != generator.get("skill"):
            errors.append("PROTOTYPE_GENERATOR_MISMATCH")
        if meta("ui-resource-generator-version") != generator.get("version"):
            errors.append("PROTOTYPE_GENERATOR_VERSION_MISMATCH")
        if meta("ui-resource-id") != (resolution.get("resource") or {}).get("id"):
            errors.append("PROTOTYPE_RESOURCE_ID_MISMATCH")
    return {
        "status": "PASS" if not errors else "FAIL",
        "errors": errors,
        "bound": not errors,
        "prototypePath": str(prototype_path),
        "prototypeSha256": sha256(prototype_path),
        "resolutionSha256": sha256(resolution_path),
    }
