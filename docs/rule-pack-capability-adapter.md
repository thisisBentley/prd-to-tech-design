# Rule Pack and Capability Adapter v1

## Purpose

Rule Pack is the single content-addressed contract consumed by generation obligations,
deterministic checks, audit planning and final admission.

```text
Delivery Policy + UI Capability Pack
→ Rule Pack
→ Capability Adapter.check
→ Finding[]
→ Repair
→ Capability Adapter.verify
```

The same `contentSha256` must be used by every stage of one run.

## Compile

```bash
python tools/compile_rule_pack.py \
  --policy-pack core/gate-policy-current.json \
  --crosswalk config/audit-crosswalk/delivery-toolbox-v2.json \
  --ui-pack config/ui-capability-pack/pack.json \
  --out .agents/policy/rule-pack.json
```

The compiler produces 58 rules from the current sources:

```text
Delivery Policy    39
UI capability      19
```

Each rule carries:

- source set and source SHA-256;
- source license status and evidence;
- gate, layer, severity and applicability;
- required evidence;
- pass, block and close conditions;
- owner and failure action;
- production status;
- execution kind.

License-blocked UI baseline rules are explicit
`NOT_APPLICABLE_LICENSE_BLOCKED`; they never enter the active production set.

## Execution Kinds

```text
DETERMINISTIC
  a built-in deterministic predicate can execute the rule

SEMANTIC_REVIEW_REQUIRED
  the rule requires an independent semantic reviewer

LICENSE_BLOCKED
  the rule cannot enter production until its source license is resolved
```

The Adapter never turns semantic rules into deterministic PASS.

## Check

```bash
python tools/capability_adapter.py check \
  --rule-pack .agents/policy/rule-pack.json \
  --artifact-root 01-delivery \
  --run-root <runRoot> \
  --workflow-id WF-1 \
  --revision r1 \
  --artifact-profile PRD_PLUS_PROTOTYPE \
  --prototype-status TRIGGERED \
  --ui-ownership LOCAL \
  --out .agents/quality/capability-check.json
```

By default only applicable, active deterministic rules are selected. Explicit
`--rule-id` can select semantic or license-blocked rules, in which case the result is
`not_executable` or `not_applicable`, never PASS.

Status:

```text
PASS
  every selected rule passed

FAIL
  at least one selected rule failed

PARTIAL
  no failure, but at least one selected rule requires semantic review

BLOCKED
  rule pack or adapter input is invalid
```

## Findings

Failed checks emit stable `CAP-<12-hex>` findings with:

```text
ruleId
severity
title
evidenceRefs
impact
closeCondition
owner
status=OPEN
```

This shape is directly consumable by the Finding Router and Repair Scheduler.

## Verify

```bash
python tools/capability_adapter.py verify \
  --rule-pack .agents/policy/rule-pack.json \
  --check-result .agents/quality/capability-check.json \
  --artifact-root 01-delivery \
  --run-root <runRoot> \
  --out .agents/quality/capability-verify.json
```

Verify reruns failed deterministic rules. Findings become:

```text
CLOSED
STILL_OPEN
NOT_REVERIFIABLE
```

A changed Rule Pack hash invalidates the check before verification.

## Explain

```bash
python tools/capability_adapter.py explain \
  --rule-pack .agents/policy/rule-pack.json \
  --rule-id R0.ARTIFACT_SET
```

Explain returns the full evidence/pass/block/close/license/owner contract for one rule.

## v1 Deterministic Predicates

- required files and candidate artifact hashes;
- decision readiness;
- six Overview tabs with canonical/legacy compatibility;
- offline Overview resources;
- Prototype manifest hash and elements;
- real-browser runtime evidence;
- artifact consistency;
- UI Resource/UI pack evidence;
- upstream gate result consistency;
- gate blockers.

Any rule outside this registry remains semantic-review-required.

## Generation Obligations and Final Gate Binding

`delivery_pipeline.py` compiles the Rule Pack before producing obligations and packages
both files into the delivery bundle:

```text
.delivery/rule-pack.json
.delivery/generation-obligations.json
.delivery/obligation-declarations.json
```

The obligation document binds:

```text
rulePackContentSha256
rulePackFileSha256
policyLockSha256
```

Producer declarations bind `rulePackContentSha256` as well. A mismatch is blocking.

`final_gatekeeper.py` adds `FINAL.DELIVERY.RULE_PACK_BINDING`, which verifies:

- Rule Pack schema;
- Obligations schema;
- obligation and declaration content hash;
- current Rule Pack file hash;
- source mode `RULE_PACK` rather than legacy policy pack;
- every obligation's execution kind and production status against the Rule Pack.

A Rule Pack changed after obligations were generated cannot pass Final Gate.

## Capability Repair Cycle

`tools/run_capability_repair_cycle.py` closes the loop from Capability Findings to
bounded repair and re-verification.

```bash
python tools/run_capability_repair_cycle.py   --rule-pack .agents/policy/rule-pack.json   --check-result .agents/quality/capability-check.json   --artifact-root 01-delivery   --run-root <runRoot>   --evidence-bundle <bundle>   --worker <repair-worker-command>   --out .agents/quality/capability-repair-cycle.json
```

Flow:

```text
Capability Finding
→ Repair Scheduler
→ AUTO_FIX / ASK_HUMAN / ESCALATE
→ explicit worker for AUTO_FIX only
→ before/after artifact snapshot
→ rerun Capability check
→ verify original Findings
```

Status:

```text
NO_REPAIR
HUMAN_REQUIRED
ESCALATED
AUTO_REPAIRED
FAILED
BLOCKED
```

Hard rules:

- workers run only for findings explicitly marked `autoFixable` with a non-empty `writeScope`;
- no worker is called when any human decision is required;
- a worker that changes no product artifact fails;
- changed files must intersect the worker's declared `changedArtifacts`;
- all originally failed Findings must verify CLOSED before `AUTO_REPAIRED`;
- evidence bundle records Patch and Reverify events when supplied.

## Audit / Delivery integration

`run_audit_repair_cycle.py` can execute the Capability Repair Cycle before each Audit
round:

```bash
python tools/run_audit_repair_cycle.py \
  --capability-repair-mode gate \
  --capability-rule-pack <bundle>/.delivery/rule-pack.json \
  --capability-repair-worker <worker-command>
```

When a Capability Finding is auto-repaired, the cycle rebuilds the Candidate Seal at the
next revision and then runs the normal Audit stage against that revision. The final Audit
report records every Capability round, including its revision and aggregate outcome. A
gate-mode human-required, escalated, failed or blocked Capability round stops the cycle.

The Delivery Pipeline passes the same Rule Pack and applicability context into this path.
The final bundle receives the last revision-bound Capability report and check result, while
the Audit repair report preserves the complete repair history.

## Delivery Package and Final Gate Binding

A Capability Repair Cycle report is not accepted only because its status string looks
healthy. `delivery_pipeline.py --capability-repair-mode gate` validates it as a
bundle-bound evidence object before package finalization:

```text
rulePackContentSha256 == current Rule Pack content hash
checkResultSha256 == copied check-result file hash
bundle-local checkResult reference
NO_REPAIR or AUTO_REPAIRED only
AUTO_REPAIRED requires every original Finding CLOSED
```

The pipeline copies both files into the delivery bundle:

```text
.delivery/capability-repair-check.json
.delivery/capability-repair-cycle.json
```

`Package Evidence` binds the cycle path, file hash, cycle status, mode, Rule Pack
content hash, validation status and production eligibility. Final Gate adds
`FINAL.DELIVERY.CAPABILITY_REPAIR` and requires `PASS + productionEligible=true`
in gate mode.

The source Rule Pack file hash is historical evidence. Cross-run consistency is bound by
`rulePackContentSha256`, because compilation time is intentionally excluded from content
identity while the file SHA changes on each compile.

## Current Boundary

The Adapter is read-only. Deterministic rules are executed by Adapter v1; semantic rules
remain independent review obligations. M7.7-F will connect findings to Bounded Repair and
MAINLINE_REENTRY.
