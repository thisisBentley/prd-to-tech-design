# External Gate Adapters

The external-gate boundary accepts QA and G1 observations but never treats an
unstructured success message as a PASS. Adapters preserve source provenance,
normalize the raw result and bind the canonical verdict to candidate hashes,
Jira identity and tool version.

```text
raw QA/G1 report
→ adapt_qa_g1_gate.py
→ canonical External Gate Verdict
→ cache_external_gate.py
→ compile_submission_contract.py
```

Reference implementation:

```bash
python scripts/adapt_qa_g1_gate.py \
  --report qa-report.json \
  --target-binding target-binding-report.json \
  --out qa-verdict.json
```

The adapter input contract is `references/external-gate-report.schema.json`.
The canonical output is `references/external-gate-verdict.schema.json`.

Hard boundaries:

- only `QA` and `G1` use this adapter;
- source report ID and evidence references are retained;
- environment failures remain `ENVIRONMENT_BLOCKED`;
- PASS with a BLOCKING finding is downgraded to `NEEDS_FIX`;
- the adapter cannot approve its own output or close a submission without the
  Submission Contract gate.

## Server-triggered Jira QA/G1

Some organizations deploy the QA/G1 executor on the Jira server. The transition
`需求设计 -> 评审中` triggers the gate; the gate writes QA/G1 comments, attachment
references and status history. The local package must not recreate that decision
or write Jira state. Its only valid role is a read-only evidence reader:

```text
Jira status transition
→ server QA/G1 gate
→ Jira QA comment + G1 comment + attachments + changelog
→ jira_auto_gate_adapter.py (GET only)
→ normalized External Gate Verdict
```

`adapters/external-gates/jira_auto_gate_adapter.py` reads one issue and binds a
specific gate comment to:

- the immediately preceding `需求设计 -> 评审中` transition;
- a paired QA comment referenced by `QA 评论`;
- the server gate agent identity;
- explicit Jira attachment IDs and filenames;
- rule results, findings and the server verdict.

A PASS is never closure-eligible unless the transition and paired QA evidence are
present. Historical PASS evidence is not reusable for a newer candidate: the
Jira attachment IDs referenced by the PASS must match the current candidate. If
the candidate has changed, re-enter `需求设计` and transition to `评审中` again so
the server gate executes on the new materials. Triggering that write requires an
explicit human authorization.
