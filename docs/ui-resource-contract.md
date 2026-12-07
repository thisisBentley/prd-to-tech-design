# UI Resource Contract

## 1. Purpose

The UI resource contract determines how a Prototype obtains visual and component
standards. It prevents implicit fallback and makes generator provenance reproducible.

```text
UNCONFIGURED
PACK
CUSTOM
```

`UNCONFIGURED` is a deployment state, not a selectable resource. A Prototype stops when
the registry is unconfigured; there is no implicit zyui fallback.

## 2. Registry

Canonical schema: `ui-resources.schema.json`.

A PACK resource must declare an ID, type, name, version, path, enabled state, generator
skill/version/entry and optional standards entry.

A CUSTOM route requires a Design Direction file. It keeps PRD consistency, state
coverage, Manifest traceability, browser runtime verification and generic quality checks.

## 3. Selection and Resolution

```bash
python tools/resolve_ui_resources.py \
  --registry ui-resources.json \
  --selection ui-resource-selection.json \
  --out ui-resource-resolution.json \
  --json
```

Exit codes:

```text
0 = RESOLVED
1 = BLOCKED
2 = UNCONFIGURED
```

The resolver verifies that resource and generator paths exist and writes byte hashes for
the registry, selection, generator source, standards source and Design Direction.

## 4. Prototype Binding

The generated Prototype must contain the exact resolution digest and generator identity.
Without this binding, the resolver output remains a planning record rather than evidence
that the generated artifact used the selected resource.

```html
<meta name="ui-resource-resolution-sha256" content="<sha256 of resolution file>">
<meta name="ui-resource-mode" content="PACK">
<meta name="ui-resource-id" content="zyui">
<meta name="ui-resource-generator" content="zy-ui-html-prototyping">
<meta name="ui-resource-generator-version" content="1.1">
```

`verify_prototype_binding` fails on missing metadata, resolution drift, mode mismatch,
resource ID mismatch or generator/version mismatch.

## 5. Legacy Compatibility

An explicit legacy `zy-prototype` binding may be retained for historical review. It is
recorded as `LEGACY_EXPLICIT_BINDING` and classified as `LEGACY_VALID` or
`MIGRATION_CANDIDATE`; it cannot support `CANONICAL_VALID` production eligibility.

## 6. Gate Integration

`validate_source_provenance.py` accepts canonical resolution evidence. When a canonical
resolution exists, the legacy `.delivery/ui-pack.lock.json` is no longer required. When
`--require-canonical` is set, missing source and UI evidence fail provenance validation.
