# U04 Install tools and connect providers

Extend `.agents/skills/vex-setup/SKILL.md` with provider-specific steps. Start from L04 against fixture diagnostics. Accept the Gmail, Calendar, and WhatsApp paths with U01, U03, F04, I02, I03 and C04. Drive is a separately qualified slice after C03 exposes its final selection and ingestion interfaces. Read [provider coverage](../../docs/connectors/provider-coverage.md), [pilot data flows](../../docs/connectors/pilot-data-flows.md), and the individual provider specs before using a live account.

## Workflow

1. Confirm the selected vault and intended provider. Determine OS, executable location and approved pin using repo-owned provider guidance. Reuse matching installs. For missing or incompatible tools, give the exact supported install procedure and verify the resolved binary, version and required command shape afterward. Guide manual authentication or WhatsApp pairing under the intended account. Keep working paths available when another provider stops.
2. For Google, use the packaged gwscli workflow and verify Gmail and Calendar reads separately. Use default Google setup only for the documented primary-account case. For selective or non-default sources, use supported connection-file flow. Confirm mailbox/calendar, bounded window, grant and data-flow approval before the first poll.
3. For WhatsApp, use the supported wacli pin and an absolute private store outside both repositories. Verify linked account and store health, explicit chat allowlist, capture window, archive ceiling and retention plan before ingestion. Place the connection file and session state in private local storage.
4. For Drive, follow the merged C03 path. Treat metadata discovery, file selection and capture as distinct steps. Use the connection-bound scope and explicit confirmation for selection and ingestion. Use an exact file link when supported and authorized. Keep broader access and file-content capture outside this setup unless separately qualified and approved.
5. Run one bounded poll for each approved connection and report safe counts, coverage and reason, connection reference, and remaining manual action. Treat a healthy empty result separately from a failed poll. Direct the user to U06 for review. Enable schedules only as a separate operator choice.

## Acceptance

Fixture walkthroughs cover missing/wrong tool, cancelled sign-in/pairing, mismatched bound account, revoked grant, rejected collection, empty poll, partial success, and same-account resume preserving key, queue and checkpoint. Use `tests/connectors`, `tests/intake`, and `tests/cli` where behavior changes. Record sanitized operator evidence per provider and platform. Report Drive readiness independently. Keep the U04 baseline mergeable while C03 is active.

## Implementation evidence (2026-12-31)

**Delivered.** `.agents/skills/vex-setup/SKILL.md` is extended (existing content preserved) with the spec workflow: vault/provider/OS confirmation and repo-owned pin discovery reusing `vex doctor` report contract v1 (`provider_tools` names the pinned gwscli 1.0.6.1026726559 and wacli 0.25.1 with expected vs installed versions); reuse of matching installs; exact install procedure plus post-install binary/version/command-shape verification; manual auth and operator-led WhatsApp pairing under the intended account; working paths kept available when another provider stops. Google: packaged gwscli workflow, Gmail and Calendar verified through separate bounded polls with separate read grants, default setup only for the documented primary-account case, connection-file flow for selective/non-default sources, and mailbox/calendar + bounded window + grant + data-flow confirmation before the first poll. WhatsApp: supported wacli pin, absolute private store outside both repositories, linked-account and store health, explicit chat allowlist, capture window (capped at 30 days), bounded sync archive ceiling, retention plan, and connection file/session state in private local storage. Drive: the merged C03 path with metadata discovery, selection, and capture as distinct confirmed steps (`drive-search`/`drive-link` with `--confirm-selection`/`--confirm-ingestion`), connection-bound `drive.file` scope, and broader access/content capture outside setup unless separately qualified. One bounded poll per approved connection reports safe counts, coverage and reason, connection reference, and remaining manual action; healthy-empty (exit 0, `ready`, zero accepted) is distinct from a failed poll (exit 1, `provider_poll_failed`); the skill directs the user to U06 for review; schedules only as a separate operator choice (`intake schedule enable`). The frontmatter description is quoted so it parses as YAML.

**CLI changes (`src/vex/cli/main.py`, dispatch only — no parser changes).** Report for orchestrator sequencing:

- Connection-file Google polls now verify the active session mailbox and read grant against the connection before the first poll: missing `account_ref` on a Gmail connection is `invalid_input`; a cancelled sign-in is `google_account_unknown`; a missing grant is `google_read_scope_missing`; a mismatched account is `account_binding_changed` (exit 5). This mirrors the existing `--provider` default-path check and reuses `active_google_account`.
- WhatsApp polls now verify linked account and store health via one read-only `wacli doctor` before any content read: `wacli_pairing_required` (cancelled/incomplete pairing or auth denial), `wacli_session_revoked`, `whatsapp_store_unavailable`, and `account_binding_changed` (exit 5) when `linked_jid` differs from the bound `account_ref`. A cancelled pairing leaves the connection authorized and uncheckpointed, so re-pairing and repolling recover without a re-enable path.
- The Calendar branch now maps a missing gwscli to `gwscli_unavailable` instead of an unhandled `ValueError`; all `gwscli_unavailable`/`wacli_unavailable` sites in the poll path exit 1 (L04 table: unavailable dependency), aligning with the setup path.
- Two existing fixture tests were updated with one-line session fixtures because the connection-file polls now exercise the session check: `tests/triage/test_intake_poll_cli.py` and `tests/connectors/test_google_drive.py` (`test_intake_poll_cli_accepts_a_drive_selection`).

**Fixture walkthroughs (`tests/cli/test_u04_provider_setup.py`, 11 credential-free tests; no live accounts, no network, injected Keychain/session/wacli adapters).** Acceptance mapping:

| Spec item | Evidence |
| --- | --- |
| Missing/wrong tool | `test_missing_and_wrong_tools_are_reported_and_block_setup`: injected doctor probes yield `tools_missing` (expected pin vs installed None) and `tools_version_mismatch`, then `tools_ok` at the pin; setup and WhatsApp poll report `gwscli_unavailable`/`wacli_unavailable` exit 1. |
| Cancelled sign-in/pairing | `test_cancelled_signin_and_pairing_fail_safely`: Google sign-in cancelled → `google_account_unknown` with nothing half-configured, then recovery by completing sign-in; WhatsApp pairing cancelled → `wacli_pairing_required` with no sync/anchor/content reads and the connection not bricked, then healthy-empty bootstrap recovery after pairing. |
| Mismatched bound account | `test_mismatched_bound_account_is_refused`: setup rerun under another account → `account_binding_changed`; default Google poll → exit 5; selective connection-file poll → exit 5; WhatsApp `linked_jid` mismatch → exit 5 with zero content reads. |
| Revoked grant | `test_revoked_read_grant_stops_affected_provider`: missing Gmail grant blocks setup (`google_read_scope_missing`); missing Drive grant blocks the Drive default poll; mid-poll authorization denial pauses only that connection (`unauthorized`, `health=unauthorized`, checkpoint cleared) while the other provider keeps its working path; no account email or grant text in output. |
| Rejected collection | `test_rejected_collection_is_not_polled`: Calendar without a matching allowlisted ID → exit 2; Gmail without the explicitly authorized `account_ref` → exit 2. |
| Empty poll | `test_healthy_empty_poll_is_distinct_from_failed_poll`: terminal empty page → exit 0, `ready`, 0 accepted; protocol error → exit 1 `provider_poll_failed`. |
| Partial success | `test_partial_success_keeps_the_working_provider_path` (one provider stops; the other's capture, queue entry and checkpoint survive) and `test_partial_page_commits_before_failure_and_replay_resumes` (a page committed before a mid-poll failure is durable; replay adds no duplicates). |
| Same-account resume | `test_same_account_resume_preserves_key_queue_and_checkpoint`: rerunning setup under the same account preserves vault identity, consults and preserves the Keychain key, and leaves the queue and checkpoint untouched. |
| Drive readiness | `test_drive_readiness_requires_selection_and_binds_connection`: polling without a saved Picker selection is refused with a safe code; a connection-file poll carries the explicit selection, saves it privately outside the vault and Git, and keeps the selection out of output. Reported independently of the C03 suites. |
| Skill contract | `test_setup_skill_frontmatter_and_workflow_anchors`: the skill frontmatter parses as YAML and keeps the provider workflow anchors. |

**Commands and results (isolated worktree on f733bc8, Python 3.12, uv):**

- `uv run --locked pytest tests/cli/test_u04_provider_setup.py` — 11 passed.
- `uv run --locked pytest tests/cli tests/triage tests/connectors tests/intake` — 287 passed.
- `uv run --locked pytest tests/cli` — 63 passed (52 pre-existing + 11 new).
- `uv run --locked ruff check src tests` — all checks passed.
- Full repository suite, lock check, and build run on the integrated branch (orchestrator).

**Sanitized operator evidence placeholders.** Live qualification stays with the authorized operator; record per provider/platform:

- Gmail (macOS, pinned gwscli): session account binding confirmed; `gmail.messages.readonly` grant verified; one bounded poll with safe counts, coverage reason, and no mailbox text in diagnostics. `[pending operator evidence]`
- Calendar (macOS, pinned gwscli): selected calendar ID allowlisted; `calendar.events.readonly` grant verified; one bounded poll; DLP refusal observed as partial coverage where it occurs. `[pending operator evidence]`
- WhatsApp (macOS, pinned wacli 0.25.1): paired under the intended account; store health and `linked_jid` binding verified; allowlist, capture window, archive ceiling, and retention plan confirmed; one bounded poll. `[pending operator evidence]`
- Drive (macOS, pinned gwscli): selection, capture confirmations, and exact file link exercised on the qualified C03 trial account; remaining C03 live criteria tracked there. `[pending operator evidence]`

**Drive readiness.** The merged C03 path is usable from this setup: Picker-selected IDs under `drive.file`, discovery/selection/capture as distinct confirmed steps, exact file link when supported and authorized, private selection sidecar, and bounded content trial only for separately approved files. C03 remains In progress with its live criteria (Picker consent UI recording, edit/replay on a real file, access removal/restore, temporary-file cleanup, one exact Meet/Drive match); U04 claims no Drive live acceptance from fixtures. Broader Drive access and durable content capture stay outside this setup unless separately qualified and approved.

**Open criteria / missing interfaces.**

- Re-enabling a paused connection: once a connection is marked unauthorized (mid-poll authorization denial) or revoked, no supported interface re-enables it — `configure` and `configure_default` keep `authorized=0`, and `run_poll` reports `poll_lease_busy`/`unauthorized`. File a change against I01 (re-enable on explicit reconfiguration with a matching account, or an explicit reauthorize command) rather than implementing it here. The WhatsApp pairing-cancel path is unaffected because the new CLI precheck fails before I01 marks anything.
- Live account qualification for every provider stays with the authorized operator (G02/G03 gates); this package claims fixture and CLI wiring evidence only.

