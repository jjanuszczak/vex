# Vex implementation plan

Status: Architecture baseline agreed. Release targets are provisional.

The first deliverable is a usable local vault and CLI. Prove collaboration with two offline clones early. Build the web app after the core local workflows work with real CRM data. Use synthetic fixtures and crm-logic examples for development. Move real records after reviewing the import manifest and vault membership.

## Implementation sequence

1. **Publish the contracts.** Create the repository and CI, agree on the record and command fixtures, and publish the connector and intake fixtures. These are independent pieces with separate owners. Provider access and account-fit checks can start at the same time.
2. **Build the offline foundation in parallel.** Assign the vault engine, Git sync, LanceDB projection, CLI and migration separately. Use fixture vaults while the real components are under development. In parallel, build the intake queue and the Gmail and Calendar adapters against the intake contract. The first integration gate is two offline clones that can edit, search and reconcile their changes.
3. **Run the sales workflow end to end.** Combine captured evidence, thread and meeting correlation, triage and CLI review. An approved change must reach Markdown and become searchable. Run a bounded Vex-only personal pilot with offline Gmail and Calendar evidence review before publication. Measure how often the operator can accept a change without entering data again.
4. **Add briefs, RAG and research.** Develop relationship briefs and cited answers against indexed fixtures. Develop research and lead-review skills against the command contract. Integrate with the live pilot once staged review works and score citation support and follow-up quality.
5. **Integrate team and web access.** Develop the remote API and web app against the published command and query fixtures while the local pilot runs. Release after the local workflow is proven. Verify round-trips from the web back to a local Git checkout and isolation between vaults.
6. **Complete the connector set.** Build Granola, Meet, Drive, WhatsApp and Telegram adapters in parallel as access and contracts permit. Each adapter has its own tests and release decision. Slack and Google Chat can follow without changing the shared chat or thread workflow.

## After G02

G02 accepted the bounded Gmail and Calendar pilot. The next local milestone pairs relationship intelligence with daily CRM work. Start K01, K02, K03, T01 and the fixture-based T02 work against their start dependencies. Start O01 with the Task queue and manual Activity workflow. O02 adds scheduled polling and intake health so K03 can measure timely coverage when a qualified schedule is running. A new agent session can pick this up from the [K01–T02 handoff](../docs/k01-t02-handoff.md).

K01, K02, K03, T01, and T02 are now Complete, and G03 is in progress pending its operator session. The next local milestone is **O01 (daily CRM operations)**, which is unblocked (start after G02, accept after L04 and I05). A new agent session can pick it up from the [O01 handoff](../docs/o01-handoff.md); O02 follows to enable K03's timely-coverage measurement.

O01, O02, and C04 (WhatsApp, including its restricted-evidence capture handoff and the 2026-12-29 operator triage run) are now Complete; G03 remains in progress pending its operator session. The current connector focus is **C03 (Google Drive files)**, which is unblocked (start after F03, accept after F01, I01, I04, F04). A new agent session can pick it up from the [C03 handoff](../docs/c03-handoff.md); C01, C02, and C05 complete the first-connector set that G04 accepts.

| Timing | Delivery |
| --- | --- |
| First local iteration | K01 context and citation fixtures, K02 research and lead review fixtures, K03 baseline scorecard, O01 Task and Activity workflows, and O02 read-only intake health. |
| Before the team pilot | Complete K01–K03 acceptance, T01 hosted acceptance and T02 review. Exercise O01 conversion and Opportunity review locally and use an available supported operational workflow in the browser-to-clone walkthrough. Exercise authorized scheduling under O02. |
| In parallel where authorized | Qualify C03 Drive access for the deferred G02 item if it remains actionable within its evidence retention window. |
| After G03 | Accept X06 data reconciliation and X07 reporting once prerequisites are met. Proceed with X08 data exchange and retention and X09 workflow administration when there is an operator use case and the dependent authorization and storage paths are ready. Preserve G04 and X03–X05 sequencing. |

Keep the [reviewed referral workflow](../docs/skill-map.md#build-the-referral-workflow) as the existing intake entry point. K02 extends it with research, refresh and lead review. O01 owns conversion and progression. Scoring-method administration retains its [existing product requirement](vex-create-lead-breakdown.md#product-requirement-for-scoring-methods).

### Default Google intake milestone

1. L04 and I01 own `vex setup`, private state provisioning and account-bound
   default polls. I02 and I03 keep their bounded read transports. C04 can reuse
   the setup workflow after its linked store and chat allowlist qualify.
2. L01 owns title-based paths for creates. L05 uses the same rule for import
   plans and resolves existing links against the vault snapshot. G01 exercises
   validation, retrieval and sync with both old and new paths.
3. F04 qualifies connected-model processing for each live provider. I05 owns
   the agent workflow and typed review. Stage useful related effects in the
   normal triage pass and retain revision-checked approval.
4. G02 runs from an empty vault with the installed commands and the authenticated
   default Google account. Record setup and resume, bounded capture from both
   providers, a connected-model proposal, combined approval, readable files,
   cited search and duplicate-free replay. Track missed warranted effects,
   incorrect proposals and acceptance without manual re-entry. Run the same
   flow with fixtures before live qualification.

## Team onboarding and daily use

The [team onboarding and daily use plan](work-packages/team-usability-plan.md)
defines U01–U10, their start and acceptance dependencies, and the dispatch and
integration sequence. The first three waves (U01–U10) are complete on fixture evidence;
the plan records each wave's results and the remaining live evidence. Deployed team
coverage remains gated by G03, and C03 remains in progress. The tracker
lists the packages under Team usability.

## Customer service

The [customer service delivery plan](work-packages/customer-service-plan.md)
defines CS01–CS07, the fixture handoffs and the shared-pilot gate. Start with
the case contract and dispatch the workflow, clocks, intake and shared queue
against its fixtures. CS07 is follow-on work gated by pilot evidence.

## Parallel work packages

`Start after` is the earliest handoff for implementation. Work that starts on fixtures can continue while other packages are in build. `Accept after` lists additional integrations or release gates. The file boundaries are proposed ownership scopes. Choose one owner per row before assigning names or dates.

| ID | Phase | Work package | Start after | Accept after | Owns | Acceptance evidence |
| --- | --- | --- | --- | --- | --- | --- |
| F01 | Foundation | Repository and CI | | | Packaging, CI and test runner | Fresh checkout runs fixture tests with no provider credentials. |
| F02 | Foundation | CRM and command contracts | | | Record and CLI/API contracts, CRM fixtures | Versioned entities, Product links, revision errors and JSON examples are agreed. |
| F03 | Foundation | Source and adapter contracts | | | Source schemas, adapter interfaces and source fixtures | Canonical source examples validate and sent, received and threaded fixtures replay. |
| F04 | Foundation | Provider access and data flows | | | Connector coverage matrix and pilot data-flow decisions | Document account fit, supported capture modes, scopes and retention for each planned provider. |
| L01 | Local vault | Vault engine and validation | F02 | F01 | Vault parser, record graph and mutation service | Preserve Markdown on typed edits, reject stale changes and validate multi-record writes. |
| L02 | Local vault | Git sync and conflicts | F02 | F01, L01 | Git sync, candidate validation and audit integration | Two clones sync and retain conflicting changes for review. |
| L03 | Local vault | LanceDB projection and search | F02 | F01, L01 | Local indexing, retrieval and embedding adapter | Index an uncommitted edit, cite its source, handle deletion and rebuild from a checkout. |
| L04 | Local vault | Developer and agent CLI | F02 | F01, L01, L02, L03 | Local CLI and JSON interface | Create, validate, search and sync records offline or after reconnection as applicable. |
| L05 | Local vault | crm-logic migration | F02 | F01, L01 | Importer, field mapping and migration fixtures | Import twice with identical results and preserve links and investment offering details. |
| G01 | Local vault | Offline foundation gate | L04 | L05 | Offline integration tests | Demonstrate Obsidian, CLI, cited local search and sync across two clones. |
| I01 | Intake | Queue and capture policy | F03 | F01, L01 | Durable intake, source identity, retention and manual capture | Replay and partial failure yield one accepted source revision and no duplicate activity. |
| I02 | Intake | Gmail adapter | F03 | F01, I01, F04 | Gmail adapter and credential-free tests | Capture sent and received messages through timestamp-window polling, deduplicate overlap replay, and document older edits/deletions as unsupported. |
| I03 | Intake | Google Calendar adapter | F03 | F01, I01, F04 | Calendar adapter and credential-free tests | Replay a recurring event, update a single occurrence and handle cancellation. |
| I04 | Intake | Threads and meeting correlation | F03 | I01 | Shared conversation and meeting links | One thread brief updates without duplicate tasks, and separate chat threads stay separate. |
| I05 | Intake | Triage and proposal review | F02 | L01, L04, I01, I04 | Triage skill, proposal lifecycle and CLI review commands | Auto-log a policy-approved activity and apply an approved proposal once. |
| G02 | Intake | Personal intake pilot gate | I05 | G01, I02, I03 | Intake integration tests and pilot measurement | Prove private offline source review, explicit publication, and report the share of updates accepted without manual entry. |
| K01 | Intelligence | [Relationship briefs and cited answers](work-packages/k01-relationship-briefs-cited-answers.md) | F02 | L03, I04 | Briefs, context assembly and cited answers | Build four cited views with partial-context and offline evidence fallbacks. |
| K02 | Intelligence | [Research and lead-review skills](work-packages/k02-research-lead-review.md) | F02 | I05, K01 | Bounded research, record refresh and lead review | Produce cited research and a revision-checked typed proposal. |
| K03 | Intelligence | [Pilot evaluation suite](work-packages/k03-pilot-evaluation.md) | F02 | G02, K01, K02 | Labeled evaluation set and pilot scorecard | Report review effort, accepted effects, missed actions and citation support with denominators. |
| O01 | Operations | [Daily CRM Operations](work-packages/o01-daily-crm-operations.md) | G02 | L04, I05 | Task and Activity workflows, Lead conversion, Opportunity lifecycle and handoff | Log an interaction, reuse a Task and apply a reviewed commercial change once. |
| O02 | Operations | [Intake health and scheduling](work-packages/o02-intake-health-scheduling.md) | G02 | I01, I02, I03 | Bounded local polling, health and operator recovery | Demonstrate restart, access refusal and measurable lag under an approved schedule. |
| T01 | Team and web | [Hosted API and vault access](work-packages/t01-hosted-api-vault-access.md) | F02 | L01, L02, L03, I05 | Authenticated API, protected Git acceptance, projection and team access | Prove authorized hosted writes, revocation, vault isolation and recovery. |
| T02 | Team and web | [Web dashboard and review](work-packages/t02-web-dashboard-review.md) | F02 | T01 | Browser views, review, editing and client fixtures | Review in the web app and pull an accepted edit into an offline-capable clone. |
| G03 | Team and web | Team pilot gate | T02 | G02, K03 | Remote integration and recovery tests | Prove concurrent edits, cross-vault isolation and recovery from accepted Git history. |
| C01 | First connectors | Granola notes | F03 | F01, I01, F04 | Granola adapter and tests | Import authorized notes with meeting provenance and replay safely. |
| C02 | First connectors | Google Meet notes | F03 | F01, I01, I04, F04 | Meet adapter and tests | Link notes and transcripts to an event and identify the backing Drive file. |
| C03 | First connectors | [Google Drive files](work-packages/c03-google-drive-files.md) | F03 | F01, I01, I04, F04 | Drive adapter and tests | Ingest authorized file revisions and deduplicate the Meet copy. |
| C04 | First connectors | [WhatsApp](work-packages/c04-whatsapp-wacli.md) | F03 | F01, I01, I04, F04 | WhatsApp adapter and tests | Publish a supported capture mode and preserve reply provenance. |
| C05 | First connectors | [Telegram](work-packages/c05-telegram-better-tg-cli.md) | F03 | F01, I01, I04, F04 | Telegram adapter and tests | Ingest permitted chats and preserve reply links on replay. |
| G04 | First connectors | Packaged release gate | G03 | C01, C02, C03, C04, C05 | Packaging and connector release checks | Publish verified capture modes and prove the shared workflow with live or approved import fixtures. |
| X01 | Follow-on | Slack | F03 | G04, I01, I04 | Slack adapter and tests | Add Slack with existing chat and thread rules. |
| X02 | Follow-on | Google Chat | F03 | G04, I01, I04 | Google Chat adapter and tests | Preserve two distinct threads in one space without changing the shared chat model. |
| X03 | Follow-on | Engagement handoff | F02 | G04, L01 | Opportunity-to-Engagement skill and workflow | Apply a won handoff through an auditable, atomic change. |
| X04 | Follow-on | Advanced product matching | F02 | G04, K01 | Product matching skill and ranking evaluation | Suggest available Products with buyer fit and supporting evidence. |
| X05 | Follow-on | Finance workflows | F02 | G04, L05, X03 | Delivery finance commands and skills | Exercise the imported finance records through a representative engagement. |
| X06 | Follow-on | [Data quality and reconciliation](work-packages/x06-data-quality-reconciliation.md) | L05 | G03, L01, L05 | Read-only hygiene audit, migration reconciliation and reviewed identity cleanup | Reconcile blocked imports and prove recovery for any enabled managed merge. |
| X07 | Follow-on | [Reporting, forecasting and saved views](work-packages/x07-reporting-forecasting-saved-views.md) | O01 | G03, L03, O01 | Shared report math, saved filters, segments and forecasts | Reconcile mixed-currency and missing-history fixtures across CLI and web. |
| X08 | Follow-on | [Governed data exchange and retention](work-packages/x08-governed-data-exchange.md) | F02 | G03, L01, L05, T01 | Reviewed import/export, bulk changes, consent and retention review | Prove revision-pinned exchange, scoped exports and auditable retention decisions. |
| X09 | Follow-on | [Workflow administration](work-packages/x09-workflow-administration.md) | O02 | G03, O01, O02, T01 | Versioned assignment and alert policies, previews and rollback | Activate one reviewed rule and verify permissions, retries and rollback. |
| CS01 | Customer service | [Case contract and vault integrity](work-packages/cs01-case-contract.md) | F02 | L01, L02 | Canonical Cases and events, source claims and acceptance validation | Validate old and new vaults and reject competing transitions and source claims. |
| CS02 | Customer service | [Manual case operations](work-packages/cs02-case-operations.md) | CS01 | L04, O01, I05 | Case commands, local workflow and Activity/Task effects | Exercise offline assignment, customer update, closure, reopen and exact replay. |
| CS03 | Customer service | [Service levels and metrics](work-packages/cs03-service-levels.md) | CS01 | CS02 | Versioned calendars, entitlements, clocks and reports | Reproduce deadlines and attainment from fixed-clock fixtures. |
| CS04 | Customer service | [Reviewed support intake](work-packages/cs04-support-intake.md) | CS01 | CS02, I01, I02, I04, I05, F04 | Mailbox matching, private proposals and reviewed evidence | Replay capture and approval with zero duplicate or wrong-Account effects. |
| CS05 | Customer service | [Shared case queue and account context](work-packages/cs05-case-queue.md) | CS01 | CS02, CS03, L03, T01, T02, K01 | Hosted/browser queue, projection and cited Account context | Prove authorized shared edits, isolation and cited clone readback. |
| CS06 | Customer service | [Customer service pilot](work-packages/cs06-support-pilot.md) | CS02 | CS03, CS04, CS05, G03, O02 | Integrated rehearsal, live runbook and rollout decision | Record fixture and authorized pilot evidence and a tested fallback. |
| CS07 | Customer service | [Internal reminders and engineering integration](work-packages/cs07-support-automation.md) | CS06 | X09 | Support reminder delivery and bounded engineering observation | Verify delivery recovery, rule rollback and independent case outcomes. |

Assign owners by work package and include its ID in the worktree, PR and acceptance evidence. Developers and agents work against shared fixtures and keep implementation within the assigned scope. Each contract has one owner. Propose shared schema or command changes separately so consumer branches can update together. Mark a package complete after its acceptance evidence and prerequisites are checked.

### Foundation handoff specs

Assign each of these packages independently. F01 owns the shared project setup. F02 and F03 own separate contract packages and fixtures. F04 works from public documentation and authorized test accounts. Run both contract suites on the F01 scaffold once the branches come together.

- [F01 Repository and CI](work-packages/f01-repository-ci.md)
- [F02 CRM record and command contracts](work-packages/f02-crm-command-contracts.md)
- [F03 Source and adapter contracts](work-packages/f03-source-adapter-contracts.md)
- [F04 Provider access and data flows](work-packages/f04-provider-access-data-flows.md)

See the [foundation implementation review](work-packages/foundation-review.md) for observed acceptance evidence and contract findings.

### Local vault handoff specs

- [L01 Vault engine and validation](work-packages/l01-vault-engine-validation.md)
- [L02 Git sync and conflicts](work-packages/l02-git-sync-conflicts.md)
- [L03 LanceDB projection and search](work-packages/l03-lancedb-projection-search.md)
- [L04 Developer and agent CLI](work-packages/l04-developer-agent-cli.md)
- [L05 crm-logic migration](work-packages/l05-crm-logic-migration.md)

Publish L01's interfaces first so L02, L03 and L05 can implement against fixtures. L04 can use service doubles until those integrations land.

### Offline gate and intake handoffs

| Handoff | First implementation task |
| --- | --- |
| [G01 Offline foundation gate](work-packages/g01-offline-foundation-gate.md) | Exercise the installed CLI, approved migration, cited working-tree search and gated Git sync in a synthetic two-clone test. Record Obsidian and provisioned-model results separately. |
| [I01 Queue and capture policy](work-packages/i01-queue-capture-policy.md) | Publish durable page acceptance, lease processing and accepted evidence interfaces using F03 fixtures. |
| [I02 Gmail adapter](work-packages/i02-gmail-adapter.md) | Qualify Google’s supported `gwscli` using the packaged skills and action schemas. Harden the bounded Gmail transport, restart and publication path. |
| [I03 Google Calendar adapter](work-packages/i03-google-calendar-adapter.md) | Requalify bounded Calendar snapshots with supported `gwscli` on explicitly selected calendars. Document missing-item, recurrence and cancellation coverage. |
| [I04 Threads and meeting correlation](work-packages/i04-threads-meeting-correlation.md) | Build source graph and meeting context with a fake I01 accepted source reader. Publish context and binding shapes for I05. |
| [I05 Triage and proposal review](work-packages/i05-triage-proposal-review.md) | Implement the policy and review service against F02 fixtures, then connect I01 evidence and I04 context. |
| [G02 Personal intake pilot gate](work-packages/g02-personal-intake-pilot-gate.md) | Exercise capture through cited retrieval in a credential-free integration test, then measure the authorized Vex-only pilot with offline local evidence review. |

G01 can build its fixture workflow in parallel with intake. I02 and I03 can build their independent mapping and checkpoint cases using a fake I01 runner. I04 can assemble fixture context while I01 implements the accepted source reader. I05 can build lifecycle and approval against fake evidence and context. The acceptance dependencies in the package table still apply.

Use the [implementation tracker](../outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx) for owners, status, target dates, blockers and PR links. This plan owns the scope and acceptance criteria. Share one working copy of the tracker for team updates.

## Release gates by phase

| Phase | Deliverable | Exit criteria |
| --- | --- | --- |
| 0. Prove offline editing and sync | Two Git clones, an Obsidian-compatible fixture, a draft schema validator and a LanceDB spike. | Both editors work offline. On reconnection, independent changes publish and a conflicting change preserves both versions for review. An invalid candidate stays off the shared branch. An uncommitted edit appears in local retrieval and a committed snapshot can rebuild an equivalent published index. |
| 1. Ship the local vault and CLI | Versioned schema, templates, import, validation, local record and relationship commands, Product inventory and Opportunity links, local search, Git sync and JSON output. | From a fresh checkout with the embedding model provisioned, a developer and a local agent can read and edit records, link an available Product to an Opportunity, validate, review a diff and retrieve cited evidence while offline. An Obsidian save is visible to the CLI and a CLI edit opens correctly in Obsidian. |
| 2. Run daily intake | Versioned intake schema and adapter contract, Gmail and Calendar pilot connectors, manual intake, durable queue, agent triage and CLI proposal review. | Email and Calendar fixtures contribute to one relationship timeline and a reviewable next action. Adapter fixtures pass validation, replay and source revisions. Tests cover expired cursors, cancellation and partial outages. The personal pilot verifies isolated local evidence and approval through Git and cited search. |
| 3. Deliver briefs, RAG and research | Local relationship brief, full-text and hybrid retrieval, cited answers, bounded public research and draft notes. | Users can trace material claims to a record, distinguish local edits from published versions and correct suggested actions. Compare local keyword and hybrid retrieval on the evaluation set. Measure quality and review time against the baseline. |
| 4. Ship the shared vault and web app | Private Git sync and access controls for a pilot team, hosted dashboard and edit/review UI, remote agent API, audit and recovery drills. | Two offline editors, a web editor and an ingestion agent sync against one vault. Every accepted change returns to a local checkout through Git. Conflicts keep recoverable edits. A second vault leaks zero results or metadata. Restore from Git and known operational backups. |
| 5. Complete the first connector set | Granola and Google Meet notes, Google Drive files, WhatsApp and Telegram. Start access and account-fit checks during the pilot. | Each supported mode passes the same adapter acceptance suite. The same meeting discovered in Calendar, notes and Drive produces linked evidence, while the same underlying document is indexed once. WhatsApp and Telegram feed the same chat workflow. |
| 6. Extend sources and workflows | Slack and Google Chat adapters, opportunity-to-engagement handoff, advanced product matching and finance workflows. | Add a new chat provider without changing the canonical chat model or the existing agent skill. Deliver each workflow with an operator acceptance example. |

## What to carry forward from crm-logic

- Use the current schema and journey specs for business semantics. Preserve the distinctions between identity, relationship, inventory, a commercial pursuit and won work. Use Product as the shared model for sellable inventory across industries.
- Carry forward staged intake, source references, thread-aware task signals, waiting-task review dates and the relationship-first daily brief. Preserve conservative matching, including the existing policy of anchoring WhatsApp and meeting-note enrichment to known business context.
- Use crm-logic's API shapes, templates, manager workflows and tests as references and fixtures. Reuse the same validation package across the standalone CLI, Git acceptance checks, web app, automation and remote agent API. Generate the vault catalog from records. Record audit events in commits and per-operation records so the team can update unrelated files independently.
- Preserve stable IDs where valid. Map aliases such as `deal-value` to `commercial-value`, import `Deal-Flow/` records into `Products/` as investment offerings, and resolve wikilinks. Preserve source and Opportunity links and map fundraising-specific data to category-specific attributes. Retain unrecognized fields for reconciliation. Report unresolved links, collisions, deprecated fields and counts by record type before import. Require an idempotent rerun, sample human check and a way back to the source checkout.

## First working slice

1. Open a fixture vault in Obsidian. Edit a relationship note directly. Create a linked Activity and Task through the CLI. Add a Product and link it to two buyer Opportunities to test reusable inventory. Confirm clean diffs and preserve unrelated Markdown edits.
2. Retrieve the changed note from the local LanceDB index with a citation while offline. Run validation and commit the edits. Reconnect and publish to a private test remote.
3. From a second clone, publish an independent edit and resolve a competing edit using the base and both proposed versions. Test invalid YAML, duplicate source IDs, delete-versus-edit and a remote update during sync.
4. Replay Gmail and Calendar fixtures through intake. Stage a source-backed proposal and apply it through the CLI. Test resync after losing a connector cursor.
5. After the local pilot, wire a web review and edit to the same Git acceptance path. Pull the web edit into Obsidian and verify the hosted dashboard catches up to the accepted commit.

## Connector delivery

Use one synthetic G04 trial vault to exercise the [Drive](work-packages/c03-google-drive-files.md), [WhatsApp](work-packages/c04-whatsapp-wacli.md) and [Telegram](work-packages/c05-telegram-better-tg-cli.md) handoffs together. Select a Drive document and provide a C02 fixture with the exact backing ID. Ingest one request and one explicit reply in each messaging provider, with the reply arriving first on one path. Include a chat reference to the selected file and another to an unselected file. Treat the first as a reviewed evidence association and verify the second cannot trigger a fetch. Replay all three sources after an injected queue failure. Expect one Drive evidence item with two provenance references, one source record per eligible message, separate provider reply chains and no duplicate proposal from replay. Use synthetic data until the selected live accounts and their local data flows pass F04.

- Use the [canonical intake contract and gold standard fixtures](source-ingestion.md) to build the first adapters. Use Gmail and Calendar for the end-to-end pilot and two messaging fixtures to test that downstream workflows are provider-independent.
- Include a Gmail fixture with a received request, a sent reply, a follow-up containing quoted history, and a final reply with the requested document. Replay the same thread and backfill an older message out of order. Verify one source record per message, one updated thread brief, and a single task suggestion supported by the relevant reply.
- Exercise the same thread workflow with normalized chat fixtures. Include two Google Chat threads in one space and a chat with an explicit reply link but no native thread ID. Verify that replies update the right thread or reply chain and never carry a commitment into an unrelated thread.
- Verify supported accounts and access early. Evaluate the official Granola API for available notes, and use Google Meet artifact references and Drive changes for notes and files. [Granola API](https://docs.granola.ai/help-center/sharing/integrations/granola-api), [Meet artifacts](https://developers.google.com/workspace/meet/api/guides/artifacts), [Drive changes](https://developers.google.com/workspace/drive/api/guides/manage-changes)
- For WhatsApp and Telegram, define exactly what each mode can capture. Evaluate Meta's Cloud API for eligible business numbers and the Telegram Bot API for permitted chats. Offer selected import or forwarding where appropriate and document any history or coverage gaps. [Meta WhatsApp Cloud API](https://www.postman.com/meta/whatsapp-business-platform/documentation/wlk6lh4/whatsapp-cloud-api), [Telegram bot access](https://core.telegram.org/bots/faq#what-messages-will-my-bot-get)

## Pilot evaluation

Build a labeled set of sanitized examples and realistic questions. Include exact names, misspellings, aliases, conflicting facts, shared contacts, dated claims and queries with insufficient evidence. Track connector lag, review backlog, proposal corrections, false identity links, recall at top 10, citation support, failed writes and indexed revision lag. Set latency and operating cost targets after measuring on expected data volume. Test restore from accepted Git history and separate operational backups. Test offline editing and search with network access disabled and preprovisioned models. Test invalid local drafts, simultaneous edits, retry after interrupted sync, account revocation and isolation between vaults.

## Decisions and implementation checks

Offline Obsidian, other Markdown editors and the CLI are first-class. The web app and remote API are first-release capabilities built on the local foundation. Access is by vault. Use a separate private vault when the audience differs.

The spike will choose the simplest Git acceptance mechanism that handles offline and hosted edits, verify the pinned LanceDB package and model on the pilot machine, and confirm the Google connector deployment and data flows before the live pilot. Start with one active connector runner per connection and record how to move its cursor and credentials when changing hosts.
