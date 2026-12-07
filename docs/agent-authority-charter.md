# Agent Authority Charter and Orchestrator Ownership

## Purpose

The orchestrator owns workflow state. Producers and reviewers own bounded output
envelopes only.

```text
Agent
→ own output / structured result
→ no shared-state write
→ no handoff authority
→ no self-approval
```

The `ai-native-orchestrator` registers handoffs and advances stages. The
`deterministic-gatekeeper` validates the final state.

## Charter

Canonical file: `config/agent-authority-charter.json`.

The Task Factory binds every new Agent Task to:

```text
authorityCharterPath
authorityCharterSha256
```

The Charter is also added as a frozen task input unless already present.

## Forbidden Agent Operations

```text
REGISTER_HANDOFF
ADVANCE_STAGE
WRITE_ORCHESTRATION_STATE
SELF_APPROVE
MODIFY_FROZEN_INPUT
CREATE_GATE_RESULT
CLOSE_FINDING
AUTHOR_HANDOFF
```

These are authority boundaries, not style preferences.

## Agent Result Boundary

When a Task binds an Authority Charter, the result must contain:

```json
{
  "authorityBoundary": {
    "charterSha256": "...",
    "outputsOnly": true,
    "sharedStateWritten": false,
    "handoffAuthored": false,
    "selfApproved": false
  }
}
```

`agent_runtime.py` revalidates this boundary during Collect, using the frozen Task
manifest stored in the runtime record. A result cannot bypass the boundary by
submitting after spawn.

## Handoff Ownership

Handoff authoring is phase-bound:

```text
discovery     → discovery-producer
delivery      → delivery-producer
tech-solution → tech-producer
```

A reviewer, gatekeeper or other non-producer cannot register a handoff as a producer.
Registration itself remains an orchestrator operation.

## Compatibility

Legacy tasks/results without Charter binding remain readable for historical evidence.
They do not receive new production authority-bound evidence automatically. New Tasks
created by the Task Factory always bind the active Charter.

## Enforcement Report

`tools/audit_agent_enforcement.py` aggregates Task, Runtime Record, Result
`authorityBoundary` and Process Sandbox Report into one report:

```text
PASS
  every task has valid authority binding, runtime, result boundary and enforced sandbox

PARTIAL
  no authority violation and no missing runtime; process sandbox is unavailable/unsupported

FAIL
  missing runtime, invalid authority boundary, authored handoff, self-approval,
  or other blocking enforcement error
```

The Delivery Pipeline writes the report to:

```text
.agents/quality/agent-enforcement.json
```

It binds the path and SHA-256 into Package Evidence. Final Gate supports:

```text
--agent-enforcement-report <report.json>
--agent-enforcement-mode off|advisory|gate
```

Gate mode requires `status=PASS` and `productionEligible=true`.

## Validation

Positive and negative tests cover:

- valid Charter binding;
- Charter hash drift;
- result declaring an authored handoff;
- result declaring self-approval;
- reviewer-authored producer handoff.
