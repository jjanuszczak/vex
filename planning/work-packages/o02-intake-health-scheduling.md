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
