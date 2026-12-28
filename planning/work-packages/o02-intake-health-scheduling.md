# O02 Intake health and scheduling

Planned. Start after G02. Accept after I01, I02 and I03. Use the existing account-bound local runner to give the operator a daily health view and a bounded, explicitly enabled poll schedule. I01 owns durable capture, leases, retention and cursor changes. Adapters own provider limits and errors. K03 consumes the measurements. Apply the same interface to additional providers after their own qualification.

## Health and operations

Return one health result per authorized connection. Include provider, safe connection label, permitted collection scopes, last attempt and durable success, next planned attempt, current health reason, actionable queue counts, oldest item age and evidence nearing expiry. Add index lag only when read safely from L03. Distinguish never run, healthy, delayed, backoff, empty, reauthorization required and policy hold. Keep opaque cursor and restricted evidence references out of health logs and notifications. The operator can select an authorized item for I05 review. Expiry reminders never extend retention.

Document inspect, pause/resume, bounded catch-up, and credential recovery through existing commands. On account mismatch, revoked grants or a provider refusal, stop that connection and require its supported recovery. Lease takeover remains an explicit I01 operation with coverage review. A deferred item follows its original retention and disposition.

## Scheduling and telemetry

Persist per-connection schedule, maximum pages and time, lookback limits, and backoff policy outside the vault. Check local authorization and bound each run before invoking I01. Coalesce overlapping triggers through the existing lease. Keep pending and captured items durable before advancing a checkpoint. Retry transient failures with bounded backoff and jitter. Prevent failed connections from blocking unrelated ones. After sleep, restart or outage resume the checkpoint and bounded coverage plan. Surface a coverage gap if the backlog exceeds policy. Use an injected clock, scheduler, credential resolver and provider boundary in tests.

Capture sanitized timestamps for source availability when known, durable queue acceptance, decision and index publication. Retain aggregate metrics or safe run IDs under the configured policy. Feed the accepted window and denominators to K03. A healthy schedule can support a timely-coverage measurement. A heartbeat alone establishes runner availability.

## Acceptance

- Install a local operator schedule using existing read grants. Show a paused connection, clean resume, overlap, bounded catch-up, rate-limit backoff and an expired or revoked connection without cursor or private text leakage.
- Reopen state during a partial page and replay after interrupted polling. Verify no lost or duplicate results, no unauthorized reads, and expected purge behavior.
- Run an approved scheduled observation across both Google transports. Document cadence, observed lag, coverage limits and recovery, then give K03 a sanitized scorecard input. Keep provider credentials and live data out of routine tests.

## Implementation evidence

O02 shipped as `src/vex/intake/scheduling.py` (versioned `SCHEDULING_CONTRACT_VERSION = 1`, `ScheduleConfig`, `ScheduleStore`, `ScheduledRunner`, `connection_health`, `scorecard_input`) plus `EvidenceStore.count_expiring()` and new `vex intake health`, `vex intake schedule show|enable|pause|resume`, `vex intake run-schedule`, and `vex intake catch-up` CLI commands. Schedules persist in `schedules.sqlite3` next to the intake state, outside the vault. Scheduled runs reuse I01's `run_poll`/`accept_batch` (leases, durable checkpoint advance, receipts); no second implementation of capture, lease, or cursor rules was added.

Checks (repository root, Python 3.12, uv): `uv lock --check`, `uv run --locked ruff check src tests`, `uv run --locked pytest` (455 passed; 13 focused in `tests/intake/test_o02_scheduling.py`), `uv build`. Focus command: `uv run --locked pytest tests/intake/test_o02_scheduling.py`.

### Operator schedule, pause/resume, overlap, catch-up, backoff, revocation (acceptance item 1)

`test_schedule_must_be_explicitly_enabled_and_pause_resume_is_clean`: no schedule means nothing runs; a created-but-unenabled schedule stays disabled; explicit enable runs the first bounded poll; pause skips provider reads; resume after the interval is clean. `test_overlapping_triggers_coalesce_through_the_existing_lease` returns `coalesced` when the I01 lease is held. `test_catch_up_is_bounded_and_stops_at_a_terminal_page` caps pages and stops early at a terminal page. `test_rate_limit_backoff_grows_with_injected_jitter_and_resets_on_success` verifies 30s → 60s growth under an injected jitter, the cap, and reset on success; transient failures leave the schedule cadence clock untouched so backoff, not the interval, governs retries. `test_revoked_connection_requires_reauthorization_and_health_leaks_nothing_private` shows a revoked connection stops, requires reauthorization, and the health JSON contains no cursor token or private text. `test_a_failed_connection_does_not_block_unrelated_connections` isolates failures per connection. `test_credential_resolver_blocks_unauthorized_reads` checks account binding before any provider read.

### Partial page, replay, and durability (acceptance item 2)

`test_partial_page_replay_neither_loses_nor_duplicates`: an interrupted poll after one accepted page leaves queued work durable; replay resumes from the durable checkpoint with no lost or duplicated items and no checkpoint advance before durable acceptance. Health classification (`test_health_classifies_every_operator_state`) covers never run, healthy, delayed, backoff, empty, reauthorization required, policy hold, and paused, with optional index lag read safely from L03. Evidence expiry counting (`test_evidence_expiry_counts_are_read_only_and_connection_scoped`) is read-only, connection-scoped, and never returns text.

### Both Google transports and K03 handoff (acceptance item 3)

`test_scheduled_observation_covers_both_google_transports` runs a scheduled observation across configured Gmail and Google Calendar connections with credential-free fake adapters and checks that neither transport leaks cursors or text. `test_scorecard_input_is_a_sanitized_aggregate` verifies the K03 input carries run IDs, outcomes, counts, and denominators only — no cursors, evidence text, or credentials. `docs/intake.md` and `docs/cli.md` document cadence, health reasons, pause/resume, catch-up, and recovery; `docs/k03-g03-handoff.md` records timely coverage as partially closed.

### Open items

- The live scheduled observation across both Google transports (real gwscli accounts, observed cadence and lag) remains an operator item; credential-free tests exercise the same interface with fake adapters.
- Coverage-gap surfacing uses a 24-hour threshold on actionable backlog; policy-tunable thresholds per connection are a follow-up if the pilot shows they are needed.
- Lease takeover stays an explicit I01 operation; O02 does not add its own takeover path.
