# Provided Artifact Pipeline Semantics

When `--producer-mode provided` and `--artifact-source-dir` are used, supplied artifacts are authoritative.

## PRD

If the source directory contains `PRD_DELIVERY.md`, the Pipeline must publish that exact file as the final PRD. It must not replace it with a deterministic reconstruction of the requirement narrative.

This prevents false FR/AC expansion such as turning a 23-AC PRD into hundreds of generated AC IDs, which then fail Prototype coverage.

## Candidate materialization

For `--readiness-mode gate`, the Pipeline materializes the active delivery bundle before readiness verification:

- copies `Overview.html`, `Prototype.html`, `prototype-manifest.json` to the delivery root;
- creates `requirements.json`, `Issue_Description.md`, `Gates.md` and `Workflow.md`;
- creates `candidate-seal.json` and the frozen candidate revision when no final seal exists.

Candidate materialization does not fabricate PASS results. After declarations and the candidate are available, the standard `--final-gate-mode gate` sequence now:

- recomputes all seven gates from current evidence;
- projects `Gates.md` and `Workflow.md` from those results;
- creates a shared deterministic process review envelope;
- issues a Final Seal only when every gate and projection is consistent.

Producer declarations use `--declarations-mode auto`: supplied declarations are collected when present; otherwise declarations are projected only from an `ACCEPTED` semantic review and a passing quality exit. A missing or failed gate, declaration, runtime, or projection still blocks the package; see `docs/final-gate-evidence.md`.
