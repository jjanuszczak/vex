# U07 Assign team intake ownership

Deliver `.agents/skills/vex-team-intake/SKILL.md` and a roster template in its references. Start against O02. Accept with U04 and T01. Read [intake operations](../../docs/intake.md), [T01 roles](../../docs/t01-hosted-api.md), and the installed takeover command before authoring steps.

## Roster and workflow

- Use the team's authorized admin channel for the roster. Each entry records vault ID, provider, sanitized scope label, responsible operator, designated runner label, primary reviewer, escalation contact if different, schedule mode, last verification date, and status. Keep raw account and collection IDs, credentials, config files, archives, queue and checkpoints on the authorized device. A roster entry coordinates work. Technical authority is checked separately through the provider connection, Vex grants, and hosted membership.
- For a proposed source, verify who can capture and who can see the private candidate. Default review to the authorized operator on the capture device. A remote reviewer receives the approved shareable record or narrowly scoped handoff permitted by policy. Show overlap for an already covered source and coordinate one runner before enabling a schedule. Lease/coalescing guarantees apply only within their documented state scope.
- For a planned reassignment, pause the old schedule, inspect outstanding work and the last known capture window, verify replacement access, run a bounded smoke test and verify deduplication where supported. Use existing takeover only when its prerequisites apply and the operator has approved the coverage and cursor consequences. For unavailable old device or unverified transfer, mark the gap, avoid copying secrets or queue files, and use approved bounded catch-up or escalate. Update ownership and enable the designated schedule once responsibilities and coverage are clear.

## Acceptance

Rehearse a second operator claiming the same scope, a reviewer who lacks local evidence access, an ordinary handover, and an interrupted handover. Record one designated runner, the pending work disposition and any unknown coverage. Use O02 fixture outcomes and `tests/intake` if integration changes. A shared scheduler, routing engine and monitored cross-device leases are separate platform changes. Publish roster and recovery handoff inputs for U08 and U10.

## Implementation evidence (2026-12-31)

Delivered `.agents/skills/vex-team-intake/SKILL.md` with `references/roster-template.md`, the `vex.intake.roster` contract (`ROSTER_CONTRACT_VERSION = 1`: `RosterEntry`, `RecoveryHandoff`, `validate_roster`, `validate_handoff`, `resolve_escalation_contact`), and four credential-free rehearsals in `tests/intake/test_u07_team_intake.py` built on the O02 fixtures (`FakeAdapter`, injected clock, `ScheduleStore`, `ScheduledRunner`, `connection_health`, `IntakeService.takeover`). No CLI parser change was needed; the skill uses only installed commands (`intake health`, `intake schedule show|pause|resume|enable`, `intake takeover`, `intake catch-up`, `intake run-schedule`, `intake poll`, `evidence open`).

Checks (repository root, Python 3.12, uv):

- `uv run --locked pytest tests/intake/test_u07_team_intake.py` — 4 passed.
- `uv run --locked pytest tests/intake` — 47 passed (43 existing O02/I01/evidence tests unaffected).
- `uv run --locked ruff check src tests` — clean.

### Acceptance mapping

- **Second operator claiming the same scope** (`test_second_operator_claiming_the_same_scope_records_one_designated_runner`): `validate_roster` rejects two active entries with different designated runners (`multiple_designated_runners`) and two active schedules per scope (`multiple_schedules`); the claim resolves to one designated runner with a co-runner/reviewer entry. Roster entries and handoffs forbid extra fields, so raw account IDs and credentials cannot ride along. Overlapping triggers coalesce through the existing I01 lease (`coalesced` outcome) within the documented state scope.
- **Reviewer without local evidence access** (`test_reviewer_without_local_evidence_access_defaults_to_the_capture_device_operator`): the private candidate is actor-scoped on the capture device (`actor_scope_denied` for a different actor, `evidence_unavailable` on a reviewer device with no local store); the roster defaults `primary_reviewer` to the authorized operator on the capture device and escalation defaults to the primary reviewer; health output leaks no private text, cursors, or evidence paths.
- **Ordinary handover** (`test_ordinary_handover_records_one_runner_and_a_clean_pending_disposition`): pause the old schedule (health reports `paused`, paused runs read nothing), transition the roster to exactly one active designated runner, verify replacement access, run a bounded smoke test, verify replayed revisions create no duplicate, and record the handoff (`pending_work_disposition="none"`, `coverage="verified"`, `smoke_test="passed"`, `cursor_consequence="preserved"`).
- **Interrupted handover** (`test_interrupted_handover_marks_the_gap_and_records_pending_disposition`): outstanding work past the coverage window on an unavailable device is marked `gap` with `coverage="unknown"` and `pending_work_disposition="unknown"`; secrets and queue files are not copied to the replacement device; the existing takeover quarantines expired coverage, resets the cursor, and marks reconciliation; bounded catch-up replays with no duplicate; ownership updates and the designated schedule enable once coverage is verified (`pending_work_disposition="quarantined"`, `coverage="verified"`, `cursor_consequence="reset"`). `validate_handoff` rejects verified coverage without a smoke test.

### Roster and recovery handoff inputs (U08, U10)

- `RosterEntry` (contract version 1, extra fields forbidden): `vault_id`, `provider`, `scope_label` (sanitized), `responsible_operator`, `designated_runner`, `primary_reviewer`, `escalation_contact` (optional; defaults to primary reviewer), `schedule_mode` (`none|manual|scheduled|paused`), `last_verification_date` (ISO date or null), `status` (`active|verifying|gap|retired`). U08 consumes `schedule_mode`, `status`, and the health/schedule commands; U10 consumes `responsible_operator`, `designated_runner`, `escalation_contact`, and retirement of the entry on offboarding or device replacement.
- `RecoveryHandoff` (contract version 1, extra fields forbidden): `vault_id`, `provider`, `scope_label`, `previous_owner`, `new_designated_runner`, `pending_work_disposition` (`none|drained|quarantined|escalated|unknown`), `coverage` (`verified|unknown`), `cursor_consequence` (`preserved|reset`), `quarantined_expired`, `smoke_test` (`passed|failed|not_run`), `escalation_contact`, sanitized `notes`. U08 consumes the disposition, coverage, and cursor fields for daily failure recovery; U10 consumes them for device-replacement recovery slices.

### Open criteria

- U04 is still landing; acceptance of provider-connected roster scopes depends on its provider setup evidence. The roster coordinates work; live provider verification stays with the authorized operator.
- Live scheduled observation across both Google transports, live takeover on a real unavailable device, and hosted-membership verification of the replacement operator remain operator/live criteria (T01 grants and G03 pilot).
- Shared scheduler, routing engine, and monitored cross-device leases are separate platform changes; file against their owning packages rather than building them here. Lease/coalescing guarantees apply only within a device's documented intake state scope.
- The roster contract has no CLI surface yet; exposing it through `vex` is a follow-up to sequence with the orchestrator after the C03 CLI diff settles.
