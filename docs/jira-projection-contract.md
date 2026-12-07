# Jira Projection Contract

## Purpose

The Jira Projection Contract prevents a delivery run from independently inventing the current issue identity, title, lineage, or status. Jira remains the external target fact source; PRD remains the business fact source; Overview, Prototype, and Jira Description are projections.

## Contract shape

```text
Jira snapshot
  + PRD metadata
  -> jira-projection-contract.json
  -> PRD / Overview / Prototype / Jira Description
  -> deterministic projection gate
```

The contract records:

- current `issueKey` and `jiraSummary`;
- source and parent issue lineage;
- PRD, external Jira title, and explicit title mapping;
- separate Jira, review, G1, and PRD statuses;
- artifact hashes and the policy for external-description hygiene.

## Required blocking rules

1. The current issue key must be present in the PRD and external projections.
2. A PRD title different from the Jira Summary must have an explicit mapping reason.
3. Internal adapter/provenance comments must not be present in the external Jira Description.
4. A projection contract must bind the exact PRD hash used for validation.

## Commands

Compile a contract:

```bash
python tools/compile_jira_projection_contract.py \
  --jira-snapshot jira-snapshot.json \
  --prd 01-delivery/PRD_DELIVERY.md \
  --workflow-id WF-001 \
  --out .agents/quality/jira-projection-contract.json
```

Generate a sanitized Jira Description and keep provenance in a sidecar:

```bash
python tools/generate_jira_description.py \
  --prd 01-delivery/PRD_DELIVERY.md \
  --requirement-key DEMO-1 \
  --contract .agents/quality/jira-projection-contract.json \
  --metadata-out .agents/quality/jira-projection-manifest.json \
  --out 01-delivery/Jira_Description.md
```

Validate before package readiness:

```bash
python tools/validate_jira_projection.py \
  --contract .agents/quality/jira-projection-contract.json \
  --prd 01-delivery/PRD_DELIVERY.md \
  --jira-description 01-delivery/Jira_Description.md \
  --out .agents/quality/jira-projection-report.json
```

`delivery_pipeline.py --projection-contract ...` forwards the contract to artifact quality and blocks package readiness on a failed projection check.

Apply a bounded projection-only repair into a separate shadow directory:

```bash
python tools/repair_jira_projection.py \
  --contract .agents/quality/jira-projection-contract.json \
  --prd 01-delivery/PRD_DELIVERY.md \
  --jira-description 01-delivery/Jira_Description.md \
  --overview 01-delivery/Overview.html \
  --prototype 01-delivery/Prototype.html \
  --out-dir .agents/quality/projection-repair-shadow \
  --out .agents/quality/projection-repair-report.json
```

This repair is restricted to identity metadata and derived projections. It does not rewrite functional requirements, business rules, states, permissions, or acceptance criteria.

When a Jira snapshot is supplied to the Delivery Pipeline, PRD version-history ordering is also checked in `gate` mode. The repair option `--normalize-version-history` only reorders existing version-history rows from newest to oldest; it does not edit their content.

## Human-gated repair package

A verified projection repair shadow can be converted into an immutable approval package:

```bash
python tools/build_projection_repair_package.py \
  --contract .agents/quality/jira-projection-contract.json \
  --repair-report .agents/quality/projection-repair-report.json \
  --out .agents/quality/projection-repair-package.json
```

The package is always:

```text
scope = PROJECTION_ONLY
approvalRequired = true
remoteWriteAllowed = false
nextAction = HUMAN_REVIEW
```

It also re-hashes every repaired artifact, so a modified shadow cannot be promoted silently. The package builder never calls Jira, changes Jira status, or uploads attachments.

## Routing rule

Projection-only findings use targeted revision. They must not trigger a full PRD regeneration. Full Delivery remains required for changes to business rules, states, permissions, core entities, or external boundaries.
