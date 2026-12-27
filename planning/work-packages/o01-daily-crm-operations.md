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
