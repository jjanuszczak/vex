# U08 Run daily intake and recover failures

Extend `.agents/skills/vex-daily-operations/SKILL.md` with a focused intake routine. Own the daily intake section and its examples. Start against O02. Accept with U03, U05, U06 and U07. Use the doctor contract, [intake commands](../../docs/cli.md), and [O02](o02-intake-health-scheduling.md). U09 owns the separate relationship handoff section. The orchestrator merges both skill changes.

## Workflow

1. Resolve vault, operator, time zone and designated connections. Read `intake health`, `intake schedule show`, `intake review`, and optionally `brief daily`. Summarize provider coverage, last known success, waiting decisions, oldest items and expiring evidence where reported. Identify the few items requiring action first and link to U06 for review and U05 for retrieval.
2. Treat backoff as a wait with the available reason, revocation as operator reauthorization, policy holds as review, and stale or interrupted runs as diagnosis. Use U03 for missing dependency or index issues and U07 for runner ownership. Distinguish a healthy empty run from a missed run.
3. When the operator authorized a due run or a bounded catch-up, run the installed schedule or catch-up command for that mode. `run-schedule` may run all due enabled connections, so explain that scope before invoking it. Honor configured budgets, backoff and leases. Recheck health and queue state and return safe counts and remaining decisions. Leave cursor resets and manual takeovers to their explicit workflows.
4. The read-only brief uses available local metadata and citations. Keep protected evidence on the authorized device. Record scheduled operating-system triggers only as a documented optional setup using the installed runner.

## Acceptance

Exercise healthy/empty, overdue, backoff, revoked, expiring evidence, overlapping triggers, partial page and safe resume. Verify that read-only mode makes no provider calls or approval writes and that authorized recovery continues from the durable checkpoint. Run `tests/intake` and relevant `tests/operations` when behavior changes. Record one sanitized operator recovery walkthrough.

## Implementation evidence (2027-01-01)

Added a marker-delimited `Daily intake (U08)` section to `.agents/skills/vex-daily-operations/SKILL.md`, appended after the U09 relationship-handoff block (U09's delimited section is unchanged; the orchestrator merges the shared file). The section covers the four workflow items: a read-only survey via `intake health`, `intake schedule show`, `intake review`, and the optional `brief daily`, summarizing provider coverage, last known success, waiting decisions, oldest items, and expiring evidence where reported, with action-first routing to U06 for review and U05 for retrieval; state routing (backoff = wait with the available reason, revocation = operator reauthorization, policy holds = review, stale/interrupted runs = U03 diagnosis, runner ownership = U07, healthy-empty distinct from a missed run); authorized runs explaining the `run-schedule` all-due-enabled-connections scope before invocation, honoring budgets, backoff, and leases, rechecking health and queue state, returning safe counts and remaining decisions, and leaving cursor resets and manual takeovers to their explicit workflows; and boundaries (read-only makes no provider calls or approval writes, the read-only brief uses local metadata and citations, protected evidence stays on the authorized device, and scheduled OS triggers are optional setup only using the installed runner). The frontmatter description remains valid quoted YAML and now names daily intake.

Added `tests/intake/test_u08_daily_intake.py` (9 credential-free tests on O02 fixtures with injected clock, fake adapter, and U07 roster/RecoveryHandoff inputs). No `src/vex/cli/main.py` parser change was needed: every workflow capability is installed (`intake health`, `intake schedule show`, `intake review`, `brief daily`, `intake run-schedule`, `intake catch-up`, `intake takeover`, `vex doctor`). No src behavior changed, so no `tests/operations` edits were required; that suite was run to confirm no regression.

Checks (repository worktree, Python 3.12, uv):

- `uv run --locked pytest tests/intake/test_u08_daily_intake.py` — 9 passed.
- `uv run --locked pytest tests/intake` — 56 passed (47 existing unaffected).
- `uv run --locked pytest tests/operations` — 72 passed (unchanged).
- `uv run --locked ruff check src tests` — all checks passed.
- Skill frontmatter YAML parse, marker balance, and U09-block preservation check — passed.

### Acceptance mapping

- **Healthy/empty:** `test_healthy_and_empty_runs_are_distinct_from_a_missed_run` — a healthy run accepts items with durable success; a healthy empty run is successful with nothing accepted and a future next attempt; a missed run reports `delayed` with a past next attempt.
- **Overdue:** `test_overdue_connection_is_reported_and_recovers_when_due` — delayed classification with an overdue next attempt; an authorized due run executes and restores healthy.
- **Backoff:** `test_backoff_waits_with_a_reason_and_retry_is_bounded` — failed with `retryable` and a next attempt; health `backoff`; no provider call inside the window; streak and backoff reset on success.
- **Revoked:** `test_revoked_connection_requires_operator_reauthorization` — stop with no unauthorized reads, health `reauthorization_required`, no cursor or private-text leakage; schedule enable and reconfigure do not re-authorize (the filed I01 re-enable gap).
- **Expiring evidence:** `test_expiring_evidence_is_reported_read_only_and_connection_scoped` — per-connection expiry counts, read-only, never text.
- **Overlapping triggers:** `test_overlapping_triggers_coalesce_without_double_capture` — coalesced through the I01 lease; no provider read and no duplicate capture.
- **Partial page and safe resume / authorized recovery from the durable checkpoint:** `test_partial_page_resumes_safely_and_authorized_recovery_continues_from_the_durable_checkpoint` — the durable queued page survives the interruption; the operator-authorized recovery run resumes from checkpoint `c1` (asserted from the adapter's recorded request checkpoint); no lost or duplicated items; safe counts and remaining decisions returned; no cursors or private text.
- **Read-only mode makes no provider calls or approval writes:** `test_readonly_daily_review_makes_no_provider_calls_or_approval_writes` — installed-CLI `intake health`, `intake schedule show`, `intake review`, and `brief daily` with intercepted provider clients, socket, and subprocess: zero provider instantiations, git-only local probes, vault tree unchanged (the brief's snapshot load touches the empty shared-checkout lock; no managed write), no receipts, review items still queued with no proposals applied, and no cursor or private text in output.
- **Runner ownership and U07 inputs:** `test_recovery_routes_runner_ownership_and_disposition_through_roster_and_handoff_inputs` — the roster resolves one designated runner; RecoveryHandoff disposition/coverage/cursor fields validate; takeover is left to the explicit I01/U07 workflow.

### Sanitized operator recovery walkthrough (placeholder)

One live operator recovery walkthrough remains a placeholder: on one authorized device, connect a supported source, drive a run into failure or interruption (or backoff), observe `intake health` reporting the state, diagnose with `vex doctor` when dependencies or the index are implicated, obtain operator authorization for the bounded recovery run, verify counts and remaining decisions from `intake health` and `intake review`, and confirm the recovered items appear without duplicates. Record sanitized timestamps, outcomes, and counts only; keep cursors, evidence paths, and private text out. Not yet captured (live provider item).

### Open criteria

- Acceptance dependencies U03, U05, U06, and U07 are all Complete; this package integrates against their published contracts (doctor report contract v1, roster/recovery handoff contract v1, the first-run review entry point, and cited source search).
- The live operator recovery walkthrough above remains open with the authorized operator.
- Revoked-connection re-enable stays a filed I01 gap (filed by U04); the daily routine routes revocation to operator reauthorization.
- Scheduled OS triggers remain optional operator setup; U08 owns no scheduler daemon.
- No `src/vex/cli/main.py` change was required; the orchestrator sequences the shared doc updates (`docs/cli.md`, `docs/skill-map.md`) proposed in the dispatch report.
