#!/usr/bin/env python3
"""Normalize backward-compatible Prototype Manifest state declarations."""
from __future__ import annotations

from typing import Any

PAGE = "PAGE"
COMPONENT = "COMPONENT"
VALID_KINDS = {PAGE, COMPONENT}


class StateModelError(ValueError):
    pass


def normalize_state(value: Any) -> dict[str, Any]:
    """Return a normalized state object.

    Legacy string states are component states. This preserves old manifests while
    ensuring page-level navigation states must be declared explicitly as PAGE.
    """
    if isinstance(value, str):
        state_id = value.strip()
        if not state_id:
            raise StateModelError("state string must not be empty")
        return {"stateId": state_id, "kind": COMPONENT, "legacy": True}
    if not isinstance(value, dict):
        raise StateModelError(f"state must be a string or object, got {type(value).__name__}")
    state_id = str(value.get("stateId") or "").strip()
    kind = str(value.get("kind") or "").strip().upper()
    if not state_id:
        raise StateModelError("state object requires stateId")
    if kind not in VALID_KINDS:
        raise StateModelError(f"state {state_id} requires kind PAGE or COMPONENT")
    normalized = {"stateId": state_id, "kind": kind}
    for key in ("precondition", "sourceState", "transition", "visibleCondition"):
        if value.get(key) is not None:
            normalized[key] = str(value[key]).strip()
    return normalized


def state_id(value: Any) -> str:
    return normalize_state(value)["stateId"]


def state_ids(values: list[Any] | tuple[Any, ...] | None) -> list[str]:
    out: list[str] = []
    for value in values or []:
        item = state_id(value)
        if item not in out:
            out.append(item)
    return out


def is_page_state(value: Any) -> bool:
    return normalize_state(value)["kind"] == PAGE


def page_states(values: list[Any] | tuple[Any, ...] | None) -> list[dict[str, Any]]:
    return [item for item in (normalize_state(value) for value in values or []) if item["kind"] == PAGE]
