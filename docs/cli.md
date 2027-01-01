# Vex CLI

Install the checkout with `uv sync`, then run `vex`. The CLI calls the vault, search and sync services directly. Keep private vaults in separate data repositories.

For a step-by-step guide for new users, see the [Vex user manual](user-manual.md). In the current private-candidate flow, the Source Artifact diff is metadata-only and its Markdown body is empty; captured provider text stays in encrypted local evidence. Full-source publication with editing or redaction is not implemented.

Global options go before the command:

```sh
vex --vault /path/to/vault --json list --type product
vex --json validate
```

Without `--vault`, Vex selects the nearest parent containing `vex-vault.json`. It never switches to another configured vault. `init` always takes its destination explicitly.

## Commands

| Command | Behavior |
| --- | --- |
| `vex setup PATH --use-default-google` | Initialize or resume a personal macOS vault and bind the active gwscli mailbox and primary calendar for private capture. |
| `vex init PATH --vault-id ID` | Initialize a vault. Repeating the same initialization succeeds. |
| `vex new TYPE --title TITLE --owner-id ID [--id ID] [--fields FILE] [--body FILE] [--operation-id ID]` | Create a schema v1 record. Fields are a JSON object; body is Markdown. An explicit operation ID requires an explicit record ID. |
| `vex get ID` | Return type, fields, relative path, byte revision and body. |
| `vex list [--type TYPE] [--related-to ID] [--category CATEGORY] [--availability STATUS]` | List valid records in type, title and ID order. Product filters select Products. Invalid drafts appear in `invalid_drafts` and are omitted. |
| `vex execute FILE` | Execute one F02 v1 JSON command. Use `-` to read stdin. Create and update use L01; `propose_changes` and `apply_proposal` use the I05 proposal service. |
| `vex validate` | Validate records, references and graph rules in the current working tree. |
| `vex search QUERY [filters] [--limit N]` | Refresh the projection and return ranked results with exact byte revisions and citations. Optional `--source-kind`, `--provider`, `--source-connection`, and `--source-object-id` filters restrict results to canonical Source Artifacts. |
| `vex brief relationship SUBJECT_ID [--as-of TS] [--time-zone TZ]` | Relationship brief: latest verified change, active Lead/Opportunity and Product context, previous interactions, open commitments, and contradictions. Claims cite exact byte revisions pinned to one snapshot. Degrades to extractive fallback when no model is provisioned. |
| `vex brief meeting --occurrence OCC [--subject ID] [--as-of TS]` | Meeting prep for one captured occurrence: participants, open commitments, quiet-hours flag, and missing pre-reads. Cancelled occurrences stay distinct from scheduled ones. |
| `vex brief daily [--as-of TS]` | Daily brief: overdue and due commitments, waiting reviews, upcoming meetings, and items requiring a decision. |
| `vex brief answer QUESTION [--as-of TS] [--limit N] [--semantic]` | Cited answer over keyword retrieval (hybrid when an embedding adapter is provisioned and `--semantic` is set). Returns ranked cited evidence, or an `insufficient_evidence` outcome when nothing matches. |
| `vex ops tasks [--owner-id ID] [--status todo\|waiting] [--related-to ID] [--from DATE] [--to DATE] [--as-of DATE] [--time-zone TZ]` | Grouped open-Task view: `todo` due today / overdue / upcoming / missing date and `waiting` due for review / future review. Dates compare in the operator time zone; counts and record IDs come from one snapshot, ordered by date then stable ID. |
| `vex ops task-complete ID --expected-revision REV --operation-id ID` | Complete a Task from an evidenced completion, direct request, or approved decision. Completion is terminal; replay is canonical. |
| `vex ops task-wait ID --expected-revision REV --review-on DATE --operation-id ID` | Move a Task to waiting with a review date; prior evidence and links are preserved. |
| `vex ops task-reschedule ID --expected-revision REV [--due-on DATE \|--review-on DATE] --operation-id ID` | Change a Task's due or review date. |
| `vex ops task-reassign ID --expected-revision REV --owner-id ID --operation-id ID` | Hand a Task to another owner. The new owner must be a known person record; a denied reassignment is audited and leaves state unchanged. An owner change carries no permission grant. |
| `vex ops task-reuse --file FILE` | Create or reuse one Task for a concrete commitment from a `TaskReuseRequest` JSON file. Ambiguous reuse or assignment routes to review instead of guessing. |
| `vex ops activity --file FILE` | Log an authorized interaction summary from an `ActivityLogRequest` JSON file: participant, relationship and pursuit IDs, occurrence time or known date, kind and status, bundled Task completions and new dated next actions. Completed and cancelled states require evidence. Duplicate delivery or replay of the same intent yields one canonical result; uncertain lineage matches stage an I05 proposal for review. |
| `vex ops transfer-preview --owner-from ID --owner-to ID` | Preview the records and open Tasks included in an owner handover, with the snapshot fingerprint to review against. |
| `vex ops transfer-apply --file FILE` | Apply selected owner changes from a `TransferApplyRequest` JSON file atomically, guarded by the reviewed snapshot fingerprint. Open commitments survive the handover. |
| `vex ops convert --file FILE` | Convert a Lead in one approved operation from a `LeadConversionRequest` JSON file: relationship-only, or commercial with a reused or new Account, linked evidence and relevant open Tasks. Conflicting identities are blocked; replay reuses the linked records. |
| `vex ops opportunity-stage \| opportunity-pause \| opportunity-reopen --file FILE` | Stage a material Opportunity change through the I05 proposal service; apply it with `vex review ID --apply`. Pause requires a named owner and a waiting Task with a review date; reopening requires a reason and a fresh review. |
| `vex ops opportunity-close --file FILE` | Stage a won or lost closeout from an `OpportunityCloseRequest` JSON file with the decision, known rationale, remaining obligations, and loss revisit dates. The approved won Opportunity is the input to delivery setup (X03). |
| `vex ops pipeline [--stale-after-days N] [--owner-id ID] [--as-of DATE] [--time-zone TZ]` | Current-state pipeline exceptions derived from typed fields: overdue commitments, missing owner or next action, and stale verified interaction against a declared cutoff. Missing coverage is reported as unknown. Grouped by owner for weekly review with record citations; recurring metrics belong to X07. |
| `vex case open --file FILE` | Open a case from a call, meeting, or approved off-system summary: Account match, queue, reporter authority, impact/urgency inputs, and receipt time with provenance commit in one batch with the opening event. Unresolved or ambiguous Account matches stay private (staged or review-required). A critical outage requires the incident-channel handoff reference and named responder; Vex records the handoff and never sends anything itself. |
| `vex case assign \| classify \| contact \| wait \| resume \| link \| restore \| resolve \| close \| reopen \| amend --file FILE` | Manual case operations from typed request files, each carrying the case ID, expected revision, and one operation ID. Assign moves a new case to in progress with an attributable event; classify records classification/severity/priority (a critical downgrade needs an authorized supervisor and reason); contact logs inbound interactions or verified outbound customer contacts as Activities with audience-safe summaries and may complete Tasks or add Case-linked commitments; wait requires a dated review; resume and restore return waiting cases to in progress; link records external work with an approved disposition; resolve and close follow the CS01 resolution rules; reopen starts a new work cycle preserving receipt time and prior events; amend stages material Account or reporter-authority changes through I05. Exact repeats of an operation ID are idempotent; reuse for a different intent is `operation_conflict`. |
| `vex case get CASE_ID` / `vex case list [--status S] [--queue Q] [--assignee ID] [--account ID]` | Read one case with its ordered event trail, or list cases filtered by status, queue, assignee, or Account. |

`vex brief` synthesis uses an operator-provisioned model when `VEX_MODEL_BASE_URL` and `VEX_MODEL_ID` are set (OpenAI-compatible chat completions; `VEX_MODEL_API_KEY` optional). Without a provisioned model, or with `--no-model`, briefs use the deterministic extractive fallback and report a `degraded_reason`. Synthesized claims must cite assembled passages; uncitable claims are dropped. Brief output never prints captured source text, credentials, or local evidence paths.
| `vex index status` / `vex index rebuild` | Inspect or explicitly rebuild the local projection. |
| `vex intake poll --provider gmail\|google_calendar\|google_drive --page-budget N` | Poll one default connection configured by setup or by an explicit connection file. Recheck account and read grants before polling. |
| `vex intake poll --connection-file FILE --page-budget N` | Poll one explicitly configured Gmail, Calendar, Drive, or WhatsApp connection through I01. Review capture requires per-connection opt-in and stores text outside the vault. Connection-file Google polls verify the active session mailbox and read grant before polling (`google_account_unknown`, `google_read_scope_missing`, `account_binding_changed` exit 5); Gmail requires an explicitly authorized `account_ref`. WhatsApp polls verify the linked account and store health (`wacli_pairing_required`, `wacli_session_revoked`, `whatsapp_store_unavailable`). Unavailable tools (`gwscli_unavailable`, `wacli_unavailable`) exit 1. The command returns safe counts and reason codes. |
| `vex intake poll --connection-file FILE --page-budget N` (Google Drive) | A Drive connection file carries `file_ids`, the explicit Picker-selected allowlist, plus optional `content_trial_file_ids` (a subset approved for the bounded content trial) and `publish_urls`. Only selected IDs are read; the selection is saved for scheduled runs. |
| `vex intake poll --connection-file FILE --page-budget N` (WhatsApp) | A WhatsApp connection file carries `chat_ids` (the explicit chat allowlist) and an absolute private `store_dir`; `account_ref` is the owner's WhatsApp JID. Only allowlisted chats are read, only metadata is captured, and the provider config is saved for scheduled runs. |
| `vex intake review` | List queued, deferred, policy-review and `source_published` follow-up candidates with metadata, source revisions, proposal IDs and opaque evidence references. |
| `vex intake health` | One safe health result per authorized connection: provider, health reason (never run, healthy, delayed, backoff, empty, reauthorization required, policy hold, paused), actionable queue counts, oldest item age, and evidence nearing expiry. Optional index lag is read from L03 only when the index is available. Never prints cursors or private text. |
| `vex intake schedule show` | Show the persisted bounded schedule and run state for every configured connection. Schedules live outside the vault. |
| `vex intake schedule enable --connection ID [--interval SECONDS] [--page-budget N] [--backlog-limit N]` | Explicitly enable the bounded poll schedule for one connection. A schedule never runs until enabled. |
| `vex intake schedule pause --connection ID` / `vex intake schedule resume --connection ID` | Pause or cleanly resume a connection's schedule without losing durable state. |
| `vex intake run-schedule` | Run every due enabled connection once, bounded by its page budget; overlapping triggers coalesce through the I01 lease. |
| `vex intake catch-up --connection ID [--max-pages N]` | Bounded catch-up polling that stops at a terminal page or the page limit. |
| `vex evidence open REF --revision REV --connection ID` | Open one local evidence item after vault, connection, actor, expiry and revision checks. This is the only CLI command that prints captured source text. |
| `vex review [PROPOSAL_ID]` | Read a published or private proposal and its exact diff. Private candidate payloads stay encrypted outside the vault. Read-only review does not change state. |
| `vex review ID --apply --expected-revision REV --operation-id ID [--include-effect EFFECT_ID]` | Apply a published proposal or approve a private candidate. A combined Source Artifact and selected CRM approval uses one L01 batch. Source-only approval publishes the Source Artifact and keeps unselected effects plus encrypted evidence available offline until the original evidence expiry; the candidate remains `source_published` for a later, separately revision-checked CRM approval. |
| `vex review ID --dismiss --expected-revision REV --operation-id ID --reason CODE` | Dismiss a private candidate, remove it from the active queue, retain deduplication state and purge its captured evidence. Published proposal dismissal still uses the existing proposal writer. |
| `vex review ID --defer --expected-revision REV --operation-id ID [--reason CODE]` | Mark a private candidate deferred while leaving it visible in the queue. Deferral creates no Markdown or provider call. |
| `vex triage --source ID [--policy-file FILE] [--effects-file FILE]` | Accept an accepted Source Artifact ID or private `candidate_ID` from `intake review`. Candidate triage checks current access/evidence/policy, assembles I04 context and can stage selectable CRM effects from a private JSON file outside the repository. It never applies effects. Existing accepted-source routing and explicit routine Activity policy behavior remain separate. |
| `vex sync [--remote NAME] [--branch BRANCH] [--receive-only]` | Sync the current branch's configured upstream. Supply remote and branch when the checkout has no configured upstream. A vault with no remote returns `local_only`. `--receive-only` fetches and fast-forwards only, never publishes local commits, and returns `receive_refused` (exit 4) when the remote branch is missing, outgoing commits exist, or histories diverged. |
| `vex conflict show ID` | Read saved base, local and incoming versions for a conflict. |
| `vex conflict resolve ID --from DIR` | Apply the explicit path resolutions described in the conflict bundle. |

### Scoped source and Drive file search

Use source filters to search approved metadata already stored in the selected vault:

```sh
vex search "Product specification.pdf" --source-kind file --provider google_drive
vex search "Product specification.pdf" --source-kind file --provider google_drive \
  --source-connection CONNECTION_ID --source-object-id FILE_ID
```

These commands search canonical Source Artifacts; they do **not** query live Drive, discover unselected files, or index raw provider bodies. File name and media type are indexed only for approved `file` Source Artifacts. Use `vex get RECORD_ID` to read the complete canonical metadata and citation.

For `execute`, JSON mode writes the native F02 result to stdout. Other commands use `{"cli_version":1,"command":"...","result":{...}}` or the matching `error` object. Diagnostics stay on stderr. The exit codes are:

| Code | Meaning |
| --- | --- |
| 0 | Success, including no results, local-only sync or usable degraded keyword search |
| 1 | I/O, recovery, unavailable dependency or remote failure |
| 2 | Invalid usage/input, unsupported operation or failed validation |
| 3 | Requested record or pending proposal absent |
| 4 | Stale revision, operation conflict, merge conflict, dirty worktree, remote advance, or a refused receive-only sync |
| 5 | Forbidden request or vault identity mismatch |

## Diagnostics

`vex doctor` runs bounded, read-only installation diagnostics. With `--json` it emits the CLI envelope wrapping the U03 report contract v1: `report_version`, a sanitized `vault_id`, and an ordered `checks` list where each entry has a stable `id`, a status from `ok`, `needs_attention`, `unavailable`, `skipped`, a stable `reason`, and optional safe `details` and a supported `next_action`. Check order is Vex runtime, vault selection, Git branch/upstream/worktree, provider tool presence and pinned versions, configured connection health and schedule state, then index status.

A completed diagnostic exits 0 even when checks report issues; standard usage and internal-failure exits still apply. An absent or invalid vault selection reports `vault_missing`/`vault_invalid` and skips vault-dependent checks; a connector-free vault never fails for a missing provider. Doctor performs no poll, fetch, login, install, checkout write, or index rebuild, and never prints credentials, remote URLs, account emails, provider text, checkpoint values, evidence paths, or command output. An offline pass reports last observed health with unverified remote or grant state. See `planning/work-packages/u03-vex-doctor.md` for the full contract.

## Daily CRM operations

O01 owns the daily workflow services. Which operations apply directly and which require review:

- **Apply directly (operator-approved command):** Task complete/wait/reschedule/reassign, Task create-or-reuse, Activity closeout, owner transfer apply, and Lead conversion. Each carries one operation ID, expected revisions where a target exists, and an L01 transactional batch.
- **Require review (staged through I05):** Opportunity stage transitions, pause, won/lost closeout, and reopening; plus Activity closeout when lineage matches are uncertain. Stage with `vex ops opportunity-*`, inspect with `vex review ID`, and apply with `vex review ID --apply --expected-revision REV --operation-id ID`.
- **Services:** L01 (`vex.vault`) owns parsing, validation, revisions and transactional writes; I05 owns proposal staging and revision-checked decisions; I04 lineage decides Activity reuse; O01 owns the workflow queries, bundling, and agent guidance. K01 owns briefing synthesis, K02 research and qualification, and X03 delivery setup from won work.

One human-readable workflow per entry point:

```sh
# Daily task review: grouped commitments, then act on one commitment.
vex ops tasks --as-of 2026-12-28
vex ops task-complete task_ID --expected-revision sha256:... --operation-id op_complete_001

# Post-meeting closeout: one authorized summary bundles completions and next actions.
vex ops activity --file closeout.json

# Weekly pipeline review: exceptions grouped by owner, then decide.
vex ops pipeline --stale-after-days 30 --as-of 2026-12-28

# Handover: preview, then apply the selected records atomically.
vex ops transfer-preview --owner-from contact_ana --owner-to contact_ben
vex ops transfer-apply --file transfer.json

# Conversion and progression: convert once, stage the next transition for review.
vex ops convert --file convert.json
vex ops opportunity-stage --file stage.json
vex review proposal_ID --apply --expected-revision sha256:... --operation-id op_apply_001
```

Read views and command payloads are versioned at `src/vex/operations/contract.py` with published fixtures at `tests/fixtures/operations/v1/`; T02 and K01 consume those shapes. Brief output and ops diagnostics never print captured source text, credentials, or local evidence paths.

## Case operations

CS02 owns manual customer-service case operations. Case, event, transition, and governed-field rules are owned by CS01 (`vex.vault`); the `vex case` commands apply them in one transactional batch per operation: case state, the attributable case event, and any Activity or Task effects commit together or not at all.

Which operations apply directly and which require review:

- **Apply directly (authorized case operator):** assign, classify (routine), log contact, wait, resume, record restoration, resolve, close, reopen. Each carries one operation ID and the expected revision; an exact repeat is idempotent and reuse of an operation ID for a different intent is `operation_conflict`.
- **Require supervisor authorization and reason:** critical severity downgrade, cross-Account correction (staged through `vex case amend` and I05 review), and resolution or closure without customer notification.
- **Require review (staged through I05):** unresolved or ambiguous Account matches at open, Account and reporter-authority amendments, and enhancement referrals with an unapproved delivery commitment. Stage with `vex case open|amend|link`, inspect with `vex review ID`, and apply with `vex review ID --apply --expected-revision REV --operation-id ID`. A denied or stale approval leaves the prior state intact.

One human-readable lifecycle per case:

```sh
# Open from a reviewed summary, assign an eligible operator, then work the case.
vex case open --file open.json
vex case assign --file assign.json          # new -> in_progress with an assigned event
vex case contact --file contact.json        # inbound note or verified outbound contact
vex case wait --file wait.json              # dated review required
vex case resume --file resume.json
vex case resolve --file resolve.json        # customer notification event or supervisor exception
vex case close --file close.json            # confirmation or approved close reason
vex case reopen --file reopen.json          # verified reply or authorized decision

# Reads and review-gated operations
vex case get CASE_ID
vex case list --status waiting_customer --queue cs-tier1
vex case amend --file amend.json            # material change staged through I05
```

Request shapes are versioned at `src/vex/support/case_contract.py` with published fixtures at `tests/fixtures/support_ops/`; CS03–CS05 consume those shapes. Activity and Task effects reuse the O01 wire shapes and ID conventions. Case diagnostics never print captured source text, credentials, or local evidence paths.

## First workflow

Initialize a private data repository and create an Organization:

```sh
vex init /path/to/private-vault --vault-id vault_private
vex --vault /path/to/private-vault new organization \
  --id org_acme --title "Acme Energy" --owner-id user_local
```

Create one shared Product, then link it from two Opportunities using explicit IDs. The Product ID stays stable across both pursuits.

```json
{"category":"energy technology","availability_status":"available"}
```

Save that object as `product-fields.json`, then:

```sh
vex --vault /path/to/private-vault new product --id product_storage \
  --title "Grid storage platform" --owner-id user_local --fields product-fields.json
```

Create each Opportunity with `--fields` JSON containing its buyer link and `product_lines`, for example:

```json
{"stage":"discovery","organization_id":"org_acme","product_lines":[{"product_id":"product_storage"}]}
```

Read a record to obtain its current revision before preparing an update. Save the entire command JSON so an agent can replay it unchanged:

```json
{
  "command_version": 1,
  "vault_id": "vault_private",
  "operation_id": "op_update_001",
  "operation": "update_record",
  "payload": {
    "record_id": "opp_acme_storage",
    "expected_revision": "sha256:replace-with-the-revision-from-get",
    "field_changes": {"stage": "qualified"}
  }
}
```

Run `vex --vault /path/to/private-vault --json execute update.json`. Review suggestions with `vex --vault /path/to/private-vault review`. Applying or dismissing requires the proposal's current byte revision and a fresh operation ID. Use `vex triage --source SOURCE_ID` to inspect accepted message context. Routine automatic Activity logging requires an explicit local policy file; unmatched or duplicate Contact identities go to review.

Obsidian and other Markdown editors can edit the same records offline. Run `vex validate` after edits, inspect citations with `vex search`, then commit the changes explicitly before `vex sync`. Sync refuses a dirty worktree and preserves conflicts for review.

## JSON examples

List output:

```json
{"cli_version":1,"command":"list","result":{"records":[],"invalid_drafts":[]}}
```

Search result fields include the cited vault, record, relative path, exact byte revision, heading path, line coordinates and evidence IDs. `mode` reports `keyword` or `hybrid`; `refresh_state` and `validation_warnings` describe projection freshness.
