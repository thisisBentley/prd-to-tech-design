
<!-- BEGIN LOCAL-SKILL-SPEC-GOVERNANCE -->
## P8/P9 Capability Integration

The local Skill supports the same evidence and specification-governance contracts as the Open-Source workspace.

### Prototype Artifact Integrity

```bash
python3 scripts/validate_prototype_quality.py \
  --prototype <Prototype.html> \
  --manifest <prototype-manifest.json> \
  --semantic-decisions <semantic-decisions.json>
```

Product prototypes must not contain hidden AC placeholders, test-only sessions, machine-local paths or undeclared remote runtimes. A user correction must exist in the Semantic Decision Ledger with permanent regression cases.

### Specification Source Governance

```bash
python3 scripts/spec_source_lock.py create \
  --repository <specRepo> \
  --scope <specRepo>/AI_Native_PRD_V2.0 \
  --source-id bot-prd-specs-gitlab \
  --required-file GENERIC_PRD_PROTOTYPE_SKILLS.md \
  --expected-commit <approvedCommit> \
  --locked-by delivery-orchestrator \
  --out <run>/.agents/locks/spec-source-lock.json
```

A dirty or drifted source cannot produce a production Policy Lock.

```bash
python3 scripts/resolve_ui_resources.py \
  --registry ui-resources.json \
  --selection ui-resource-selection.json \
  --out ui-resource-resolution.json
```

The Prototype must embed `ui-resource-resolution-sha256`, mode, resource ID, generator and generator version.

```bash
python3 scripts/validate_spec_governance.py \
  --delivery-root <run>/01-delivery \
  --artifact-profile PRD_PLUS_PROTOTYPE \
  --mode gate \
  --out <run>/.agents/quality/spec-governance.json
```

Validation profiles:

```text
CANONICAL_VALID
LEGACY_VALID
MIGRATION_CANDIDATE
SPEC_SOURCE_UNVERIFIED
```

Only `CANONICAL_VALID` is production eligible. `LEGACY_VALID` is historical-only. A specification change requires a new revision and fresh affected gates; external PASS is never inherited.

### Baseline Decision and Migration Package

```bash
python3 scripts/spec_baseline_decision.py create \
  --repository <specRepo> \
  --scope <specRepo>/AI_Native_PRD_V2.0 \
  --source-id bot-prd-specs-gitlab \
  --required-file GENERIC_PRD_PROTOTYPE_SKILLS.md \
  --decision-owner product-spec-owner \
  --out spec-baseline-decision.json
```

The decision freezes committed and candidate bytes, dirty entries, diff hash and evidence fingerprint. Approval is explicit and becomes stale if the source changes.

```bash
python3 scripts/prepare_spec_migration.py \
  --delivery-root <oldDelivery> \
  --governance-report <spec-governance.json> \
  --decision <approved-decision.json> \
  --artifact-manifest <oldDelivery>/PACKAGE_MANIFEST.json \
  --target-revision v4.12 \
  --artifact-profile PRD_PLUS_PROTOTYPE \
  --out-dir <migration>
```

Migration packages are never release eligible. They preserve historical hashes, list regeneration work and required gates, create an empty workspace and prohibit copying old seals, external PASS or legacy `ui-pack` evidence.

### Process Sandbox Boundary

New Agent Tasks declare `processSandbox` with READ_ONLY or WORKSPACE_WRITE mode and explicit write scopes. Runtime probes macOS Seatbelt or Linux bubblewrap and fails closed if enforcement is unavailable. The allow-list contains only the result, declared producer scopes and a task-local temp directory. Each attempt emits a hash-bound `process-sandbox-report.json`. This does not silently degrade to an unrestricted process. `scripts/audit_agent_enforcement.py` aggregates authority and sandbox evidence into `agent-enforcement.json`; Package Evidence binds it and Final Gate gate mode requires `productionEligible=true`.

### Agent Authority Charter

New Agent Tasks bind `config/agent-authority-charter.json` by SHA-256. Agents write only their own output/result and may not register handoffs, advance stages, write orchestration state, self-approve, modify frozen inputs or author handoffs. Runtime Collect revalidates the frozen Task and result `authorityBoundary`. Handoffs are producer-bound by phase; registration remains an orchestrator operation.

### Rule Pack and Capability Adapter v1

```bash
python3 scripts/compile_rule_pack.py --out <run>/.agents/policy/rule-pack.json
python3 scripts/capability_adapter.py check \
  --rule-pack <run>/.agents/policy/rule-pack.json \
  --artifact-root <run>/01-delivery --run-root <run> \
  --workflow-id <workflowId> --revision <revision> \
  --out <run>/.agents/quality/capability-check.json
```

The Rule Pack binds evidence, pass/block/close conditions, owner, source hash and license status. License-blocked UI baseline rules are `NOT_APPLICABLE_LICENSE_BLOCKED`. The deterministic Adapter executes only registered predicates; semantic rules remain `not_executable` and cannot be converted to PASS. Findings use stable `CAP-*` IDs and are re-verifiable through the `verify` subcommand.

Delivery Pipeline compiles the Rule Pack, binds its content/file SHA-256 into Generation Obligations and producer declarations, and Final Gate rejects any Rule Pack changed after obligation generation.

`scripts/run_capability_repair_cycle.py` routes Capability Findings, executes a worker only for explicit AUTO_FIX findings with bounded write scopes, reruns the Capability check and verifies the original Findings before reporting `AUTO_REPAIRED`. Delivery Pipeline binds the report in gate mode, copies the cycle and check result into the bundle, records their hashes in Package Evidence, and Final Gate revalidates `FINAL.DELIVERY.CAPABILITY_REPAIR`.

### External Adapter Parity

```bash
python3 scripts/validate_external_adapter_parity.py \
  --adapter-config config/external-check-adapters.json \
  --adapter-id gitlab-prd-tool \
  --out-dir <run>/.agents/quality/external-parity
```

`CONFIGURED_AND_VERIFIED` requires pinned tool identity, enforced read-only evidence,
hash-bound contracts, 100% known-bad recall and zero rule-coverage gaps. `FIXTURE_VERIFIED` proves only the harness and is never production eligible. `UNCONFIGURED` permits no external parity claim.

Final Gate mode:

```bash
python3 scripts/final_gatekeeper.py ... \
  --external-parity-report <report.json> \
  --external-parity-mode gate
```
<!-- END LOCAL-SKILL-SPEC-GOVERNANCE -->
