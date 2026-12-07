# Case Family Task Audit and Manual Approval

`audit_case_family_tasks.py` is the read-only audit entry for a Case Family task package. It verifies:

1. `task-set.json` satisfies its schema;
2. every JSONL task file exists and matches its recorded SHA-256 and count;
3. every task satisfies `case-family-task.schema.json`;
4. manifest `taskIds` exactly equal the unique IDs in task files;
5. source family files still match their recorded hashes;
6. aliases and tasks remain inside one family-level validation/test split;
7. every regression rule exists and applies to its family;
8. all task-level training flags remain false;
9. `SHA256SUMS` covers the complete package without drift;
10. an optional approval ledger is hash-bound to the task set and cannot unlock training.

The command can emit a pending ledger template:

```bash
python tools/audit_case_family_tasks.py \
  --task-set outputs/case-family-tasks/task-set.json \
  --out outputs/case-family-tasks/task-audit.json \
  --emit-ledger-template outputs/case-family-tasks/approval-ledger.json \
  --strict
```

A reviewer may only mark a family `APPROVED` when:

- its sanitization status is `APPROVED`;
- reviewer, reviewed time and evidence refs are present;
- the ledger still points at the same task-set SHA and task IDs.

Approval of the task package is not approval to train. The Task Audit schema keeps `trainingEligible=false`; dataset release and training activation remain separate human-gated steps.
