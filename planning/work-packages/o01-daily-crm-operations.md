# O01 Daily CRM Operations

Planned. Start after G02. Accept after L04 and I05. Build local operations in this order: Task management, manual Activity and meeting closeout, then Opportunity lifecycle and handoff. T02 can consume stable views and commands as they land. K01 owns briefing synthesis and K02 owns research and qualification. X03 owns delivery setup from won work.

## Interfaces and ownership

Own workflow services and agent guidance for task management, manual Activity logging and Opportunity review. Define typed read views and command fixtures for L04 and future API clients. Read through existing validated vault snapshots. Use current record revisions, actor context, related IDs, evidence IDs and one operation ID per intent. Reuse I05 for material proposals and L01 for transactional apply. If an existing I05 route cannot represent a workflow, extend its contract with the owner before introducing a client entry point. Rules that bind across all writers belong to F02/L01. Start with existing v1 fields. Any new typed field needs a schema, legacy handling and downstream handoff.

### Tasks and handoffs

- List open Tasks grouped by `todo` due today, overdue, upcoming or missing date, and `waiting` due for review or future review. Compare calendar dates in the configured operator time zone. Filter by owner, status, relationship and date range. Order by date then stable ID. Provide counts and record IDs from the same snapshot.
- Create or reuse a Task for a concrete commitment. Identify the owner, related record and action. Ask on ambiguous reuse or assignment. An intake acknowledgment alone leaves the waiting Task active. An evidenced completion, direct request, or approved decision completes it.
- Support reschedule, wait, complete and reassign. Require `review_on` for waiting and keep prior evidence. Preserve open commitments across owner handover. Preview the related records and Tasks included in a transfer and apply selected changes atomically. A record owner change carries no permission grant. Reminders build on the queue once the operator needs delivery beyond the daily brief.

### Activity and post-meeting closeout

- Capture an authorized summary of an actual call, email, meeting or off-system interaction. Resolve participant, relationship and pursuit IDs. Use I04 positive lineage to reuse an existing Activity. Route uncertain matches to review.
- Record occurrence time or known date, kind and status. A Calendar occurrence supports scheduled status. Cancellation and actual completion require the corresponding evidence. Preserve decisions and disputed details with provenance. Put interpretation in a linked Note where appropriate.
- Inspect open Tasks for the same commitments. Bundle justified completions or new dated next actions with the Activity. Preserve evidence and unrelated body text. Duplicate source delivery or replay of the same intent yields one canonical result. A distinct occurrence or action can produce a distinct result.

### Conversion, progression and weekly pipeline review

- Verify Organization and Contact identity and reuse an existing Account when the managed relationship matches. A relationship-only conversion can preserve Contact/Organization without a commercial pursuit. Commercial conversion links or creates the supported Account and Opportunity, links evidence and relevant open Tasks, and marks the Lead converted in one approved operation. Block conflicting identities and reuse an already-converted Lead's linked records on replay.
- For a pursuit present current stage, buyer, products, commercial terms, open commitments and evidence dates. Stage intentional transitions for human review. Pausing needs a named owner and a waiting Task with a review date where follow-up remains. Reopening a closed record requires a reason and fresh review. Record the close decision, known rationale and remaining obligations. Use the approved won Opportunity as the input to X03. Capture known loss reasons and revisit dates with evidence. Preserve unknown fields and prior decisions.
- Derive pipeline exceptions from current typed fields: overdue commitments, missing owner or next action, and stale verified interaction against a declared cutoff. Stage age requires trusted stage transition history. Use unknown when coverage is absent. Weekly review groups exceptions by owner and asks for decisions with record citations. K03 can measure missed actions and corrections. X07 owns recurring analytical metrics.

## Delivery and acceptance

1. Build deterministic Task and pipeline queries with a fixed-clock fixture spanning time zones, date boundaries, legacy missing fields and owner filters. Publish CLI JSON fixtures and one human-readable workflow per entry point.
2. Exercise meeting closeout and a handoff with an existing waiting Task. Test correction, duplicate evidence, a new occurrence and ambiguous identity.
3. Exercise both conversion paths, reused Accounts, progressed and paused Opportunities, lost and won closeout, and reopening. Verify apply is atomic when an effect depends on another and that stale revisions, retries and recovery preserve consistent state.
4. Run the installed workflow from manual interaction through Task reuse, reviewed Opportunity change, committed receipt and cited readback. Preserve Product independence and Markdown body text. Audit a denied reassignment and repeat after reload.
5. Link new skills from the skill map and document which operations can apply directly, which require review and which service is responsible. Hand query fixtures to K01 and T02. Add a G03 operator scenario when capabilities are available without changing gate dependencies.

## Implementation evidence

O01 shipped as `src/vex/operations/` (versioned contract plus `WorkflowService`) with `vex ops` CLI entry points, credential-free fixtures under `tests/operations/` and `tests/fixtures/operations/v1/`, the `vex-daily-operations` skill, and CLI documentation. Writes reuse L01 (`apply_batch`, revisions, receipts, journal recovery); material changes stage through I05 (`ProposalService`); Activity reuse follows I04-style source lineage. No second implementation of vault, sync, or contract rules was added.

The [Create Opportunity](../../.agents/skills/vex-create-opportunity/SKILL.md) and [Lead-to-Opportunity Journey](../../.agents/skills/vex-lead-opportunity-journey/SKILL.md) skills adapt crm-logic's relationship-only and commercial paths to the installed Vex contracts. They check for a distinct buyer initiative before creating a pursuit and keep Lead qualification separate from Opportunity stage evidence. O01 commercial conversion creates a new discovery Opportunity. A match to an existing Opportunity goes to reviewed enrichment and an explicit Lead disposition. The current conversion request has no existing-Opportunity target.

Both skills passed `skill-creator/scripts/quick_validate.py`. A synthetic installed-CLI smoke check staged an Opportunity and linked Task with `vex execute`, applied the proposal with its returned revision, and validated both records. The focused run `.venv/bin/pytest -q tests/operations tests/record_contract` passed 103 tests with temporary XDG data and state. This skill addition leaves the existing O01 gate evidence in place.

Checks (repository root, Python 3.12, uv): `uv lock --check`, `uv run --locked ruff check src tests`, `uv run --locked pytest` (442 passed; 63 focused in `tests/operations`), `uv build`. Focus commands: `uv run --locked pytest tests/operations`.

### Deterministic Task and pipeline queries (acceptance item 1)

`tests/operations/test_task_views.py` uses a fixed clock and covers: group assignment (overdue, due today, upcoming, missing date, review due, review future), ordering by date then stable ID, owner/status/relationship/date-range filters, legacy Tasks missing dates, injected-clock conversion across time zones (20:00 UTC Dec 27 is Dec 28 in Asia/Manila; the same instant is Dec 27 in America/New_York), and snapshot-invalid reporting. `test_pipeline.py` covers overdue commitments, missing owner, missing next action, stale interaction against a declared cutoff, unknown coverage, owner grouping and filters. `TaskListView` and `PipelineExceptionView` enforce counts/total invariants at runtime. Published fixtures: `tests/fixtures/operations/v1/requests/*.json` and `responses/*.json`, validated by `test_contract_fixtures.py`. CLI JSON envelopes and one human-readable workflow per entry point are documented in `docs/cli.md#daily-crm-operations`.

### Meeting closeout and handoff (acceptance item 2)

`test_activity_closeout.py`: closeout bundles justified Task completions and new dated next actions in one atomic L01 batch; completed/cancelled require evidence; scheduled needs an occurrence time; duplicate delivery and replay of the same intent yield one canonical result; a distinct occurrence produces a distinct result; lineage reuse finds the existing Activity; two matches route to an I05 proposal for review; participant identity must resolve to existing Contacts. `test_transfer.py`: preview lists owned records and open Tasks with the snapshot fingerprint; apply is atomic and guarded by the reviewed snapshot; waiting Tasks keep status, review date, and evidence across handover; unselected records and foreign owners are rejected; unknown transfer targets are denied.

### Conversion and Opportunity lifecycle (acceptance item 3)

`test_conversion.py`: relationship-only conversion preserves Contact/Organization without a pursuit; commercial conversion reuses a matching Account (never duplicates), creates an Account only with a title, links evidence and relevant open Tasks, and marks the Lead converted in one approved operation; conflicting identities are blocked; replay reuses the linked records; missing evidence is rejected. `test_opportunity_lifecycle.py`: stage transitions, pause (named owner plus waiting Task with review date), won closeout with obligations, lost closeout with reason and revisit date in the proposal rationale, and reopening requiring a reason and fresh review all stage through I05; a stale target between staging and review yields `stale_revision` with zero partial effects; applying is one revision-checked batch and replay is canonical.

### Installed workflow (acceptance item 4)

`tests/operations/test_installed_workflow.py` runs the installed CLI end to end: Task reuse for a concrete commitment, the grouped task view from the same snapshot, a staged Opportunity change applied through `vex review --apply`, the committed `.vex-audit` receipt, cited search readback pinned to the exact byte revision, Product independence (reusable inventory untouched), preserved human-authored Markdown body text, and a denied reassignment audited with unchanged state after reload (exit 5, `forbidden`).

### Guidance, handoff, and gate notes (acceptance item 5)

`docs/skill-map.md` lists `vex-daily-operations` as Available and documents which operations apply directly (Task lifecycle, Activity closeout, transfer apply, conversion), which require review (Opportunity stage/pause/close/reopen and uncertain Activity lineage via I05), and which service owns each rule. Query fixtures are published for K01 and T02 consumption. G03 operator scenario: add a session step exercising `vex ops tasks`, a denied reassignment, and one staged-and-applied Opportunity transition on the deployed build (see `docs/g03-next-session-checklist.md`); gate dependencies are unchanged.

### Open items

- Live operator walkthrough of the installed daily workflow (manual interaction through closeout and pipeline review) remains for the next operator session; credential-free tests do not prove it.
- Stage age requires trusted stage transition history, which v1 does not carry; current exceptions derive from present typed fields only. A transition-history field needs schema, legacy handling, and downstream handoff before stage-age exceptions ship.
- Interpretation Notes linked from Activity closeouts are operator-authored today; the workflow records the authorized summary in the Activity body and preserves unrelated text.
- O02 adds scheduled polling and intake health; K03 measures timely coverage from those views.
