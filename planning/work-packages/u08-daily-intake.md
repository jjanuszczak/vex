# U08 Run daily intake and recover failures

Extend `.agents/skills/vex-daily-operations/SKILL.md` with a focused intake routine. Own the daily intake section and its examples. Start against O02. Accept with U03, U05, U06 and U07. Use the doctor contract, [intake commands](../../docs/cli.md), and [O02](o02-intake-health-scheduling.md). U09 owns the separate relationship handoff section. The orchestrator merges both skill changes.

## Workflow

1. Resolve vault, operator, time zone and designated connections. Read `intake health`, `intake schedule show`, `intake review`, and optionally `brief daily`. Summarize provider coverage, last known success, waiting decisions, oldest items and expiring evidence where reported. Identify the few items requiring action first and link to U06 for review and U05 for retrieval.
2. Treat backoff as a wait with the available reason, revocation as operator reauthorization, policy holds as review, and stale or interrupted runs as diagnosis. Use U03 for missing dependency or index issues and U07 for runner ownership. Distinguish a healthy empty run from a missed run.
3. When the operator authorized a due run or a bounded catch-up, run the installed schedule or catch-up command for that mode. `run-schedule` may run all due enabled connections, so explain that scope before invoking it. Honor configured budgets, backoff and leases. Recheck health and queue state and return safe counts and remaining decisions. Leave cursor resets and manual takeovers to their explicit workflows.
4. The read-only brief uses available local metadata and citations. Keep protected evidence on the authorized device. Record scheduled operating-system triggers only as a documented optional setup using the installed runner.

## Acceptance

Exercise healthy/empty, overdue, backoff, revoked, expiring evidence, overlapping triggers, partial page and safe resume. Verify that read-only mode makes no provider calls or approval writes and that authorized recovery continues from the durable checkpoint. Run `tests/intake` and relevant `tests/operations` when behavior changes. Record one sanitized operator recovery walkthrough.
