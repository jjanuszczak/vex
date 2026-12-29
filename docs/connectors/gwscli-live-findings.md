# Google-sponsored gwscli live findings

**Purpose:** Handoff for planning an alternative Google mail/calendar ingestion path. This records observed live behavior during G02, the CRM-logic behavior Vex tried to support, and the remaining gaps. It is not a provider diagnosis or proof of complete coverage.

**Sanitization:** This repository contains no mailbox address, calendar/event/message IDs, subjects, body text, attendee details, OAuth tokens, CLI session data, or raw provider responses. Do not add private event identity or content here.

The current decision resumes supported `gwscli` development. See the [Gmail implementation spec](../../planning/work-packages/i02-gmail-adapter.md) and [Calendar acceptance](../../planning/work-packages/i03-google-calendar-adapter.md). The results below record the earlier setup.

## Executive finding

The installed Google-sponsored `gwscli` can read some Gmail messages and Calendar events on the authenticated operator account. A default-window Calendar list call succeeds, but bounded list calls covering particular time windows return a structured refusal: “Cannot complete request because one or more events are restricted by DLP or grounding policies.” The refusal does not identify an event. Narrowing the request isolates affected intervals, but does not reveal the cause or provide a supported way to skip the problematic event while reading the rest.

The operator's observation is that externally organized events may be involved. That is a hypothesis, not a confirmed finding: we did not obtain an event ID or inspect the event. The refusal could arise from the CLI/service policy layer or event access/content behavior. Successful unbounded access rules out a blanket account/scope failure, but does not establish complete, bounded, resumable ingestion.

**G02 consequence:** Calendar live acceptance is not met, and a calendar-dependent side-by-side pilot cannot claim complete source coverage. Gmail has one successful content-mode page smoke, not a full live acceptance run. See the [pilot runbook](../personal-intake-pilot.md) and [G02 gate](../../planning/work-packages/g02-personal-intake-pilot-gate.md).

## CLI identity and guidance

- The binary used was Google's sponsored `gwscli`, version `1.0.6.1026726559`. The separate `gws` executable is the older community CLI used by crm-logic; it is a different project and was not used for the Vex live test.
- We read the global `gwscli` skill and used the official binary's command help and JSON schema before reads. In this installation, `gwscli skills list` reports only the general skill; it has no separate Calendar skill. The global `gws-calendar*` skills target community `gws` and are not evidence for sponsored `gwscli` behavior.
- Official help/schema confirms Calendar `list_calendars`, `list_events`, and `get_event`; `list_events` accepts calendar, time bounds and page token. Its response includes events and a next-page token. The CLI surface did not expose Calendar API sync-token, `updatedMin`, `showDeleted`, `singleEvents`, or `list_instances` controls.
- `search_events` is semantic search limited to the primary calendar, not an equivalent replacement for bounded list on an explicitly selected calendar.
- The user's successful `gwscli calendar list_events --calendarId primary --pageSize 25` was reproduced: it succeeded and returned two events in the observed response. The CLI authenticated and could list the selected personal calendar. This confirms some reads work, not that all event records are readable.

## Calendar refusal investigation

- A bounded week request failed with a structured error envelope and non-success status. The same refusal remained for a primary-calendar bounded query without the explicit time-zone parameter, so that parameter alone does not explain it.
- We subdivided the affected local-time windows. Dec 5–9 and Dec 12 were readable; Dec 8 returned one event. Dec 10 and Dec 11 failed as full-day ranges. Further subdivision found readable empty intervals adjacent to refused intervals, including Dec 10 15:00–16:30 and Dec 11 09:45–10:30 in the calendar's local timezone. No event identity or content was saved here.
- Using the explicitly selected calendar ID instead of `primary` succeeded on the sampled Dec 8 window and failed on the sampled Dec 10 window in the same way. Calendar alias selection is unlikely to explain those samples.
- The CLI call itself returned the structured refusal; this was not a successfully returned event that Vex later hid. The enforcing layer and triggering property are unknown.
- Vex's `GwsCliSnapshotAdapter` successfully handled a readable one-day window: it emitted one in-memory typed `calendar_event` input and a checkpoint. No vault write was performed. On a refused page, the adapter fails closed and does not advance the checkpoint, leaving that window un-ingested.

Established: the default list can succeed; some bounded ranges fail; smaller ranges isolate where refusal occurs; `primary` and the selected calendar ID behaved the same on sampled ranges; Vex does not checkpoint a refused page.

Not established: that an external organizer caused the refusal; that event description, link, attendee, ACL, DLP or grounding content is responsible; that `get_event` can diagnose it; that skipping the window is safe; or that another API/CLI mode is permitted. We did not attempt to bypass or weaken the refusal. An alternative must preserve account/calendar allowlists, make partial coverage visible, and not equate a successful default query with complete capture.

## Gmail live and content-mode findings

- Official Gmail help distinguishes `get_message` (one message) from `get_thread` (conversation) and supports `PLAIN_TEXT` for a selected message. Vex represents one source per message while retaining thread identity separately.
- An initial Vex content-mode implementation requested `get_thread --messageFormat PLAIN_TEXT` while enumerating candidates. That risked fetching all thread bodies before local page selection. We corrected it: enumerate with IDs/metadata and `METADATA_ONLY`, then call `get_message --messageFormat PLAIN_TEXT` only for selected message IDs on the current page.
- The CLI asked for explicit approval of `get_message`; the operator selected persistent “Always allow” for that tool. Vex fixes the operation and format to its intended read path, but the persistent CLI approval is tool-wide and remains under operator control.
- A bounded seven-day Gmail search returned ten thread IDs on its first page. A Vex page-size-one content-mode smoke captured one message and a continuation checkpoint. The deterministic local extractor returned zero action strings and zero commercial signals for that sample, retained a Gmail source link, and omitted the raw body from typed input. No raw content or identifiers were added to this repo.
- The sample was a no-action message. It validates mechanics for one selected-message read and body omission, not extractor quality, sent-mail coverage, replay correctness, full pagination, durable intake, or CRM outcomes.
- Content mode is off by default. When enabled, the body is processed in memory, limited to 512 KiB, passed to Vex's local deterministic rules extractor, and discarded before the typed source is built. Vex has no durable body store, so no body TTL applies. Attachments are not fetched. If a future workflow needs excerpts, it needs a separately designed encrypted store, expiry and deletion process.

See the [Gmail adapter](gmail.md) for its current contract and live gate.

## Google Drive live and transport findings (C03, 2026-12-29)

Qualified the pinned `gwscli` 1.0.6.1026726559 Drive surface against the C03 selected-file contract with read-only calls on the authorized operator session, which has `drive.file` granted (additional session grants are allowed). No private file identity or content is recorded here.

- `drive get_file_metadata --fileId` returned id, title, mimeType, trashed, modifiedTime, etag, fileSize, viewUrl, capabilities, and downloadRestriction for a real file, and the returned id matched the requested id. An unknown/unselected id returned a structured `isError` envelope ("Item not found"), so the read boundary rejects IDs outside the grant.
- The metadata response does not expose Drive `version`, `md5Checksum`, `sha256Checksum`, or `capabilities.canDownload`. The CLI transport therefore cannot satisfy revision-polling mode. Vex runs it in current-state mode (opaque etag revision, timestamp ordering, ambiguous updates held in review) and versioned revision polling uses the Drive API v3 baseline client with the C03 field mask.
- `drive download_file_content --fileId` downloads blob content to a local file path returned in the JSON (`filePath`). Without `-o` the CLI defaults to a `drive_downloads/` directory in the working directory, so Vex always passes `-o` inside a disposable private directory and verifies the returned path stays within it. With `--exportMimeType application/pdf` it exports a native Google Doc to PDF, verified live (the native document produced an 8-page PDF). The CLI help documents a 10 MB export limit; Vex enforces a 10 MiB ceiling before and during transfer and cleans the disposable destination on success and failure.
- Error shapes differ by action: metadata errors arrive as a JSON `isError` envelope on stdout with exit 0; content errors arrive on stderr as `Error: ... (status NNN)` with a nonzero exit. Both map to typed codes: 404/403 file-unavailable, 401/quota/5xx retryable, revoked or insufficient scope authorization.
- `gwscli drive get_file_metadata --show-scopes` lists `drive.file` among supported and recommended minimal scopes.
- Established: metadata read of a real file, unselected-ID rejection, blob-download shape, native Doc-to-PDF export shape, and error-shape mapping.
- Not established: Picker consent in the Vex app OAuth context, account-specific selection binding, edit/replay on a real file, access removal and restore, and a live Meet/Drive backing-file match. These remain operator-session gates in the [C03 spec](../../planning/work-packages/c03-google-drive-files.md); C02 is not built, so dedup acceptance runs against a C02 fixture.

See the [Gmail adapter](gmail.md) for its current contract and live gate.

## CRM-logic behavior used as reference

The design reference was `/Users/johnjanuszczak/Projects/crm-logic` and its `crm-ingest-gws` skill/workflow. It uses community `gws`, not Google's sponsored `gwscli`. We reviewed it as a behavioral example; Vex is the implementation target. No changes were made to crm-logic, whose working tree had unrelated local changes that were preserved.

The behavior to support goes beyond downloading messages:

1. Read email/calendar content as evidence and retain native source identity and links.
2. Turn content into activity evidence and identify possible action items and commercial signals.
3. Correlate participants, threads and prior CRM context to candidate people/companies and existing records.
4. Log routine, verifiable Activity while staging uncertain Task, lead qualification and Opportunity progress decisions for review.
5. Preserve human review/waiting-task behavior and cite evidence behind proposed changes.

Vex has implemented part of this path. Gmail content mode and the local extractor create typed message inputs with short `action_strings`, limited `commercial_signals`, and a Gmail link; raw bodies are dropped. Triage can represent review-required task candidates and commercial signals. Vex does not yet reproduce crm-logic's full contextual correlation, activity logging/summary quality, task lifecycle, lead qualification or opportunity progression. The one live content sample yielded no candidates, so it did not demonstrate those outcomes. Calendar refusal prevented a meaningful live meeting/activity comparison.

CRM semantics belong in Vex packages; crm-logic is a reference and pilot comparator, not a runtime dependency. For the one-week pilot, crm-logic remains the working CRM.

## Vex adapter limits and acceptance status

- Gmail uses bounded timestamp-window search with overlap, not Gmail history cursors. Arbitrary edits/deletions to older messages are not observed. Live sent/received reconciliation and multi-page completion remain unverified.
- Calendar uses `GwsCliSnapshotAdapter` because this CLI surface lacks the API sync-token and recurring-instance operations used by Vex's injected API adapter. It fingerprints normalized events, compares snapshots after the final page, and treats missing IDs as reconciliation candidates rather than deletes.
- Calendar mapping omits descriptions, attendee lists and meeting links. The CLI path cannot guarantee occurrence-level reconciliation for recurring changes/cancellations. Failed pages do not advance checkpoints; successful snapshots do not prove refused events are absent.
- Neither adapter has passed the full authorized G02 live gate. Synthetic integration proves intake wiring only. The live smokes were not durable vault publication and were not the one-week side-by-side pilot.

## Questions for the alternative design

1. Can it enumerate bounded, resumable pages while surfacing an item-level access/policy failure without silently omitting the rest of a window?
2. Can it safely distinguish organizer ownership, event ACL, content restrictions and tool-side policy without exposing private content in diagnostics?
3. What are its recurrence, cancellation, pagination and checkpoint semantics, and how does it signal incomplete coverage?
4. Does it use a supported Google read path, and what scopes/account policies apply? A different wrapper does not itself remove Google policy restrictions.
5. How will Gmail bodies be selected, processed locally and omitted from durable sources; how will any future retained excerpts expire?
6. How will email/event evidence support Activity logging and reviewed Task, lead qualification and Opportunity proposals with links and provenance?
7. What evidence will establish sent/received coverage, calendar coverage, restart/replay safety, privacy and side-by-side outcomes?

## Related docs

- [Google Calendar adapter](google-calendar.md)
- [Gmail adapter](gmail.md)
- [Personal intake pilot runbook and smoke log](../personal-intake-pilot.md)
- [Pilot data flows](pilot-data-flows.md)
- [G02 acceptance gate](../../planning/work-packages/g02-personal-intake-pilot-gate.md)
