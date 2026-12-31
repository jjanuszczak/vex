---
name: vex-setup
description: "Set up a personal Vex vault and connect providers: the default Google intake, selective connections, WhatsApp capture, and Drive trial files."
---

# Set up a personal Vex pilot

Use a private vault destination outside the Vex checkout. Reuse the active
supported gwscli session. Confirm the active mailbox and primary calendar
are authorized for bounded capture under the
[pilot data flow](../../../docs/connectors/pilot-data-flows.md).

On macOS, configure or resume the vault and queue:

```sh
uv run --locked vex setup PATH --use-default-google
uv run --locked vex --vault PATH intake poll --provider gmail --page-budget 1
uv run --locked vex --vault PATH intake poll --provider google_calendar --page-budget 1
uv run --locked vex --vault PATH --json intake review
```

Rerunning setup with the same account preserves existing vault identity,
Keychain key, queue, and checkpoints. Stop the affected provider if access or
provider policy blocks a read. Preserve any successful capture from the other
provider. If the account changes, restore the bound session or use a separate
vault. Report safe reason codes and keep provider output out of diagnostics.

Use [vex-triage](../vex-triage/SKILL.md) for selected evidence, connected-model
proposals, and revision-checked approval. Verify the receipt, readable Markdown
paths, vault validation, and cited search after approval. Resume an existing
queued candidate without refetching its source.

## Confirm the vault, provider, and installation first

Before connecting anything, confirm the selected vault and the intended
provider, and determine the OS, executable location, and approved pin from the
repo-owned guidance: [provider coverage](../../../docs/connectors/provider-coverage.md),
the [gwscli live findings](../../../docs/connectors/gwscli-live-findings.md),
the [WhatsApp adapter page](../../../docs/connectors/whatsapp.md), and each
provider's work-package spec. Run the U03 diagnostic:

```sh
uv run --locked vex doctor
uv run --locked vex --vault PATH --json doctor
```

Report contract v1 lists one ordered check per component. The `provider_tools`
check names each required pinned CLI with the expected and installed versions
(`gwscli` 1.0.6.1026726559 for Gmail, Calendar, and Drive; `wacli` 0.25.1 for
WhatsApp). Reuse a matching install when the pin and command shape already
match; a completed diagnostic exits 0 even with issues, so act on
`needs_attention` results rather than the exit code.

For a missing or incompatible tool, give the exact supported install procedure
for the pinned release, then verify the resolved binary, version, and required
command shape before any connection:

```sh
gwscli --version            # must equal the pinned version
wacli --version             # must equal the pinned version
wacli --store STORE --read-only --json doctor   # success/data envelope shape
```

Discover the gwscli command schema and scopes through the packaged gwscli
skill and the official CLI guide before reads. Guide manual authentication or
WhatsApp pairing under the intended account (see the provider sections below).
Keep working paths available when another provider stops: a blocked or refused
provider pauses only its own connection.

## Google: default account or selective connections

Use the default setup above only for the documented primary-account case: the
active gwscli session is the operator's own account, and the mailbox and
primary calendar are authorized for bounded capture. Verify Gmail and Calendar
reads separately — each provider needs its own explicit read grant
(`gmail.messages.readonly` or `gmail.readonly`; `calendar.events.readonly` or
`calendar.readonly`) and its own bounded poll. Before the first poll, confirm
the mailbox or calendar ID, the bounded capture window, the read grant, and
the approved data flow in [pilot data flows](../../../docs/connectors/pilot-data-flows.md).

For selective or non-default sources, use the supported connection-file flow
instead of default setup. Write one JSON file outside both repositories
carrying the `connection` (F03 scope, with the exact `account_ref` mailbox or
`collection_ref` calendar), the `policy` (I01 `PolicyRule`), and bounded
window settings, then poll it:

```sh
uv run --locked vex --vault PATH intake poll --connection-file FILE --page-budget 1
```

The CLI verifies the active session mailbox and read grant against the
connection before polling: a cancelled sign-in reports `google_account_unknown`,
a missing grant reports `google_read_scope_missing`, and a session that is not
the bound account reports `account_binding_changed` (exit 5) instead of
reading the wrong mailbox. A cancelled sign-in leaves nothing half-configured;
complete the sign-in and rerun setup or the poll.

## WhatsApp: linked-device capture

WhatsApp uses the supported `wacli` pin (0.25.1) with a dedicated absolute
private store directory outside both the vault and the source checkout. Pair
through WhatsApp's Linked Devices screen under the intended account, with the
account owner's approval; pairing is operator-led and the Vex worker never
calls a pairing or account-management command. Before ingestion, confirm:

- Linked account and store health: the poll precheck verifies the authenticated
  session, the linked device identity against the bound `account_ref`, and the
  store. A cancelled or incomplete pairing reports `wacli_pairing_required`, a
  revoked session reports `wacli_session_revoked`, an unusable store reports
  `whatsapp_store_unavailable`, and a mismatched linked account reports
  `account_binding_changed` (exit 5). None of these reads message content.
- An explicit chat allowlist (`chat_ids`): only listed chats are read, and the
  allowlist is enforced before content reads and again per message.
- A capture window (`window_days`, capped at 30) and the bounded sync archive
  ceiling (fixed sync flags: 10000 messages, 250 MB).
- A retention plan: the F04 30-day restricted-evidence ceiling, purge on
  disconnect, and no pruning of unread allowed items.

Place the connection file and session state in private local storage: the
wacli store, session, and the connection-local identity secret (macOS Keychain)
stay outside the vault and Git, on an encrypted, access-restricted volume.

## Google Drive: the merged C03 selected-file path

Drive follows the merged C03 contract and keeps metadata discovery, file
selection, and capture as distinct steps. Use the connection-bound
`https://www.googleapis.com/auth/drive.file` scope; the session may carry
other grants, but Vex reads only selected files.

- Discovery and selection: `intake drive-search` requires explicit
  `--search-enabled` and `--search-scope`; file selection requires
  `--confirm-selection`. Only Picker-selected IDs enter the connection.
- Capture: requires explicit `--confirm-ingestion`. An exact file link is
  supported and authorized through `intake drive-link URL --connection-file
  FILE --confirm-selection --confirm-ingestion`.
- Keep broader access (broad Drive scopes, domain discovery) and file-content
  capture (the bounded `content_trial_file_ids` trial, 10 MiB ceiling) outside
  this setup unless separately qualified and approved by C03 and F04.

A Drive connection polls only after an explicit connection-file poll saves the
selection; `intake poll --provider google_drive` refuses a connection with no
saved Picker selection.

## First polls, review handoff, and schedules

Run one bounded poll for each approved connection and report safe counts,
coverage and reason, the connection reference, and the remaining manual action.
A healthy empty result (exit 0, status `ready`, zero accepted items) is
distinct from a failed poll (exit 1, `provider_poll_failed`): report the empty
window as coverage, not as an error. When one provider stops, keep the working
provider paths available and pause only the affected connection.

Direct the user to U06 (the first intake review) for review: `vex intake
review` lists queued candidates, `vex evidence open` opens one authorized
captured revision, and `vex triage`/`vex review` stage and apply the reviewed
decision. Schedules are a separate operator choice, never part of setup:
enable one only on explicit request with `vex intake schedule enable
--connection ID`, then run `vex intake run-schedule` or `intake catch-up`.