# External Adapter Parity

## Purpose

An external adapter is not proven by returning `PASS`. It is proven only when three
things hold together:

```text
identity + read-only boundary + contract + known-bad behavior
```

`tools/validate_external_adapter_parity.py` executes a corpus against a configured
adapter and emits a machine-readable report.

## Profile

Canonical schema: `external-adapter-profile.schema.json`.

A profile records:

- tool ID, version and source commit;
- execution class `EXTERNAL_REAL`, `LOCAL_FIXTURE` or `UNCONFIGURED`;
- supported gate types (`QA`, `G1`, `G2`, `G3`);
- read-only enforcement and hash-bound enforcement evidence;
- input and output schema IDs and SHA-256 hashes;
- known-bad corpus, minimum recall, maximum false-positive rate and rule-level
  comparison requirement.

## Corpus

Canonical schema: `external-parity-corpus.schema.json`.

Each case declares:

- `KNOWN_BAD` or `CONTROL_PASS`;
- a gate type;
- an input artifact;
- expected verdict;
- expected finding IDs and rule IDs;
- expected not-applicable rule IDs.

Every declared rule ID must be observed or explicitly and correctly marked not applicable.
A missing rule becomes a coverage gap.

## Execution

```bash
python tools/validate_external_adapter_parity.py \
  --adapter-config config/external-check-adapters.json \
  --adapter-id gitlab-prd-tool \
  --out-dir outputs/external-parity
```

The adapter command may use placeholders:

```text
{case}
{casePath}
{caseId}
{gateType}
{rawOutputDir}
```

Raw stdout and stderr are retained per case.

## Status

```text
CONFIGURED_AND_VERIFIED
  external real adapter passed identity, read-only, contract, known-bad,
  rule-coverage and control checks; productionEligible=true

FIXTURE_VERIFIED
  local fixture proves the harness, but productionEligible=false

UNCONFIGURED
  no enabled external command; no parity claim is allowed

FAILED
  unreachable, contract drift, identity mismatch, missed known-bad,
  false positive or rule-coverage gap

UNREACHABLE
  reserved for an enabled but unavailable external command
```

The current `gitlab-prd-tool` profile remains `UNCONFIGURED`.

## Final Gate

```bash
python tools/final_gatekeeper.py ... \
  --external-parity-report <report.json> \
  --external-parity-mode gate
```

Gate mode requires:

```text
status=CONFIGURED_AND_VERIFIED
productionEligible=true
```

Advisory mode accepts `FIXTURE_VERIFIED`, but does not make the delivery production
eligible.

## Hard Boundaries

- A local fixture cannot be reported as an external organization gate.
- A plain `PASS` without finding/rule evidence does not satisfy known-bad recall.
- A detected finding without rule-level coverage is insufficient.
- Tool identity drift invalidates the report.
- Read-only enforcement requires hash-bound evidence in production mode.
- The parity report does not replace the actual QA/G1 verdict or Submission Contract.

## Server-side Jira gate

For a server-triggered Jira gate, an `EXTERNAL_REAL` parity profile may use a
read-only evidence reader. The corpus must contain at least:

- one real known-bad run whose server verdict, finding IDs and failed rule IDs
  are observable in Jira;
- one real control-pass run from the same issue or project;
- the triggering `需求设计 -> 评审中` changelog evidence;
- explicit Jira attachment IDs used by the gate.

The reader's process exit code is not the gate verdict. A successful read of a
server `NEEDS_FIX` result exits `0` and returns `verdict=NEEDS_FIX`; adapter
execution errors remain non-zero. This prevents a valid rejection from being
misclassified as a broken adapter.
