# Prototype Artifact Integrity

## Why

A prototype may not prove its own acceptance. Hidden `data-ai-id` markers,
test-only sessions and local build metadata are not product behavior. When they
are placed inside a product prototype, structural gates can pass while the
actual user interaction is still missing.

The ZY20260119-525 r32 incident showed:

- 18 hidden AC placeholder spans;
- 15 sessions, 9 of which were fixtures;
- default session was `全场景命中示例`;
- remote intranet Vue runtime dependencies;
- a local `/Users/.../SKILL.md` path in HTML;
- a binding checker that compared only IDs and FR/AC strings.

## Artifact roles

Every artifact has one primary role:

```text
PRODUCT_PROTOTYPE
VALIDATION_FIXTURE
RUNTIME_EVIDENCE
BINDING_MANIFEST
BUILD_METADATA
```

Rules:

- product prototypes contain only the product flow and representative samples;
- test states live in separate fixtures or explicit state documents;
- binding manifests contain selectors, actions, expected results and evidence refs;
- build metadata stays outside the product HTML;
- user corrections become semantic decisions with permanent regression cases.

## Behavioral binding

A product binding must identify real behavior:

```json
{
  "bindingType": "UI_INTERACTION",
  "uiElementId": "UI-IMAGE-THUMBNAIL",
  "selector": "[data-ai-id='image-thumbnail']",
  "visibleLabel": "图片缩略图",
  "frIds": ["FR-003"],
  "acIds": ["AC-007"],
  "action": "click/dblclick",
  "expectedResult": "click selects the message and dblclick opens the image",
  "evidenceRef": "runtime/U1.IMAGE_THUMBNAIL_SELECTED.json"
}
```

Allowed binding types:

```text
UI_VISIBLE
UI_INTERACTION
DATA_EVIDENCE
RUNTIME_EVIDENCE
NON_APPLICABLE
```

A hidden empty span is not a binding.

## Runtime portability

Product prototypes declare a runtime mode:

```text
SELF_CONTAINED
RELATIVE_ASSETS
INTRANET_REMOTE
```

`SELF_CONTAINED` and `RELATIVE_ASSETS` must not load remote `<script>`, `<link>`
or CSS URL resources. `INTRANET_REMOTE` is allowed only when explicitly declared.

## Semantic decision regression

User corrections are stored as:

```json
{
  "semanticDecisionId": "SD-FAQ-LINK",
  "canonicalDecision": "FAQ title is blue and non-navigable; answer link is underlined and clickable.",
  "rejectedInterpretations": ["FAQ title is clickable"],
  "sourceEvidence": ["user://conversation/5902"],
  "affectedArtifacts": ["Prototype.html", "manifest.json"],
  "regressionCases": ["U1.FAQ_TITLE_NO_NAVIGATION", "U1.FAQ_ANSWER_LINK_CLICKABLE"],
  "confirmedBy": "product-owner"
}
```

A decision without a regression case is incomplete.

## Commands

```bash
python tools/validate_prototype_quality.py \
  --prototype <Prototype.html> \
  --manifest <prototype-manifest.json> \
  --semantic-decisions <semantic-decisions.json> \
  --out <prototype-quality.json>
```

Delivery Pipeline:

```bash
--prototype-quality-mode off|advisory|gate
--prototype-quality-policy config/prototype-quality-policy.json
--semantic-decisions <semantic-decisions.json>
```

`gate` blocks the pipeline when product purity or behavioral binding fails;
`advisory` records the report without changing historical compatibility.

## r33 clean candidate result

For `ZY20260119-525`, the clean candidate keeps three representative product
sessions, externalizes twelve validation sessions, removes all hidden AC
placeholders and uses selector-based bindings. The product prototype and
manifest pass the new quality validator and both binding modes. This candidate
is still not external G1 evidence for its new hash.

## Version safety

If a prototype has passed an external gate, its hash is immutable. A cleaned
prototype is a new revision and must run QA/G1 again. An internal cleanup cannot
inherit the external PASS of the previous hash.
