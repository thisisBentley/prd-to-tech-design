# AI-Native Agile Product-Engineering: A Multi-Agent Collaborative Architecture from PRD to Tech Design

**AI-Native Agile Product-Engineering** is a portable multi-agent product-engineering architecture. It coordinates Producers, downstream Consumer Reviewers, Independent Reviewers, Human Decision Owners and a deterministic Gatekeeper to carry an idea from requirement discovery through PRD, delivery artifacts and technical design with traceable, evidence-backed handoffs.

中文项目名：**AI 原生敏捷产研：从 PRD 到技术方案的多智能体协同架构**

The project separates a **portable methodology core** from **environment-specific adapters**:

- The core defines producer/reviewer roles, handoff contracts, authority boundaries, the discovery and delivery processes, gates, finding ledger, rerun rules and orchestration state.
- Adapters provide optional integrations with issue trackers, code-search systems, knowledge bases, Git repositories, UI kits, and model hosts.
- A run can execute with no network or external service by using the bundled manual/neutral adapters.

## What it does

A complete product-engineering run produces six primary artifacts in a fixed order:

1. `Issue_Description.md` — concise, human-readable issue summary
2. `Overview.html` — offline review page
3. `PRD_DELIVERY.md` — the sole source of business truth
4. `Prototype.html` — optional interaction prototype
5. `Gates.md` — gate results, findings, owners, and next actions
6. `Workflow.md` — execution summary, hashes, decisions, and status

After the six candidates are sealed, an independent worker runs the full review `R0/G1/O1/U1/U2/QA/Q1`. The final delivery also includes a separate `gate-outputs/` directory with `Final_Gate_Review.md` and one Gate Result v2 JSON for each gate. The wider three-stage workflow adds cross-stage consumer reviews and a final deterministic Gatekeeper.

Discovery can optionally run first and produce:

```text
Requirement_Brief.md
.context/context-snapshot.json
.context/capability-ideation.json
.context/capability-matrix.json
```

Discovery and Delivery are independent. Discovery is not a mandatory predecessor of Delivery.

## How agents collaborate

![Controlled multi-agent delivery swimlane](docs/assets/agent-collaboration-swimlane.svg)

- **Producers create frozen handoffs.** Discovery, Delivery and Tech Solution each own their stage output.
- **Downstream consumers accept or reject.** Delivery checks whether Discovery is sufficient; Tech Solution diagnoses whether the PRD is implementable; Delivery verifies whether the technical solution faithfully inherits the product contract.
- **Independent reviewers challenge the work.** Delivery Reviewer + QA Red Team and Tech Reviewer use separate contexts and evidence-backed checks.
- **Humans decide business choices.** Decision Cards cover permissions, scope, irreversible risk and unresolved disagreement.
- **A deterministic Gatekeeper decides readiness.** It verifies the review chain, hashes, evidence, blockers, decisions and escalations; no agent can override it.

[Open the Chinese 16:9 presentation version](docs/assets/agent-collaboration-swimlane-zh.png) · [Open the English SVG](docs/assets/agent-collaboration-swimlane.svg)

<details>
<summary>Editable Mermaid overview</summary>

```mermaid
flowchart LR
  subgraph H["Human Decision Owner"]
    D["Decision Cards & Escalations"]
  end

  subgraph P["Producers"]
    DP["Discovery Producer"]
    DELP["Delivery Producer"]
    TP["Tech Producer"]
  end

  subgraph C["Consumer Reviewers"]
    INT["Delivery Intake Reviewer"]
    TPD["Tech PRD Diagnostician"]
    PAR["Product Acceptance Reviewer"]
  end

  subgraph I["Independent Reviewers"]
    DR["Delivery Reviewer + QA Red Team"]
    TR["Tech Reviewer"]
  end

  subgraph O["Orchestration and release"]
    ORCH["Orchestrator"]
    G["Deterministic Gatekeeper"]
  end

  DP --> G1{"R1<br/>Discovery accepted"}
  INT --> G1
  G1 --> DELP
  DELP --> G2{"R2<br/>Delivery reviews accepted"}
  DR --> G2
  TPD --> G2
  G2 --> TP
  TP --> G3{"R3<br/>Technical acceptance"}
  TR --> G3
  PAR --> G3
  G3 --> G
  G --> READY["READY"]

  INT -.->|RETURNED| DP
  DR -.->|RETURNED| DELP
  TPD -.->|RETURNED| DELP
  TR -.->|RETURNED| TP
  PAR -.->|RETURNED| TP
  D -.->|BLOCKED / unresolved| ORCH
  ORCH -.->|route reviews / new revision| G1
  ORCH -.-> G2
  ORCH --> G
```

</details>

The native SVG files are standalone and can be inserted into slide decks. Regenerate them with:

```bash
python tools/build_agent_swimlane.py
node tools/render_agent_swimlane.mjs
```

## Core ideas

- **Separation of duties.** Producers cannot approve their own work; downstream consumers and independent reviewers use distinct contexts.
- **Bidirectional acceptance.** Delivery validates Discovery sufficiency; Tech Solution diagnoses PRD completeness; Delivery performs product acceptance of the technical solution.
- **PRD is the sole fact source.** Overview, prototype, issue description, tests, and generated summaries consume the PRD; they never redefine it.
- **Discovery is evidence based.** Claims about existing capability must identify their source and confidence.
- **Gates stay independent.** Prototype, overview, or QA failures do not silently rewrite the PRD gate.
- **Evidence-first PASS.** A passing gate needs an executed check ledger, evidence references, input hashes, an independent review worker, and zero blockers; an empty findings array is never proof.
- **Findings are root-cause based.** The same problem keeps one stable identity across artifacts and reruns.
- **Formal gates are full-copy based.** Every candidate revision is sealed and every formal review reruns all gates on that frozen copy; hashes prove the reviewed copy did not change.
- **Cross-artifact preflight.** Role/permission matrices, action contracts, enum dictionaries, exception fields, and timeout events are checked before formal G1/U1 scoring.
- **External systems are adapters.** No company endpoint, tracker field, Git host, UI library, or private knowledge base is hard-coded in the core.
- **Deterministic final gate.** The Gatekeeper is a program that checks the complete review chain, evidence, hashes, decisions and escalations.
- **Read only by default.** The framework does not update external systems unless a write adapter is explicitly enabled and separately confirmed.
- **Runtime evidence is a first-class output.** Every requirement run writes a hash-chained Evidence Bundle covering Findings, human decisions, patches, reentry and the final gate; the bundle is evidence, not a replacement for authoritative product artifacts.
- **Artifacts have one primary role.** Product prototypes may not contain validation fixtures, hidden AC placeholders, machine-local paths or build metadata. Behavioral bindings resolve to visible UI, real actions or external evidence.

## Execution Evidence Plane

`tools/execution_evidence.py` creates a per-run bundle under
`.agents/evidence/runs/<runId>/`. The executor records structured events as it
works; downstream agents do not write evidence after the fact.

```bash
python tools/execution_evidence.py init   --run-root <runRoot> --workflow-id <workflowId> --case-id <caseId>
python tools/execution_evidence.py status --run-root <runRoot>
```

The bundle contains the event chain, Finding and decision projections, artifact
and patch records, reentry evidence, final-gate evidence and external-check
records. `seal` writes `evidence-index.json`; `verify` rejects broken event
chains, missing files and indexed-file hash drift. Production evidence signing
is required by default through `EVIDENCE_SIGNING_SECRET`. The Delivery pipeline
defaults to `--evidence-mode required`, and Final Gate requires a SEALED bundle
unless a fixture explicitly opts out with `--allow-missing-evidence`.

`tools/repair_scheduler.py` provides conservative routing: business decisions
always go to `ASK_HUMAN`; `AUTO_FIX` requires an explicit `autoFixable` flag and
write scope; everything else escalates.

Evidence governance is policy-driven: `config/evidence-policy.json` controls
redaction, retention, access, export and archive approval.
`tools/evidence_index.py` provides controlled query/export/retention operations;
`tools/external_check_runner.py` binds raw external-gate output;
`tools/evidence_metrics.py` derives iteration metrics; and
`tools/independent_evidence_review.py` reviews the sealed bundle without reading
the producer's narrative. `tools/replay_real_case.py` replays a declared real
case package through the mainline reentry path. See
[docs/execution-evidence-plane.md](docs/execution-evidence-plane.md),
[docs/evidence-governance.md](docs/evidence-governance.md) and
[docs/real-case-replay.md](docs/real-case-replay.md).

## Prototype Artifact Integrity

`tools/validate_prototype_quality.py` rejects hidden AC placeholders, test-only sessions, machine-local paths, undeclared remote runtimes and placeholder bindings. Product bindings use `UI_VISIBLE`, `UI_INTERACTION`, `DATA_EVIDENCE`, `RUNTIME_EVIDENCE` or `NON_APPLICABLE`, and user corrections must exist in a semantic decision ledger with permanent regression cases.

```bash
python tools/validate_prototype_quality.py   --prototype <Prototype.html>   --manifest <prototype-manifest.json>   --semantic-decisions <semantic-decisions.json>
```

See [docs/prototype-artifact-integrity.md](docs/prototype-artifact-integrity.md).

## Specification Source and UI Resource Governance

Production provenance now distinguishes the approved specification baseline from a local
working copy. `tools/spec_source_lock.py` records Git commit, scoped dirty files and
required-file hashes; dirty, drifted or unpinned sources cannot generate a production
Policy Lock. `tools/resolve_ui_resources.py` resolves PACK/CUSTOM UI resources and binds
registry, selection, generator and standards bytes. The generated Prototype must embed
the exact resolution digest.

`tools/validate_spec_governance.py` classifies each delivery as `CANONICAL_VALID`,
`LEGACY_VALID`, `MIGRATION_CANDIDATE` or `SPEC_SOURCE_UNVERIFIED`. Only canonical
evidence is production eligible. A specification change requires a new artifact revision
and fresh affected gates; an old G1/QA pass remains historical evidence and is never
inherited.

When a local specification working copy is dirty, `tools/spec_baseline_decision.py`
freezes committed vs candidate evidence and requires an explicit human choice between
adopting the committed baseline and committing the local change. Approval fails if the
source fingerprint has changed since the card was created.

`tools/prepare_spec_migration.py` turns the decision into a non-destructive migration
work package: authoritative historical artifact hashes, regeneration list, required
gates, empty workspace and explicit no-inheritance rules. The package is never release
eligible, even when execution is ready.

See [docs/spec-source-governance.md](docs/spec-source-governance.md) and
[docs/ui-resource-contract.md](docs/ui-resource-contract.md).

## Repository map

```text
.
├── core/                 Portable methodology, authority and collaboration contracts
├── agents/               Role index and producer/reviewer definitions
│   └── roles/
├── skills/               Agent-facing orchestration, Discovery, Delivery and Tech Solution skills
├── engine/               Workflow stage contracts
├── adapters/             External-system interface specifications
├── templates/            Neutral artifact templates
├── schemas/              JSON contracts for handoffs, reviews, decisions and workflow state
├── examples/             Synthetic, non-company demo input/output
├── tools/                Local validation and sanitization utilities
└── docs/                 Architecture and operation guides
```

## Quick start

1. Inspect `config/config.example.yaml`.
2. Read `skills/ai-native-orchestrator/SKILL.md`.
3. Read the role boundaries in `agents/roles/` and `core/authority-matrix.md`.
4. Run the end-to-end orchestration example:

```bash
python tools/orchestrate.py init --run-root /tmp/demo-run --workflow-id demo-1 --requirement-name Demo
```

5. Use only the bundled adapters for a no-network run.
6. Replace adapters only when your environment permits their use.

## Default adapter set

| Capability | Default | Result |
|---|---|---|
| Issue tracker | `manual` | Requirement text is supplied by the user |
| Code intelligence | `none` | Code-backed claims remain unverified |
| Knowledge source | `none` | No historical-reference claims are generated |
| Git source | `none` | Branch-level implementation is not asserted |
| UI kit | `neutral-html` | Produces a standalone HTML prototype |
| Model provider | `host-agent` | Uses the hosting agent/runtime |
| Agent runtime | `agent-runtime` | Spawns isolated producer/reviewer contexts or maps them to another runtime |

## PRD_ONLY minimum execution loop

`agent_task_factory.py` converts a dependency-ready Delivery Work Plan task into a frozen, schema-valid Agent Task. It includes the requirement input and every successful dependency result, each bound by SHA-256.

```bash
python tools/agent_task_factory.py   --run-root /tmp/demo-run   --plan .agents/delivery-plan.json   --task-id PRD-PRODUCE   --requirement requirement.md   --runtime codex

python tools/delivery_loop.py   --run-root /tmp/demo-run   --plan .agents/delivery-plan.json   --requirement requirement.md   --worker tools/deterministic_worker.py
```

The minimum loop currently proves PRD_ONLY DAG ordering, dependency-bound context construction, structured execution, Work Plan/Runtime state synchronization and fail-safe stopping. Producer tasks materialize a frozen `PRD_DELIVERY.md` artifact; the task factory forwards its path and SHA-256 to downstream reviewers. Reviewer workers emit contract-valid Review Results into `.agents/reviews`; after the three PRD reviews, the loop reconciles findings, completes `FINDING-CONSOLIDATE`, creates and executes dependency-ready `PRD-REPAIR-*` tasks. A clean run reaches `M1_CONTRACT_COMPLETE` through Final Package Review, Deterministic Gatekeeper and Delivery Handoff. A blocking finding additionally creates `PRD-REPAIR-*`, runs three Reviewer Recheck tasks, then reaches the same completed state. Recheck, gatekeeper and handoff results are contract validated. `deterministic_worker.py` is a contract worker; real Producer and Reviewer adapters replace it without changing the loop contract.

## Codex semantic worker adapter

`codex_worker.py` is the controlled bridge from Agent Tasks to semantic Codex execution. It builds a role-specific prompt, injects every frozen input path and output path, invokes `codex exec --ephemeral --skip-git-repo-check --sandbox read-only --output-last-message ...`, captures stdout/stderr to the task transcript, and accepts only the required structured JSON envelope.

```bash
python tools/delivery_loop.py   --run-root /tmp/demo-run   --plan .agents/delivery-plan.json   --requirement requirement.md   --worker tools/codex_worker.py   --timeout 120
```

The default sandbox is read-only. A Producer that must write its bounded artifact directory can use `--sandbox workspace-write` through the adapter CLI or a task-specific command. Invalid or non-JSON Codex output fails closed. `fake_codex.py` is used only by regression tests.

## Real runtime, Producer Registry and Research synthesis

M6 adds three production-readiness capabilities:

```bash
# Real Chromium evidence via Playwright
python tools/delivery_pipeline.py ...   --browser-runner python3 adapters/browser-runtime/playwright_runner.py   --require-real-browser

# Registered semantic/provided producers for Prototype, Overview and Jira
python tools/delivery_pipeline.py ...   --producer-registry examples/research/producer-registry.example.json

# Research query -> Research Record / TECH gap / Product Decision Card
python tools/synthesize_research.py   --request research-request.json   --query-result research-query-result.json   --run-root <runRoot>

# Explicit product decision closure and PRD resync instruction
python tools/close_decision.py   --decision <decision-card.json>   --selected-option A   --closed-by product-owner   --out <confirmed.json>   --resync-out decision-resync.json
```

Static runtime remains `STATIC_CONTRACT`; only real browser evidence can support a production candidate Prototype. See `docs/m6-production-runtime-and-producers.md`.

## Semantic closure, runtime AC and external contract hardening

The M7 hardening path closes three upstream gaps:

```text
Decision Impact Graph
Configuration AC + Runtime AC + Evidence Contract
External Skill Contract Profile + Source Lock
```

Run these checks independently:

```bash
python tools/build_decision_impact_graph.py   --prd 01-delivery/PRD_DELIVERY.md   --decision-context 01-delivery/.delivery/decision-context.json   --workflow-id DEMO --out 01-delivery/.delivery/hardening/decision-impact-graph.json

python tools/validate_runtime_ac_coverage.py   --prd 01-delivery/PRD_DELIVERY.md   --workflow-id DEMO --out 01-delivery/.delivery/hardening/runtime-ac-coverage.json

python tools/validate_external_skill_contract.py   --bundle 01-delivery   --profile config/external-skills/delivery-external-v2.3.0.profile.json   --workflow-id DEMO --artifact-profile PRD_PLUS_PROTOTYPE   --out 01-delivery/.delivery/hardening/external-skill-contract.json
```

`delivery_pipeline.py` exposes `--semantic-closure-mode`, `--runtime-ac-mode` and
`--external-contract-mode` with `off|advisory|gate`. Gate failures return
`HARDENING_BLOCKED`. See `docs/semantic-closure-runtime-ac-contract.md`.

## Trusted bounded delivery: task routing and decision contracts

M7.6 adds a deterministic control plane before artifact production. A task is first
classified as `DIAGNOSIS_ONLY`, `TARGETED_REVISION`, `FULL_DELIVERY` or `ESCALATE`;
a local revision cannot silently expand into a full delivery run. Target binding
checks the current Jira key, URL, owner and candidate hashes before sealing, and a
specialist PRD tool is selected by the Agent instead of by the user.

```bash
python tools/run_trust_kernel.py   --task-request execution-task-request.json   --execution-mode-policy config/trust-kernel/execution-mode-policy-v1.json   --tool-policy config/trust-kernel/specialist-tool-routes-v1.json   --intent PRD_LOCAL_REVISION   --target-binding-request target-binding-request.json   --out trust-kernel-run.json

python tools/normalize_external_gate.py   --input external-gate-input.json   --target-binding target-binding-request.json   --out external-gate-verdict.json
```

`FULL_DELIVERY` also requires a Decision Contract. The compiler binds product
decisions to semantic `FR / BR / AC` objects and their verification evidence.
Every semantic object must be traceable, and an open blocking decision can never
produce `READY`.

```bash
python tools/compile_decision_contract.py   --prd PRD_DELIVERY.md   --decision-context decision-context.json   --semantic-model semantic-model.json   --decision-impact-graph decision-impact-graph.json   --workflow-id WF-1   --revision r1   --out decision-contract.json

python tools/validate_decision_readiness.py   --contract decision-contract.json   --prd PRD_DELIVERY.md   --workflow-id WF-1   --revision r1   --out decision-readiness.json
```

See `docs/trust-kernel.md` and `docs/decision-contract.md`.

### External gate oracle and submission contract

M7.6-B makes Jira QA/G1 the closure authority. QA/G1 observations are normalized
into immutable, content-addressed verdicts; the Submission Contract binds them to
the current candidate hashes, Jira key, specialist-tool version and target binding
report. Missing or unknown gates produce `EXTERNAL_GATE_PENDING`, failures produce
`EXTERNAL_GATE_FAILED`, environment failures remain `ENVIRONMENT_BLOCKED`, and
only all policy-required PASS results produce `CLOSED`.

```bash
python tools/adapt_qa_g1_gate.py   --report qa-report.json   --target-binding target-binding-report.json   --out qa-verdict.json

python tools/cache_external_gate.py   --verdict qa-verdict.json   --cache-dir .submission/gate-cache

python tools/compile_submission_contract.py   --request submission-request.json   --out submission-contract.json   --manifest-out submission-bundle-manifest.json

python tools/validate_submission_contract.py   --contract submission-contract.json   --manifest submission-bundle-manifest.json   --out submission-readiness.json
```

The final Gatekeeper now requires both a valid Trust Kernel run and a CLOSED
Submission Contract. See `docs/submission-contract.md`.

### External adapter parity

Returning `PASS` is not enough to prove an external adapter is real. A parity profile
must pin tool identity, enforce a read-only boundary with hash-bound evidence, bind input
and output contracts, detect every known-bad case and cover every expected rule ID.

```bash
python tools/validate_external_adapter_parity.py \
  --adapter-config config/external-check-adapters.json \
  --adapter-id gitlab-prd-tool \
  --out-dir outputs/external-parity
```

`CONFIGURED_AND_VERIFIED` is production eligible. `FIXTURE_VERIFIED` proves the harness
only and can never be production evidence. The current real GitLab profile remains
`UNCONFIGURED`. Final Gate mode requires `productionEligible=true` through
`--external-parity-mode gate`.

See `docs/external-adapter-parity.md`.

### Process Sandbox Boundary

New Agent Tasks declare `processSandbox` mode and explicit producer write scopes. Runtime
probes macOS Seatbelt or Linux bubblewrap before execution and fails closed when the
required provider is unavailable. The allow-list contains only the structured result,
declared write scopes and a task-local temp directory; frozen inputs are read-only.
Every attempt writes a hash-bound `process-sandbox-report.json`.

`tools/audit_agent_enforcement.py` aggregates task/runtime/result authority and sandbox
enforcement into `agent-enforcement.json`, which Package Evidence binds. Final Gate
gate mode requires `productionEligible=true`; advisory mode records PARTIAL without
claiming production readiness.

See `docs/process-sandbox.md` and `docs/agent-authority-charter.md`.

### Agent Authority Charter

Agent Tasks bind `config/agent-authority-charter.json` by SHA-256. Agents may write only
their own result; they cannot register handoffs, advance stages, write orchestration
state, self-approve or author handoffs. Runtime Collect revalidates the frozen Task and
the result's `authorityBoundary`; phase handoffs are producer-bound. Legacy results stay
readable but do not inherit the new binding.

See `docs/agent-authority-charter.md`.

### Rule Pack and Capability Adapter v1

Delivery Policy and UI capability rules compile into one content-addressed Rule Pack.
Every rule includes evidence, pass/block/close conditions, owner, source hash and license
status. License-blocked UI baseline rules are explicit non-applicable rules, not hidden
coverage gaps.

```bash
python tools/compile_rule_pack.py --out .agents/policy/rule-pack.json
python tools/capability_adapter.py check --rule-pack .agents/policy/rule-pack.json   --artifact-root 01-delivery --run-root <runRoot>   --workflow-id WF-1 --revision r1   --out .agents/quality/capability-check.json
python tools/capability_adapter.py verify --rule-pack .agents/policy/rule-pack.json   --check-result .agents/quality/capability-check.json   --artifact-root 01-delivery --run-root <runRoot>   --out .agents/quality/capability-verify.json
```

Semantic rules remain `not_executable` until an independent semantic reviewer runs.
The Adapter never converts them into deterministic PASS. Delivery Obligations and producer
declarations bind both the Rule Pack content hash and file hash, and Final Gate rejects a
Rule Pack that changed after obligations were generated.

`tools/run_capability_repair_cycle.py` routes Capability Findings through the Repair
Scheduler, invokes a worker only for explicit AUTO_FIX findings, reruns the Capability check
and verifies the original Findings before reporting `AUTO_REPAIRED`. Delivery Pipeline can
bind the report with `--capability-repair-mode gate --capability-repair-cycle <report>`;
Package Evidence records the cycle hash and Rule Pack content hash, and Final Gate adds
`FINAL.DELIVERY.CAPABILITY_REPAIR`. With bounded Audit Repair enabled, the same cycle can
run before each Audit round, create a new Candidate Seal revision after an auto repair, and
record the complete Capability repair history. See `docs/rule-pack-capability-adapter.md`.

### Finding router and bounded Change Sets

Blocking findings are grouped by root cause before any repair task is planned. The
Change Set classifier routes `DECISION_GAP`, `SOURCE_CONFLICT`, `SPEC_MISSING`,
`ARTIFACT_DRIFT`, `IMPLEMENTATION_RISK`, `TEST_GAP`, `EDITORIAL` and `MECHANICAL`
work to the correct repair track. Business revisions are never created for a
mechanical finding, and an ambiguous or incomplete finding blocks instead of being
silently inferred.

```bash
python tools/compile_change_sets.py   --review review-r1.json   --policy config/trust-kernel/change-set-policy-v1.json   --out change-set-batch.json

python tools/validate_change_sets.py   --batch change-set-batch.json   --policy config/trust-kernel/change-set-policy-v1.json   --review review-r1.json   --out change-set-validation.json

python tools/plan_repairs.py   --change-set-batch change-set-batch.json   --out repair-plan.json
```

Each Change Set carries affected artifacts, verification checks and a bounded
budget. A legacy repair batch or a blocked Change Set cannot generate a Repair
Plan. See `docs/change-sets.md`.

### Bounded repair shadow mode

The bounded repair controller evaluates patch scope, derived rebuild, independent
verification and convergence one round at a time. It is shadow-only and cannot
submit or close a delivery.

```bash
python tools/evaluate_bounded_repair.py   --change-set-batch change-set-batch.json   --policy config/trust-kernel/bounded-repair-policy-v1.json   --round round-1.json   --out bounded-repair-run.json
```

At most two rounds are allowed. Scope violations, self-verification, derived
rebuild failures, regressions, repeated root causes and exhausted budgets stop the
run. A successful run ends at `READY_FOR_HUMAN_SUBMISSION` with
`closureEligible=false`; external QA/G1 and the Submission Contract remain the
closure authority. See `docs/bounded-repair.md`.

### Consumer acceptance for real delivery evidence

M7 Exit also requires two real requirements to pass product-manager and architect
consumer proxies. The proxy checks whether PRD, Overview and Prototype are
reviewable, and whether Decision Contract and source-locked technical facts are
consumable by an architect. Fixtures can exercise the evaluator but cannot count as
M7 Exit evidence.

```bash
python tools/evaluate_consumer_acceptance.py   --request consumer-request.json   --policy config/consumer-acceptance/policy-v1.json   --out consumer-report.json
```

The final Gatekeeper requires two distinct REAL reports with `status=PASS` and
`m7ExitEvidenceEligible=true`. See `docs/consumer-acceptance.md`.

Before reviews exist, create two isolated consumer jobs from the frozen request:

```bash
python tools/build_consumer_review_jobs.py   --request consumer-request.json   --out-dir consumer-review-jobs

python tools/run_consumer_review_jobs.py   --request consumer-request.json   --manifest consumer-review-jobs/manifest.json   --policy config/consumer-acceptance/policy-v1.json   --out-dir consumer-review-execution   --out consumer-review-execution.json   --worker python tools/codex_worker.py --sandbox read-only

python tools/run_consumer_acceptance_pipeline.py   --request consumer-request.json   --policy config/consumer-acceptance/policy-v1.json   --out-dir consumer-acceptance-run   --out consumer-acceptance-pipeline.json   --worker python tools/codex_worker.py --sandbox read-only
```

The builder emits product-manager and architect tasks plus review plans. Both jobs
receive the same input hashes, but distinct roles, contexts, questions,
counterexamples and selected checks.

### Historical consumer replay

Historical delivery packages can be replayed against the current consumer checks
to separate legacy-format gaps from real content gaps. Historical replay is a
compatibility and regression signal; it is never counted as an unseen REAL case
for M7 Exit.

```bash
python tools/run_historical_consumer_replay.py   --spec historical-replay-samples.json   --out-dir outputs/historical-replay
```

The replay result always sets `m7ExitEvidenceEligible=false` and reports
`versionCompatibility` separately from `contentReadiness`. See
`docs/historical-replay.md`.

### Historical semantic migration planning

The migration planner proposes FR↔AC links from explicit table references and
unambiguous local evidence. Ambiguous or generic acceptance criteria remain
unresolved. It reads source packages and emits plans; it never edits source files
or invents business rules.

```bash
python tools/plan_historical_semantic_migration.py   --spec historical-replay-samples.json   --out-dir outputs/historical-migration-plans
```

See `docs/historical-semantic-migration.md`.

### Historical migration review queue

Migration candidates require explicit product-owner adjudication. The queue
turns every AC and migration action into a hash-bound review item; approval
records require a reason, evidence and FR IDs that already exist in the source
plan. Queue generation never approves a mapping.

```bash
python tools/build_historical_migration_review_queue.py   --plans-dir outputs/historical-migration-plans   --out review-queue.json

python tools/apply_historical_migration_decisions.py   --queue review-queue.json   --decisions decisions.json   --out adjudication.json
```

See `docs/historical-migration-review-queue.md`.

## Case Family Review / Repair / Evaluation tasks

Historical issue aliases and reopened tickets must be normalized before they become
training or evaluation data. The task builder creates one evidence-bounded Review,
Repair and Evaluation task per Case Family, binds the source-family hash, keeps all
aliases in one validation/test split, and leaves manual approval required.

```bash
python tools/build_case_family_tasks.py \
  --family case-family-1043.normalized.json \
  --family case-family-CASE448-448.normalized.json \
  --out-dir outputs/case-family-tasks
```

Permanent regressions are maintained in
`config/case-family-regression-rules.json`. The current regression set includes FAQ
source semantics, prototype state preservation, parameter limits and the boundary
that an unrun Audit Track cannot be represented as `DESIGN_READY`.

See `docs/case-family-task-generation.md`.

## Provided artifact pipeline

In `provided` mode, a supplied `PRD_DELIVERY.md` is authoritative and is not
reconstructed from the requirement narrative. Gate-mode runs also materialize the
supplied Overview/Prototype/Manifest into the active delivery bundle and create a
candidate seal. This does not fabricate gate results, final seals or declarations.

See `docs/provided-artifact-pipeline.md`.

## Prototype state model

Prototype Manifest states now distinguish page states from component states. New
manifests can declare `{stateId, kind, precondition, sourceState, transition}`
objects; legacy string states remain readable and are treated as component states.
Only page states participate in the page-state precondition semantic gate.

See `docs/prototype-state-model.md`.

## Case Family task audit and manual approval

A task package must pass a separate audit before humans review it. The audit checks
manifest/file identity, SHA-256 coverage, family-level split atomicity, regression rules,
training flags and an optional hash-bound approval ledger.

```bash
python tools/audit_case_family_tasks.py \
  --task-set outputs/case-family-tasks/task-set.json \
  --out outputs/case-family-tasks/task-audit.json \
  --emit-ledger-template outputs/case-family-tasks/approval-ledger.json \
  --strict
```

The emitted ledger starts at `PENDING_MANUAL_APPROVAL`. A family can be approved only
after sanitization and human review; task approval still cannot activate training.
See `docs/case-family-task-audit.md`.

## Production quality and Research adapters

Research queries execute through read-only adapters with timeout, retry and attempt-level evidence:

```bash
python tools/run_research_queries.py   --request examples/research/research-request.example.json   --adapters examples/research/adapter-config.example.json   --out /tmp/research-query-result.json
```

The bundled Jira adapter uses Project Management Space snapshots:

```text
adapters/research/providers/project_management_space_adapter.py
```

Delivery artifacts now have an explicit production-quality contract:

```bash
python tools/validate_delivery_artifacts.py   --prd PRD_DELIVERY.md   --artifact-profile PRD_PLUS_PROTOTYPE   --producer-mode provided   --prd-producer-mode semantic   --prototype Prototype.html   --manifest prototype-manifest.json   --overview Overview.html   --jira Jira_Description.md   --out artifact-quality.json
```

`deterministic` artifacts are structurally valid but remain `BASELINE_ONLY`. Production candidates require semantic/provided downstream artifacts and a semantic/provided PRD producer, recorded from Runtime Results rather than asserted by a flag.

The pipeline accepts high-quality external artifacts with `--artifact-source-dir` and still runs Pair, runtime, consistency, semantic coverage, Quality Exit and Handoff gates. See `docs/m5-production-quality-and-adapters.md`.

## Unified Delivery pipeline

`delivery_pipeline.py` now executes the full artifact chain rather than stopping at a PRD-only contract:

```bash
python tools/delivery_pipeline.py   --run-root /tmp/delivery-run   --requirement requirement.md   --workflow-id demo-1   --requirement-name Demo   --artifact-profile PRD_PLUS_PROTOTYPE   --prototype-status TRIGGERED   --ui-ownership LOCAL
```

The pipeline builds PRD, Prototype, Pair, final semantic evidence, Overview, Jira Description, Quality Exit and Delivery Handoff, then evaluates the baseline COMPLETE gate. Formal finalization defaults to `--readiness-mode gate`: `PACKAGE_READY` requires `CONTENT_READY`, `EVIDENCE_READY` and `BUNDLE_READY`; otherwise it returns `PACKAGE_BLOCKED`. `--readiness-mode advisory` is for structural smoke runs only. Production COMPLETE still requires real 3-5 sample benchmark and replay evidence.

Research packages can be imported and hash-verified before the run:

```bash
python tools/delivery_pipeline.py ... --research-package /path/to/package
```

See `docs/m4-unified-delivery.md`.

## Independent Audit Track

The Delivery Harness can run a second, independent audit path over the same frozen revision. It maps every applicable policy rule to a deterministic, semantic or human check, then separately validates edge review and global integration review.

```bash
python3 tools/build_audit_plan.py   --policy-lock .delivery/policy-lock.json   --profile config/audit-profiles/prd-prototype.json   --crosswalk config/audit-crosswalk/delivery-toolbox-v2.json   --workflow-id <workflowId>   --revision r1   --out .delivery/audit-plan.json

python3 tools/validate_audit_results.py   --plan .delivery/audit-plan.json   --results-dir .delivery/audit-results   --out .delivery/audit-summary.json
```

The runner executes one isolated process per job and rejects artifact mutation. `validate_audit_results.py` fails on missing jobs, missing rule coverage, stale plan/policy hashes, weak evidence, duplicate results and blocking findings. Readiness checks the audit plan, summary and runner report when present; `--require-audit` makes them mandatory and prevents `DESIGN_READY` without `AUDIT_PASS`.

Pipeline gate mode runs the audit before finalization:

```bash
python3 tools/delivery_pipeline.py ... \
  --audit-mode gate \
  --audit-profile config/audit-profiles/prd-prototype.json \
  --audit-crosswalk config/audit-crosswalk/delivery-toolbox-v2.json \
  --audit-worker python3 tools/audit_worker.py
```

`--audit-mode gate` automatically builds or reuses the Candidate Seal before auditing. `run_delivery_audit_stage.py` then audits `candidate-seal.frozenCopy` and rejects a bundle that already has `final-seal.json`.

See [docs/audit-track.md](docs/audit-track.md).

## Gate policy packs and rule coverage

Gate rules are compiled into a frozen machine-readable policy pack. Formal Gate Results must bind the same `policyLockSha256` and return one result for every applicable `ruleId`.

```bash
python tools/build_policy_lock.py   --artifact-profile PRD_PLUS_PROTOTYPE   --requirement-types CRUD,UI_INTERACTION   --prototype-status TRIGGERED   --ui-ownership LOCAL   --out .delivery/policy-lock.json

python tools/validate_gate_rule_coverage.py   --policy-lock .delivery/policy-lock.json   --gate-dir .delivery/gate-results/<revision>   --out .agents/gate-rule-coverage.json
```

Missing, unknown, duplicate or non-passed applicable rules block PASS. See `docs/gate-policy-coverage.md`.
The policy lock is converted into producer-facing Generation Obligations. Producer and Reviewer Agent Tasks freeze both files:

```bash
python tools/build_generation_obligations.py   --policy-lock .delivery/policy-lock.json   --workflow-id <workflowId>   --out .agents/policy/generation-obligations.json
```

See `docs/generation-obligations.md`.
Producers must return `obligationDeclarations` for every declaration-required obligation. The Pipeline collects them into `.delivery/obligation-declarations.json` and includes coverage in Delivery Readiness. A declaration is not a Gate PASS.

## Delivery readiness integrity

`DESIGN_READY` is now split into three independent checks:

```text
CONTENT_READY   semantic package and stable Prototype bindings
EVIDENCE_READY  internally consistent gates, hashes and final seal
BUNDLE_READY    self-contained, replayable delivery root
```

```bash
python tools/validate_prototype_binding.py   --prototype Prototype.html   --manifest prototype-manifest.json   --prd PRD_DELIVERY.md   --json

python tools/verify_delivery_bundle_integrity.py   --bundle 01-delivery   --out .agents/delivery-readiness.json
```

A contradictory hash-stability check invalidates a gate even if the gate result says PASS. A final package that depends on files outside its delivery root is not bundle-ready. See `docs/delivery-readiness.md`.

The standard `--final-gate-mode gate` sequence recomputes the seven gates from current evidence, projects `Gates.md` / `Workflow.md`, and creates a Final Seal only when all gates, the shared review run and the projection hashes agree. Candidate content and gate projections use separate hash domains to avoid a self-referential seal. See `docs/final-gate-evidence.md`.

## Delivery control plane

A `DESIGN_READY` bundle must also be consistent with orchestration, the latest Delivery handoff and the active evidence revision. The pipeline synchronizes a completed Delivery to `DELIVERY_SEALED` and then validates the full control plane:

```bash
python tools/orchestrate.py sync-delivery   --run-root <runRoot>   --handoff <delivery-handoff.json>   --revision <revision>

python tools/validate_delivery_control_plane.py   --run-root <runRoot>   --bundle <runRoot>/01-delivery   --readiness <runRoot>/.agents/delivery-readiness.json   --out <runRoot>/.agents/quality/delivery-control-plane.json
```

Readiness now also rejects current-revision evidence that points to an older revision. Archived candidate revisions remain valid history but cannot appear in active evidence. See `docs/delivery-control-plane.md`.

When a repair changes derived evidence, rebuild it into a fresh candidate revision rather than editing the sealed revision in place:

```bash
python tools/rebuild_derived_evidence.py   --bundle <runRoot>/01-delivery   --source-revision r19   --target-revision r20   --manifest-out <runRoot>/.agents/quality/derived-rebuild-manifest.json
```

`--activate` archives the prior active evidence and old Final Seal, then promotes the clean candidate evidence. Changing evidence invalidates the prior final review; formal re-review is still required.

## Semantic decomposition and integration review

Long Delivery bundles can now be decomposed into Global Contracts, Feature Slices, Acceptance Criteria, Interaction Contracts and Journeys, then reviewed at four layers:

```text
CONTRACT -> LOCAL -> EDGE -> GLOBAL
```

The pipeline records:

```text
.agents/context/generation-contract.json
.agents/semantics/delivery-semantic-model.json
.agents/semantics/semantic-integration-review.json
.agents/semantics/review-jobs/job-manifest.json
```

Default mode is `advisory`; strict enforcement is opt-in:

```bash
python tools/delivery_pipeline.py ...   --generation-contract-mode gate   --semantic-decomposition-mode gate
```

See `docs/semantic-decomposition.md` for the model, job contract, worker runner and consolidation rules.

## Semantic review, quality benchmark and Delivery COMPLETE gate

Three deterministic quality surfaces sit after the producer/reviewer loop:

```bash
# Six-axis semantic consistency review over a frozen evidence ledger
python tools/semantic_consistency_review.py   --input examples/semantic-review/accepted.json   --out /tmp/semantic-review.json

# P0.5 quality measurement over 3..5 runs
python tools/evaluate_delivery_quality.py   --input examples/p05/delivery-quality-baseline.json   --out /tmp/quality-benchmark.json

# Aggregate M1, M2, P0.7, M3, P0.5, Handoff and replay evidence
python tools/delivery_complete_gate.py   --input examples/delivery-complete/gate-input.json   --out /tmp/delivery-complete.json
```

The bundled benchmark is synthetic and cannot reach `productionEligible=true`. The COMPLETE gate accepts it only as `BASELINE_READY`; `PRODUCTION` requires 3..5 real production-eligible samples and replays both the semantic review and benchmark from their frozen inputs.

Research records distinguish `PRODUCT`, `TECH` and `DELIVERY` resolution owners. Missing interface contracts or unavailable MCP evidence are routed to Tech research instead of becoming unnecessary product questions.

## Safety boundary


This project is designed to be safe to run in a closed environment:

- No credentials are committed.
- No write adapter is enabled by default.
- No historical company/customer data is required.
- Synthetic examples are fictional.
- Before publishing or contributing, run `tools/sanitize_scan.py`.

## License

The repository is prepared under the MIT License. Adjust the copyright line before your first public release if you choose a different license.

## Artifact profiles and prototype contracts

The core routes requirements by artifact profile instead of forcing every request through a local UI workflow:

- `PRD_ONLY`: no local Prototype; UI gates are `NOT_APPLICABLE`, while product, data, event, permission and recovery contracts remain required.
- `PRD_PLUS_PROTOTYPE`: Prototype Contract Preflight, visible interaction checks and clean runtime evidence are required.
- `EXISTING_PROTOTYPE_REVIEW`: review a supplied Prototype before treating it as an input.
- `EXTERNAL_UI_BOUNDARY`: the external owner supplies the UI; the run records a UI Boundary Contract instead of inventing a Prototype.

Artifact Profile and Prototype Contract are portable core contracts. They do not depend on Jira or any external gate.

```bash
python tools/orchestrate.py init \
  --run-root /tmp/demo-run \
  --workflow-id demo-1 \
  --requirement-name Demo \
  --artifact-profile PRD_PLUS_PROTOTYPE \
  --prototype-status TRIGGERED \
  --ui-ownership LOCAL

python tools/orchestrate.py validate-profile \
  --profile artifact-profile.json \
  --prototype-contract prototype-contract.json
```

A Runtime PASS requires zero unhandled console errors. A visible interaction is not complete unless its visible label, clickability, target view and preserved context are evidenced.

## Artifact Pair and PRD-Prototype consistency gate

For `PRD_PLUS_PROTOTYPE` and `EXISTING_PROTOTYPE_REVIEW`, PRD, Prototype, Overview and Prototype Manifest are sealed as one revision-bound Artifact Pair.

```bash
python tools/build_artifact_pair.py   --workflow-id WF-1   --artifact-profile PRD_PLUS_PROTOTYPE   --prd PRD_DELIVERY.md   --prototype Prototype.html   --prd-revision r3   --prototype-revision r3   --overview Overview.html   --overview-revision r3   --out artifact-pair.json

python tools/validate_artifact_consistency.py   --pair artifact-pair.json   --prd PRD_DELIVERY.md   --prototype Prototype.html   --manifest prototype-manifest.json   --previous-manifest prototype-manifest-r2.json   --overview Overview.html   --out consistency-result.json
```

The deterministic gate checks revision and hash binding, PRD FR/AC ↔ UI element links, HTML `data-ai-id` drift, missing and orphan UI elements, stale Overview, and deleted-element reconciliation. If Prototype deletes `UI-approval-comment` while PRD still contains `FR-008` / `AC-014`, the gate emits `DELETED_UI_ELEMENT_STILL_PRESENT_IN_PRD` with the exact UI element, FR, AC, owner and close condition. A non-`SYNCED` pair cannot reach the final Gatekeeper.

### Prototype Delta and PRD reconciliation

```bash
python tools/build_prototype_delta.py   --previous prototype-manifest-r2.json   --current prototype-manifest-r3.json   --workflow-id WF-1   --out prototype-delta.json

python tools/reconcile_prototype_delta.py   --delta prototype-delta.json   --prd PRD_DELIVERY.md   --from-prd-revision r2   --to-prd-revision r3   --status SYNCED   --apply   --out prd-reconciliation.json
```

`artifact_sync_loop.py` coordinates Delta → Reconciliation → Artifact Pair reseal → Consistency Gate → Repair Group → Final Gate. `plan_artifact_repairs.py` converts blocking consistency findings into owner-specific PRD / Prototype / Overview repair tasks.

### Small multi-requirement lane runner

```bash
python tools/lane_runner.py --manifest lanes.json --workspace /tmp/requirement-lanes --max-workers 5 --out lane-summary.json
```

The runner supports up to five isolated `PRD_ONLY` requirement lanes. Each lane has an independent runRoot, Workflow ID, Runtime Records and artifacts. A failed lane does not block successful lanes. `totalDurationSeconds`, `queueWaitSeconds` and `gateDurationSeconds` are recorded per lane.

## Evidence-only change classification

When only Gates, Workflow, transcripts, seals or runtime evidence change, the quality core must not restart the Producer/Reviewer chain. Use the deterministic classifier:

```bash
python tools/classify_change.py \
  --previous <previous-revision> \
  --current <current-revision> \
  --previous-revision r1 \
  --current-revision r2 \
  --out change-classification.json
```

Semantic changes require full core review. Projection changes require projection review. Evidence-only changes require deterministic evidence recheck. Unknown changes fail safe to manual triage.

Runtime PASS rejects console diagnostics, page errors and request failures; a key assertion passing does not override an unhandled runtime error. Formal U1 evidence must also bind `workflowId`, `prototypeRevision` and `runRoot`; a byte-identical historical run is not current-run proof.

## Structured Context Packs

Context is shared as frozen facts and evidence, not private reasoning. Build a `PROJECT`, `REQUIREMENT` or `ROLE` pack from structured inputs; every fact carries a source reference and hash. Packs are deterministic and do not depend on Jira or any external gate.

```bash
python tools/orchestrate.py build-context-pack \
  --pack-type ROLE \
  --requirement-id DEMO-1 \
  --revision r1 \
  --role qa-red-team \
  --scope FR-1 \
  --input project-context.json \
  --input requirement-context.json \
  --out role-context-pack.json
```

A Producer/Reviewer must not share private reasoning. A Context Pack may share frozen facts, source hashes, rule IDs and evidence anchors only.

## ReviewGroup and concurrent state

Reviewers may run concurrently only inside an explicit `ReviewGroup`. State mutations use an orchestration lock and atomic replacement. Group status is aggregated from target handoff, revision and required reviewer verdicts:

```bash
python tools/orchestrate.py review-group-init \
  --run-root /tmp/demo-run \
  --group-id delivery-r1 \
  --stage DELIVERY_REVIEW \
  --target-handoff-id HO-DELIVERY-R1 \
  --target-revision r1 \
  --reviewer delivery-reviewer \
  --reviewer qa-red-team

python tools/orchestrate.py review-group-status --run-root /tmp/demo-run
```

## Runtime Executor MVP

Delivery Work Plan tasks can be packaged into Agent Tasks with frozen input hashes, role boundaries, structured result requirements and an explicit runtime adapter. `noop` validates and records the contract; `process` executes a local argv command; `codex` uses the same argv boundary for `codex exec`.

```bash
python tools/orchestrate.py agent-spawn --run-root /tmp/demo-run --task .agents/tasks/TASK-1.json --delivery-plan .agents/delivery-plan.json
python tools/orchestrate.py agent-spawn --run-root /tmp/demo-run --task .agents/tasks/TASK-1.json --execute
python tools/orchestrate.py agent-collect --run-root /tmp/demo-run --task-id TASK-1 --result .agents/results/TASK-1.json --delivery-plan .agents/delivery-plan.json
python tools/orchestrate.py agent-collect --run-root /tmp/demo-run --task-id TASK-1 --cancel --delivery-plan .agents/delivery-plan.json
```

The runtime validates task schema and frozen input hashes, executes the selected adapter, validates the structured result, records transcript/stderr summaries, hashes the task and result, and fails closed on timeout, non-zero exit, missing results, invalid results and reviewer isolation violations. Runtime records are auditable replay artifacts. Orchestrated spawn/collect can synchronously update the matching Delivery Work Plan task and retain `runtimeRecordPath`.

A real `codex` task is expected to use an argv form equivalent to `codex exec --json --sandbox read-only --output-last-message <result-path> "<review prompt>"` and then persist the adapter's required structured JSON envelope. The portable core itself remains model-neutral.
