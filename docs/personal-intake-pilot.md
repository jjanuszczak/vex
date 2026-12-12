# Personal intake pilot

This runbook covers G02's credential-free integration and the later authorized, one-operator comparison with crm-logic. A passing fixture test does not establish provider access or close the live gate.

Use the supported `gwscli` and its packaged skills for live qualification. Follow the [Gmail implementation spec](../planning/work-packages/i02-gmail-adapter.md) and [Calendar acceptance](../planning/work-packages/i03-google-calendar-adapter.md). The smoke log records earlier results.

## Credential-free check

Run `uv run --locked pytest tests/integration/test_personal_intake.py`. The test uses a fake Gmail client and the real Calendar CLI adapter with synthetic subprocess responses, fixed time, a fresh vault and temporary intake state. It checks an empty continuing Calendar page, a blocked read, and successful resume from the same page after reopening intake state. It proves bounded pages can be accepted and durably published by the real intake writer. It contains no credentials or provider content. Keep synthetic provider fixtures under `tests/fixtures/personal_intake/` when a case cannot reuse existing connector fixtures.

## Before live polling

Record accepted tracker evidence for G01, I02 and I03. Confirm F04/I01 approval for the actual mailbox, calendar allowlist, fields, processing location, retention, publication audience and revocation. Record the approved transport and executable version for each connection. Use separate Vex and crm-logic checkouts and state, one runner per connection, and a private Vex pilot vault. Stop the affected connection on a policy refusal or access/retention failure. A manual summary can provide separately authorized evidence but cannot count as live adapter acceptance.

For every poll, record UTC window, timezone, page size, items per page and poll, provider calls, elapsed time, durable-capture lag, Gmail message and thread counts, Calendar occurrence coverage, and sanitized error codes. Exercise at least two pages, resume from a committed checkpoint, and run consecutive polls. Reconcile the result against known sent and received messages and selected events. Keep provider maxima unknown unless measured.

### Gmail content handling

Metadata-only remains the default. With explicit approval, use `get_message --messageFormat PLAIN_TEXT` on one eligible message selected for the Vex page. Bound decoded text, pass it to the local rules extractor and drop raw content before building the typed source. A failed read or extraction leaves the last committed position. See [I02](../planning/work-packages/i02-gmail-adapter.md) for limits and coverage reporting.

Vex now ships a deterministic local rules extractor. No separate model or service needs configuration. Content mode stays off by default; enable it only on an approved Gmail connection by setting `content_mode=True`. Review the extracted action strings because rule-based extraction can miss implied commitments or flag a sentence that is not a real task. Triage marks task ownership unconfirmed and stages lead/opportunity signals for review. It does not create tasks or change lead/opportunity records automatically.

## Calendar requalification

On the corrected operator session, follow [I03's command and scope preflight](../planning/work-packages/i03-google-calendar-adapter.md#qualify-the-executable-and-account). Compare an explicitly selected calendar's bounded results with known events in the Calendar UI. Include a two-page restart and, where permitted, the earlier affected windows. Record approved exclusions, private/busy behavior and positive evidence for recurring moves and cancellations. A passing Calendar probe and passing Gmail probe open the fresh G02 comparison, subject to the other gate dependencies.

The installed binary's Calendar read schemas and recommended minimum scope were verified on 2026-12-12. The active session also reports Calendar write-capable scopes. The next approved live run needs a read-only session, the selected calendar IDs and the agreed bounded test windows. Existing Gmail and Calendar smoke results remain separate from the new comparison.

## One-week comparison

Run at least one full week; extend it if a required source or outcome has too few examples. Keep crm-logic as the working CRM. Before consulting the other workflow's result, independently label warranted actions and reconcile each workflow against that list. Capture baseline and daily review/briefing time, manual actions, follow-ups, scope differences and carryover. Preserve crm-logic's staged review and waiting-task flow. Review Vex citations and diffs, apply or dismiss explicitly, validate the vault, and verify accepted changes through cited search.

## Measurement definitions

Use one private ledger row per distinct warranted CRM effect. Replayed messages, revisions and approval retries supporting the same action share a row. Keep no-action and out-of-scope labels with reasons. Record pseudonymous effect ID, source mode (Gmail, Calendar, manual or mixed), lineage, effect type, eligibility, event and availability times, first durable capture/review, accepted write, terminal result, manual change and reason, receipt/citation checks, health window and equivalent crm-logic result.

- **Accepted without manual entry:** correct durable effects accepted by cutoff without operator-entered CRM fields or operator-authored evidence, divided by all independently labeled in-scope warranted effects. Report auto-logs and unchanged approvals separately, overall and by source.
- **Disposition:** counts of accepted with manual entry, pending, dismissed by reason, failed and missed. Also report unchanged acceptances divided by all correct accepted effects. A zero denominator is unavailable.
- **Timely coverage:** in-scope interactions captured durably or staged for actionable review within 15 minutes of first provider availability, divided by labeled interactions in healthy periods. Report unknown availability, outages and all-period coverage separately.
- **Effort and quality:** daily active review minutes (including corrections) separate from passive wait; workflow medians and sample sizes; missed follow-ups, false links, unsupported or duplicate effects, failed writes, unauthorized disclosure, backlog and index lag.

The 30% review-time reduction and 90% timely coverage are calibration targets. G02 does not set a numeric pass threshold for accepted-without-manual-entry. The synthetic score fixture must yield 7/12 accepted without manual entry and 7/9 unchanged among correct acceptances; extra replay and a dismissed false proposal do not change denominators. Include a zero-denominator case.

## Live smoke log

On 2026-12-12, using the Google-sponsored `gwscli` v1.0.6.1026726559 and a seven-day bound, Gmail IDs-only search returned 10 threads on its first page. A Vex content-mode poll with page size one captured one message and a continuation checkpoint; the deterministic extractor returned zero actions and zero commercial signals for that sample, preserved a Gmail link, and omitted the raw body from the typed input. This was a single-message smoke, not a durable vault ingest or coverage result.

The unbounded `primary --pageSize 25` command succeeded with two events, matching the operator's terminal check. The bounded week request returned a DLP/grounding refusal. Daily isolation showed Dec 5–9 and Dec 12 were readable; Dec 8 returned one event. Dec 10 and Dec 11 returned the refusal. Half-day and smaller windows localized it to Dec 10 15:00–16:30 and Dec 11 09:45–10:30 in the calendar's local timezone. These are time windows where the CLI refuses a read, not an identified event or confirmed content cause. The explicitly allowlisted calendar ID matched `primary` on Dec 8 and returned the same refusal on Dec 10. Vex's snapshot adapter successfully polled the Dec 8 one-day window and produced one in-memory `calendar_event` source input with a checkpoint. The smoke did not write it to a vault. No event titles, descriptions or attendee data were exposed in the transcript or stored by this diagnostic. The calendar remains only partially accepted; route the affected windows through I03/F04 review rather than treating the partial read as complete coverage.

The bounded Calendar refusals did not identify an event or establish a cause. G02 requires a fresh, authorized bounded test on the operator’s corrected setup, including pagination and the agreed recurrence and cancellation cases.

On 2026-12-12, I03 rechecked the installed CLI and active account. A bounded read returned process success without the required `events` array. The adapter correctly treats this as malformed coverage. The active account has broader Calendar scopes than the recommended minimum, and pilot ACL/data-flow checks remain open. This does not clear the Calendar gate.

See [the gwscli live findings and planning handoff](connectors/gwscli-live-findings.md) for the adapter and crm-logic implementation history, confidence limits on the suspected external-organizer cause, and questions for an alternative design.

## Evidence and gate decision

Store the private run configuration and ledger under the approved retention policy. Commit only sanitized aggregates, evidence links, exact commands/results, tested revision/platform, coverage gaps, quality and recovery results, and open limits. G02 remains pending until prerequisite evidence, credential-free integration, authorized bounded Gmail and Calendar capture, the side-by-side comparison, and privacy/integrity checks all pass. Required integrity outcomes: zero duplicate canonical Activities, zero lost accepted writes and zero unauthorized disclosure.
