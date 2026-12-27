# G02 Personal intake pilot gate

Implement and test the dependency changes in the order below. Start the live pilot after I05 and component-level readiness checks. G02 requires accepted G01 evidence, completed I02/I03 component qualification, and I01/F04 authorization for live access. Verify revisions and evidence in the [implementation tracker](../../outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx). I05 carries I04 and the review dependencies. G02 delivers the end-to-end intake test and a bounded, one-operator Vex pilot. The crm-logic project is a historical implementation reference for behavior and reusable logic, not a parallel runtime or scoring comparator. Successful G02 acceptance supplies the final pilot evidence required to accept I01, I02 and I03. K03 consumes the pilot findings and G03 consumes the gate decision.

The [local evidence review specification](../g02-local-evidence-review.md) is required for G02. It defines the private capture and approval protocol. A successful poll or a metadata-only Source Artifact establishes capture progress. G02 additionally requires the operator and local triage to open captured Gmail plaintext and Calendar descriptions offline before publication.

## Dependency changes and implementation order

| Order | Owner | Required handoff to G02 |
| --- | --- | --- |
| 1 | [F03](f03-source-adapter-contracts.md), [I01](i01-queue-capture-policy.md) | Inject a restricted evidence writer at the adapter boundary. Ship scoped encrypted storage, durable page handoff, revision-pinned local reads, access checks, expiry and purge. Preserve default metadata-mode and explicit manual-summary paths. |
| 2 | [F04](f04-provider-access-data-flows.md), [I02](i02-gmail-adapter.md), [I03](i03-google-calendar-adapter.md) | Implement both paths using fake clients while F04 confirms the actual content-read scope, fields, model, retention and audience. Complete live qualification only after F04 approval. Run the adapter work in either order after agreeing on the I01 interface. |
| 3 | [I04](i04-threads-meeting-correlation.md) | Return private thread/occurrence context with current evidence revisions and candidate relationship matches. Existing accepted-source readers remain available. |
| 4 | [I05](i05-triage-proposal-review.md), [L04](l04-developer-agent-cli.md) | Ship the triage skill and installed CLI flow from local source through inspection, approval or dismissal. Resolve private citations into canonical links and commit via L01. |
| 5 | G02, [G01](g01-offline-foundation-gate.md), [L01](l01-vault-engine-validation.md), [L02](l02-git-sync-conflicts.md), [L03](l03-lancedb-projection-search.md) | Exercise the existing writer, sync and search from the integrated flow. Validate the committed tree and a second clone. Record credential-free results and accepted G01 evidence before beginning the bounded live pilot. |

## Ownership and deliverables

- Own `tests/integration/test_personal_intake.py`, additions under `tests/fixtures/personal_intake/` where existing fixtures lack a scenario, and `docs/personal-intake-pilot.md` for the runbook, metric definitions and evidence template.
- Keep capture, replay and retention in I01, provider access and transport in F04/I02/I03, correlation in I04, and review and policy in I05. Route gaps to the owner with a credential-free reproducer. Use L01 for writes, L04 for CLI review and L03 for cited retrieval. G01 supplies offline editor and sync evidence.
- Exercise Gmail, Calendar and operator-selected manual capture in one private local Vex vault. Consult crm-logic's implementation and workflow as historical reference when choosing behavior and fixtures; do not run a parallel comparison or require a crm-logic baseline. Use isolated Vex state and a private pilot vault. A Vex approval applies only to the pilot vault. First-release chat and meeting-note connectors, hosted processing and team rollout have their own packages.

## Readiness and current limits

| Dependency | Evidence required to run or close the gate |
| --- | --- |
| G01 | Accepted offline foundation result. The tracker records the Obsidian round trip and automated checks, with the provisioned-model run still pending as of 2026-12-11. |
| I02 Gmail | Qualify Google’s supported `gwscli` using the shipped skills and I02 action contract. Verify mailbox binding, sent and received capture, bounded multi-page restart, overlap and an action-bearing message readable offline from I01 evidence. |
| I03 Calendar | Requalify Google’s supported `gwscli` on explicitly selected calendars. Verify bounded paging, a description-bearing event readable offline, recurrence and positive cancellation evidence. Record remaining policy/ACL gaps. |
| I01/F04 | Confirm the actual account, effective grants, authorized collections and local processing, storage, publication, retention and revocation arrangements before any live processing. Verify scoped local access and the configured retention and purge controls. Persistent capture is currently absent. |
| I04/I05 | Use private evidence and published relationship context through the supported triage and review entry points. Verify that the operator can inspect the proposed diff and citations, apply or dismiss explicitly, and recover a committed decision after interruption. Code in the worktree is implementation evidence only. |

I02 and I03 must each verify bounded text capture and offline review for at least one eligible content-bearing item under the approved flow. A deterministic fixture extractor must consume stored evidence through the same scoped evidence and proposal path used for agent triage. In a live run, record insufficient evidence when a claim requires content the approved transport cannot provide. Include those outcomes in coverage and denominator accounting. Use the connected agent model when the exact F04 flow qualifies. Use a local or alternate model only when explicitly selected and authorized. Record the actual transport, model or deterministic extractor, and the fields each can use. [Gmail status](../../docs/connectors/gmail.md) · [Calendar status](../../docs/connectors/google-calendar.md) · [Local intake](../../docs/intake.md) · [Pilot data flows](../../docs/connectors/pilot-data-flows.md)

### Live polling verification

Work with I02 and I03 to test each approved mode on a small, known source window. Confirm which fields reach Vex, then exercise at least one multi-page read, a resumed poll and consecutive scheduled polls. Reconcile returned objects and changes against known sent and received messages or selected Calendar events. Record the actual time window, page size where configurable, items per page and per poll, calls and elapsed time per poll, and lag to durable capture. For Gmail, record both thread and message counts. For Calendar, record occurrence coverage. Capture any truncation, throttling, policy refusal or continuation failure as a sanitized code.

Use that evidence to set the tested lookback, page and item budgets, cadence and catch-up behavior for the pilot. Report the highest volume exercised and any confirmed limit separately. Leave provider maxima unknown unless verified. If a query is refused, stop the affected mode and route the finding to its owner.

## Rerun after the Calendar setup correction

Run the credential-free slice with the actual `GwsCliCalendarClient` and snapshot adapter. Inject CLI responses at the subprocess boundary, including an empty continuing page, a sanitized blocked continuation, and the same continuation succeeding after opening I01 state again. Verify the original bounds and token, the durable local source, and publication only after explicit approval. Retain token-mode tests in I03. Complete I02 and I03 authorized smoke gates on the intended runner before starting the fresh Vex-only pilot. Keep historical smoke results as regression evidence. Start a new ledger and record the corrected setup, pinned binary, skills, approved scope, sample windows, result counts and remaining coverage gaps. G02 requires successful bounded coverage for both providers, not just a cleared error message. [I02 Gmail](i02-gmail-adapter.md) · [I03 Calendar](i03-google-calendar-adapter.md)

## Credential-free integration

Run the test with a fresh temporary vault, an isolated `XDG_STATE_HOME` for intake, correlation and review, and a separate `VEX_STATE_DIR` for search. Supply explicit vault, connection, policy and actor identities. Disable external calls and use a fixed clock and synthetic inputs. Use I02 and I03 with fake clients, I01's `IntakeService.run_poll()` and `process_next()`, and the I04 and I05 public interfaces from the accepted revisions. Inject a deterministic extractor at the I05 boundary. Exercise the installed CLI in subprocesses for manual capture, intake status, proposal review and apply, validation and search. Keep the actual vault writer, receipts, state reopening and LanceDB index in the test.

Seed a Contact with a unique verified email, an Organization and its Account, a linked Opportunity, and a waiting Task with a review date. Include a same-name Contact and a distinct thread with a matching subject. Script pages and checkpoints so the same run covers a missed poll and a retried delivery. Use positive meeting lineage or an explicit reviewed link to tie the email context and Calendar occurrence to the same relationship. Cover an ambiguous link in a companion case.

| Scenario | Required assertions |
| --- | --- |
| Initial Gmail and Calendar capture | Poll at least two pages within a finite window. Advance the checkpoint only with durable jobs and evidence or an explicit unavailability result. Keep one local source identity per scoped message or occurrence. Restart with provider access disabled and open both the captured Gmail text and Calendar description. Assert zero new canonical artifacts before approval. Preserve Gmail directions, ordered thread citations and Calendar occurrence identity. One relationship timeline includes both sources with the Calendar occurrence labeled scheduled. |
| Log and stage | Stage the routine Activity in the default pilot path. Exercise the existing policy-approved auto-log separately with an audience-approved source and explicit fixture policy. Stage the waiting Task action and any material commercial change. An acknowledgment preserves the Task and its review date. A later reply supplying the requested material proposes completing that Task. Cite the newly contributed evidence. An ambiguous identity or meeting link stays in review. |
| Review, apply and retrieve | Inspect the exact diff with current evidence and target revisions. Approve a source without its suggested effect in one case. Dismiss a separate unpublished source and verify all of its pending proposals close locally. Apply a reviewed proposal through the supported CLI and require a successful terminal decision, atomic Markdown effects and one receipt. Confirm F02 relationships and waiting-task semantics. Validate the vault, then search for the accepted change. Match the citation's vault, record, relative path, heading or lines, and byte revision to current Markdown. Compare canonical proposal and target evidence links to the accepted sources. |
| Replay and isolation | Reprocess overlap, duplicate labels, a late older reply and a repeated triage call. Preserve the current source revisions and one active thread brief. Assert no duplicate Activity, Task effect or receipt and no reopening of a dismissal. Keep the same-subject thread and its commitments separate. A second incremental update with a distinct action can stage a distinct proposal. |
| Occurrences and transport recovery | Move and explicitly cancel one recurring occurrence while preserving its original slot identity and its siblings. Exercise the token API client's expired checkpoint and bounded reconciliation. Exercise an incomplete rolling snapshot separately and confirm that missing events alone produce reconciliation candidates. An outage or failed page leaves the last durable boundary recoverable. The unaffected connection can keep processing. |
| Restart and stale decisions | Interrupt intake after a committed page and around the vault-write/receipt boundary. Reopen SQLite and resume through public APIs. Compare IDs, record bytes and receipts with the uninterrupted result. Interrupt approved apply after receipt and retry the same operation ID. Change a target or evidence revision after review and verify a fresh review is required and zero partial effects land. |
| Manual capture and access | Capture the same synthetic note and confirmed summary twice with one capture ID. Assert one accepted artifact and provenance. Check that a policy hold, restricted excerpt or pending private proposal stays out of ordinary retrieval and printed diagnostics. Revoke access and confirm future reads and writes stop for that connection, with cleanup tested against the documented retention policy. |

Place synthetic canary values in restricted inputs and provider error bodies. Scan the working tree, Git-tracked paths, CLI output, diagnostics and search results for those canaries, raw inputs and operational state. Assert valid canonical links after every successful write and compare bytes, semantic counts and receipts after retry, rejection and replay. Check search refresh through the normal L03 path. If refresh fails, require a visible lag state and verify recovery to the accepted revision. Keep provider behavior assertions appropriate to each transport. [Source fixtures](../source-ingestion.md) · [I04 context](i04-threads-meeting-correlation.md) · [I05 review](i05-triage-proposal-review.md)

## Vex-only pilot runbook

1. Record the tested commit, dependency acceptance evidence, operator and publication audience, separate state and vault paths, pinned executable and approved transport mode for each connection. Confirm the mailbox binding, Calendar allowlist and private-event handling, bounded read settings, and signed-off data flows. Use one active intake runner per logical pilot vault. Keep credentials, checkpoint state, prompts, private proposals and any provider content in the approved local locations outside the vault and code Git repositories. Confirm cleanup and revocation before enabling the connections.
2. Seed Vex from an approved baseline using the L05 manifest flow if migration is needed. Record its date and relationship coverage. Use crm-logic documentation and implementation history to identify expected workflow behavior and reusable logic, then translate applicable cases into Vex acceptance criteria. Agree on bounded source windows, timezone, poll cadence, page budget, labels, timing rules and cutoff before the pilot. Run the bounded Vex pilot long enough to exercise required source cases, recovery and review outcomes. Extend it only when a required case lacks evidence; a fixed one-week duration is not required.
3. Independently label eligible work from the approved source window and CRM context. Reconcile provider views and the seeded Vex context against captured, staged, accepted, missed and insufficient-evidence outcomes. Record the evidence for each label and any limitation in source visibility or initial CRM context. Do not calculate comparative crm-logic scores or require crm-logic to run during the pilot.
4. Each scheduled cycle, poll to the configured budget, drain eligible work, refresh correlation and triage changed groups. Use `vex --vault VAULT --json intake status` to inspect safe counts and health. Open captured source text from the review item, inspect the citations and exact publication diff, then approve or dismiss with the expected revision. Validate and retrieve accepted changes through the CLI. Mark manual correction, catch-up work and stale re-review in the pilot ledger. Preserve original event and availability times through replay. Record whether the index caught up to the accepted record.
5. On a provider refusal, access or retention failure, stop the affected connection or run. Record safe error codes, time range and coverage affected. Resume through the approved mode after the owning package clears the issue. Where a provider remains blocked, use synthetic fixtures or separately authorized operator summaries and label them as such. A default-window CLI smoke or manual substitute cannot satisfy the bounded live adapter gate.
6. At cutoff, reconcile all labeled work against Vex outcomes. Record pending, failed, missed, insufficient-evidence and out-of-scope cases explicitly. Close each test connection or document its approved continuation. Verify due retention and index cleanup. Preserve only sanitized aggregate evidence in this repository.

## Measurement contract

Use a private, versioned ledger with one row per distinct actionable CRM effect the operator independently labels as warranted within the agreed scope. The evaluation unit can be an Activity, Task creation or transition, or a material record update. Set its identity from the relationship and action with source lineage. Multiple messages, repeated deliveries, approval retries and revisions that support the same action share a row. A genuinely separate commitment has a separate row. Keep no-action and out-of-scope labels with reasons for audit. Score in-scope missed effects and effects lacking enough captured evidence alongside produced effects.

Each row records a pseudonymous effect ID, source mode, lineage class, effect kind, eligibility and exclusion reason, event and source-availability timestamps, first durable log or actionable review timestamp, first accepted-write timestamp, terminal result at cutoff, manual change flag, correction reason, receipt and citation verification, and health window. Use UTC timestamps and the declared operator timezone for daily totals. Keep any private mappings, paths, IDs and verification material in authorized local state. Reports carry aggregate counts, versions, coverage gaps and sanitized reason codes. crm-logic references may be recorded as design provenance, but do not score or compare its runtime outcomes.

Publish the mode breakdown using Gmail, Calendar, manual and mixed as mutually exclusive categories. A manual summary that fills a Gmail or Calendar evidence gap stays linked to its original effect and counts as manual entry. Count queued or applied work only when the effect matches the independently labeled target and action.

| Measure | Calculation |
| --- | --- |
| **Share accepted without manual entry** | Divide the number of correct, durable Vex effects accepted by cutoff with zero operator-entered CRM fields or operator-authored supporting evidence by all independently labeled, in-scope warranted effects. Count a policy auto-log and an unchanged explicit approval in the numerator. Selecting a citation or clicking approve is review. Supplying a missing CRM value, choosing a different target, editing proposed business content, or writing a summary required to produce the effect is manual entry. Report the numerator split by automatic log and unchanged approval, with counts and percentages overall and by source. |
| Acceptance and manual work | Report accepted with manual entry, pending, dismissed with reason, failed and missed counts. A rejected false proposal belongs in the quality tally. A warranted effect with a rejected incorrect suggestion remains unresolved until a correct effect lands. Also report unchanged acceptances divided by all correct accepted effects to show reviewer effort among accepted work. State its denominator separately. Mark zero denominators as unavailable. |
| Timely interaction coverage | For the PRD's healthy scheduled-sync measure, divide in-scope labeled interactions durably logged or staged for actionable review within 15 minutes of first provider availability by all labeled in-scope interactions in healthy periods. Count each interaction once. Record how availability was established, use a cadence and page budget capable of supporting the target, and report unknown availability, outage intervals and all-period coverage separately. |
| Review effort and quality | Record Vex active inbox and briefing review minutes, including verification, corrections and manual entry, separately from passive wait. Report sample size and scope without claiming improvement over crm-logic. Count missed material follow-ups, false links, unsupported effects, duplicate canonical effects, failed writes and unauthorized records or excerpts. Capture review backlog, connector lag and accepted-write-to-index lag for K03. |

Use a synthetic reporting fixture with 12 warranted effects, including four auto-logs, three unchanged approvals, two corrected approvals, one pending effect and two missed effects. Assert a headline rate of 7/12 and an unchanged share among acceptances of 7/9. An extra replay or a dismissed false proposal leaves both denominators fixed. Add a zero-denominator case.

Treat the PRD's 30% median review-time reduction as a future comparative calibration target; G02 makes no review-time improvement claim without a baseline. Record Vex review effort and timely coverage with denominators as operational observations, and treat the PRD's 90% timely coverage as a calibration target rather than a G02 pass threshold. The plan calls for reporting the share accepted without manual entry and sets no numerical threshold for that share. The fixture gate requires zero duplicate canonical Activities, zero lost accepted writes and zero unauthorized disclosure. An observed failure of those invariants in a live run blocks completion pending a verified fix. [PRD targets](../prd.md) · [Implementation plan](../implementation-plan.md)

## Acceptance and handoff

1. Run `uv run --locked pytest tests/integration/test_personal_intake.py` and the README lock, sync, lint, full test and build commands. Record revision, platform, commands, outcomes and fixture evidence for each table row. Keep credential-free checks runnable in CI.
2. Confirm G01 acceptance, I02/I03 component qualification, and the integrated I05 handoff. Record the two live modes, effective scope verification and bounded capture evidence. For each provider, verify one eligible content-bearing item offline through review. Verify a live approval through the CLI with a durable receipt, canonical citations and cited search. Record dismissal or deferral without publication and verify the Git and ordinary search boundary.
3. Complete the bounded Vex-only pilot, reconcile the ledger, and record the score, denominator breakdown, review effort, quality counts, privacy and recovery results, and limits of the evidence. Publish aggregate evidence in the runbook and a sanitized handoff for K03. Keep a private copy of the run configuration and ledger under the approved retention policy.
4. Update G02 and I01/I02/I03 tracker rows with the evidence links, exact results, open dependencies and gate decision. Accept I01, I02 and I03 only when G02's prerequisite acceptance, credential-free integration, authorized live coverage, Vex-only pilot and integrity checks pass. Keep incomplete runs pending and identify the failed or missing condition in the tracker. [Tracker](../../outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx)

See [I02](i02-gmail-adapter.md) and [I03](i03-google-calendar-adapter.md) for qualification and the [sanitized live findings](../../docs/connectors/gwscli-live-findings.md) for earlier observations.

## G02 live review-queue milestone, 2026-12-14

Implemented the installed poll and candidate review path described by the local-evidence spec. Credential-free verification passed: `uv lock --check`, `uv sync --locked --all-groups`, `uv run --locked ruff check src tests`, `uv run --locked pytest` (151 passed), and `uv build`. Synthetic installed-CLI Gmail and Calendar tests exercise poll, queue listing, candidate triage, private proposal display and no canonical write before approval.

A fresh bounded live run through Vex polled two pages from each configured provider and captured four Gmail plus four Calendar items. It left eight queued candidates. One real candidate per provider was opened offline after restart and triaged; both proposals remain pending. The pilot vault contains no canonical Markdown from those pending decisions. The private source evidence and proposal payloads remain outside the repository; normal search does not index private source text. The user has the exact local identifiers and commands in the handoff for offline inspection.

Milestone complete: the live review queue is ready for the operator. **G02 remains open** until the pending decisions and publication receipts, canonical validation, local Git remote sync and cited search are verified, and all other bounded coverage/reconciliation criteria above have evidence. Do not infer full live acceptance from the two-page queue run.

## Source-only approval and CRM follow-up milestone, 2026-12-16

After implementing bounded source-published follow-up, the operator approved the Source Artifact only through installed `vex review ... --apply` with the current review revision and no `--include-effect` flags. L01 committed one Source Artifact receipt; no Contact, Organization, Lead, Activity, Task, or Opportunity was written. The candidate remains `source_published`; its encrypted source and the existing three private CRM effects remain available through the original evidence expiry. The proposal now displays the Source Artifact as existing, pins its current revision, and keeps the three effects pending for later user review and a separate L01 batch.

Restarted offline verification: `vex intake review` reports eight queued/reviewable items and the source-published candidate with its proposal reference; `vex evidence open` reopens the captured source; `vex review` returns the source-published diff and all three pending effect IDs. `vex validate` reports a valid vault. An ordinary-search query for a phrase present only in the captured body returns zero results. The private evidence expires on its original 30-day schedule (2027-01-13 UTC); review does not extend it. The effect decision remains pending. **G02 remains open** pending that decision and publication verification, the other queue decisions, and remaining bounded coverage, reconciliation, Git sync, and search acceptance evidence.

## Private-candidate decision milestone, 2026-12-16

Implemented and specified the offline decision path for the existing private queue; see [private-candidate decisions](../private-candidate-decisions.md) and [I05 evidence](i05-triage-proposal-review.md). The installed CLI now supports exact private proposal review and explicit apply with zero or selected CRM effects, dismiss, and defer. I01 metadata migration preserves the existing queue and encrypted references. The repo-local triage skill walks the operator through these choices one candidate at a time. Focused installed-CLI and decision tests passed (13 tests); the full repository lock/sync/lint/test/build check set passed earlier in this implementation session (162 tests).

The offline queue listing reports eight items (two with pending proposals, six awaiting triage). No live item was approved, dismissed, or deferred in this milestone, and no pending decision has published Markdown. **G02 remains open** pending the user's decisions and verification of the resulting L01 receipts, canonical records, validation, sync and cited search, in addition to the remaining gate criteria. This decision milestone is not evidence of full G02 acceptance.
# G02 execution note, 2026-12-13

Credential-free result: `uv lock --check`, `uv sync --locked --all-groups`, `uv run --locked ruff check src tests`, `uv run --locked pytest` (150 passed), and `uv build` pass. The new evidence CLI, existing proposal apply test, and personal intake integration pass together. The synthetic Calendar flow verifies encrypted capture precedes page checkpoint acceptance, reopens offline after IntakeService restart, writes no Calendar artifact before processing, and keeps the private description out of ordinary search. Live preflight verified gwscli 1.0.6.1026726559, packaged skill gwscli 1.0.0, the active operator account, Gmail and Calendar schemas/minimal read scopes, two bounded Gmail IDs-only pages, and a bounded `primary` Calendar read. No live source body/description was durably captured or reviewed. G02 remains open: G01 is not accepted, F04 is not qualified for this evidence flow, explicit approval/dismissal and receipt recovery are incomplete, and the bounded Vex-only pilot has not run.

### Default-account setup milestone (2026-12-21)

The installed CLI configured Gmail and primary Calendar in a disposable macOS
vault using the existing gwscli session and Keychain. Running setup twice
returned the same vault identity. The credential-free
[personal intake integration test](../../tests/integration/test_personal_intake.py)
starts from an empty directory, blocks an account mismatch, reopens encrypted
Gmail evidence, approves linked Organization, Contact, Lead and Task effects,
and applies a Calendar follow-up to the existing Lead. It checks title-based
paths, approval replay, vault validation and cited retrieval.

The actual session exposes Gmail and Calendar read grants plus write grants.
Both connectors require an explicit read grant and restrict Vex to read actions.
Additional session grants are permitted. The G02 live pilot still requires
qualified connected-model evidence handling, combined approval and cited retrieval. Setup did not read provider
items.

With the operator's existing Google session, both bounded polls succeeded in
the same local pilot vault. The Gmail and primary Calendar commands each used
a three-page budget and accepted six items. Both connections saved a
checkpoint. The 12 items remained in the private review queue and vault
validation succeeded. Live proposal approval and cited CRM retrieval remain
open.

## Implementation evidence (2026-12-26) — first live approval and cited retrieval

The operator qualified the connected pi agent session (Qwen4 via a controlled
tailnet inference endpoint) for live Google evidence handling; the decision and
allowed fields are recorded in [the pilot data flows](../../docs/connectors/pilot-data-flows.md#model-decision).

Offline review of the 12 queued candidates opened all six Gmail bodies and the
available Calendar descriptions within retention; three Calendar items had no
description and expire 2026-12-28. The operator selected the Boardy referral
for Suren Pillai (Gmail candidate_4). One proposal staged four interdependent effects (Organization Partnerpad, Contact Suren Pillai without a verified email,
Lead at prospect, and a todo Task) and was applied in one L01 batch under a
single operation ID with the reviewed revision. Verification: the candidate left
the active queue (12 -> 11), `vex validate` returned valid with no issues, a
durable receipt was written to `.vex-audit/`, and cited keyword search returned
the Lead with its record revision, Markdown path, and evidence citation. The
Source Artifact published metadata only (sender, subject, timestamps); the raw
body remains encrypted locally. One earlier apply attempt failed closed with
`invalid_input` because a selected effect ID did not match the staged proposal;
the retry with the stored ID succeeded and no partial effects landed.

G02 remains open: remaining bounded live coverage, dismissal/deferral outcomes,
the pilot ledger, and the operator's Git-sharing decision are outstanding.

Update (same day): the operator dismissed candidates 8, 10, and 11 (three
untitled Calendar standup occurrences) as `not_actionable` after identifying
them through a bounded provider read and the new event-title capture. Each
dismissal was a source-only private proposal dismissed with its own operation
ID; all three left the active queue (17 -> 14), vault validation stayed clean
with no Markdown added, and ordinary search returns no standup records while
the approved Lead remains retrievable. This satisfies the dismissal-without-
publication boundary for the pilot.

Final queue disposition (same day), operator-directed:

- Applied: the Padilla counsel proposal (email-verified Contact and Farcove
  Law Organization; the invoice itself was labeled a procurement item, not a
  CRM item) and the Erispe referral proposal (Organization, Contact, prospect
  Lead, and Task), each in one batch with a durable receipt.
- Deferred: the iTransfer/DA5 term-sheet comment notification
  (`waiting_for_context`) until Drive integration supplies the document.
- Dismissed without publication: the Dec 21 team-call recap and its Calendar
  occurrence (`out_of_scope`), the earlier Pillai pitch (`duplicate`), and the
  remaining eight standup occurrences (`not_actionable`).
- Final state: one deferred item, fourteen dismissed, three processed; vault
  validation clean; dismissed evidence purged immediately (`evidence_unavailable`
  on reopen); deferred evidence retained to its 2027-01-20 expiry.

Privacy scan: raw-evidence canaries (transaction hash, recap platform text,
note URLs, raw phrases) appear in no vault Markdown; the only deliberate
overlap is the approved Pillai summary. Provider-native IDs appear only in the
Source Artifact metadata. A private pilot ledger (`g02-ledger-v1`) records
three warranted effects accepted without manual entry (share 3/3), eight
no-action labels, one pending deferral, and zero duplicates, lost writes, or
unauthorized disclosure. Timely 15-minute coverage is unavailable because the
run used manual bounded polls, not a scheduled cadence.

G02 remains open pending the operator's vault Git-sharing decision and the
final gate decision; the tracker row records the same state.

Vault sharing and clone verification (2026-12-26, operator-approved):

- The pilot vault was committed and pushed to the separate **private** GitHub
  repository `jjanuszczak/vex-live-pilot-vault`. The first commit contains the
  vault marker, `.gitignore` (excluding `.vex-local/` and `.obsidian/`), the
  13 approved Markdown records (including three Source Artifact metadata-only
  records whose sender/subject/recipient fields were reviewed for audience),
  and three apply receipts. No evidence, queue, checkpoints, pending proposals,
  or search index is in the vault tree.
- A fresh clone at `/tmp/vex-clone-test` validated cleanly (`valid: true`, zero
  issues), built its own local index, and cited search returned all four Pillai
  records with matching Markdown paths, byte revisions, and evidence citations.
  The teammate boundary holds: the clone holds approved Markdown only.

Aggregated pilot evidence (sanitized, for K03):

- Sample: 12 captured source items (6 Gmail, 6 Calendar) plus 6 titled
  Calendar backfill occurrences; 18 queue candidates dispositioned.
- Warranted effects independently labeled by the operator: 3 (two referral
  pursuits, one counsel relationship); all 3 accepted without manual entry
  (share 3/3; unchanged approvals, fields entirely from evidence).
- No-action labels: 8 rows (procurement invoice, internal recap, duplicate,
  5 standup occurrence groups). Pending: 1 (term-sheet item deferred for Drive
  integration, evidence retained to 2027-01-20). Missed: 0.
- Quality: zero duplicate canonical effects, zero lost accepted writes, zero
  unauthorized disclosure (canary scan clean). Dismissal purged evidence
  immediately; deferred evidence retained to expiry.
- Limits: manual bounded polls only, so 15-minute timely coverage is
  unavailable; review effort is approximate (~40 active minutes in one
  session); no scheduled cadence, no crm-logic comparison, and live
  interruption/restart scenarios rest on the credential-free suites.

Gate decision: awaiting the operator's accept/extend call. Accepting G02
supplies the final pilot evidence for I01, I02, and I03 and the sanitized
handoff K03 consumes.

## Gate decision: G02 accepted (2026-12-26)

The operator accepted G02. The bounded Vex-only pilot, its dispositions,
ledger, privacy scan, retention results, private-repo sharing, and clone
verification above are the acceptance evidence. I01, I02, and I03 carry this
as their final live pilot evidence; their tracker rows are updated accordingly.

Connection continuation at cutoff: both Google connections remain authorized
with saved checkpoints so the deferred term-sheet item (evidence retained to
2027-01-20) can be re-reviewed after Drive integration (C03) supplies the
term-sheet document. Retention sweeps run on startup and during polling; the
three description-less Calendar captures expired and were dismissed before
expiry. The sanitized aggregate section above is the K03 handoff.
