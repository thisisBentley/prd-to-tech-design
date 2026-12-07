# Prototype State Model

Prototype Manifest states support two representations:

```json
"states": ["saving", "success"]
```

is a legacy declaration. Every string is treated as a `COMPONENT` state.

New manifests should declare state objects:

```json
"states": [
  {
    "stateId": "page-ready",
    "kind": "PAGE",
    "precondition": "current workspace configuration is loaded",
    "sourceState": "initial-load",
    "transition": "LOAD_SUCCESS"
  },
  {
    "stateId": "saving",
    "kind": "COMPONENT",
    "visibleCondition": "save request is in flight"
  }
]
```

## Rules

- `PAGE` states are navigation or page-presentation states and require a precondition.
- `COMPONENT` states are local UI states such as saving, success, error, empty, expanded or validation failure.
- Legacy string states remain readable and are classified as `COMPONENT` to preserve historical manifests.
- Semantic Review only raises `SEMANTIC.STATE.PRECONDITION` for page states.
- Semantic Coverage checks that every declared `PAGE` state appears in `stateAssumptions`.
- PRD state sections remain the source of page-level business states.

This avoids treating every transient component state as a separately navigable page while retaining strict gating for page state transitions.
