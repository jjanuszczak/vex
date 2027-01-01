# Vex product requirements

Status: Architecture baseline agreed. Release targets are provisional.

Vex is a relationship-first CRM for a principal operator and a small team. It turns email, meetings and notes into a shared memory of each relationship, with evidence, commitments and the next decision in one place. Developers and agents are the primary users. A local Markdown vault, Obsidian or any text editor, and a scriptable CLI are the primary interfaces. A web app provides remote access to the same records and workflows.

## What the first release must do

1. **Work locally.** Open any authorized vault as plain files. Create and edit records directly in Obsidian, another editor, or the CLI. Validate, browse relationships, review proposals and search the local vault offline. Use a stable JSON output mode for agents and scripts. A personal vault works with local Git and can add a remote when needed.
2. **Capture.** Connect supported email, calendar, chat, meeting note, file and app sources. Let users capture off-system updates manually. Show what each connection can access, what it processed, and what needs attention. Normalize equivalent items from different providers into the same source type.
3. **Make a first pass.** Vex classifies relevant evidence, finds the likely relationship, identifies material changes and proposes the next move. Send ambiguous matches, contradictory facts and consequential updates to a review queue with the proposed change and its evidence. Bundle related proposals so the operator can resolve a thread or meeting at once.
4. **Maintain relationship memory.** Show one brief per relationship with current context, what changed, open commitments, pipeline state, missing evidence and the next action. Link email, calendar events, meeting notes and existing records to the same interaction where the evidence supports that link. Keep contradictory claims visible with their dates and sources.
5. **Research and retrieve.** Answer questions across CRM records with citations. Let Vex run bounded public research for a known person, organization or opportunity, then draft a dated, source-linked research note. Support evidence comparison, fresh follow-up suggestions and a clear insufficient-evidence result.
6. **Collaborate.** Sync offline edits to a private Git remote. Detect conflicting changes, show the competing edits and keep the local work recoverable. Share a distinct vault with each group that needs access.
7. **Manage product inventory.** Create, find and update sellable products and link them to opportunities. Browse by category and availability. Show the product, buyer and progress when reviewing an active sale.
8. **Work remotely.** Browse, review and edit records in the web app. Let remote agents use a scoped API. Show when a local or remote view last synced and which changes are still pending.

## The daily workflow

The home view answers who needs attention, why now and what the operator owes. The relationship brief shows the latest change, the evidence and the current owner. A waiting task identifies who owes the reply and when to check back. A new relevant reply can suggest closing or changing the task.

For email and chat, keep one source record per eligible message, including both sent and received email. Show native threads and reply chains in order where available. Update the existing brief when a new reply changes the next action. Let the reviewer open the exact message behind each suggestion.

For example, an introduction email and its calendar invitation should lead to one relationship briefing. Vex may find an existing organization, identify missing diligence materials and suggest a follow-up. If two people have the same name, Vex stages the candidate matches. The operator can confirm the relationship and accept the follow-up in the same review.

Use the operator's existing `[BLOCKER]`, `[UPDATE]`, `[CLIENT VETTING]` and `[ACTION REQUIRED]` labels in their action feed. Configure screening criteria, meeting guardrails and briefing preferences per workspace or operator. Ship the Manila sleep window and 24-hour pre-read check as profile settings for the initial operator.

### Personal intake setup and triage

A macOS operator starts with a private vault location and an already authenticated
`gwscli` account. One setup action provisions or reuses the vault, Keychain key,
private queue, and Gmail and primary Calendar connections. It preserves
checkpoints on repeat runs and stops if the active account changes. The operator
authorizes the bounded capture and selected collections. Use the same setup
pattern for WhatsApp once C04 qualifies its linked store and chat allowlist.

Keep capture, evidence, and pending proposals device-local. Triage defaults to
the connected model of the agent doing the work. Qualify the provider-to-model
flow before passing evidence into the model or its tool logs. Offer local or
alternate models as explicit options. If the selected model cannot receive the
evidence, keep the item queued. Draft evidence-backed CRM creates, updates and
reuse for review, including related effects from the same referral or follow-up.
Offer plausible matches and missing fields for the operator to resolve before
dependent writes. Apply only the selected revision-checked effects.

## Authority and evidence

| Vex can automate | Human decision or explicit delegation |
| --- | --- |
| Capture permitted evidence, deduplicate replays, classify and propose links | Resolve ambiguous identities and merge entities |
| Log a routine activity against an exact verified identity under workspace policy | Change commercial stage or value, disqualify a lead, or accept a commitment |
| Draft research notes, relationship briefs, task suggestions and message drafts | Publish a material judgment, send an external message or change a calendar event |

Every material recommendation carries its source, date and rationale. Keep observed events, model inferences and human decisions identifiable in the record history, CLI output and web views. Users can trace and correct an automated change. Vex uses the actor's workspace permissions when retrieving evidence or applying a change.

## Record model

Give new Markdown records a readable title slug and stable collision suffix. Keep record identity in frontmatter and paths stable on title edits. Accept existing paths.

Preserve crm-logic's business distinctions. Organization owns identity. Account represents the relationship to that organization. Contact represents a person. Lead is a pre-conversion relationship. Opportunity is a specific commercial pursuit. Product represents an item or offering available for sale. Engagement begins with a commercial commitment, and Workstream belongs to an Engagement. A Note holds interpretation, an Activity records an interaction, a Source Artifact points to evidence, an Inbox item holds intake, and a Task holds a commitment or next action.

A Product can be a physical item, software license, service package or investment offering. It stands on its own and can appear in multiple Opportunities. An Opportunity tracks a specific commercial pursuit with a buyer and can reference multiple Products. It can begin before the buyer selects a product. Product availability belongs to the inventory. Buyer-specific quantity, price and terms belong to the Opportunity.

The first release needs Organization, Account, Contact, Lead, Opportunity, Product, Activity, Note, Source Artifact, Inbox and Task. Import legacy crm-logic Deal records as investment offerings with their source links and fundraising details. Preserve and expose existing Engagement, Workstream and finance records on migration. Expand their dedicated workflows after validating the core intake and relationship loop. Add a canonical proposal record when a review decision must survive restarts, sharing or audit.

Lead scoring starts with a documented B2B method and stores the numeric score and method version together. Planned scoring administration lets a user or authorized agent create or revise a versioned method, validate it, preview score changes, and explicitly activate and rescore. Support different methods for B2B, SMB, and B2C sales as those workflows develop. [Scoring product requirement](vex-create-lead-breakdown.md#product-requirement-for-scoring-methods)

## Customer service extension

A Case tracks one customer's service request, accountable operator, next customer commitment and evidenced outcome. Activities record interactions, Tasks track next actions, and Source Artifacts point to approved evidence. Separate cases can reference the same engineering defect, incident or enhancement while retaining independent customer commitments. Start with internal case handling, reviewed intake from one approved mailbox, and an explicit vault audience. Keep restricted evidence in approved source or evidence systems. See the [customer service delivery plan](work-packages/customer-service-plan.md) for implementation scope and release gates.

## Release measures

Initial pilot targets, to calibrate against a one-week crm-logic baseline and a labeled evaluation set:

- Cut median daily inbox and briefing review time by 30% without increasing missed material follow-ups.
- Log at least 90% of labeled in-scope CRM interactions or queue them for review within 15 minutes during healthy scheduled sync.
- Show a valid citation for every material factual claim in the evaluated RAG answers. At least 90% of sampled claims should be supported by the cited passage.
- From two offline clones, sync simultaneous edits to different records, preserve competing edits to the same field and bring a web edit back into Obsidian by pulling.
- Emit zero duplicate canonical activities on replay, zero silent lost writes in concurrent edit tests and zero unauthorized records or excerpts in access tests.
- Recover canonical records and rebuild the dashboard and search projection from an authorized Git checkout after loss of the index.

## Release boundaries

Begin the personal pilot with Gmail, Google Calendar and manual capture. Target Granola meeting notes, Google Meet notes, Google Drive files, WhatsApp and Telegram in the first packaged connector set. Document the mode and coverage each provider supports before calling it available. Treat Slack and Google Chat as follow-on adapters for the same chat message model. See the [source contracts and examples](source-ingestion.md). Keep advanced product matching, stock fulfillment and delivery finance as follow-on workflows. The personal pilot starts with the local vault and CLI. Team rollout must demonstrate offline collaboration, vault-level access, and web writes that round-trip to Markdown.
