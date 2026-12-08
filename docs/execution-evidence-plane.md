# Execution Evidence Plane

## Purpose

Every requirement run must leave a machine-readable execution record that is
independent of the final artifact package. The record answers:

- what was reviewed;
- what Findings were raised;
- which decisions were made by a human;
- what patch was applied and to which write scope;
- whether the original Findings were closed;
- whether the main workflow accepted the new revision;
- what the final gate and external check saw.

The bundle is evidence, not a new source of business truth. Product facts remain
in the PRD, prototype, Decision Ledger and other authoritative artifacts.

## Bundle layout

```text
<run-root>/.agents/evidence/
├── current.json
└── runs/<runId>/
    ├── run-manifest.json
    ├── events.jsonl
    ├── stage-events.jsonl
    ├── findings.json
    ├── decisions.jsonl
    ├── actions.jsonl
    ├── artifacts.json
    ├── patches.jsonl
    ├── reverify.jsonl
    ├── reentry.jsonl
    ├── final-gate.json
    ├── external-check.jsonl
    └── evidence-index.json
```

`events.jsonl` is the canonical ordered event stream. Other JSONL files are
domain projections derived from events. `evidence-index.json` is created only at
seal time and binds every required file by SHA-256.

## Create and record

```bash
python tools/execution_evidence.py init \
  --run-root /tmp/REQ-1 \
  --workflow-id WF-REQ-1 \
  --case-id REQ-1
```

Record structured events through the executor that produced them:

```bash
python tools/execution_evidence.py record-finding \
  --run-root /tmp/REQ-1 --payload '{"findingId":"F-1","ruleId":"QA.B1","severity":"BLOCKING"}'
python tools/execution_evidence.py record-decision \
  --run-root /tmp/REQ-1 --payload '{"decisionId":"D-1","status":"confirmed","owner":"product"}'
python tools/execution_evidence.py record-final-gate \
  --run-root /tmp/REQ-1 --payload '{"status":"PASS"}'
```

Do not let an Agent hand-write a bundle after completion. An executor writes its
own event; downstream reviewers only read and verify.

## Seal and verify

```bash
python tools/execution_evidence.py seal --run-root /tmp/REQ-1
python tools/execution_evidence.py verify --run-root /tmp/REQ-1
```

A sealed bundle has:

- a continuous `prevHash -> eventHash` chain;
- `payloadHash` for every event;
- an `evidence-index.json` file-hash map;
- a `BUNDLE_SEALED` terminal event;
- a manifest `lastEventHash` equal to the chain root.

Any changed event, file, index entry, or chain predecessor is a verification
failure. Appending after seal is rejected.

## Candidate verification and evidence-only admission

Before final seal, verify a candidate chain with:

```bash
python tools/execution_evidence.py verify --run-root <runRoot> --allow-candidate
```

`final_gatekeeper.py --evidence-only` runs evidence-level admission only. It
checks the candidate chain, Patch-to-Reentry binding and independent review,
binds the reviewed chain root, seals the evidence bundle, and returns
`EVIDENCE_ONLY_READY` with `releaseEligible=false` and `m7ExitEligible=false`.
It must not be presented as a product release gate.

## Final Gate binding

The production final gate should pass:

```bash
python tools/final_gatekeeper.py \
  --run-root <run-root> \
  --requirement-name <name> \
  --require-evidence
```

Evidence is required by default. `--allow-missing-evidence` is an explicit
fixture-only opt-out; a run using it is not evidence-eligible. The final gate
records its own result into the bundle and seals it only when all domain checks
pass. Production sealing also requires `EVIDENCE_SIGNING_SECRET`, and the
Delivery pipeline defaults to `--evidence-mode required`.

## Repair routing

`tools/repair_scheduler.py` routes Findings conservatively:

- `decisionRequired=true` always routes to `ASK_HUMAN`;
- `AUTO_FIX` requires `autoFixable=true` and a non-empty `writeScope`;
- missing write scope or unproven safety routes to `ESCALATE`.

Routing can be written into the active evidence bundle with `--evidence-bundle`.

## Capability repair binding

Capability Repair Cycle evidence is accepted only when the active Rule Pack content hash,
copied check-result hash, original Finding closure and bundle-local report reference all
agree. Package Evidence binds the report and Final Gate re-evaluates it with
`FINAL.DELIVERY.CAPABILITY_REPAIR`. A `HUMAN_REQUIRED`, `ESCALATED`, `FAILED` or `BLOCKED`
cycle is not production eligible.

## Governance and independent review

Access, redaction, retention, export, archive approval, external-check capture,
metrics and independent evidence review are described in
[evidence-governance.md](evidence-governance.md).

## Training boundary

The bundle is a runtime record, not a training sample. `trainingEligible` remains
false until an explicit human decision and a separate dataset approval process.
