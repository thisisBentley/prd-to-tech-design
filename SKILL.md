---
name: ai-native-delivery
description: 本地三阶段、受控多 Agent 的 AI Native Delivery 总入口。编排 Discovery Producer、Delivery Producer、Tech Producer、跨阶段消费者复审、独立复审、人工决策和确定性 Gatekeeper，并支持 T1/R1、条件架构 BA1/TA1/AX1 与正式 G2。用于从需求构想到技术方案的本地完整交付；不替代人工业务决策和正式组织审批。
metadata:
  version: "0.68.2"
  phases: "discovery,delivery,tech-solution"
  local-orchestrator: "scripts/orchestrate.py"
---

# AI Native Delivery（本地版）

本地三阶段总入口：

```text
Discovery
→ Decision Elicitation
→ Delivery
→ Tech Solution
   ├─ 技术方案
   ├─ T1 技术自查
   ├─ R1 需求与来源承接自查
   ├─ 条件架构设计
   │  ├─ 业务架构
   │  └─ 技术架构
   ├─ BA1 / TA1 / AX1
   └─ 可选正式 G2
```

## 多 Agent 协作模型

本 Skill 是本地 Orchestrator，不亲自生产 PRD、原型或技术方案。

```text
Discovery Producer
→ Delivery Intake Reviewer
→ Delivery Producer
→ Delivery Reviewer + QA Red Team
→ Tech PRD Diagnostician
→ Tech Producer
→ Tech Reviewer
→ Product Acceptance Reviewer
→ Deterministic Gatekeeper
→ READY
```

每个阶段都遵循：

```text
Producer 产出冻结 Handoff
→ 下游 Consumer Reviewer 判断能否消费
→ 独立 Reviewer 主动挑战
→ RETURNED 时由原 Producer 修改并生成新 revision
→ Gatekeeper 检查完整证据链
```

硬规则：

- Producer 不能审查或批准自己的产物；
- Producer 与 Reviewer 必须使用不同上下文；
- Reviewer 只接收冻结 Handoff、证据和规则，不接收 Producer 私有推理；
- Reviewer 不得修改候选产物；
- 有子 Agent 时使用独立子 Agent；只有独立进程时使用独立进程；
- 二者都不可用时标记 `BLOCKED_INSUFFICIENT_ISOLATION`，不得由同一上下文模拟通过；
- 开放 Decision Card、Escalation 或阻断 finding 均阻止 READY；
- Gatekeeper 是程序，不是 LLM，不能被自然语言覆盖。

角色和权限：

```text
references/agent-collaboration.md
references/agent-authority-matrix.md
references/local-runbook.md
agents/roles/
```

## 编排命令

初始化：

```bash
python3 scripts/orchestrate.py init   --run-root "<runRoot>"   --workflow-id "<ISSUE_KEY>-workflow"   --requirement-name "<需求名称>"   --requirement-id "<ISSUE_KEY>"
```

注册交接和复审：

```bash
python3 scripts/orchestrate.py register-handoff   --run-root "<runRoot>" --file "<handoff.json>"

# Delivery 完成后同步编排状态并登记 Deliverable Handoff
python3 scripts/orchestrate.py sync-delivery   --run-root "<runRoot>" --handoff "<delivery-handoff.json>" --revision "<revision>"

python3 scripts/orchestrate.py register-review   --run-root "<runRoot>" --plan "<review-plan.json>" --review "<review-result.json>"
```

推进与守门：

```bash
python3 scripts/orchestrate.py advance   --run-root "<runRoot>"

python3 scripts/orchestrate.py gatekeeper   --run-root "<runRoot>"
```

## M6 Production Runtime and Research Closure

真实浏览器 Runtime 通过 `adapters/browser-runtime/playwright_runner.py` 或环境等价 Adapter 执行。Producer Registry 路由 semantic/provided 下游 Producer。Research Query Results 由 `synthesize_research.py` 合成为 Research Record / TECH gap / Product Decision，`close_decision.py` 负责关闭并发出 PRD resync。

静态 Runtime 只能得到 `BASELINE_ONLY`；生产候选必须满足 `RUNTIME.REAL_BROWSER`。

## Version Manifest and Shared Hash Baseline

The local Skill records its exact Open-Source relationship in:

```text
config/versioning/version-manifest.json
config/versioning/shared-file-hashes.json
config/versioning/shared-sync-report.json
```

Check that all shared tools, schemas, policies, configs, templates and contract docs still match the pinned Open-Source commit:

```bash
python3 scripts/check_shared_sync.py \
  --open-source-root "/Users/bentley/AI-Native Agile Product-Engineering: A Multi-Agent Collaborative Architecture from PRD to Tech Design" \
  --manifest config/versioning/version-manifest.json \
  --out config/versioning/shared-sync-report.json
```

Create a new baseline only after an intentional synchronization:

```bash
python3 scripts/check_shared_sync.py \
  --open-source-root "/Users/bentley/AI-Native Agile Product-Engineering: A Multi-Agent Collaborative Architecture from PRD to Tech Design" \
  --manifest config/versioning/version-manifest.json \
  --write
```

Rules:

- local-only files remain outside the shared baseline;
- the pinned Open-Source commit mismatch blocks the check;
- local or Open-Source hash drift blocks the check;
- a new baseline requires an explicit manifest update and verification.

## M7 Semantic Closure, Runtime AC and External Contract

生产候选必须显式执行三层硬化：

```text
关闭 Decision Card
→ Decision Impact Graph
→ affectedObjects / expectedInvariant / conflictingObjects / verificationObjects

运行态 FR
→ 配置态 AC + 运行态 AC + 证据类型/证据引用

外部 Skill 合同
→ Source Lock SHA-256 + 产物结构/元数据 + final seal 前 Review 时序
```

工具：

```text
scripts/build_decision_impact_graph.py
scripts/validate_runtime_ac_coverage.py
scripts/validate_external_skill_contract.py
```

`delivery_pipeline.py` 支持三个独立模式：

```text
--semantic-closure-mode off|advisory|gate
--runtime-ac-mode        off|advisory|gate
--external-contract-mode off|advisory|gate
```

生产候选要求三项均为 `gate`。失败返回 `HARDENING_BLOCKED`，报告写入
`01-delivery/.delivery/hardening/`，并进入 Package Evidence 与只读完整性复核。
详细语法与字段见 `references/semantic-closure-runtime-ac-contract.md` 和
`templates/prd-delivery.md`。

## M7.4 Agent Contract Compiler

运行时、训练目标、数据集审计和 Reviewer 共用同一个已发布合同。禁止再维护独立的
Prompt 输出协议和训练目标协议。

```text
contract profile
→ compiled + hashed contract release
→ Agent Task binds contractId/version
→ validate_agent_result
→ compile_training_record
→ audit_dataset_contract
→ training approval remains a separate human decision
```

主要对象：

```text
references/agent-task-contract.schema.json
references/agent-result.schema.json
references/agent-trace.schema.json
references/agent-contract-release.schema.json
config/agent-contracts/agent-contract-release-v1.json
```

命令：

```bash
python3 scripts/build_agent_contract.py \
  --profile config/agent-contracts/agent-contract-profiles-v1.json \
  --out config/agent-contracts/agent-contract-release-v1.json

python3 scripts/validate_agent_result.py \
  --release config/agent-contracts/agent-contract-release-v1.json \
  --result result.json \
  --context-pack context.json \
  --json

python3 scripts/compile_training_record.py \
  --input first-batch-candidate.jsonl \
  --release config/agent-contracts/agent-contract-release-v1.json \
  --out first-batch-contract-v1.jsonl \
  --context-dir contexts \
  --dataset-root <datasetRoot> \
  --strict

python3 scripts/audit_dataset_contract.py \
  --input first-batch-contract-v1.jsonl \
  --release config/agent-contracts/agent-contract-release-v1.json \
  --dataset-root <datasetRoot> \
  --out dataset-contract-audit.json \
  --strict
```

硬规则：

- `DRAFT_REFERENCE` 不得进入可训练目标；
- `reviewVerdict=FINDINGS` 没有结构化 Finding 时必须 fail closed 为 `taskStatus=UNKNOWN` / `reviewVerdict=NOT_APPLICABLE`；
- `reviewVerdict=REPAIR_PLAN` 必须有结构化 Finding 和可执行修复结论；
- `taskStatus=BLOCKED/UNKNOWN` 必须说明证据或决策边界；
- 所有证据必须来自冻结 Context Pack 且可解析；
- 训练目标合同合法不等于训练批准；
- 合同合法也不等于 Gate PASS。

详细说明：`references/agent-contract-compiler.md`。

## M7.5-A Interaction Contract V2

Prototype 不再只靠 Manifest 的 UI→FR/AC 绑定表。系统从 HTML 中提取 DOM、事件、
脚本和状态证据，再与 Manifest 与 Interaction Overlay 合并成可验证行为合同。

```text
Prototype HTML
→ Prototype Model
→ Manifest binding
→ Interaction Contract V2
→ Runtime Scenario
→ Browser Replay
```

主要对象：

```text
references/prototype-model.schema.json
references/interaction-contract.schema.json
references/interaction-overlay.schema.json
```

命令：

```bash
python3 scripts/build_prototype_model.py \
  --prototype prototype.html \
  --out prototype-model.json

python3 scripts/audit_prototype_migration.py \
  --prototype prototype.html \
  --model prototype-model.json \
  --manifest prototype-manifest.json \
  --prd PRD_DELIVERY.md \
  --out migration.json

python3 scripts/build_interaction_contract.py \
  --prototype prototype.html \
  --model prototype-model.json \
  --manifest prototype-manifest.json \
  --overlay interaction-overlay.json \
  --prd PRD_DELIVERY.md \
  --out interaction-contract.json

python3 scripts/validate_interaction_contract.py \
  --contract interaction-contract.json \
  --prd PRD_DELIVERY.md \
  --out validation.json \
  --json
```

硬规则：

- 每个 Manifest UI 元素必须绑定真实 DOM selector；
- 每个事件必须有 precondition / postcondition / state transition / data effect 中的适用部分；
- 每个事件必须引用至少一个 runtime scenario；
- 没有真实语义时必须输出 `INCOMPLETE`，不得从按钮文案推断业务后置条件；
- `visible-label` 只能作为迁移辅助，不能替代稳定的 `data-ai-id`；
- Contract `PASS` 不等于 Runtime `PASS`；浏览器场景仍必须执行。

详细说明：`references/interaction-contract-v2.md`。

## M7.5-B Change Set / Impact / Patch Scope / Scoped Patch

Prototype 变更必须从真实模型计算，并把“影响报告 → 写范围 → 最小上下文 → 局部 Patch”
贯通。禁止把自然语言修复请求直接变成整页重写。

```text
Previous Model + Current Model
→ Change Set
→ Impact Report
→ Patch Scope
→ Context Pack V2
→ Scoped Patch
→ Patch Result
```

主要对象：

```text
references/prototype-change-set.schema.json
references/prototype-impact-report.schema.json
references/prototype-patch-scope.schema.json
references/prototype-context-pack.schema.json
references/scoped-patch.schema.json
references/scoped-patch-result.schema.json
```

命令：

```bash
python3 scripts/build_prototype_change_set.py \
  --previous-model previous-model.json \
  --current-model current-model.json \
  --workflow-id WF-1 --from-revision r1 --to-revision r2 \
  --out change-set.json

python3 scripts/build_prototype_impact_report.py \
  --change-set change-set.json \
  --current-model current-model.json \
  --manifest prototype-manifest.json \
  --out impact-report.json

python3 scripts/build_prototype_patch_scope.py \
  --change-set change-set.json \
  --impact-report impact-report.json \
  --current-model current-model.json \
  --prototype prototype.html \
  --out patch-scope.json

python3 scripts/build_prototype_context_pack.py \
  --current-model current-model.json \
  --change-set change-set.json \
  --impact-report impact-report.json \
  --patch-scope patch-scope.json \
  --token-budget 4000 --out context-pack.json --strict

python3 scripts/apply_scoped_patch.py \
  --prototype prototype.html \
  --current-model current-model.json \
  --patch-scope patch-scope.json \
  --patch scoped-patch.json \
  --out patched.html --result-out patch-result.json
```

硬规则：

- DOM / Event / State 变更必须绑定稳定 `data-ai-id`，否则 Impact `BLOCKED`；
- Impact `BLOCKED` 时不得生成 Patch Scope；
- Patch 只能使用 `replace-exact`，且必须唯一命中目标节点范围；
- 超出 Patch Scope、重叠修改、模糊命中和字符上限都必须失败；
- Context Pack V2 必须保留全部受影响节点与依赖闭包，超预算只能显式告警，不能静默裁剪；
- Patch 成功不等于 Gate 或 Runtime 通过，仍需静态、运行态和语义复审。

详细说明：`references/prototype-change-set-and-scoped-patch.md`。

## M7.5-C Real Browser Replay and Three-Layer Gate

Prototype 验证固定为三层，任何一层都不能替代其他层：

```text
Static Contract
+ Real Browser Scenario Replay
+ Semantic Consistency
= Prototype Three-Layer Gate
```

运行场景：

```bash
python3 scripts/verify_prototype_runtime.py \
  --prototype prototype.html \
  --interaction-contract interaction-contract.json \
  --browser-runner python3 adapters/browser-runtime/playwright_runner.py \
  --require-real-browser \
  --required-state-kind success \
  --required-state-kind error \
  --required-state-kind empty \
  --required-state-kind timeout \
  --required-state-kind no-permission \
  --evidence-dir runtime-evidence \
  --out runtime.json
```

生成三层报告并收口：

```bash
python3 scripts/build_prototype_static_report.py \
  --contract interaction-contract.json --prd PRD_DELIVERY.md \
  --out prototype-static-report.json

python3 scripts/build_prototype_runtime_report.py \
  --runtime runtime.json --out prototype-runtime-report.json

python3 scripts/build_prototype_semantic_report.py \
  --aggregate semantic-review-aggregate.json --contract interaction-contract.json \
  --out prototype-semantic-report.json

python3 scripts/run_prototype_three_layer_gate.py \
  --static prototype-static-report.json \
  --runtime prototype-runtime-report.json \
  --semantic prototype-semantic-report.json \
  --require-real-browser \
  --out prototype-three-layer-gate.json
```

浏览器场景支持：

```text
click / fill / select / press / wait
assert-visible / assert-text / assert-url / assert-hash / assert-state
```

硬规则：

- 每个场景独立 browser context；
- 角色和初始状态必须显式注入；
- 成功、失败、空态、超时、无权限必须至少各有一条可执行场景；
- 必须捕获 console / page error / request failure；
- 必须保存 DOM snapshot、screenshot 和 trace；
- 三层必须绑定同一 workflow / contract / Prototype hash；
- 生产候选要求 `REAL_BROWSER`；
- Chromium 启动被环境阻断时返回 `ENVIRONMENT_BLOCKED`，不得降级为 PASS。

详细说明：`references/prototype-replay-three-layer-gate.md`。

## M7.5-D0/D1 Roadmap State and Semantic Convergence

Roadmap、Changelog、Skill、Dataset 状态必须先形成一个确定性快照。语义修复必须先证明
Finding 收敛和不变量稳定，再允许 Agent 自主循环。

```text
Roadmap State Snapshot
→ Semantic Ledger
→ Candidate Invariant Registry
→ Baseline / Current Finding Snapshots
→ Convergence Gate
```

主要对象：

```text
references/roadmap-state.schema.json
references/semantic-ledger.schema.json
references/invariant-registry.schema.json
references/convergence-finding-snapshot.schema.json
references/convergence-policy.schema.json
references/convergence-report.schema.json
```

命令：

```bash
python3 scripts/build_roadmap_state.py \
  --roadmap ROADMAP_CURRENT_V1.md \
  --changelog ROADMAP_CHANGELOG_V1.md \
  --version-manifest version-manifest.json \
  --dataset-status DATASET_STATUS.json \
  --expected-milestone M7.5-D1 \
  --out ROADMAP_STATE_V1.json --strict

python3 scripts/build_semantic_ledger.py \
  --semantic-model delivery-semantic-model.json \
  --out semantic-ledger.json

python3 scripts/build_invariant_registry.py \
  --ledger semantic-ledger.json \
  --out invariant-registry.json

python3 scripts/apply_invariant_review.py \
  --registry invariant-registry.json \
  --review invariant-review-result.json \
  --out reviewed-invariant-registry.json

python3 scripts/audit_invariant_candidates.py \
  --registry invariant-registry.json \
  --ledger semantic-ledger.json \
  --review-out invariant-review-result.json \
  --audit-out invariant-source-audit.json \
  --reviewer-role independent-source-checker

python3 scripts/evaluate_convergence.py \
  --baseline baseline-findings.json \
  --current current-findings.json \
  --policy convergence-policy.json \
  --invariant-registry invariant-registry.json \
  --out convergence-report.json
```

硬规则：

- Roadmap / Changelog / Skill / Dataset 状态不一致时必须 `FAIL`；
- Semantic Ledger 必须复用 Delivery Semantic Model；
- Invariant Registry 只从显式来源生成 `CANDIDATE`，不得自动 `LOCKED`；
- `ACTIVE` / `LOCKED` 必须由独立 Review 绑定 registry hash 和证据后晋升；
- 源文核验只能晋升 `ACTIVE`；必须逐条定位 PRD，不能把聚合不变量自动 `LOCKED`；
- `DEFER` 必须保持 `CANDIDATE`，`REJECT` 只能转 `DEPRECATED`；
- Finding 身份使用 `rootCauseId + affectedObjectIds`，不能只看 `findingId`；
- 新增 blocking、reopen、跨多轮重复 rootCause、invariant violation、semantic drift、scope drift 任一出现即阻断；
- LOCKED coverage 不得空集通过；要求覆盖时必须至少存在一个已核验的 LOCKED 不变量；
- 质量、时间和 Token 必须绑定同一 workflow / revision；历史数据无遥测时必须标 `UNAVAILABLE`，不得估算；
- `IMPROVING` 只能表示继续下一轮 Repair，不能表示完成；
- 只有 `PASS` 可以关闭收敛 Gate；
- Candidate invariant、合同合法和 Gate 通过都不等于训练批准。

详细说明：`references/semantic-convergence.md`。

## Evaluation Integrity and Capability Attribution

Before using evaluation scores to justify training, prove that every task can be
answered within its declared evidence scope.

```text
Task contract
→ Evidence scope audit
→ Versioned task correction
→ Model rerun
→ Human blind review
→ Capability attribution
```

```bash
python3 scripts/audit_evaluation_integrity.py \
  --tasks golden-validation-v2.jsonl \
  --tasks golden-test-v2.jsonl \
  --issue-root issues \
  --policy evaluation-integrity-policy.json \
  --out evaluation-integrity-report.json \
  --strict

python3 scripts/analyze_capability_attribution.py \
  --integrity evaluation-integrity-report.json \
  --historical-integrity evaluation-integrity-v1-report.json \
  --capability-gap capability-gap-v2-report.json \
  --out capability-attribution-report.json

python3 scripts/audit_evaluation_run.py \
  --integrity evaluation-integrity-report.json \
  --tasks golden-validation-v2.jsonl \
  --tasks golden-test-v2.jsonl \
  --predictions-dir predictions-v2 \
  --out evaluation-run-report.json \
  --strict
```

硬规则：

- 任务要求原始客户契约 / PRD / Overview / Prototype 时，这些对象必须在允许证据范围内；
- 证据范围与任务不一致时，旧任务标记为 invalid，并创建新 `taskVersion`，不能继续计入模型能力统计；
- 旧预测只能做 provisional reclassification，不能冒充模型重跑；
- 低 lexical recall、loss 下降或 JSON 更长都不能单独证明模型能力；
- 模型参数能力缺口必须同时满足公平任务、完整证据、跨任务稳定失败和人工盲认；
- baseline 必须有完整的 validation/test 预测 ID 集合，缺失、额外或重复任务均阻断；
- 运行环境阻断必须显式记录，不得用旧预测冒充 v2 重跑；
- 评测完整性未关闭前，训练决策保持 `HOLD`。

详细说明：`references/evaluation-integrity.md`。

## M7.6-0 Trust Kernel

Before routing any delivery task, classify the execution mode and bind the target
identity. The Trust Kernel prevents local revisions from expanding into full
delivery, prevents stale Jira identity from reaching sealing, and ensures external
gates remain the final authority.

```text
Task Request
→ Execution Mode Decision
→ Specialist Tool Route
→ Target Binding Preflight
→ External Gate Normalization
```

Execution modes:

```text
DIAGNOSIS_ONLY
TARGETED_REVISION
FULL_DELIVERY
ESCALATE
```

```bash
python3 scripts/run_trust_kernel.py \
  --task-request execution-task-request.json \
  --execution-mode-policy config/trust-kernel/execution-mode-policy-v1.json \
  --tool-policy config/trust-kernel/specialist-tool-routes-v1.json \
  --intent PRD_LOCAL_REVISION \
  --target-binding-request target-binding-request.json \
  --out trust-kernel-run.json

python3 scripts/normalize_external_gate.py \
  --input external-gate-input.json \
  --target-binding target-binding-report.json \
  --out external-gate-verdict.json
```

Hard rules:

- `TARGETED_REVISION` must not trigger Discovery or a full Audit Track;
- structural change forces `FULL_DELIVERY`;
- a former issue key may be lineage but cannot satisfy current target binding;
- GitLab PRD Tool is selected by the Agent as a specialist tool, not by the user;
- internal PASS cannot replace external PASS;
- only external PASS with valid target binding and matching candidate hashes is `CLOSED`;
- environment failures remain `ENVIRONMENT_BLOCKED`;
- BOT-41040 is failure evidence only and must not be edited further.

Details: `references/trust-kernel.md`.

## M7.6-A Decision Contract Compiler

`FULL_DELIVERY` cannot start from a prose claim that requirements are settled.
The Decision Contract binds each `FR / BR / AC` semantic object to a product
decision and records the verification object and expected invariant.

```text
Decision Context
+ Semantic Model
+ Optional Decision Impact Graph
→ Decision Contract
→ Decision Readiness Gate
```

```bash
python3 scripts/compile_decision_contract.py   --prd PRD_DELIVERY.md   --decision-context decision-context.json   --semantic-model semantic-model.json   --decision-impact-graph decision-impact-graph.json   --workflow-id WF-1   --revision r1   --out decision-contract.json

python3 scripts/validate_decision_readiness.py   --contract decision-contract.json   --prd PRD_DELIVERY.md   --workflow-id WF-1   --revision r1   --out decision-readiness.json
```

Hard rules:

- `READY` requires zero open blocking decisions and zero blocking findings;
- every `FR-*`, `BR-*`, and `AC-*` in the semantic model must trace to a decision;
- an affected or verification object counts as traceability, so an AC may be
  covered as a verification object;
- a missing semantic model blocks readiness and can never produce `PASS`;
- closed decisions require an owner, selected option, affected object,
  verification object and expected invariant;
- every decision target must exist in the semantic model;
- the contract binds the PRD and semantic model by SHA-256 and fails on drift;
- the legacy field `uncoveredP0P1ObjectIds` means all required `FR/BR/AC` objects
  in M7.6-A, not only objects carrying a priority field;
- an internal decision contract is not an external Jira QA/G1 PASS.

Details: `references/decision-contract.md`.

## M7.6-B External Gate Oracle + Submission Contract

External gate results are normalized, cached by candidate evidence, and compiled
into a Submission Contract. Internal Trust Kernel `READY` cannot close a
submission; only policy-required QA/G1 PASS results bound to the current hashes
and tool version can produce `CLOSED`.

```text
QA/G1 report
→ QA/G1 Adapter
→ External Gate Verdict
→ content-addressed Verdict Cache
→ Submission Contract
→ Submission Bundle Manifest
→ Submission Readiness
```

```bash
python3 scripts/adapt_qa_g1_gate.py \
  --report qa-report.json \
  --target-binding target-binding-report.json \
  --out qa-verdict.json

python3 scripts/cache_external_gate.py \
  --verdict qa-verdict.json \
  --cache-dir .submission/gate-cache

python3 scripts/compile_submission_contract.py \
  --request submission-request.json \
  --out submission-contract.json \
  --manifest-out submission-bundle-manifest.json

python3 scripts/validate_submission_contract.py \
  --contract submission-contract.json \
  --manifest submission-bundle-manifest.json \
  --out submission-readiness.json
```

Hard rules:

- policy selects required QA/G1 gates; a mismatched request is `BLOCKED`;
- every verdict binds candidate SHA-256, Jira target, tool id/version/source
  commit and target binding report id;
- missing or UNKNOWN external gates produce at most `EXTERNAL_GATE_PENDING`;
- `NEEDS_FIX` / `REJECTED` produce `EXTERNAL_GATE_FAILED`;
- environment failures remain `ENVIRONMENT_BLOCKED`;
- repeated results reuse one cache key; conflicting results block;
- only all required gates PASS produces `CLOSED` and `closureEligible=true`;
- final Gatekeeper checks both `FINAL.TRUST_KERNEL.BINDING` and
  `FINAL.SUBMISSION.CONTRACT`.

Details: `references/submission-contract.md`.

## M7.6-C Finding Router + Change Set

Blocking findings are grouped by root cause and compiled into bounded Change Sets
before any Repair Plan exists. The Change Set fixes routing, affected artifacts,
verification and budget; it does not perform the repair.

```text
Blocking findings
→ root-cause grouping
→ problem classification
→ Change Set
→ independent coverage validation
→ Repair Plan
```

```bash
python3 scripts/compile_change_sets.py \
  --review review-r1.json \
  --policy config/trust-kernel/change-set-policy-v1.json \
  --out change-set-batch.json

python3 scripts/validate_change_sets.py \
  --batch change-set-batch.json \
  --policy config/trust-kernel/change-set-policy-v1.json \
  --review review-r1.json \
  --out change-set-validation.json

python3 scripts/plan_repairs.py \
  --change-set-batch change-set-batch.json \
  --out repair-plan.json
```

Hard rules:

- `DECISION_GAP / SOURCE_CONFLICT / SPEC_MISSING` route to `BUSINESS_REVISION`;
- `ARTIFACT_DRIFT` routes to `ARTIFACT_SYNC`;
- `IMPLEMENTATION_RISK` routes to `TECH_SOLUTION`;
- `TEST_GAP` routes to `TEST_PLAN`;
- `EDITORIAL / MECHANICAL` route to `MECHANICAL_REPAIR` and cannot bump a
  business revision;
- same root cause becomes one Change Set; conflicting classifications block;
- missing root cause or affected artifact blocks;
- every blocking finding must be covered exactly once;
- each Change Set carries verification checks and a bounded budget;
- legacy repair batches and blocked Change Sets cannot generate Repair Tasks.

Details: `references/change-sets.md`.

## M7.6-D Bounded Repair Controller — Shadow Mode

A validated Change Set batch may produce bounded repair work, but the controller
never submits or closes the delivery. It evaluates patch scope, derived rebuild,
independent verification and convergence one round at a time.

```text
Change Set
→ scoped patch
→ derived rebuild
→ independent verify
→ PASS / IMPROVING / STALLED / REGRESSED / BLOCKED
```

```bash
python3 scripts/evaluate_bounded_repair.py \
  --change-set-batch change-set-batch.json \
  --policy config/trust-kernel/bounded-repair-policy-v1.json \
  --round round-1.json \
  --out bounded-repair-run.json
```

Hard rules:

- shadow mode only; `closureEligible=false` and `externalSubmissionAllowed=false`;
- at most 2 rounds;
- producer and verifier must use different roles and contexts;
- changed artifacts must stay inside the selected Change Set scope;
- patch and derived rebuild must both PASS;
- non-business Change Sets cannot create a business revision;
- new blocking findings or score regression immediately `REGRESSED`;
- the same root cause open across consecutive rounds becomes `STALLED`;
- no improvement becomes `STALLED`;
- round exhaustion becomes `MAX_ROUNDS_REACHED`;
- a PASS can only produce `READY_FOR_HUMAN_SUBMISSION`;
- external QA/G1 remains the only closure authority.

Details: `references/bounded-repair.md`.

## Consumer Acceptance Contract

M7 Exit requires two real requirements to pass both product-manager and architect
consumer proxies. The proxies detect thin content, projection drift, weak AC,
incomplete prototype behavior and non-consumable technical inputs. They never
claim that a human review already happened.

```bash
python3 scripts/build_consumer_review_jobs.py \
  --request consumer-request.json \
  --out-dir consumer-review-jobs

python3 scripts/run_consumer_review_jobs.py \
  --request consumer-request.json \
  --manifest consumer-review-jobs/manifest.json \
  --policy config/consumer-acceptance/policy-v1.json \
  --out-dir consumer-review-execution \
  --out consumer-review-execution.json \
  --worker python3 scripts/codex_worker.py --sandbox read-only

python3 scripts/run_consumer_acceptance_pipeline.py \
  --request consumer-request.json \
  --policy config/consumer-acceptance/policy-v1.json \
  --out-dir consumer-acceptance-run \
  --out consumer-acceptance-pipeline.json \
  --worker python3 scripts/codex_worker.py --sandbox read-only

python3 scripts/evaluate_consumer_acceptance.py \
  --request consumer-request.json \
  --policy config/consumer-acceptance/policy-v1.json \
  --out consumer-report.json
```

Hard rules:

- `FIXTURE` reports can exercise the evaluator but cannot become M7 Exit evidence;
- only `REAL + PASS` sets `m7ExitEvidenceEligible=true`;
- the builder generates isolated PM/Architect tasks and review plans with the same
  frozen input hashes;
- the final Gatekeeper requires two distinct real case reports;
- producer, product-manager and architect contexts must be distinct;
- each consumer verdict must bind a Review Result, Runtime Record, Task Manifest,
  structured-result hash and non-empty transcript;
- a thin PRD, Overview or Prototype becomes `NEEDS_REVIEW`;
- decision, hash, source-lock or independence failures become `BLOCKED`;
- missing consumer reports fail closed;
- `humanConsumerReviewRequired` remains true.
- the Pipeline entry point creates the Job Manifest automatically; callers do not manually wire the manifest into the Runner.
- the runner executes both isolated consumer tasks before evaluating the report;
- source task and frozen-input hashes are checked before execution;
- Runtime Record, review result, transcript and structured result hashes must all bind;
- an execution failure never degrades into a consumer PASS.

Details: `references/consumer-acceptance.md`.

## Historical Consumer Replay

Historical real packages can validate backward compatibility before new M7 Exit
cases arrive. The replay adapter separates parser compatibility from content
readiness and never treats historical evidence as an unseen M7 Exit case.

```bash
python3 scripts/run_historical_consumer_replay.py \
  --spec config/consumer-acceptance/<historical-replay-samples.json> \
  --out-dir outputs/historical-consumer-replay-v1
```

Hard rules:

- replay results are `HISTORICAL_REPLAY`, never `REAL` M7 Exit evidence;
- `m7ExitEvidenceEligible=false` always;
- legacy headings, bindings and runtime formats are recognized for diagnosis;
- legacy recognition does not weaken current production gates;
- missing FR/AC traceability or Prototype binding remains a blocking quality gap;
- missing modern hash, runtime, Jira or gate evidence is reported separately.

Details: `references/historical-replay.md`.

## Historical Semantic Migration

Historical migration creates reviewable suggestions for bringing legacy delivery
packages into the current consumer contract. It never edits source artifacts and
never invents ambiguous FR/AC relationships.

```bash
python3 scripts/plan_historical_semantic_migration.py \
  --spec config/consumer-acceptance/<historical-replay-samples.json> \
  --out-dir outputs/historical-migration-plans-v1
```

Hard rules:

- explicit table FR references produce candidate links;
- local-window inference requires one unambiguous FR;
- multiple equally strong candidates remain unresolved;
- generic AC text is never auto-linked;
- every candidate link carries evidence and confidence;
- source packages remain read-only;
- migration plans do not approve themselves or count as M7 Exit evidence.

Details: `references/historical-semantic-migration.md`.

## Historical Migration Review Queue

The migration planner creates candidates; it does not approve them. The review
queue turns every AC and migration action into an explicit product-owner
decision item bound to the source plan hash.

```bash
python3 scripts/build_historical_migration_review_queue.py \
  --plans-dir outputs/historical-migration-plans-v1 \
  --out outputs/historical-migration-review-queue-v1/review-queue.json

python3 scripts/apply_historical_migration_decisions.py \
  --queue outputs/historical-migration-review-queue-v1/review-queue.json \
  --decisions decisions.json \
  --out adjudication.json
```

Hard rules:

- every AC becomes a `FR_AC_ASSOCIATION` review item, including unresolved ACs;
- candidate links remain evidence, never approval;
- a decision record binds both `queueId` and the queue content SHA-256;
- only an independent product owner may adjudicate;
- approved FR IDs must already exist in the source migration plan;
- every decision requires a reason and evidence reference;
- `APPROVE_MAPPING` creates sidecar mapping evidence but never edits the source package;
- rejected, deferred or pending items leave migration incomplete;
- adjudication never becomes M7 Exit evidence or training approval.

Details: `references/historical-migration-review-queue.md`.

## Gate Policy Pack and Rule Coverage

Gate files are compiled into a frozen Policy Pack rather than treated as prose guidance.

```bash
python3 scripts/build_policy_lock.py   --artifact-profile <PROFILE>   --requirement-types <TYPE1,TYPE2>   --prototype-status <STATUS>   --ui-ownership <OWNER>   --out .delivery/policy-lock.json

python3 scripts/validate_gate_rule_coverage.py   --policy-lock .delivery/policy-lock.json   --gate-dir .delivery/gate-results/<revision>   --out .agents/gate-rule-coverage.json
```

Hard rules:

- each applicable rule must appear in the corresponding Gate Result with `ruleId`;
- each formal gate must bind the same `policyLockSha256`;
- missing, unknown, duplicate or non-passed applicable rules block PASS;
- `not_applicable` is decided by the applicability resolver, not by the reviewer;
- policy pack changes invalidate the old lock and require a new revision.

Details: `references/gate-policy-coverage.md`.

The lock is converted into Producer Generation Obligations:

```bash
python3 scripts/build_generation_obligations.py   --policy-lock .delivery/policy-lock.json   --workflow-id <workflowId>   --out .agents/policy/generation-obligations.json
```

Producer and Reviewer Agent Tasks freeze both the policy lock and obligation file. Producer obligations are generation constraints; only independent Gate Results can prove PASS.

Producer results must return `obligationDeclarations` for every `declarationRequired=true` obligation. The Codex adapter materializes them under `.agents/policy/declarations/`; the Pipeline collects and validates coverage before Delivery Readiness. A declaration is not a PASS, and `NOT_APPLICABLE` does not close a required obligation.

## Independent Audit Track

The Audit Track is a second, independent path over the same frozen revision. It does not replace formal gates.

```text
Policy Lock
→ Audit Profile
→ Toolbox Rule Crosswalk
→ rule-bound audit jobs
→ independent deterministic / semantic / human results
→ AUDIT_PASS / AUDIT_BLOCKED
```

Commands:

```bash
python3 scripts/build_audit_plan.py \
  --policy-lock .delivery/policy-lock.json \
  --artifact-root 01-delivery \
  --profile config/audit-profiles/prd-prototype.json \
  --crosswalk config/audit-crosswalk/delivery-toolbox-v2.json \
  --workflow-id <workflowId> \
  --revision <revision> \
  --out .delivery/audit-plan.json

python3 scripts/run_delivery_audit_stage.py \
  --run-root <runRoot> \
  --bundle 01-delivery \
  --workflow-id <workflowId> \
  --revision <revision> \
  --profile config/audit-profiles/prd-prototype.json \
  --crosswalk config/audit-crosswalk/delivery-toolbox-v2.json \
  --worker python3 scripts/audit_worker.py
```

Hard rules:

- every applicable policy rule must be mapped and independently checked;
- one rule may require deterministic, semantic and human executors;
- the Pipeline builds or reuses Candidate Seal before Audit;
- Final Seal must not exist before audit;
- audit runs against `candidate-seal.frozenCopy`, never the mutable live bundle;
- each job executes in its own process and executor context;
- the plan freezes the candidate artifact hash snapshot;
- worker-side artifact mutation rejects the result;
- single-rule PASS cannot replace `EDGE_REVIEW` or `GLOBAL_INTEGRATION_REVIEW`;
- stale plan, policy lock, revision or artifact evidence invalidates the audit;
- repair creates a new revision and requires a full re-audit;
- `--require-audit` prevents `DESIGN_READY` unless Plan, Runner Report and Summary agree and the summary is `AUDIT_PASS`;
- `audit_worker.py` refuses to simulate a `HUMAN` audit job; a genuine human result is required;
- `delivery_pipeline.py --audit-mode gate` stops as `AUDIT_BLOCKED` unless the pre-finalization stage reaches `AUDIT_PASS`;
- `run_audit_repair_cycle.py` provides a bounded `r1 → repair → r2 → full re-audit` cycle; it remains a controlled standalone path until derived artifact rebuilding is integrated into the default Pipeline.

Details: `references/audit-track.md`.

## Delivery Readiness: Content, Evidence and Bundle

`DESIGN_READY` requires three base dimensions:

```text
CONTENT_READY   PRD / AC / semantic review / Prototype Manifest and stable bindings
EVIDENCE_READY  gates, hashes, reviewRunId and final-seal internally consistent
BUNDLE_READY    final delivery root is self-contained and replayable
```

When the Audit Track is required, a fourth `AUDIT_READY` dimension is enforced.

Commands:

```bash
python3 scripts/validate_prototype_binding.py   --prototype <Prototype.html> --manifest <prototype-manifest.json>   --prd <PRD_DELIVERY.md> --json

python3 scripts/verify_delivery_bundle_integrity.py   --bundle <01-delivery> --require-audit   --out <runRoot>/.agents/delivery-readiness.json

# 跨平面状态一致性：Orchestration / Delivery / Readiness / Seal / Handoff
python3 scripts/validate_delivery_control_plane.py   --run-root <runRoot>   --bundle <runRoot>/01-delivery   --readiness <runRoot>/.agents/delivery-readiness.json   --out <runRoot>/.agents/quality/delivery-control-plane.json

# 从冻结候选重建当前 revision 的派生物证；--activate 会归档旧 active evidence 与旧 Final Seal。
python3 scripts/rebuild_derived_evidence.py   --bundle <runRoot>/01-delivery   --source-revision <sourceRevision>   --target-revision <targetRevision>   --manifest-out <runRoot>/.agents/quality/derived-rebuild-manifest.json   --activate

# 当前 revision 的 active evidence 不得引用历史 revision；历史证据只能进入 historicalEvidenceRefs / archive。
```

Hard rules:

- a gate's hash-stability observation must equal its `objectHashes`;
- natural-language line references cannot substitute for `data-ai-id/fr/ac`;
- a final package cannot depend solely on candidate-revision files;
- final gatekeeper exposes `contentReady`, `evidenceReady`, `bundleReady`, `auditReady` and `designReady`;
- `--require-audit` returns `AUDIT_BLOCKED` when audit evidence is missing, stale or incomplete.

See `references/delivery-readiness.md`.

## Semantic Decomposition and Integration Review

Long PRDs are not reviewed as one undifferentiated document. The pipeline can build a semantic model, export isolated review jobs and consolidate local, edge and global integration findings.

```text
Generation Contract
→ Global Contracts
→ Feature Slices / AC / Interaction Contracts / Journeys
→ Dependency Edges
→ CONTRACT / LOCAL / EDGE / GLOBAL review
→ Aggregate
```

Commands and contracts:

```text
references/semantic-decomposition.md
```

Pipeline controls:

```text
--generation-contract-mode off|advisory|gate
--semantic-decomposition-mode off|advisory|gate
```

Default is `advisory`: evidence is recorded but legacy first-pass pipelines are not broken. Promote to `gate` only after real-sample calibration.

## External Research Dependency: dialogos-mcp

`dialogos-mcp` is mounted as a read-only external dependency of the Research / Discovery plane. It is an Adapter, not a fourth Agent and not a business-fact authority.

```text
dialogos_get_overview -> conversation-platform module map / Talk chain
dialogos_find_code    -> locate implementation by symbol / config / error / route
dialogos_read_code    -> read only cited code windows
dialogos_diagnose     -> namespace/trace diagnosis when runtime identifiers exist
```

Hard boundaries:

- only the conversation platform is in scope;
- static code proves current implementation, not product intent;
- `dialogos_diagnose` returning `unknown` / `insufficient_evidence` is not a confirmed fault;
- credentials stay in global Codex config and never enter research artifacts or transcripts;
- a component with no registered MCP is recorded as uncovered, never inferred as “not implemented”.

Provider contract:

```text
adapters/research/providers/dialogos-mcp/README.md
```

## M5 Production Quality and Adapter Reliability

Research is now executable through adapter commands with bounded retry:

```bash
python3 scripts/run_research_queries.py   --request <request.json> --adapters <adapters.json> --out <query-result.json>
```

Delivery artifacts now distinguish structural PASS, `BASELINE_ONLY` and `PRODUCTION_CANDIDATE`. Producer provenance is read from Runtime Results, not asserted by a single CLI flag. High-quality external artifacts can be supplied to `delivery_pipeline.py --artifact-source-dir`; all downstream gates still run.

## M4 Unified Delivery Pipeline

完整需求使用统一主链：

```bash
python3 scripts/delivery_pipeline.py   --run-root <runRoot> --requirement <requirement.md>   --workflow-id <workflowId> --requirement-name <需求名称>   --artifact-profile PRD_PLUS_PROTOTYPE --prototype-status TRIGGERED --ui-ownership LOCAL
```

主链同时支持：

- `--research-package`：哈希验证后导入 Research Record、Decision Card 和 TECH gaps；
- `--semantic-input`：注入独立 Agent 形成的六轴语义证据账本；
- `--benchmark-input`：消费 3~5 个真实样本的 P0.5 批次；
- `--comparison-run-root`：提供真实 replay 对比。

未提供真实 benchmark/replay 时，完整产物最多得到 `PACKAGE_READY`，COMPLETE Gate 必须阻断。

Pipeline 的正式 finalize 分支默认启用 Delivery Readiness gate：

```text
--readiness-mode gate
```

只有 `CONTENT_READY + EVIDENCE_READY + BUNDLE_READY` 同时成立，才返回 `PACKAGE_READY`；否则返回 `PACKAGE_BLOCKED`，并写出 `.agents/quality/delivery-pipeline-report.json` 和 `.agents/delivery-readiness.json`。

如需只生成产物、不执行正式 readiness 门禁，可显式使用：

```text
--readiness-mode advisory
```

## Delivery COMPLETE Gate

Delivery 是否可以宣布 COMPLETE 由确定性聚合门禁判断，不由对话结论判断：

```bash
python3 scripts/delivery_complete_gate.py   --input <gate-input.json> --out <complete-result.json>
```

聚合证据必须包括 M1 Quality Exit、M2 Final Gate、Pair / Consistency、六个语义轴、Research Record、M3 Recovery、P0.5 Benchmark、零开放项的 Delivery Handoff 和 replay hash。

```text
SYNTHETIC / MIXED benchmark -> 最多 BASELINE_READY
3~5 个 REAL productionEligible 样本 + semantic replay + benchmark replay -> 才可 COMPLETE
```

详细契约见：

- `references/semantic-consistency-review-matrix.md`
- `references/p05-quality-acceptance.md`
- `references/research-first-decision.md`
- `references/harness-plane.md`

## 路由

| 用户意图 | 调用的 Skill |
|---|---|
| 需求探索、历史实现、复用判断 | `$discovery` |
| 需求决策启发、选项后果、产品决策上下文 | `$discovery elicit`（无 Discovery 时由 `$delivery decision-preflight` 兜底） |
| PRD、Overview、Prototype、六件套与门禁 | `$delivery` |
| 门禁 finding 的证据化、选项后果与修复决策包 | `$delivery enrich-findings` |
| 技术方案生成、技术决策关闭、T1/R1 | `$tech-solution`（技术决策使用 `$tech-solution close-decisions`） |
| 架构触发、输入包、业务/技术架构 | `$architecture-kit` → `$architecture-authoring` |
| BA1/TA1/AX1 | `$architecture-review` |
| 正式 G2 | `$tech-solution-admission` |
| Jira / TAPD 证据读取 | `$project-management-space` |

## 默认执行顺序

```text
1. 定位当前需求 runRoot
2. 初始化或读取 .agents/orchestration.json
3. 读取 .delivery/state.json
4. 判断当前 Agent 阶段和角色
5. 为 Producer / Reviewer 分配独立上下文
6. Producer 生成冻结 Handoff
7. Orchestrator 注册 Handoff 并路由 Consumer Review
8. 必需 Reviewer 全部 ACCEPTED 后推进
9. RETURNED 回原 Producer；BLOCKED 生成 Decision Card
10. Tech 阶段完成后执行 Product Acceptance Review
11. Gatekeeper 验证完整复审链后进入 READY
```

`.agents/orchestration.json` 管协作与审查；`.delivery/state.json` 管业务阶段。两者都必须存在且 revision 一致。

## runRoot 规则

优先复用当前工作区中已存在的：

```text
outputs/<scope>/<ISSUE_KEY>/.delivery/state.json
```

没有时创建：

```text
outputs/<scope>/<ISSUE_KEY>/
```

没有 Issue Key 时使用需求 slug。

## 第三阶段启动

完整执行：

```text
$tech-solution run
```

强制 Delivery 接管：

```text
$tech-solution from-delivery
```

独立 PRD：

```text
$tech-solution standalone
```

仅判定架构：

```text
$tech-solution assess-arch
```

架构触发后：

```text
$tech-solution prepare-arch
$tech-solution arch
$tech-solution review-arch
```

## 本地产物

```text
runRoot/
├── 00-discovery/
│   ├── {{需求名称}}_Requirement_Brief.md
│   ├── {{需求名称}}_Decision_Context.md
│   └── .context/decision-context.json
├── 01-delivery/
├── 02-tech-solution/
├── .agents/
│   ├── orchestration.json
│   ├── handoffs/
│   ├── reviews/
│   ├── decisions/
│   └── escalations/
└── .delivery/
    └── state.json
```

技术方案目录：

```text
02-tech-solution/
├── {{需求名称}}_功能描述与技术方案.md
├── {{需求名称}}_技术方案技术自查报告.md
├── {{需求名称}}_技术方案需求承接自查报告.md
├── {{需求名称}}_Gates.md
├── {{需求名称}}_Workflow.md
├── architecture/
├── gate-outputs/
└── .tech/
```

## 本地校验

协作链：

```bash
python3 scripts/validate_agent_contracts.py \
  "<runRoot>/.agents/handoffs/"*.json "<runRoot>/.agents/reviews/"*.json

python3 scripts/orchestrate.py validate \
  --run-root "<runRoot>"

python3 scripts/final_gatekeeper.py \
  --run-root "<runRoot>" --requirement-name "<需求名称>"
```

技术方案：

```bash
python3 scripts/phase3.py validate \
  --run-root "<runRoot>" \
  --requirement-name "<需求名称>"
```

状态：

```bash
python3 scripts/phase3.py status \
  --run-root "<runRoot>"
```

## Gate Contract v2

Delivery 正式门禁必须使用 Gate Result v2，参见 `delivery/references/gate-result-contract.md` 与 `references/gate-result.schema.json`。

- PASS 必须有完整检查账本、非空证据、输入哈希、独立 worker、可定位 transcript 和 `blockingCount=0`；
- 空 findings、低于 Gate 最低检查数、含 failed/unverified/not_executed check、未批准 RuleSet、legacy/generator tool 的 PASS 均无效，必须输出 `INCOMPLETE`；
- 生成会话或 Producer 直接写 Gate Result、Seal 或 `independentContext=true` 不构成准出证据；
- Prototype 触发时，final gatekeeper 只接受与当前 Prototype hash 匹配的 `REAL_BROWSER` Runtime；
- `export_review_job.py` 由生成会话导出只读 review job；
- 独立 worker 按本目录与 delivery 的 `references/gate-contract.md` 执行七门禁；
- finalize 前必须运行：

```bash
python3 scripts/gate_contract_validator.py \
  "<runRoot>/01-delivery/.delivery/gate-results/<revision>/"*.json
python3 scripts/validate_delivery_bundle.py \
  "<runRoot>/01-delivery"
python3 scripts/validate_source_provenance.py \
  "<runRoot>/01-delivery" --prd "<runRoot>/01-delivery/<PRD>" \
  --prototype "<runRoot>/01-delivery/<Prototype>" --overview "<runRoot>/01-delivery/<Overview>"
python3 scripts/check_cross_artifact_contracts.py \
  --prd "<runRoot>/01-delivery/<PRD>" --prototype "<runRoot>/01-delivery/<Prototype>" \
  --out "<runRoot>/01-delivery/.delivery/cross-artifact-preflight.json"
```

## 本地依赖

- Decision Elicitation 契约：
  `references/decision-elicitation.md`
- Decision Context schema：
  `references/decision-context.schema.json`
- Project Management Space 配置：
  `/Users/bentley/.codex/project-management-spaces.json`
- 本地协作编排器：
  `scripts/orchestrate.py`
- 本地最终守门：
  `scripts/final_gatekeeper.py`
- 第三阶段契约：
  `/Users/bentley/.codex/skills/tech-solution/`
- 架构输入：
  `/Users/bentley/.codex/skills/architecture-kit/`
- G2 Checklist：
  `/Users/bentley/.codex/skills/tech-solution-admission/references/tech-solution-checklist.md`

## 边界

- 不替产品确认业务事实；
- 不把缺少业务场景和选项后果的技术字段直接抛给产品；
- 不把技术默认写成产品事实；
- 不把历史实现或当前代码写成产品要求；
- 不跳过独立审查；
- 不把 `TECH_SOLUTION_READY` 当作正式 G2；
- 不直接写 Jira / TAPD 状态、评论或字段；
- 不直接进入 OpenSpec propose。

## Artifact Profile 路由

Delivery 必须在 Discovery Handoff 或初始化状态中明确 Artifact Profile：

```text
PRD_ONLY
PRD_PLUS_PROTOTYPE
EXISTING_PROTOTYPE_REVIEW
EXTERNAL_UI_BOUNDARY
```

- `PRD_ONLY` / `EXTERNAL_UI_BOUNDARY` 不生成伪造 Prototype；U1/U2 标记 `NOT_APPLICABLE`，但仍审查 PRD、数据、权限、事件、异常、恢复和 UI Boundary Contract。
- `PRD_PLUS_PROTOTYPE` / `EXISTING_PROTOTYPE_REVIEW` 必须执行 Prototype Contract Preflight。
- Visible Interaction Contract 必须同时证明可见文案、可点击性、目标页面和上下文保留。
- Runtime PASS 要求未处理 console error 为 0。

初始化时可显式声明：

```bash
python3 scripts/orchestrate.py init \
  --run-root "<runRoot>" \
  --workflow-id "<workflowId>" \
  --requirement-name "<需求名称>" \
  --artifact-profile "PRD_PLUS_PROTOTYPE" \
  --prototype-status "TRIGGERED" \
  --ui-ownership "LOCAL"
```

Artifact Profile 和 Prototype Contract 可独立预检：

```bash
python3 scripts/orchestrate.py validate-profile \
  --profile "<artifact-profile.json>" \
  --prototype-contract "<prototype-contract.json>" \
  --runtime-result "<runtime-result.json>"
```

不得把 `NOT_APPLICABLE` 或未执行的 Prototype 检查改写成 PASS。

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

Runtime PASS rejects console diagnostics, page errors and request failures; a key assertion passing does not override an unhandled runtime error.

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

## PRD_ONLY minimum execution loop

Use `agent_task_factory.py` to convert a dependency-ready Work Plan task into a frozen Agent Task. The factory carries the requirement input and successful dependency results by SHA-256.

```bash
python scripts/agent_task_factory.py   --run-root /tmp/demo-run   --plan .agents/delivery-plan.json   --task-id PRD-PRODUCE   --requirement requirement.md   --runtime codex

python scripts/delivery_loop.py   --run-root /tmp/demo-run   --plan .agents/delivery-plan.json   --requirement requirement.md   --worker scripts/deterministic_worker.py
```

The current loop proves PRD_ONLY DAG ordering, frozen dependency context, structured execution, Work Plan/Runtime state synchronization and fail-safe stopping. Producer tasks materialize a frozen `PRD_DELIVERY.md` artifact; the task factory forwards its path and SHA-256 to downstream reviewers. Reviewer workers emit contract-valid Review Results; the loop then reconciles findings, completes `FINDING-CONSOLIDATE`, creates and executes dependency-ready `PRD-REPAIR-*` tasks. Clean runs reach `M1_CONTRACT_COMPLETE` through Final Package Review, Deterministic Gatekeeper and Delivery Handoff. Blocking findings additionally create `PRD-REPAIR-*`, run three Reviewer Recheck tasks, then reach the same completed state. Recheck, gatekeeper and handoff results are contract validated. `deterministic_worker.py` is a contract worker; role-specific Codex adapters can replace it without changing the loop contract.

## Artifact Pair and PRD-Prototype consistency gate

For `PRD_PLUS_PROTOTYPE` and `EXISTING_PROTOTYPE_REVIEW`, seal PRD, Prototype, Overview and Prototype Manifest as one revision-bound Artifact Pair.

```bash
python scripts/build_artifact_pair.py   --workflow-id WF-1   --artifact-profile PRD_PLUS_PROTOTYPE   --prd PRD_DELIVERY.md   --prototype Prototype.html   --prd-revision r3   --prototype-revision r3   --overview Overview.html   --overview-revision r3   --out artifact-pair.json

python scripts/validate_artifact_consistency.py   --pair artifact-pair.json   --prd PRD_DELIVERY.md   --prototype Prototype.html   --manifest prototype-manifest.json   --previous-manifest prototype-manifest-r2.json   --overview Overview.html   --out consistency-result.json
```

The gate checks revision/hash binding, PRD FR/AC ↔ UI element links, HTML `data-ai-id` drift, missing/orphan UI elements, stale Overview and deleted-element reconciliation. `DELETED_UI_ELEMENT_STILL_PRESENT_IN_PRD` blocks until PRD removes, migrates, or marks the affected FR/AC as NOT_APPLICABLE. A non-`SYNCED` pair cannot reach the final Gatekeeper.

### Prototype Delta and PRD reconciliation

```bash
python scripts/build_prototype_delta.py   --previous prototype-manifest-r2.json   --current prototype-manifest-r3.json   --workflow-id WF-1   --out prototype-delta.json

python scripts/reconcile_prototype_delta.py   --delta prototype-delta.json   --prd PRD_DELIVERY.md   --from-prd-revision r2   --to-prd-revision r3   --status SYNCED   --apply   --out prd-reconciliation.json
```

`artifact_sync_loop.py` coordinates Delta → Reconciliation → Pair reseal → Consistency Gate → Repair Group → Final Gate. `plan_artifact_repairs.py` creates owner-specific PRD / Prototype / Overview repair tasks.

### Small multi-requirement lane runner

```bash
python scripts/lane_runner.py --manifest lanes.json --workspace /tmp/requirement-lanes --max-workers 5 --out lane-summary.json
```

Supports up to five isolated `PRD_ONLY` lanes. Each lane has an independent runRoot, Workflow ID, Runtime Records and artifacts. A failed lane does not block successful lanes. `totalDurationSeconds`, `queueWaitSeconds` and `gateDurationSeconds` are recorded.

## Codex semantic worker adapter

`scripts/codex_worker.py` converts an Agent Task into a role-specific `codex exec` invocation. It injects frozen input paths and explicit result/review/artifact paths, captures transcript/stderr, and accepts only the required structured JSON envelope. Default sandbox is read-only; invalid output fails closed.

```bash
python scripts/delivery_loop.py   --run-root /tmp/demo-run   --plan .agents/delivery-plan.json   --requirement requirement.md   --worker scripts/codex_worker.py   --timeout 120
```

`scripts/fake_codex.py` is for regression only.

## Sub-agent Runtime Executor MVP


Delivery Work Plan tasks can be packaged into Agent Tasks with frozen hashes, role boundaries, structured result requirements and an explicit runtime adapter. Runtime spawn/collect can synchronously update the matching Work Plan task state and retain its Runtime Record path. `noop` validates and records the contract; `process` executes a local argv command; `codex` invokes `codex exec` through the same argv boundary.

```bash
python scripts/orchestrate.py agent-spawn --run-root /tmp/demo-run --task .agents/tasks/TASK-1.json --delivery-plan .agents/delivery-plan.json
python scripts/orchestrate.py agent-spawn --run-root /tmp/demo-run --task .agents/tasks/TASK-1.json --execute
python scripts/orchestrate.py agent-collect --run-root /tmp/demo-run --task-id TASK-1 --result .agents/results/TASK-1.json --delivery-plan .agents/delivery-plan.json
python scripts/orchestrate.py agent-collect --run-root /tmp/demo-run --task-id TASK-1 --cancel --delivery-plan .agents/delivery-plan.json
```

Spawn validates schema and frozen input hashes. Execution validates the structured result and hashes both task and result. Timeout, non-zero exit, missing or invalid result, and reviewer isolation violations fail closed. A real Codex task should use an argv equivalent to `codex exec --json --sandbox read-only --output-last-message <result-path> "<prompt>"` and persist the required structured JSON envelope.

Reviewer tasks require isolated, read-only frozen inputs. The core does not bind to a specific model or external platform.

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
