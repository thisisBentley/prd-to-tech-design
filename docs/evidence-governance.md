# Evidence Governance and Independent Review

## Policy

Evidence behavior is controlled by `config/evidence-policy.json`, validated by
`schemas/evidence-policy.schema.json`.

The policy defines:

- classification and default retention days;
- read, export and archive roles;
- deletion approval requirement;
- `trainingEligible=false`;
- sensitive-key redaction and secret-value patterns;
- sealed-only export.

A run manifest records the evidence policy ID, classification, `retentionDays`,
`retainUntil`, access role and `trainingEligible`. The policy is the default
runtime control; product-specific retention and visibility decisions must still
be recorded in the human Decision Ledger.

## Redaction

`tools/execution_evidence.py` redacts every event payload before hashing and
before writing domain projections. Redaction is recursive and covers:

- sensitive keys such as password, token, secret, credential, authorization,
  cookie and API key;
- common bearer tokens, `sk-*` keys, GitHub tokens and AWS access key shapes.

Every event carries:

```json
{
  "redaction": {"applied": true, "fieldCount": 1}
}
```

The payload hash is calculated after redaction, so raw secrets never enter the
hash chain.

## Access, Query and Export

```bash
python tools/evidence_index.py query \
  --run-root <runRoot> --role audit --finding-id F-1

python tools/evidence_index.py export \
  --run-root <runRoot> --role audit --out <exportDir>

python tools/evidence_index.py retention \
  --run-root <runRoot> --role audit
```

- `query` requires a reader role and verifies a sealed bundle before returning
  events.
- `export` requires an exporter role and a sealed bundle. It copies the indexed
  bundle and writes `evidence-export-manifest.json`.
- `retention` reports retention state and never deletes evidence.

Archiving requires the archiver role and an approval file containing a matching
run ID, approval ID, approver, timestamp and reason. The operation moves the
bundle into `.agents/evidence/archive/` and appends an archive log; it is not an
unaudited hard delete.

## External Check Binding

`tools/external_check_runner.py` executes a concrete external gate command and
stores `stdout.raw`, `stderr.raw`, command metadata, exit code and candidate
hash inside the bundle. The raw files become part of the sealed file index.
A concrete GitLab/G1/G2/G3 adapter supplies the command; the runner does not
invent an external result.

## Metrics

`tools/evidence_metrics.py` computes deterministic metrics from a sealed bundle,
including Finding closure, human decisions, repair rounds, reentry success and
external pass rate. False-positive and false-negative rates remain explicitly
unverified unless an adjudicated label set is supplied through a later extension.

## Signing

Evidence signing is configured by `config/evidence-signing-keys.json`; the
secret is read only from the configured environment variable and is never stored
in the repository or bundle.

When a signing secret is available, seal writes a signature over
`evidence-index.json`. Independent review reports are also signed. If signing is
required by policy, a missing secret or signature fails closed. Final Gate
verifies the review signature before accepting the review.

## Independent Evidence Review

`tools/independent_evidence_review.py` reads only:

- the sealed evidence bundle;
- the frozen Rule Pack;
- candidate artifact hashes.

It checks:

- bundle verification and event-chain integrity;
- reviewer, context and authority separation;
- Rule Pack hash binding;
- candidate artifact hashes;
- blocking Finding closure and absence of new blocking Findings;
- confirmed human decisions for decision-required Findings;
- patched revisions being accepted back by the mainline;
- Final Gate status;
- external-check binding.

A missing external check is `unverified`, not PASS, unless an explicit waiver is
provided. The review report has `resultAuthority=EVIDENCE_REVIEW_ONLY`,
`releaseEligible=false` and `trainingEligible=false`; it is evidence for an
independent gate, not a replacement for organization approval.

## Two-phase review and seal

Final admission uses two phases to avoid a circular dependency between
independent review and sealing:

1. **Candidate evidence**: the Final Gate records its result while the bundle is
   still `RUNNING`; the chain remains append-only and verifiable.
2. **Independent review**: the reviewer verifies the candidate chain and records
   `candidateChainRoot` plus `reviewedBundleStatus`.
3. **Final seal**: Final Gate reruns with the review report. The review must be
   PASS, come from a distinct reviewer, and bind the same current chain root.
   Only then does the bundle append `BUNDLE_SEALED` and write
   `evidence-index.json`.

`tools/final_gatekeeper.py` binds the report with:

```bash
--independent-evidence-review <report.json>
--require-independent-review
```

If the review is missing, the gate records a failed review check and leaves the
candidate bundle unsealed. If evidence changes after review, the chain root
changes and the stale review is rejected.
