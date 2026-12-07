# Process Sandbox Boundary

## Purpose

The Authority Charter stops an Agent at the Task/Result/Handoff contract level. The
process sandbox boundary additionally constrains what the child process can write.

```text
Task Authority Charter
+ processSandbox policy
→ provider probe
→ generated write allow-list
→ sandboxed process
→ sandbox report
```

## Task Policy

New Task Factory tasks include:

```json
{
  "processSandbox": {
    "mode": "READ_ONLY",
    "providerPreference": "AUTO",
    "allowedWritePaths": [],
    "requireEnforcement": true
  }
}
```

Reviewers use `READ_ONLY`. Producers use `WORKSPACE_WRITE` with their explicit
`writeScope`. Runtime augments the allow-list with the structured result path and a
task-local temporary directory.

## Providers

```text
SANDBOX_EXEC
  macOS Seatbelt via /usr/bin/sandbox-exec

BWRAP
  Linux bubblewrap via bwrap
```

`AUTO` selects the platform provider. If no provider is available and
`requireEnforcement=true`, execution fails closed with
`SANDBOX_PROVIDER_UNAVAILABLE`. There is no silent fallback to an unrestricted process.

## Write Boundary

The macOS profile starts with `(deny default)` and allows:

- reads and process execution;
- network access (network is not the authority boundary here);
- writes to the structured result file;
- writes within explicitly declared producer scopes;
- a task-local temporary directory.

The frozen inputs are not placed on the write allow-list.

The Linux profile uses read-only root binding and writable binds only for the declared
result/scope paths.

## Enforcement Report

`audit_agent_enforcement.py` combines the sandbox report with Task/Runtime/Result
authority checks. A missing or unavailable required sandbox cannot produce a
production-eligible enforcement report.

## Report

Canonical schema: `process-sandbox-report.schema.json`.

Runtime writes:

```text
.agents/runtime/sandboxes/<taskId>/profile.sb
.agents/runtime/sandboxes/<taskId>/report.json
```

The report records provider, mode, enforcement result, allowed/denied paths and profile
hash.

## Current Environment

The current Codex execution environment is itself sandboxed. Nested `sandbox-exec`
returns `sandbox_apply: Operation not permitted`. The integration test therefore:

- proves profile generation and fail-closed behavior;
- skips the real write-denial execution when no provider is available.

The capability must not be reported as fully production-verified until a real provider
probe and write-denial test pass on the deployment host.
