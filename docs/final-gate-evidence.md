# Final Gate Evidence and Projection Bindings

## Why gates are generated after candidate sealing

The candidate seal hashes the immutable content that reviewers consume. `Gates.md`
and `Workflow.md`, however, summarize gate results. If those files were fed back
into the candidate hash set after the gates ran, every result would invalidate the
candidate that produced it, creating an unclosable self-reference.

The evidence plane therefore separates two hash domains:

```text
candidate artifactHashes     PRD / Overview / Prototype / Manifest / Jira / requirements / Issue
gate projectionHashes        Gates.md / Workflow.md
```

The frozen candidate keeps the placeholder projections created at seal time.
Those bytes remain part of the candidate snapshot. The active root projections
are regenerated from the seven final gate files and are bound to the Final Seal
with `gateProjectionHashes`; they are not content artifacts and are not folded
back into `artifactHashes`.

## Standard sequence

```text
Candidate Seal
→ seven current-revision Gate Results
→ one shared process reviewRunId
→ gate projections (Gates.md / Workflow.md)
→ projection manifest
→ Final Seal
→ CONTENT / EVIDENCE / BUNDLE readiness
```

The Final Seal is created only when:

- all seven gates pass;
- every gate binds the current candidate hash set;
- all gates share one `reviewRunId`;
- the review envelope binds the same revision and candidate hashes;
- real-browser runtime evidence is bound to the current workflow, revision and run root, not merely copied from a byte-identical historical run;
- the frozen candidate has not changed;
- both projection files match the projection manifest and gate result tables;
- no blocking finding remains.

A missing or failed gate is never converted into `PASS`. A failed attempt leaves
no active `final-seal.json`.

## Commands

```bash
python3 scripts/build_gate_results_from_evidence.py \
  --bundle 01-delivery \
  --workflow-id WF-1 \
  --revision r1 \
  --m2-dir .agents/m2 \
  --semantic-review .agents/reviews/SEMANTIC-FINAL-PACKAGE-REVIEW.review.json \
  --quality-exit .agents/quality/delivery-quality-exit.json \
  --declarations-validation 01-delivery/.delivery/obligation-declarations-validation.json

python3 scripts/build_gate_projections.py \
  --bundle 01-delivery \
  --revision r1

python3 scripts/build_final_seal.py \
  --bundle 01-delivery \
  --revision r1
```

`delivery_pipeline.py` runs this sequence in `--final-gate-mode gate` when
`--readiness-mode gate` is active. `--final-gate-mode advisory` records gates and
projections without issuing a Final Seal. `--declarations-mode auto` uses
supplied declarations when present and otherwise projects declarations only
from accepted semantic plus passing quality evidence.

## Production boundary

A clean environment failure, most notably a browser that cannot launch, remains
`ENVIRONMENT_BLOCKED`. The pipeline does not substitute DOM parsing, a static
report, or a historical runtime artifact for `REAL_BROWSER` evidence.
