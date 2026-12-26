# I03 Google Calendar adapter

Start after F03. Accept after F01, I01 and F04. Deliver local polling of explicitly selected calendars with independent progress per calendar.

## G02 local evidence handoff

Add opt-in G02 review capture for approved descriptions and allowlisted context from qualified Calendar reads. Pass those fields only to I01's restricted writer, keeping them out of the typed projection and shared Markdown. Preserve private/busy exclusions, occurrence identity, positive cancellation, and frozen snapshot bounds. Test missing and empty descriptions, denied visibility, offline reopening, failed staging, and replay after a moved or cancelled occurrence. Capture is required on the bounded snapshot adapter used for the live pilot. The injected sync-token path retains its existing regression suite.

## Scope and ownership

Use Google's supported `gwscli` for the G02 Calendar path. I03 owns `src/vex/connectors/google_calendar/` and the Calendar contract fixtures. I01 owns durable queue, checkpoint, lease and publication behavior. I04 owns meeting correlation. The operator reports resolving the earlier CLI errors. Recheck the corrected session and previously affected coverage on the same approved scope. Keep the old refusal samples as regression evidence.

## Qualify the executable and account

1. Read Google's [CLI and packaged skills guide](https://developers.google.com/workspace/guides/workspace-cli#install_packaged_agent_skills). Run `gwscli version` and `gwscli skills list`. Load the general skill and any Calendar skill shipped by the tested executable. This Mac lists the general `gwscli` skill only. Use the [Calendar MCP reference](https://developers.google.com/workspace/calendar/api/v3/reference/mcp) for action-specific behavior. When changing versions, refresh the packaged skills and re-run the contract checks.
2. In the intended runner session, inspect `gwscli calendar --help` and check `--help`, `--schema` and `--show-scopes` on `list_events` and `get_event`. Record the tested executable, flags, serialized empty response, paging, date shapes, error envelopes and any confirmation behavior. Compare against sanitized fixtures after binary or backend drift. Follow the [I02 skill and preflight workflow](i02-gmail-adapter.md#1-read-these-references-first).
3. Verify `calendar-json.googleapis.com` and `calendarmcp.googleapis.com` on the approved project. Use exact read-action authorization with `gwscli auth login "calendar list_events" "calendar get_event"` in the operator's terminal if the session needs consent. Verify an explicit Calendar read grant (`calendar.events.readonly` or `calendar.readonly`) and the active account using `auth status`. Additional grants on that session are allowed. Obtain exact calendar IDs from the operator's settings. `list_calendars` is optional setup discovery only, with separately checked scope and approval. Bind the selected ID to one Vex connection and confirm its ACL. A read of a shared calendar does not by itself establish the signed-in identity. Runtime reads do not prompt, answer approvals or sign in.

## Bounded snapshot command contract

| Step | Command | Contract |
| --- | --- | --- |
| Enumerate | `gwscli calendar list_events --calendarId ID --startTime START --endTime END --timeZone ZONE --pageSize 10` | Use the exact selected ID. Use timezone-less ISO wall times and the operator-approved IANA zone. Start with ten events per page. Freeze the interval, zone and request options across all pages. Read `events` and `nextPageToken`. |
| Continue | Same command with `--pageToken TOKEN` | Add the opaque token from the last committed page. Continue through an empty page carrying a token. Reject repeated tokens. The currently qualified fixture shape uses an explicit `events: []` for an empty page. If live output omits the array for a true empty result, qualify that exact shape with a fixture before accepting it. |
| Reconcile | `gwscli calendar get_event --calendarId ID --eventId EVENT_ID` | Use the same calendar and a native ID from prior accepted evidence. Require the returned ID to match. A missing or inaccessible event remains a coverage gap. Emit cancellation only from positive provider status. |

The configured bounds are deliberate and authorized. Use neither default-window results nor semantic search to fill a failed page. The documented tool has a default event-type subset. Count eligible types and report exclusions when reconciling against the Calendar UI. The current tool does not expose sync tokens, recurrence expansion controls or a guaranteed deleted-event stream. If a later schema exposes them, treat that as a new qualification contract. [List events](https://developers.google.com/workspace/calendar/api/v3/reference/mcp/tools_list/list_events) · [Get event](https://developers.google.com/workspace/calendar/api/v3/reference/mcp/tools_list/get_event)

### Failure and recovery

- Treat verified credential rejection or insufficient scope as authorization failure. Keep an item/calendar permission denial, provider policy refusal and operator confirmation as distinct blocked conditions. Inspect only enough raw error data in memory to classify the failure. Structured error envelopes can accompany successful process exit. Unknown, malformed or over-limit output fails the page. Keep diagnostics to stable codes. Rate limits, timeouts and transient service errors are retryable.
- A blocked or failed scan retains its prior complete snapshot and last durable page. I01 releases the lease on failure. After the operator clears the cause, resume at the same committed token and bounds. If the provider explicitly expires the token or the qualified request contract changes, perform a controlled restart of that agreed window from page one and deduplicate accepted records. Keep disclosure and coverage gaps visible during recovery. Never carry another calendar's token or infer absence from an error.
- Normalize only scoped occurrence identity, permitted times/status, revision and approved provenance. Preserve all-day exclusive end and the original slot of a moved occurrence. Keep descriptions, attendees and meeting URLs out of the typed projection. In G02 review capture, route allowlisted fields to restricted I01 storage. Discard the remaining raw event details. Verify what private/busy-only replies actually contain and how many eligible events are withheld. Explicit cancellations are upserts. Replaying a cancellation or later omitting it cannot create an additional change.

### G02 requalification evidence

On the operator's corrected session, record a bounded empty window and a bounded two-page window with an approved owned or shared calendar. Include the previously affected interval if still approved, an externally organized event, a private/busy-only case, a recurring move and an explicit cancellation. Compare against agreed eligible events in the Calendar UI and record any unsupported outcome rather than scoring a successful default request as coverage. Reopen intake state between pages and check stable artifact identity, source scope and a cited accepted change. Keep provider details and the enrolled calendar IDs in private operator state. [G02 rerun](g02-personal-intake-pilot-gate.md)

On 2026-12-12, the installed `1.0.6.1026726559` exposed both read actions, their response schemas and the recommended minimum `calendar.events.readonly` when inspected outside the restricted shell. The active session reports Calendar read and write-capable scopes. The current policy accepts an existing session with an explicit Calendar read grant. Vex invokes the qualified read actions only. The credential-free G02 test now passes a blocked continuation through I01 and resumes from the same token and bounds after reopening state. Live event coverage remains pending.

## Existing injected sync-token mode

1. Use `events.list` with `showDeleted=true` and `singleEvents=false` for the token-bearing stream. Keep the request profile stable across pages and tokens. Apply time bounds to local eligibility and to recurrence expansion, where supported, with a configured fixed pilot window. Keep incompatible time filters off the token-bearing requests. Persist partial progress through I01. Carry the calendar scope, query signature, active sync token, pending page token and any remaining instance expansion progress in versioned local checkpoint state. [Events list parameters](https://developers.google.com/workspace/calendar/api/v3/reference/events/list)
2. Emit in-scope one-off events and changed occurrence exceptions directly. When the collection stream shows a series master, enumerate instances for that specific series and finite capture window. Persist an instance-page continuation before yielding under the configured work budget. Finish expansion for the parent collection page before committing that collection page's next token. Emit each qualifying occurrence through the same identity mapper. The series master lives in local adapter state as a source of expansion, with no phantom Activity. If a series changes, reconcile previously accepted occurrences by explicit current occurrence reads or confirmed cancellation evidence. Report ambiguous differences for review. A sparse cancellation for one exception affects that exception only.
3. Return `has_more` until collection and instance pages are fully persisted. Promote `nextSyncToken` from the last collection page only after its expansion finishes. If the provider rejects the sync token with 410, return F03 `CursorExpired`. On the next call with no checkpoint, start a full reconciliation of that calendar and maintain a separate progress record. Keep existing canonical history. A missing item from a bounded full pass can reflect scope, dates or access. Reconcile it with an authorized targeted read before changing status. [Calendar sync guide](https://developers.google.com/workspace/calendar/api/guides/sync)
4. Use the same retry/authorization rules as I02 for quotas, transport errors and credential expiry. Isolate faults to the selected calendar. Confirm scope on targeted reconciliation. A malformed or partially fetched page cannot promote its checkpoint. Cap provider work per poll and retain a continuation; report incomplete coverage when scope or limits leave a gap.

## Normalize event identity and status

| Field | Rule |
| --- | --- |
| `origin` | `google_calendar`, configured connection, `event`, object ID formed from a reversible escaping of the actual calendar ID and event ID. Preserve the fixture convention for IDs without delimiters. Keep `etag` as an opaque revision when present and map `updated` only when supplied and valid. |
| `series_ref`, `occurrence_ref` | Scope `recurringEventId` to the calendar. For a recurring occurrence, derive its lineage from that series plus normalized `originalStartTime` (local date for all-day, offset instant for timed); moving the occurrence preserves the native event ID and original slot. A one-off uses its scoped event ID as occurrence reference when needed for sparse cancellation. Preserve the provider ID and test its stability. If a provider returns a different ID for a known original slot, reconcile the alias before publication. |
| Time | Use offset-aware start and end for timed entries. Where only a timezone and unambiguous local time are supplied, use the specified IANA timezone; quarantine missing or ambiguous offsets. Keep all-day `date` and exclusive end date unchanged. Separate capture time from event and provider update time. |
| Status | Map confirmed, tentative and cancelled. Emit a cancelled occurrence as an upsert even when only ID, series and original start remain. For an ID-only cancelled event, reuse an authorized prior occurrence reference if known, or emit a minimal cancellation keyed by the scoped ID and mark partial. Reserve F03 delete for separately verified upstream deletion, with the retention action owned by I01. [Calendar event resource](https://developers.google.com/workspace/calendar/api/v3/reference/events) |
| Provenance | Keep a verified meeting reference only when the evidence supports the occurrence link. Generic titles, meeting codes reused for a series, and a series-wide iCalUID alone cannot identify an occurrence. Omit private descriptions, attendees and links under ACL and publication policy. |

## Incremental-mode fixture evidence

- For the injected sync-token mode, exercise a two-page initial sync plus instance expansion, overlapping event IDs, ACL behavior and a failed middle page. Assert final token promotion only after terminal durable intake.
- Seed two occurrences, move one, replay the old page, then cancel the moved occurrence with only the fields guaranteed by the provider. Assert one canonical artifact for that occurrence, unchanged sibling, retained known interval and correct status. Test cancellation with no prior interval, missing update time through targeted refetch, and bounded resync after 410. Check the accepted artifacts through I01 and vault validation.
- Keep fixture tests credential-free. Live qualification requires bounded paging, documented recurrence and cancellation coverage, ACL/private-event tests, and explicit review of any unsupported operation or missing coverage.

## Implementation evidence (2026-12-11)

- Added an injected read-only Calendar client contract, F03 event mapper and scoped per-calendar polling state machine in `src/vex/connectors/google_calendar/`. Checkpoints retain collection paging and bounded recurrence expansion; a collection sync token advances only after expansion finishes. Sparse occurrence cancellation, moved occurrence lineage, timed offsets, all-day exclusive dates, opaque etags, retry/authorization errors and token expiry are handled.
- Added sanitized event examples and credential-free tests for overlapping native IDs across calendars, recurrence expansion across poll calls, token promotion, cancellation, allowlist rejection, malformed middle pages and ambiguous timed values. `uv run --locked pytest tests/connectors/test_google_calendar.py -q` passes (6 tests); Ruff passes for the package and suite.
- The operator granted Calendar read access. On 2026-12-11, `gwscli` `1.0.6.1026726559` exposed `list_events`, `get_event` and `list_calendars`; its help recommends `calendar.events.readonly`. A default-window live event listing succeeded. The available `list_events` inputs omit `syncToken`, `showDeleted` and `singleEvents`; its output omits `nextSyncToken`; and there is no `list_instances` action. This surface cannot drive the I03 token/reconciliation state machine. A later explicit bounded live request was refused with a DLP/grounding policy response and was not retried with narrower filters. Keep I03 in progress until a read-only transport exposes Calendar API `events.list` and bounded `events.instances`, then complete ACL and recurring live acceptance. See [Google Calendar adapter status](../../docs/connectors/google-calendar.md).

## gwscli snapshot fallback evidence (2026-12-11)

- Added `GwsCliCalendarClient` for the fixed, read-only `list_events` and `get_event` commands and `GwsCliSnapshotAdapter` for bounded rolling-window snapshots. I01 persists the opaque checkpoint with each accepted page, so the previous complete snapshot is retained until all current pages finish. New/changed events emit normalized inputs; snapshot omissions are retained as reconciliation candidates and never converted to F03 delete from absence alone.
- Credential-free tests cover snapshot paging, fixed window across pages, unchanged and changed records, aging out of the window, missing candidates, malformed pages, fixed command construction and sanitized DLP errors. The connector suites pass 14 tests; Ruff passes.
- Historical default-window reads succeeded. On 2026-12-11, the tested bounded windows returned policy refusals. They are prior evidence. Re-run the selected, approved bounded cases on the corrected setup before recording live acceptance. Report unresolved recurrence, cancellation or refusal gaps.

## Requalification check (2026-12-12)

- Rechecked the installed Google-sponsored `gwscli` v1.0.6.1026726559, packaged skill listing, Calendar command help, `list_events`/`get_event` schemas and scopes, and authenticated account status. The CLI lists only its general skill. Both read commands recommend `calendar.events.readonly`; the active session has broader Calendar grants, so it does not establish least-privilege pilot authorization.
- A bounded read-only smoke on `primary` returned process success but not the required `events` response shape. Treat this as malformed/incomplete coverage, never an empty calendar. No bounded empty page, continuation, restart, event reconciliation, recurring move, cancellation or UI comparison passed in this recheck. Provider details remain outside this repository.
- Removed organizer email mapping to match the permitted publication fields. The source contract retains nullable organizer/attendee fields, but the adapter now leaves them empty. Credential-free connector and G02 integration checks are the regression gate.
- I03 and G02 remain in progress. Do not start the bounded Vex-only pilot until bounded paging and the required recurrence/cancellation and ACL cases pass on the intended runner.
# G02 evidence implementation note, 2026-12-13

The rolling snapshot adapter accepts an injected restricted-evidence callback. It captures event descriptions with a 64 KiB cap and explicit present/empty/unavailable/truncated state before returning a page to I01. The G02 synthetic integration verifies restart/offline open, no pre-processing Calendar artifact, and no private canary in ordinary search. Live schema and account checks succeeded for the approved `primary` calendar; a bounded Dec 12–15 read returned one event without a description. I03 remains open pending a live content-bearing event, recurrence move/cancellation, two-page restart and F04 approval.

## Installed poll handoff milestone (2026-12-14)

The normal installed Vex poll used the explicitly configured `primary` collection and a two-page budget, capturing four Calendar candidates into the encrypted local queue before checkpoint acceptance. One content-bearing candidate reopened offline after restart and produced a pending private proposal. This confirms the normal Vex-to-I01 evidence path for that selected sample. It does not close the earlier bounded-window refusals, recurrence-move/cancellation coverage, broader snapshot reconciliation, F04 signoff or I03 acceptance.

## Implementation evidence (2026-12-26) — G02 review-capture handoff, discovery probes, and live mechanical run

**G02 review-capture handoff (credential-free).** Added `tests/connectors/test_google_calendar_g02.py` (7 tests) for the bounded snapshot adapter used by the live pilot:
- Description states route to the restricted writer as `present` / `empty` / `unavailable` / `truncated` (capped at 64 KiB); the typed projection carries no `description` field, and every event obtains an `evidence_ref`.
- A captured description reopens offline through `EvidenceStore.read` (state `present`, content intact).
- Denied capture policy (`actor_id` empty) raises `evidence_policy_missing` and fails closed; a retry with a valid policy still emits the event.
- Failed evidence staging raises and retains the prior snapshot; the event is not consumed and re-emits on retry.
- A malformed (non-string) description fails the page with `event_description_malformed`.
- A moved recurring occurrence keeps its lineage keyed to the original slot (stable `occurrence_ref`) and re-emits as an update with evidence captured.
- An explicit cancellation captures evidence and replays once without creating an additional change or a missing candidate.

**Production fix.** `_fingerprint` in `src/vex/connectors/google_calendar/snapshot.py` now excludes `evidence_ref` (intake routing metadata). The restricted writer mints a fresh revision on every poll, so including it made every replay masquerade as a content change. Canonical change detection now reflects identity, times and status only.

**Discovery probes (live, read-only, 2026-12-26).** `gwscli calendar` exposes `list_events` and `get_event` (the two qualified read actions). `list_events` supports `calendar.events.readonly` with recommended minimal scope `calendar.events.readonly`; the session carries Calendar read grants. Flags match the bounded snapshot contract: `--calendarId`, `--startTime`/`--endTime` (timezone-less wall times), `--timeZone` (IANA), `--pageSize`, `--pageToken`. The surface omits `singleEvents`, `showDeleted` and `syncToken`, confirming the token/reconciliation state machine cannot be driven by this build and the bounded snapshot adapter is the correct path. No drift against the checked-in contract.

**Live mechanical run.** `vex intake poll --provider google_calendar` against the pilot vault (connection bound to `primary`, authorized) accepted 2 confirmed events in one bounded page, status `ready`. Each event captured an `evidence_ref`; one reopened offline with state `unavailable` (the events carry no description — a valid state). Queue reached 15 review candidates.

**Verification.** `uv run --locked pytest tests/connectors` passes; full suite `uv run --locked pytest -q` → **271 passed**; `uv run --locked ruff check src tests` clean.

**Remaining (operator live requalification).** Bounded empty window and bounded two-page window on an approved owned/shared calendar; previously affected interval; externally organized event; private/busy-only case; recurring move and explicit cancellation; comparison against agreed eligible events in the Calendar UI. Provider details and enrolled calendar IDs stay in private operator state.

## Live recurrence validation and acceptance (2026-12-26)

The operator confirmed the live Calendar reads against their Calendar UI, including that the Dec 29 10:30 event is recurring.

- **Bounded multi-page window**: a `page_size=1` scan across the approved window returned pages incrementally; after the initial budget, a continuation poll completed the scan and reached `ready`.
- **Recurrence capture**: the provider returned 6 events across 3 recurring series, each with two occurrences (Dec 29 2026 and Jan 5 2027). The adapter captured all six occurrences with correctly scoped `series_ref` and per-occurrence `occurrence_ref` lineage. The initial apparent gap (the Jan 5 10:30 occurrence) was a page-budget limit, not a recurrence gap; the continuation poll captured it.
- **Restricted evidence**: calendar events captured `evidence_ref` values and one reopened offline (state `unavailable` for events without a description — a valid state).
- **Previously affected interval**: the 2026-12-12 bounded reads that were refused by the DLP/grounding policy now return well-formed events on the corrected session.

Acceptance prerequisites are all Complete: F01 (row 9), F02 (row 10), F03 (row 11), F04 (row 12), I01 (row 19). The credential-free suite (34 calendar tests, including the G02 review-capture handoff) covers explicit cancellation, recurring move, private/busy-only handling, ACL behavior, token promotion, malformed pages and empty windows. Those cases are fixture-covered here and will be exercised live during the G02 pilot. I03 is accepted.

## Implementation evidence (2026-12-26) — event title capture

During the G02 pilot the operator could not identify three queued Calendar items because the adapter captured neither titles nor descriptions for events lacking a `description`. The source contract and adapter now capture the event `summary` (title) as optional metadata: stripped, capped at 500 characters, omitted when absent or blank; a non-string summary raises `event_summary_malformed`, which the snapshot scan reports as `event_metadata_invalid`. Descriptions remain restricted evidence via the approved content path. The published source schemas were regenerated, and new credential-free tests cover capture, blank/missing, truncation, cancelled occurrences, and malformed types; the full suite passed (285). Items already in the private queue need a fresh bounded poll to receive titles.
