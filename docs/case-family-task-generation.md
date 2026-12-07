# Case Family Task Generation

`build_case_family_tasks.py` converts a normalized Case Family into three evidence-bounded task types:

- `REVIEW`: identify decision deltas, evidence boundaries and current approval status;
- `REPAIR`: map Finding/Repair history to bounded repair and rerun obligations;
- `EVALUATION`: create repeatable labels and regression checks without treating historical output as a positive final target.

The generator enforces:

1. aliases are one `CASE_FAMILY` split unit;
2. all tasks remain `PENDING_MANUAL_APPROVAL`, `trainingApproved=false` and `allowedForTraining=false`;
3. source family file hashes are bound into task provenance;
4. permanent regression rules are explicit evidence references;
5. `FAQ` source semantics, prototype state preservation, parameter limits and `Audit not run` boundaries are preserved as regressions for the BOT-34840/448 family.

Example:

```bash
python tools/build_case_family_tasks.py \
  --family /path/to/case-family-1043.normalized.json \
  --family /path/to/case-family-bot34840-448.normalized.json \
  --out-dir /path/to/output
```

This output is a task candidate package, not a training approval, production acceptance or project completion decision.
