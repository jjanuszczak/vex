# U09 Hand off a relationship

Extend `.agents/skills/vex-daily-operations/SKILL.md` with a separate relationship handoff section. Start from O01 and accept with K01 and U02. Use [K01](k01-relationship-briefs-cited-answers.md), [O01](o01-daily-crm-operations.md), and the [CLI reference](../../docs/cli.md). The orchestrator merges the daily intake section from U08 separately.

## Workflow

1. Resolve the selected vault, relationship ID, current owner, incoming owner and requested scope. Clarify ambiguous names and verify the incoming owner's access separately. Use `vex brief relationship`, `vex ops tasks` and relevant CRM records on a declared snapshot where supported. Return a cited packet with recent verified change, live pursuits, open and waiting commitments, due dates, next action, and coverage gaps.
2. If the user asks to transfer ownership, run `vex ops transfer-preview`, which previews the outgoing owner's records. Filter the preview to the requested relationship and show exactly which record and task IDs will transfer. Leave unrelated and unresolved dependencies visible for a decision. If the installed contract cannot express the selected scope, report the blocking change to O01 before attempting transfer.
3. On approval, submit only the selected IDs with the reviewed snapshot fingerprint and a stable operation ID through the supported O01 transfer apply path. A stale preview requires refreshed citations/diff and renewed approval. Verify resulting owners and open commitments. Use U02 when shared publication was requested. Treat permissions, commercial stages and ownership as separate actions.

## Acceptance

Use synthetic records with two relationships under one owner, unrelated tasks, ambiguous identity, an expired preview and an absent incoming owner grant. Prove the approved relationship subset transfers, retains dates and commitments, and can be retrieved from a second authorized clone after publication. Run `tests/operations` and `tests/context` for changed behavior. Supply U10 with the packet and receipt for outstanding responsibilities.
