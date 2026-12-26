# F04 Provider access and data flows

Determine what Vex can ingest from each planned provider for the personal pilot, first connector set and later team deployments. Publish documented account fit, capture modes and data handling so connector developers can test against realistic access boundaries. This package is research and decision documentation. Live adapter code is assigned separately.

## G02 local evidence handoff

Before live G02 content capture, record approval for the actual account, selected collections, explicit provider read grants and fixed read-only connector actions, per-provider field allowlist, evidence storage and encryption, expiry and disconnect, actual model processing and logging, and the shared vault audience. Qualify Gmail and Calendar separately with the existing read-only action contracts. Record the approved request mode and visibility/omission outcomes. Provider refusal blocks that flow until the owner clears it. A successful call and the accepted product design do not establish provider authorization. Update the [pilot data flows](../../docs/connectors/pilot-data-flows.md) with recorded qualification evidence.

## Ownership and inputs

Own `docs/connectors/provider-coverage.md` and `docs/connectors/pilot-data-flows.md`. Read the [PRD release boundaries](../prd.md#release-boundaries), [source contract](../source-ingestion.md), and [access and retention design](../architecture.md#access-and-retention). Start independently with public provider documentation. For account-specific assertions, use an authorized test account or mark the assertion unverified.

## Provider coverage matrix

For every proposed provider and mode, record:

- Release tier and proposed capture mode. Include local polling, guest or bot delivery, webhook, approved export, selected import or forwarding where relevant.
- Account and plan prerequisites, consent actor, administrator involvement, the exact scopes or permission classes required, and whether any platform review, verification or assessment applies to the chosen deployment.
- In-scope sources and data. State whether sent and received items, private and shared collections, history, threads, edits, deletions, attachments and meeting artifacts are available. Distinguish a provider capability from availability on the pilot account.
- Polling or delivery mechanism, cursor and resync behavior, expected coverage gaps, and the fallback mode. Use the source kinds defined by F03.
- Evidence status per row. Use `documented`, `verified on test account`, or `unverified`. Record the documentation date and an official source link. An unknown that would affect the pilot gets an explicit validation step and owner.

| Provider | Release target and investigation |
| --- | --- |
| Gmail | Personal pilot. Check delegated access for incoming and sent messages, timestamp-search coverage and permitted attachment reads. Record that the current polling mode misses later changes to older messages. Determine which scopes and Limited Use terms apply to local processing, the shared vault, hosting and model use. [Scopes](https://developers.google.com/workspace/gmail/api/auth/scopes), [Search/filtering](https://developers.google.com/workspace/gmail/api/guides/filtering), [Workspace user data policy](https://developers.google.com/workspace/workspace-api-user-data-developer-policy) |
| Google Calendar | Personal pilot. Check selected calendars, occurrence identity, cancellations and scope fit. [Scopes](https://developers.google.com/workspace/calendar/api/auth), [Sync](https://developers.google.com/workspace/calendar/api/guides/sync) |
| Manual capture | Personal pilot. Specify user-selected notes or files and what can be stored or shared. Include what happens when an imported artifact is later found by a connector. |
| Granola | First connector set. Check the pilot account plan and API access to selected notes, transcripts and shared spaces. Document supported export or manual capture if automated access is unavailable. [Granola API](https://docs.granola.ai/help-center/sharing/integrations/granola-api) |
| Google Meet | First connector set. Check authorized access to smart notes and transcripts, organizer or participant limits, artifact creation and availability, and backing Drive document keys. [Meet artifacts](https://developers.google.com/workspace/meet/api/guides/artifacts) |
| Google Drive | First connector set. Compare file-selected access with any broader access required for discovery, changes and exports. Test the proposed collection or shared-drive boundary. [Scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth), [Track changes](https://developers.google.com/workspace/drive/api/guides/manage-changes) |
| WhatsApp | First connector set. Establish whether the pilot number and account can use the intended business integration. Assess eligible webhook coverage and approved selected import or forwarding for gaps. Document personal conversation and history coverage explicitly. [Meta WhatsApp Cloud API](https://www.postman.com/meta/whatsapp-business-platform/documentation/wlk6lh4/whatsapp-cloud-api) |
| Telegram | First connector set. Verify which chats a configured bot can access and whether it sees replies, updates and attachments. Document selected import or forwarding as a distinct mode where appropriate. [Telegram bots](https://core.telegram.org/bots/faq#what-messages-will-my-bot-get), [Bot API](https://core.telegram.org/bots/api) |
| Slack | Follow-on. Check workspace installation, event subscriptions, channel visibility, history and thread permissions. [Slack Events API](https://docs.slack.dev/apis/events-api/) |
| Google Chat | Follow-on. Check user and app authorization, supported spaces, event subscriptions and native thread visibility. [Authorization](https://developers.google.com/workspace/chat/authenticate-authorize), [Chat events](https://developers.google.com/workspace/chat/events-overview) |

## Pilot data-flow decisions

Write one data-flow table for the personal pilot and one for the hosted or shared team mode. Include provider, actor, processing host, intake queue, evidence store, model, Markdown vault, Git remote, LanceDB, logs and backups. For each hop, specify which data moves, who can access it, what approval or policy applies and its retention or deletion behavior.

Use the architecture's local runner as the personal-pilot starting point. Keep provider credentials and raw evidence outside Git. Record the proposed retention period or deletion trigger for each data class, including model request logging if a remote model is considered. Distinguish removal from current projections from removal from Git history and existing clones. Define how to revoke a connection, remove or hide expired indexed material, and confirm that the vault audience can view any summaries published to Git.

For Gmail and Calendar, recommend one concrete pilot mode for each of the following:

1. **Ready for fixture work.** A connector developer can build against documented endpoints and captured synthetic shapes immediately.
2. **Eligible for live pilot.** Specify the account type, OAuth consent setup, exact scopes, selected mailbox or calendar, processing location, model access and retention each needs. Identify where team hosting needs a separate decision.
3. **Fallback if access is unverified or unavailable.** Specify a bounded synthetic or approved import workflow and what fidelity it loses.

Keep account names, credentials and real payloads out of the documents. Account-specific validation can use synthetic events in an already authorized environment. Public research and documented assumptions remain deliverable when a live test is unavailable.

## Acceptance and handoff

- Deliver both documents with all provider rows populated or explicitly marked unverified. Every material access claim links to provider evidence.
- Give I02 and I03 a concrete pilot and fallback mode, scope list, connector inputs and exact checks before live use. Send first-release connector owners their supported-mode criteria.
- Walk a single received email, a Calendar cancellation and an imported chat message through the proposed flows. Verify that each can be staged or published under the intended vault rules and that credentials, raw payloads and restricted excerpts have defined handling.
- Document each unresolved access or approval dependency, who needs to resolve it and which live mode it affects. Treat provider authorization as a separate release decision.
