# Real Case Replay

`tools/replay_real_case.py` replays a declared repair package through the
mainline orchestrator. It is intentionally input-strict: it never invents a
Finding, human decision, patch or reverify result.

## Manifest

```json
{
  "schemaVersion": 1,
  "caseId": "ZY20260119-1043",
  "workflowId": "WF-REAL-1043",
  "requirementName": "Real 1043 Replay",
  "revision": "r44",
  "toStage": "DELIVERY_REVIEW",
  "rulePackId": "RP-REAL",
  "rulePackHash": "<sha256>",
  "artifacts": [{"kind": "PRD", "path": "PRD.md"}],
  "findingsPath": "findings.json",
  "decisionsPath": "decisions.jsonl",
  "patchesPath": "patches.jsonl",
  "reverifyPath": "reverify.json"
}
```

Paths may be absolute or relative to the manifest directory. The artifact
records are hashed before replay.

## Flow

```text
orchestrate init
→ build delivery handoff
→ register handoff
→ record real Findings
→ record real human Decisions
→ record real Patch records
→ orchestrate reentry
```

`reentry` rejects the replay when:

- the handoff revision does not match the requested revision;
- an artifact is missing or its hash differs;
- a requested Finding is not closed by the reverify report;
- reverify introduces a new blocking Finding;
- the active evidence bundle is missing.

## Output

The replay writes `.agents/reviews/real-case-replay.json` by default. A PASS
means the mainline accepted the revision, not that the candidate has passed an
external organization gate. The evidence bundle still needs:

- Final Gate with `--require-evidence`;
- independent evidence review;
- real external-check binding before any release claim.

The replay harness is therefore the bridge between real case data and the
evidence/reentry chain; it does not replace the real case itself.
