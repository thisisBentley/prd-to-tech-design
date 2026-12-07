# Specification Source Governance

## 1. Problem

A delivery can pass every gate and still be invalid for a new production claim when the
approved specification is ambiguous. The common failure is:

```text
GitLab committed baseline A
local working copy A + uncommitted change B
artifact validated against B
gate report claims the result is canonical
```

The artifact may be usable under A, but it is not evidence for B. Conversely, an artifact
validated under A must not inherit G1/QA approval after the team adopts B.

## 2. Evidence Chain

Production provenance now has four explicit links:

```text
Spec Source Lock
→ Policy Lock
→ UI Resource Selection / Resolution
→ Prototype binding + runtime evidence
→ Spec Governance Report
```

### Spec Source Lock

`tools/spec_source_lock.py` records:

- repository root, resolved symlink target, Git root, remote and branch;
- HEAD commit and subject;
- whole-worktree and used-scope dirty state;
- exact dirty entries inside the selected specification scope;
- SHA-256 and size of every required specification file;
- expected-commit verification and optional `git ls-remote` verification.

A lock is not a claim that the source is clean. It is a byte-bound observation. The
verifier rechecks Git state and file hashes and fails on drift.

```bash
python tools/spec_source_lock.py create \
  --repository <specRepo> \
  --scope <specRepo>/AI_Native_PRD_V2.0 \
  --source-id bot-prd-specs-gitlab \
  --required-file GENERIC_PRD_PROTOTYPE_SKILLS.md \
  --expected-commit <approvedCommit> \
  --locked-by delivery-orchestrator \
  --out <run>/.agents/locks/spec-source-lock.json

python tools/spec_source_lock.py verify \
  --lock <run>/.agents/locks/spec-source-lock.json \
  --out <run>/.agents/locks/spec-source-verification.json
```

`VERIFIED_PINNED` means HEAD matches an explicit approved commit. `VERIFIED_REMOTE`
means an optional remote lookup also matched. Dirty scoped files always make the source
ineligible for a new production claim, even when the commit matches.

### Policy Lock

`build_policy_lock.py --spec-source-mode gate --spec-source-lock <lock>` verifies the
source lock before freezing the applicable gate rules. Missing, dirty, drifted or
unverified sources block policy generation.

### UI Resource Evidence

The canonical route is:

```text
ui-resources.json + ui-resource-selection.json
→ resolve_ui_resources.py
→ ui-resource-resolution.json
```

The resolution binds:

- registry and selection SHA-256;
- selected resource ID, path and version;
- generator skill, version, entry and source SHA-256;
- standards entry and source SHA-256;
- CUSTOM Design Direction SHA-256 when no pack is used.

See [ui-resource-contract.md](ui-resource-contract.md).

The generated Prototype must explicitly bind the exact resolution bytes:

```html
<meta name="ui-resource-resolution-sha256" content="...">
<meta name="ui-resource-mode" content="PACK">
<meta name="ui-resource-id" content="zyui">
<meta name="ui-resource-generator" content="zy-ui-html-prototyping">
<meta name="ui-resource-generator-version" content="1.1">
```

A resolution file without a Prototype binding is not canonical evidence.

## 3. Validation Profiles

`tools/validate_spec_governance.py` emits one of four profiles.

| Profile | Meaning | Production eligible |
|---|---|---|
| `CANONICAL_VALID` | Clean pinned source, intact files, schema-valid policy lock, canonical UI evidence and Prototype binding | Yes |
| `LEGACY_VALID` | Historical artifact has explicit legacy evidence and is evaluated in `--historical-only` mode | No |
| `MIGRATION_CANDIDATE` | Source is verified, but the artifact still uses legacy UI evidence or lacks the canonical Prototype binding | No |
| `SPEC_SOURCE_UNVERIFIED` | Source lock is missing, dirty, drifted, unreachable or not pinned to an allowed baseline | No |

Advisory mode returns `WARN` for non-canonical profiles. Gate mode returns `BLOCKED`.

```bash
python tools/validate_spec_governance.py \
  --delivery-root <run>/01-delivery \
  --artifact-profile PRD_PLUS_PROTOTYPE \
  --mode gate \
  --out <run>/.agents/quality/spec-governance.json
```

## 4. Baseline Decision

A dirty source requires an explicit product/specification-owner decision. The decision
document freezes both sides of the comparison:

- committed file bytes from `HEAD`;
- current candidate file bytes;
- every dirty entry, including untracked backup files;
- diff SHA-256 and diff statistics;
- the exact two supported options.

```bash
python tools/spec_baseline_decision.py create \
  --repository <specRepo> \
  --scope <specRepo>/AI_Native_PRD_V2.0 \
  --source-id bot-prd-specs-gitlab \
  --required-file README.md \
  --required-file GENERIC_PRD_PROTOTYPE_SKILLS.md \
  --decision-owner product-spec-owner \
  --out spec-baseline-decision.json
```

The command writes a JSON decision and a readable `spec-baseline-decision.md`. Automatic
approval is disabled. The only supported choices are:

- `ADOPT_COMMITTED_BASELINE`;
- `COMMIT_LOCAL_CHANGE`.

Approval is evidence-bound:

```bash
python tools/spec_baseline_decision.py decide \
  --decision spec-baseline-decision.json \
  --select COMMIT_LOCAL_CHANGE \
  --approved-by <owner> \
  --approval-ref <Jira or review reference> \
  --rationale <why> \
  --out approved-spec-baseline-decision.json
```

Before writing approval, the tool recomputes the source fingerprint. If any required file,
dirty entry, diff or HEAD changed after the card was created, approval fails as stale.

## 5. Migration Package

A migration package converts the approved decision into an executable work order without
copying old product artifacts.

```bash
python tools/prepare_spec_migration.py \
  --delivery-root <v4.11> \
  --governance-report <spec-governance.json> \
  --decision <approved-spec-baseline-decision.json> \
  --artifact-manifest <v4.11>/PACKAGE_MANIFEST.json \
  --target-revision v4.12 \
  --artifact-profile PRD_PLUS_PROTOTYPE \
  --out-dir <migration>
```

Outputs:

```text
migration-package.json
MIGRATION_PLAN.md
HISTORICAL_EVIDENCE.json
workspace/README.md
SHA256SUMS
```

The package records the full manifest hash, selects only authoritative historical
artifacts for readable review, lists artifacts to regenerate and gates to rerun, and
creates an empty workspace. It never copies the old Final Seal, Prototype hash, external
G1/QA PASS or legacy `ui-pack` lock as reusable evidence.

`WAITING_FOR_DECISION` and `READY_FOR_EXECUTION` are both `releaseEligible=false`.
`READY_FOR_EXECUTION` only means migration work may start.

## 6. Migration Impact

When the specification or UI resource baseline changes, the report records:

- affected artifacts;
- `NEW_REVISION_REQUIRED`;
- affected gates `R0/U1/U2/QA/Q1/G1`;
- old revision role `HISTORICAL_ONLY`;
- `externalGateInherited=false`.

An old G1/QA pass remains historical evidence. It is not inherited by a new revision
built against a different specification or resource baseline.

## 7. Gate Integration

- `delivery_pipeline.py --spec-governance-mode gate` blocks before readiness when the
  source or UI evidence is not canonical.
- `validate_delivery_control_plane.py --spec-governance-mode gate` requires a report with
  `status=PASS` and `productionEligible=true`.
- `final_gatekeeper.py --spec-governance-mode gate` applies the same rule at final
  admission.
- Package Evidence binds the report path and SHA-256.

## 8. Handling Existing Deliveries

Do not mutate an artifact that was already accepted under a committed older baseline.
Classify it explicitly:

```bash
python tools/validate_spec_governance.py \
  --delivery-root <existing>/01-delivery \
  --artifact-profile PRD_PLUS_PROTOTYPE \
  --historical-only \
  --mode gate \
  --out <review>/spec-governance-historical.json
```

`LEGACY_VALID` keeps the historical result usable for review while stating that it cannot
be reused as evidence for the new canonical production baseline. A new claim requires a
new revision and the affected gates must run again.
