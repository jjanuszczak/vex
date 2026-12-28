# C04 WhatsApp ingestion with wacli

Start after F03. Accept after F01, I01, I04 and F04. Capture eligible messages and their explicit reply links from selected WhatsApp conversations through a local linked-device archive. History coverage is best effort and depends on what the linked device receives and the archive retains.

## Ownership and authorization

Own `src/vex/connectors/whatsapp/`, `tests/connectors/test_whatsapp.py` and sanitized fixtures under `tests/fixtures/connectors/whatsapp/`. Inject a sync supervisor, read client and clock around the F03 adapter. I01 owns queue and checkpoint durability. I04 owns reply correlation. Use the crm-logic [WhatsApp ingestion workflow](/Users/johnjanuszczak/Projects/crm-logic/.agents/skills/crm-ingest-gws/SKILL.md) as precedent for bounded sync and retention. Use wacli's own journal as the primary incremental cursor.

Use a dedicated pilot account and store with a reviewed linked-device policy, account owner consent, and explicit chat consent. `wacli` is an unofficial WhatsApp Web protocol client. Pair in an operator-led setup outside the ingestion wrapper. Verify the account and connected store before enabling recurring capture. The linked-device sync can archive messages outside the selected chats. F04 approval must cover this wider local collection, including any initial pairing history. Use a synthetic-only account or manual capture if the approved archive boundary cannot accommodate it. Enforce the allowlist before content reads and again against each returned message. Use full canonical JIDs and exact account/store binding. [wacli overview](https://wacli.sh/)

## Commands and execution boundary

Pin `wacli 0.25.1` as the initial qualification target. Local help confirmed the listed sync, list, show and change commands. Check the release artifact's provenance, JSON schema, journal retention and error behavior before approving the pin. Use the configured absolute binary and a private store outside Git. Build arguments directly and capture bounded stdout and stderr. Expose only these actions. [wacli v0.25.1](https://github.com/openclaw/wacli/releases/tag/v0.25.1) · [Sync docs](https://wacli.sh/sync.html) · [Message docs](https://wacli.sh/messages.html)

| Role | Allowed command shape |
| --- | --- |
| Health | `wacli --store STORE --read-only --json doctor`, with flags verified against the pin |
| Sync | `wacli --store STORE sync --once --idle-exit 20s --presence-mode quiet --max-messages 10000 --max-db-size 250MB`, with a 120-second subprocess deadline as the trial starting budget |
| Bootstrap anchor | `wacli --store STORE --read-only --json messages changes --checkpoint` |
| Scoped history | `wacli --store STORE --read-only --json messages list --chat JID --asc --limit N`, with a fixed bootstrapping date window and continuation via `--cursor` |
| Incremental scan | `wacli --store STORE --read-only --json messages changes --since TOKEN --limit N` |
| Scoped current read | `wacli --store STORE --read-only --json messages show --chat JID --id MSG_ID` |

Serialize sync and extraction per store, including pages of a bootstrapping traversal. Release the lock on deadline, and report incomplete or stale sync separately from the latest message time. Resume with another bounded run. Enable neither media download nor webhooks. Enforce the scan cap, on-disk quota and reserve space for the session store, WAL and logs. Allow only the fixed supervisor sync operation to write the archive. Exclude provider mutation commands, pairing, follow mode, account management, unrestricted chat reads and a general shell from the worker. Keep the session out of agent reach.

## Bootstrap, incremental reads and reset

1. Run health checks and one bounded sync. Record an archive journal checkpoint before scanning selected chat histories. Freeze the trial window (proposed maximum 30 days on bootstrap), chat ordering and store identity. Carry the anchor, selected-chat position and list cursor in the Vex checkpoint. Honor the runner limit and cap pages even if payloads are sparse.
2. On completing history pages, drain the local changes journal from the anchor. Validate store ID, progress and page shape. It is an archive-wide, payload-free stream. Discard entries for other JIDs in memory before any message lookup. For an allowed upsert read current state by chat and ID. If several entries in a page refer to one message, resolve current state once. A vanished row between read and lookup requires reconciliation with the journal before advancing past it. The cursor uses archive sequence, so a late message with an old timestamp remains eligible inside the configured capture window. Mark archive gaps as partial.
3. Scope the checkpoint to vault, connection, store, adapter version and selection version. Persist each normalized page and proposed checkpoint together through I01, including an empty filtered page with valid progress. A transient sync/read error, malformed reply, store mismatch or stuck cursor cannot commit progress for the affected page.
4. On cursor expiration, store replacement or selection change, return `CursorExpired`. Restart from a fresh anchor and bounded allowlisted scan. An invalidated list cursor restarts history from the beginning of that frozen scan with its anchor still in force. If the journal expired during recovery, report the unrecoverable gap and run a new bounded baseline. Replayed pages are safe through I01. The journal describes local changes, not complete provider history. [wacli message pagination and journal](https://wacli.sh/messages.html)
5. Keep deletions disabled in the initial descriptor. Local pruning, missing rows, journal hard purge and remote tombstones are distinct outcomes. Route confirmed remote revocation and identity moves to review with sanitized codes. For phone JID/LID moves, stop automatic ingestion of the affected identities until verified alias continuity and selection consent are reconciled. Avoid creating a second canonical record on a move. Enable edit capability only after proving meaningful changes and current revision ordering end to end. Unordered edits remain in review. Skip direct SQLite extraction for this pin. Any fallback to read-only SQLite needs a separately qualified schema and cursor that handles late entries and archive replacement.

## Mapping and retention

| Field | Mapping |
| --- | --- |
| Source and object ID | `chat_message`, provider `whatsapp`, object kind `message`. Use an unambiguous pair of scoped conversation reference and native message ID. Store one record per eligible message. |
| Conversation and sender | Derive stable opaque refs from the verified chat JID and sender account ID with a connection-local secret. Persist the secret in OS-backed storage so state recovery preserves identity. Use the authenticated self identity for outgoing messages when the sender field is absent and the pin proves the row is outgoing. |
| Timestamp and revision | Use the original message time in aware UTC. Use the trusted provider edit time if exposed and validated. Otherwise compare stable normalized fields and let I01 hold ambiguous revisions. Store sequence orders archive reads. It is distinct from a provider revision. |
| Reply and thread | Map the native quoted message ID, when verified in the pinned schema, to the exact parent object ID using the same conversation reference. Keep a missing parent's ID so I04 can link it later. Withhold out-of-chat references and leave `thread_ref` unset. Drop quoted body and sender display names. |
| Payload | Capture eligible direct/group message metadata. Exclude service events, statuses, call logs and ephemeral or view-once payloads. Require verified classification or exclude the affected message mode. Keep media bytes and free text outside F03, diagnostics, Markdown and search. |

Keep the linked device's session and broad raw archive on an encrypted, access-restricted local volume with backups governed by F04. Make the archive ceiling and deletion procedure part of live qualification. Verify the F04 30-day raw evidence ceiling after successful intake and agree an expiry for failed and out-of-scope items. A full archive that cannot be cleaned safely blocks further live sync. Never prune unread allowed items or advance the checkpoint based on prune time. Perform any approved cleanup in a separate maintenance path after affected items are processed, with a fixture proving cursor continuity or an explicit rescan. Report retention pressure and pause sync when safe cleanup is unavailable. Unpair, remove session/archive and clear queued work/checkpoints on disconnect under F04.

## Acceptance evidence

- Fixture tests exercise fixed command arguments, denied JIDs, store mismatch, mixed-chat journal pages, same timestamp paging, an older timestamp arriving later, parent arriving after reply, repeated delivery, uncertain edit ordering, local cleanup versus remote revocation, identity move, malformed JSON, timeout and archive cap. Inject a queue commit failure to prove replay. Test credential-free I04 correlation and two unrelated reply chains in one chat.
- Live qualification uses approved test conversations and the exact binary pin. Verify account identity, archive collection during pairing and sync, a sent and received message, a late message, an explicit reply, retention, bounded sync and replay after restarting Vex. Check logs, Git and index for leakage and record the coverage limits. When policy or coverage fails, release only the approved manual selected-message capture or fixture path. The official Cloud API/coexistence branch remains a separate business mode under F04.
- Run `uv run --locked pytest tests/connectors/test_whatsapp.py tests/source_contract` and the shared intake/correlation integration tests. Record mode and results in the tracker and [pilot data flows](../../docs/connectors/pilot-data-flows.md).

## Implementation evidence

**Shipped (C04):** `src/vex/connectors/whatsapp/` — a read-only `WacliClient` protocol, a subprocess `wacli` transport pinned at 0.25.1 (fixed argv, absolute private store, bounded stdout, single bounded sync), a `SyncSupervisor` that owns the one archive write and serializes it per store, an `IdentityMapper` with a Keychain-held connection-local secret, a metadata-only message mapper, and a `WhatsAppAdapter` bootstrap/incremental state machine. CLI wiring: `intake poll --connection-file` accepts a WhatsApp connection (explicit `chat_ids` allowlist, absolute private `store_dir`, `account_ref` as the owner JID), validates the allowlist before any read, saves the provider config for scheduled runs, and maps protocol/store errors to safe reason codes; the schedule adapter factory and credential resolver (`wacli doctor` health) support WhatsApp. 30 credential-free tests and 8 fixtures.

**Checks:** `uv lock --check` resolved; `uv run --locked ruff check src tests` clean; focused `uv run --locked pytest tests/connectors/test_whatsapp.py tests/source_contract tests/intake tests/correlation tests/integration` → **121 passed**; full suite and `uv build` run at the package gate.

**Acceptance evidence (fixture tests, all credential-free):** fixed command arguments; denied JIDs filtered before lookup and re-checked per message; store mismatch and selection change return `CursorExpired` and restart; mixed-chat journal pages and same-timestamp paging; an older timestamp arriving later stays eligible (archive-sequence cursor); a parent arriving after its reply is linked by I04; repeated delivery and replay after a queue-commit failure are idempotent through I01; uncertain edit ordering under one revision is held for review; local cleanup versus remote revocation are distinct; an identity move stops auto-ingestion and routes to review; malformed JSON, timeout, and archive caps fail closed; I04 correlation with two unrelated reply chains in one chat. Synthetic fixtures never contain the raw-text canary, and the adapter never writes text to the queue.

**Open items:**
- Live qualification against approved test conversations and the exact `wacli 0.25.1` pin (account identity, a sent and received message, a late message, an explicit reply, retention, bounded sync, replay after restart) is pending the operator session; the fixture suite does not establish it.
- The pin exposes no trusted provider edit revision, so an ambiguous edit under one revision is held for human review rather than guessed.
- Ephemeral and view-once classification is limited to what the pin exposes; unverifiable payload modes are excluded.
- Identity move and alias continuity across a linked-device session are bounded by the archive journal; a confirmed remote tombstone and a local prune are distinct and the former requires review.
- Live scheduled observation across the real store (cadence, journal lag, backoff) remains an operator item.
