# Personal intake pilot

To continue the December 21 live test from its existing vault and queue, use
the [live intake handoff](live-intake-handoff.md).

This runbook covers G02's credential-free integration and the later authorized, one-operator Vex pilot. crm-logic is a historical reference for ingestion behavior and reusable logic, not a parallel runtime or scoring comparator. A passing fixture test does not establish provider access or close the live gate.

Use the supported `gwscli` and its packaged skills for live qualification. Follow the [Gmail implementation spec](../planning/work-packages/i02-gmail-adapter.md) and [Calendar acceptance](../planning/work-packages/i03-google-calendar-adapter.md). The smoke log records earlier results.

The [G02 local evidence specification](../planning/g02-local-evidence-review.md) defines the accepted local-evidence design. The installed local review commands are available; their existence does not close the live acceptance gate. See the [user manual](user-manual.md) for operator instructions. Keep historical smoke results distinct from evidence collected through the revised normal Vex intake flow.

## Credential-free check

Run `uv run --locked pytest tests/integration/test_personal_intake.py`. The test uses a fake Gmail client and the real Calendar CLI adapter with synthetic subprocess responses, fixed time, a fresh vault and temporary intake state. It checks an empty continuing Calendar page, a blocked read, and successful resume from the same page after reopening intake state. It proves bounded pages can be accepted and durably published by the real intake writer. It contains no credentials or provider content. Keep synthetic provider fixtures under `tests/fixtures/personal_intake/` when a case cannot reuse existing connector fixtures.

Extend the credential-free run with the G02 [failure and leakage matrix](../planning/g02-local-evidence-review.md#failure-and-leakage-matrix). Verify local reading before publication, restart and approval, then inspect a fresh test clone.

## Before live polling

Record accepted tracker evidence for G01, I02 and I03. Confirm F04/I01 approval for the actual mailbox, calendar allowlist, fields, processing location, retention, publication audience and revocation. Record the approved transport and executable version for each connection. Use isolated Vex state and a private Vex pilot vault. Consult crm-logic's implementation and workflow as historical reference when selecting cases; it need not run during this pilot. Stop the affected connection on a policy refusal or access/retention failure. A manual summary can provide separately authorized evidence but cannot count as live adapter acceptance.

For every poll, record UTC window, timezone, page size, items per page and poll, provider calls, elapsed time, durable-capture lag, Gmail message and thread counts, Calendar occurrence coverage, and sanitized error codes. Exercise at least two pages, resume from a committed checkpoint, and run consecutive polls. Reconcile the result against known sent and received messages and selected events. Keep provider maxima unknown unless measured.

Gmail's current catalog says confidential, encrypted and suspicious messages can be filtered before search without appearing in `omittedContent`. Record this as a source-coverage limitation and have F04 confirm whether those categories are outside the approved pilot scope. Do not try to bypass the filter. If any are in scope, keep I02 and G02 pending until an approved supported path establishes their handling.

### Gmail content handling

Metadata-only remains the default. The existing transient extraction mode can produce action strings without retaining the body. For the new G02 run, enable the approved local review mode and confirm eligible selected-message plaintext survives a restart and opens offline. Check a content-bearing and an unavailable or legitimately empty case. Record bounds and sanitized coverage gaps. [I02](../planning/work-packages/i02-gmail-adapter.md)

## Calendar requalification

On the corrected operator session, follow [I03's command and scope preflight](../planning/work-packages/i03-google-calendar-adapter.md#qualify-the-executable-and-account). Compare an explicitly selected calendar's bounded results with known events in the Calendar UI. Include a two-page restart, a description-bearing event that can be opened offline, and the earlier affected windows where permitted. Record approved exclusions, private/busy behavior and positive evidence for recurring moves and cancellations. A passing Calendar probe and passing Gmail probe open the fresh Vex-only pilot, subject to the other gate dependencies.

The installed binary's Calendar read schemas and recommended minimum scope were verified on 2026-12-12. The active session also reports Calendar write-capable scopes. The next approved live run needs a read-only session, the selected calendar IDs and the agreed bounded test windows. Existing Gmail and Calendar smoke results remain separate from the new pilot.

## Bounded Vex-only pilot

Use crm-logic's implementation history to select relevant behavior and reusable logic, then test Vex against independently labeled source evidence and explicit acceptance cases. No parallel crm-logic run or fixed one-week duration is required. Choose bounded windows that exercise Gmail, Calendar and manual capture, paging, restart, review and recovery. Extend only when a required source case or outcome lacks evidence. Record Vex review effort, manual changes, follow-ups and limitations as operational observations, not comparative results. Review Vex citations and diffs, apply or dismiss explicitly, validate the vault, and verify accepted changes through cited search.

## Operator review sequence

1. Use `vex --vault VAULT intake status` and `vex --vault VAULT --json intake review` to list local candidates. Record the candidate ID, candidate revision, connection ID and opaque evidence reference in the private review session. Do not copy private payloads into the repository.
2. Open captured text explicitly with `vex --vault VAULT evidence open REF --revision EVIDENCE_REV --connection CONNECTION_ID`. The `REF` is the opaque reference before `@`; the matching evidence revision follows the `@` in `intake review`. This command is the only installed command that prints captured text. It works offline after provider access is disabled.
3. Run `vex --vault VAULT triage --source candidate_ID`. Open `vex --vault VAULT review PROPOSAL_ID` and inspect the evidence citation and exact publication diff. Candidate review is private until approval and does not create a canonical Markdown record. Check which fields and effects will become visible to clone holders.
4. Apply or dismiss the reviewed revision with an operation ID using the [installed CLI contract](../planning/g02-local-evidence-review.md#installed-cli-contract). Use source-only approval when the evidence belongs in the vault and the proposed CRM effect needs more review. Confirm the receipt, validate and check cited search. Commit through the normal Git workflow only after verifying the working tree.
5. Record evidence availability by provider, offline-open success, decisions, stale re-reviews and purge verification as safe outcomes. Keep source text and original provider IDs in private state.

## G02 live review-queue milestone, 2026-12-14

The installed `vex intake poll --connection-file FILE --page-budget N` now runs one explicit, configured Gmail or Calendar connection through I01. It captures review evidence durably before accepting the provider checkpoint and reports safe counts. `vex intake review`, `vex evidence open`, candidate-aware `vex triage --source candidate_ID`, and `vex review PROPOSAL_ID` provide the private queue and exact source-publication diff.

Credential-free checks passed on macOS / Python 3.12.12: lock check, locked sync, Ruff, full test suite (151 passed), and build. The two new installed-CLI fixtures exercise synthetic Gmail and Calendar polling, encrypted handoff, triage, private proposal display and no Markdown publication. A fresh offline CLI process reopened one live candidate from each provider and displayed their pending proposals after provider access was disabled. A fresh bounded live poll through Vex used two pages per provider and queued four Gmail plus four Calendar candidates (eight total). One Gmail and one Calendar source were triaged; both proposals remain pending. The isolated pilot vault currently has no canonical Markdown records. The private state, encrypted evidence and pilot vault remain outside this repository. Do not record provider text, provider identifiers, evidence references or candidate/proposal IDs in this runbook.

This is a queue-readiness milestone, not G02 acceptance. The live reviewer has not decided the pending proposals; approval receipts, canonical validation, local Git remote synchronization and cited search after publication remain pending. The wider live coverage matrix and bounded-pilot reconciliation are not complete. G02 remains open until those criteria are evidenced.

## One-message Contact pilot (2026-12-19)

Vex verified the required Gmail read grant on the authenticated session and captured one referral using a one-day lookback, a message page size of one, and a one-page budget. The candidate reopened through the evidence command and produced one encrypted Contact proposal with a metadata-only Source Artifact. The operator approved writing just the Contact to the isolated pilot vault through `vex execute`. `vex validate` and `vex get` confirmed the record, its introduction note, and the absence of an unverified email address. The referral came through an introducer, so the sender's email did not belong on the Contact.

This run verified live capture, private staging, and a separate direct Contact write. It did not exercise acceptance of selected effects through `vex review --apply`, publish the source, or write a Lead or Organization. `vex get` verified the Markdown path. Obsidian did not register the temporary vault during the run. Use **Open folder as vault** on the initialized Vex folder for the next Obsidian check. The [skill map](skill-map.md) defines the referral flow to test next.

## Measurement definitions

Use one private ledger row per distinct warranted CRM effect. Replayed messages, revisions and approval retries supporting the same action share a row. Keep no-action and out-of-scope labels with reasons. Record pseudonymous effect ID, source mode (Gmail, Calendar, manual or mixed), lineage, effect type, eligibility, event and availability times, first durable capture/review, accepted write, terminal result, manual change and reason, receipt/citation checks, and health window. crm-logic can be cited as design provenance, but runtime outcomes are not compared.

- **Accepted without manual entry:** correct durable effects accepted by cutoff without operator-entered CRM fields or operator-authored evidence, divided by all independently labeled in-scope warranted effects. Report auto-logs and unchanged approvals separately, overall and by source.
- **Disposition:** counts of accepted with manual entry, pending, dismissed by reason, failed and missed. Also report unchanged acceptances divided by all correct accepted effects. A zero denominator is unavailable.
- **Timely coverage:** in-scope interactions captured durably or staged for actionable review within 15 minutes of first provider availability, divided by labeled interactions in healthy periods. Report unknown availability, outages and all-period coverage separately.
- **Effort and quality:** daily Vex active review minutes (including corrections) separate from passive wait; Vex median and sample size; missed follow-ups, false links, unsupported or duplicate effects, failed writes, unauthorized disclosure, backlog and index lag.

The PRD's 30% review-time reduction remains a future comparative target and is not claimed or scored in this pilot. Record Vex review effort and timely coverage with denominators; the PRD's 90% timely coverage is a calibration target, not a G02 pass threshold. G02 does not set a numeric pass threshold for accepted-without-manual-entry. The synthetic score fixture must yield 7/12 accepted without manual entry and 7/9 unchanged among correct acceptances; extra replay and a dismissed false proposal do not change denominators. Include a zero-denominator case.

## Live smoke log

On 2026-12-12, using the Google-sponsored `gwscli` v1.0.6.1026726559 and a seven-day bound, Gmail IDs-only search returned 10 threads on its first page. A Vex content-mode poll with page size one captured one message and a continuation checkpoint; the deterministic extractor returned zero actions and zero commercial signals for that sample, preserved a Gmail link, and omitted the raw body from the typed input. This was a single-message smoke, not a durable vault ingest or coverage result.

The unbounded `primary --pageSize 25` command succeeded with two events, matching the operator's terminal check. The bounded week request returned a DLP/grounding refusal. Daily isolation showed Dec 5–9 and Dec 12 were readable; Dec 8 returned one event. Dec 10 and Dec 11 returned the refusal. Half-day and smaller windows localized it to Dec 10 15:00–16:30 and Dec 11 09:45–10:30 in the calendar's local timezone. These are time windows where the CLI refuses a read, not an identified event or confirmed content cause. The explicitly allowlisted calendar ID matched `primary` on Dec 8 and returned the same refusal on Dec 10. Vex's snapshot adapter successfully polled the Dec 8 one-day window and produced one in-memory `calendar_event` source input with a checkpoint. The smoke did not write it to a vault. No event titles, descriptions or attendee data were exposed in the transcript or stored by this diagnostic. The calendar remains only partially accepted; route the affected windows through I03/F04 review rather than treating the partial read as complete coverage.

The bounded Calendar refusals did not identify an event or establish a cause. G02 requires a fresh, authorized bounded test on the operator’s corrected setup, including pagination and the agreed recurrence and cancellation cases.

On 2026-12-12, I03 rechecked the installed CLI and active account. A bounded read returned process success without the required `events` array. The adapter correctly treats this as malformed coverage. The active account has broader Calendar scopes than the recommended minimum, and pilot ACL/data-flow checks remain open. This does not clear the Calendar gate.

### G02 implementation check, 2026-12-13

The pinned `gwscli` binary was `1.0.6.1026726559`; the loaded packaged skill was `gwscli` 1.0.0. Outside the sandbox, `auth status` bound the session to the approved operator account. Gmail `search_threads`, `get_thread`, and `get_message` schemas and Calendar `list_events` and `get_event` schemas loaded successfully. Gmail metadata and single-message plaintext reads recommend `gmail.messages.readonly`; Calendar event reads recommend `calendar.events.readonly`. The account still has additional service and write grants. The operator selected `primary` as the Calendar allowlist.

Sanitized bounded qualification: `gwscli gmail search_threads --query 'after:2026/12/10 before:2026/12/14' --pageSize 2 --view THREAD_VIEW_IDS_ONLY` returned two pages of two thread IDs, each with a continuation token. A metadata-only read of one selected thread confirmed one received message. `gwscli calendar list_events --calendarId primary --startTime 2026-12-12T00:00:00 --endTime 2026-12-15T00:00:00 --pageSize 2` returned one event without a description. No live body or description was read through Vex, and these probes do not qualify the live content flow.

Subsequent bounded content qualification on the same approved operator account used two Gmail pages (page size two) for Dec 10–14 and two Calendar pages (page size two) for Dec 1–Jan 1 on `primary`. A selected eligible Gmail message returned plaintext; three of four Calendar events contained descriptions. The selected Gmail text and Calendar descriptions were written directly into the AES-GCM local evidence store, with no source text or provider IDs printed or retained in this repository. Fresh reader processes reopened both providers' evidence successfully from the macOS Keychain key. Counts: Gmail 4 threads observed, 1 selected message durably captured/opened offline; Calendar 4 events observed, 3 descriptions captured/opened offline. These reads qualify provider content availability and the encrypted local store on this operator session. They do not constitute the Vex-only pilot: the live captures were not queued through the full Vex runner, correlated, reviewed for CRM effects, approved/dismissed, committed with L01 receipts, searched, or reconciled in a private pilot ledger. Sent/received coverage, recurrence move/cancellation and consecutive poll/replay remain unverified live.

Credential-free implementation evidence on macOS/Python 3.12: `uv lock --check`, `uv sync --locked --all-groups`, `uv run --locked ruff check src tests`, `uv run --locked pytest` (149 passed), and `uv build` passed before the latest CLI evidence test was added. Focused regression after that addition: the new CLI test, proposal apply test and personal-intake integration test passed (3 passed), with Ruff clean. The integration fixture captures an encrypted Calendar description before `run_poll` commits the page checkpoint, reopens it after recreating the intake service, proves no Calendar Source Artifact exists before processing, and confirms the private canary is absent from ordinary search after processing. Explicit proposal approval/dismissal and live receipt coverage remain outstanding.

See [the gwscli live findings and planning handoff](connectors/gwscli-live-findings.md) for the adapter and crm-logic implementation history, confidence limits on the suspected external-organizer cause, and questions for an alternative design.

## Evidence and gate decision

Store the private run configuration and ledger under the approved retention policy. Commit only sanitized aggregates, evidence links, exact commands/results, tested revision/platform, coverage gaps, quality and recovery results, and open limits. G02 remains pending until prerequisite evidence, credential-free integration, authorized bounded Gmail and Calendar capture, the Vex-only pilot, and privacy/integrity checks all pass. Successful G02 acceptance supplies the pilot evidence for I01, I02 and I03. Required integrity outcomes: zero duplicate canonical Activities, zero lost accepted writes and zero unauthorized disclosure.
