# Pilot data flows and handling decisions

**Status:** Proposed F04 decisions, based on public documentation reviewed 2026-12-10. No provider account, OAuth app, hosting environment, or model processor was tested. Provider access remains a separate release approval.

## Personal pilot: local vault and CLI

### Chosen modes

| Source | Mode | Data read | Account boundary |
| --- | --- | --- | --- |
| Gmail | Local supported `gwscli` using qualified Gmail read scopes | Metadata by default. Optional selected-message plaintext for authorized local evidence review. Publish only approved metadata, provenance and concise derived evidence. | One mailbox explicitly authorized by its owner |
| Google Calendar | Local supported `gwscli` with qualified Calendar event read grant | Bounded event metadata, status and times, with authorized descriptions for local evidence review. Record recurrence, cancellation and privacy limits. | Calendar IDs explicitly allowlisted by the operator |
| Google Drive | Local supported `gwscli` transport qualified for metadata reads and bounded content; Drive API v3 baseline for versioned revision polling | Picker-selected file IDs only under `drive.file`; metadata capture for every selected file; per-approved-file content trial with a 10 MiB ceiling; no durable raw evidence until F04 controls exist | File owner selects each file through Picker; Vex binds IDs to account, OAuth app, connection, vault and selection version |
| Manual capture | Local user selection | One selected note or file and only the metadata needed for provenance | The operator confirms the item and its intended vault audience |
| WhatsApp (optional local connector) | `wacli` linked-device sync and local read-only extraction, after account-policy review | Messages from explicitly allowlisted chats; best-effort local history | Account owner links device; Vex enforces a chat allowlist |
| Telegram (optional local connector) | `better-tg-cli` user-account session behind a read-only wrapper | Messages/context from explicitly allowlisted chats | Account owner authorizes session; Vex enforces a chat allowlist |

The optional WhatsApp CLI path is a local, unofficial linked-device integration, not a Meta-supported API. The Vex WhatsApp adapter is implemented and credential-free tested, but do not enable recurring capture until the account owner and product/security have reviewed account-policy fit and selected-chat consent. Standard Cloud API and Embedded Signup coexistence remain separate business-only modes; coexistence history is limited to eligible Business App accounts and one-to-one chats. Telegram's CLI also uses a user-account session with wider access than Vex's selected chat set, so the wrapper must enforce the chat allowlist. Both CLI paths remain pending live account and security checks; see [provider coverage](provider-coverage.md) and the [WhatsApp adapter](whatsapp.md).

The [G02 local evidence specification](../../planning/g02-local-evidence-review.md) defines the required content mode. Live qualification for that mode is pending. Use the supported `gwscli`, its packaged skills and discovered action help/schema. Pin the qualified tools and verify an explicit read grant for each provider. Both connectors use fixed read actions and can reuse a session with other grants. Verify the operator, collections, publication audience and permitted processing before live activation. [I02 Gmail](../../planning/work-packages/i02-gmail-adapter.md) · [I03 Calendar](../../planning/work-packages/i03-google-calendar-adapter.md)

### Hop-by-hop flow

| Hop | Data movement | Access | Approval/policy | Retention and deletion |
| --- | --- | --- | --- | --- |
| Provider to connector | Local connector retrieves the current message/event; notifications, if used, carry only a wake-up signal | Operator's authorized local process and provider API | Explicit account OAuth grant; user selects mailbox/calendar IDs. Gmail additionally needs Google policy and OAuth readiness. | Provider remains system of record. Vex does not alter provider content. Disconnect revokes the token and stops fetches. |
| Local CLI to adapter | Supported `gwscli` returns selected Gmail and Calendar data. `wacli` or `better-tg-cli` returns selected chat messages. | Per-account local CLI session and Vex adapter | Enforce fixed reads and provider collection boundaries. | CLI caches, sessions and raw archives stay outside Git. WhatsApp sync is bounded. |
| Connector to restricted evidence store | Approved Gmail plaintext and Calendar description fields with scoped IDs and revisions | Authorized local operator and scoped local triage reader | Opt-in per connection after F04 verifies the fields, grants and audience. | Encrypted local storage outside Git. At most 30 days from successful capture, seven days for incomplete or failed capture. Purge on disconnect or confirmed upstream deletion. |
| Connector to intake queue | Typed F03 source metadata, opaque scoped reference and availability state. Raw evidence uses the separate store. | Local queue scoped to the operator process | Intake durably commits evidence or an explicit availability result with the queue and checkpoint handoff. | Remove queue payloads after processing or after seven days in a failed state. Clear the checkpoint on disconnect or reset. |
| Intake to triage model | The product defaults to the connected agent model. The current live qualification covers local processing only. | Approved processor and operator | Qualify the exact provider, processor, fields, and tool-output path before private evidence enters a connected model. Leave the candidate queued if the path is unqualified. | Follow the approved prompt, tool-log, and retention terms. |
| Intake to Markdown vault | Explicitly approved source metadata, an audience-safe summary, permitted provenance and approved linked CRM effects | Clone holders with access to this vault; vault policy applies | The user confirms publication audience. Never commit secrets, raw bodies, attachments, transcripts, or restricted excerpts. | Accepted source summaries follow vault retention. Removal from current files/index does not remove Git history or existing clones. For mistakenly published sensitive data, follow an incident/history-rewrite process and notify clone holders. |
| Vault to local LanceDB | Index only accepted metadata, approved summaries and content explicitly permitted by vault policy | Same local user/machine as the vault | Index is derivative and cannot broaden the vault audience. | Rebuild or delete the affected vectors on record removal/revocation. Index lives outside Git and is regenerated from accepted working-tree content. |
| Logs and checkpoints | Provider name, pseudonymous connection ID, object ID hash, cursor, counts, timing and error code; no body, token, attachment, or prompt text | Local operator/admin | Redact headers and exception payloads. Treat provider content in errors as sensitive. | Proposed 30 days for diagnostic metadata; delete at disconnect or after incident retention ends. Cursor is deleted when connection is revoked. |
| Backups | G02 excludes private evidence and content-bearing queue state from backups. | Local operator | Verify the evidence path is excluded before enabling capture. | Confirm expiry and purge against the local store and any staged copies. |

The 30-day local evidence window is a proposed product default, not a provider-mandated retention term. Meet transcript entries have a provider-side 30-day lifetime; the Vex local policy should not extend this without a distinct user-facing need and approval. Provider deletion/revocation does not erase copies already pushed to Git or cloned by other people.

### Gmail and Calendar pilot decision cards

#### Gmail

- **Ready for fixture work.** Test one message per source, native thread IDs, sent/received, fixed windows, replay, scoped page tokens and optional local extraction. History cursors and older message changes are future work.
- **Eligible for live pilot.** Verify one authorized mailbox, the necessary service and OAuth client settings, and action-level consent. Prefer qualified `gmail.messages.readonly`, with `gmail.readonly` only if F04 approves and the action requires it. Verify permitted use, disclosure, restricted-data handling and publication audience through F04. [I02 authorization](../../planning/work-packages/i02-gmail-adapter.md#2-operator-setup-and-authorization)
- **Fallback:** Synthetic fixture replay or a manually written summary with a Gmail source link. No Gmail API one-time/bulk export fallback. Manual capture is user-authored context and must not be represented as complete mailbox ingestion.

#### Google Calendar

- **Ready for fixture work.** Test explicitly selected calendars, bounded snapshots, page continuation, missing candidates, positive cancellation evidence and observed recurrence limits. Sync-token polling is a separate mode.
- **Eligible for live pilot:** One operator-owned Google account; OAuth Calendar API enabled; operator authorizes `https://www.googleapis.com/auth/calendar.events.readonly`; locally allowlist each calendar ID; allow other grants on a session with an explicit Calendar read grant; keep connector actions read-only; qualify any connected-model route separately; explicit review of shared-calendar ACLs and private-event behavior. No admin consent is expected for an ordinary personal account, but Workspace policy and public OAuth verification may apply and must be checked on the actual account.
- **Fallback:** Synthetic event/cancellation fixtures or a single manually entered event note. This loses automatic recurrence changes and cancellation discovery.

## Hosted or shared team mode

This flow is a future design. It is not a provider approval or a recommendation to enable Gmail/Drive/Chat restricted data on the hosted service now.

### Hop-by-hop flow

| Hop | Data movement | Access | Approval/policy | Retention and deletion |
| --- | --- | --- | --- | --- |
| Provider to hosted connector | OAuth/webhook data enters a tenant-isolated adapter only for an explicitly selected account, calendar, space, number, or file | Connector service identity scoped to one authorized vault; authorized connector operators under audited access | Provider OAuth/app review, admin approval, security review, user consent, and data-processing terms must all match this deployment. Gmail restricted scopes are a no-go until Google's current requirements are satisfied. | Provider-specific cursor and object selection are revoked on disconnect. No account-wide discovery by default. |
| Webhook/queue | Normalized source input and encrypted pointer to raw evidence; no credential in the queue | Tenant-keyed queue and worker; queue operators are restricted and access logged | Verify webhook signature, replay ID, tenant/connection mapping, allowed source kind, and durable persistence before acknowledgement. | Queue deleted after processing or 7 days if stuck; dead letters contain identifiers and error codes, not payload bodies. |
| Evidence store | Encrypted raw body, attachment, transcript, or selected file only when required | Tenant-scoped service role; break-glass human access requires an approved incident and audit trail | Use separate encryption keys and storage prefixes by vault. Do not expose evidence through global search or cross-vault agent retrieval. | Proposed maximum 30 days after successful intake; purge earlier on source deletion or disconnect unless a legal hold requires a separately governed exception. |
| Processing/model | Minimized, policy-filtered excerpts go to the shared domain/intake service; remote model only if the exact processor, region, logging and training terms are approved | Service account restricted to the current vault; model provider receives only approved context | Obtain user and, where required, administrator approval. Contractually prohibit model training and human review of customer data; disable request retention where supported. Confirm Google Limited Use permits the exact processor flow before sending Google data. | Request logs off by default. If provider request logs cannot be disabled or bounded, do not send sensitive evidence. Processing context expires on completion. |
| Vault/Git publication | Only approved Source Artifact metadata, summaries and citations are committed to that vault's separate Git remote | Members authorized for the entire vault and its history; review and admin roles remain scoped to their vault | Publish only when every clone holder is an intended audience member. A shared vault cannot hide one record from a subset of its members. | Accepted Git history persists until rewritten; existing clones may retain copies after removal. Revocation stops future access but does not erase clones. |
| Hosted index | Index accepted records for one vault only; no raw provider content unless a separately approved source policy allows it | Search API enforces vault access before retrieval; index worker is service-scoped | Same permissions as the Markdown vault. Never query across vaults, even for an agent. | Delete affected vectors and cached snippets when source is removed or access changes; verify with a deletion check. |
| Logs, backups and observability | Counts, timings, pseudonymous IDs, cursor state, approval and deletion events; no raw content or access tokens | Named operations/security roles; audited break-glass for support | Redact provider payloads and authorization headers from traces and exception capture. Encrypt backups and test restore/deletion. | Logs 30 days; evidence backups no more than 30 days; record backup expiry and deletion confirmation. Legal retention exceptions require an explicit policy. |

### Model decision

The connected agent model is the default product workflow. Local inference is an explicit option under the existing local data-flow decision.

**Qualified 2026-12-26 (G02 pilot):** The operator approved the connected pi agent session running Qwen4-35B via the `splash-tailscale` provider (an inference endpoint on the operator's controlled tailnet, treated as local inference) as the qualified processor for live Google evidence in this pilot. Allowed fields: minimized sender/subject/body excerpts for Gmail and title/description/time for Calendar, filtered locally before entering model context. Prompt and tool logs remain in the local pi session store on the operator's Mac; no external prompt retention, no training use. Raw evidence stays encrypted in local state; only the triage output and approved summaries may leave the session. Team mode may use an external model only after the team has approved a named processor, deployment region, access control, prompt/log retention, training terms, and redaction policy. Google Workspace data adds a separate gate: its Limited Use rules and restricted-scope assessment must permit the exact transmission and processing arrangement. If the terms are unclear, keep the feature local or disable model processing. A provider's permission to read an item does not itself authorize Vex to publish its content to a shared vault or transmit it to a model.

## Approval, revocation, deletion

1. **Connect:** Show the account/collection, scopes, data types, retention, local/hosted processor, model destination, and intended vault audience before redirecting to provider consent. Store refresh/access tokens in the OS credential store or a hosted secret manager, never in Markdown, Git, logs, or a source record.
2. **Limit:** Persist the selected mailbox/calendar IDs, file IDs, spaces, chats, or business phone number with the connection. Enforce this boundary in the adapter, not only in UI filters. Reject events from any other connection or collection.
3. **Revoke:** Stop polling and webhook intake, unsubscribe/disable provider watches, revoke or delete tokens, delete cursor/checkpoint and queued deliveries, and mark records whose only evidence was that connection for review. Do not erase CRM history automatically if an approved summary is still valid.
4. **Remove derived evidence:** Delete restricted raw payloads, attachments, transcript fragments, evidence caches, temporary model context, and related index vectors. Record the deletion result without retaining the deleted content. Check backup expiry separately.
5. **Git and audience:** If approved content already entered Git, remove it from the current tree and follow the repository's sensitive-data/history-rewrite process. Notify vault clone holders because a local clone cannot be remotely erased. Confirm every vault member remains an acceptable audience for remaining summaries.
6. **Verify:** Run an access test as a non-member, a local index deletion check, a cache search, a backup expiry check, and a Git history audit. Track the outcome before marking revocation complete.

## Three acceptance walkthroughs

These walkthroughs use synthetic values and F03's typed source kinds. A live account is not available, so the checks establish intended behavior and fixture readiness, not provider authorization.

### 1. One received email

1. Gmail searches bounded thread IDs, enumerates metadata and reads plain text only for approved messages already selected for a Vex page. The restricted store holds eligible plaintext. Durable queue inputs carry scoped metadata and an evidence reference.
2. Shared intake validates `email_message` and deduplicates on vault, provider, connection and message ID. It commits normalized page items and continuation together. The watermark advances only after the terminal page.
3. Local review extracts only the new contribution, removes quoted history/signature from the proposed summary, and cites the individual Source Artifact. It can create a pending Inbox/proposal in the local working tree.
4. On approval, the operator publishes metadata, a short audience-safe summary, and provenance into the selected vault. Raw body, full quoted thread, attachment, token, and restricted excerpt remain outside Git. A vault-member check confirms the whole clone audience is appropriate.

**Checks before live use.** Verify the actual read grant and mailbox, sent and received test messages, two pages, frozen-window replay after failure, and the clone audience. Scan Git, diagnostics and index for raw-body and token canaries.

### 2. One Calendar cancellation

1. Calendar adapter polls one allowlisted calendar and receives a cancellation for one recurring occurrence. It preserves `calendar_id`, `event_id`, `recurringEventId`, occurrence time, status `cancelled`, and provider update time. The cancellation is an update to the occurrence identity, not a second meeting.
2. Intake validates the sparse cancellation contract, matches the existing occurrence, and durably records the current revision before advancing the sync token. If the event's previous detail is unavailable, retain only known status/identity and mark the context partial.
3. Review updates the linked Activity/Inbox state using the cancellation evidence. Do not infer that the entire series was cancelled or delete prior relationship history.
4. An approved vault update records the occurrence cancellation and source link. Any private attendee or description detail not visible to the account is omitted.

**Checks before live use:** select one primary and one secondary calendar; create a recurring series; change one occurrence; cancel that occurrence; replay it; expire the sync token; verify full resync and no series-wide cancellation; test a private event under the actual ACL.

### 3. One imported chat message

1. For manual mode, the operator selects one message and records it as a partial-context `chat_message`. For a CLI mode, the adapter reads one message by native ID from an allowlisted chat and preserves provider, account connection, chat/message IDs, sender, timestamp, and any explicit reply reference. A CLI read does not imply complete history.
2. Raw selected content stays in local restricted evidence storage. Intake validates the source kind and sends the normalized record to the local review queue. A later connector copy remains a separate provenance path until a stable provider ID or reviewed match confirms duplication.
3. The user writes/reviews a concise summary and confirms the vault audience. The published artifact contains only approved summary, source provenance and partial-context label. Private conversation text or attachments are not committed by default.

**Checks before live use:** demonstrate a selected item and explicit reply; test each CLI wrapper against an allowed and denied chat ID; verify no write/raw-API command can pass; verify local-only raw storage; replay one duplicate and one late-arriving WhatsApp message; verify resumable Telegram export; inspect Git, logs and index for excluded content; confirm no automatic team publication. Use manual capture if account/policy checks are incomplete.

For a WhatsApp Business App coexistence import, add these mode-specific checks: confirm the operator qualifies to run Embedded Signup v5; get the business's explicit history-sharing choice; subscribe and process `history`, `smb_message_echoes`, `account_update`, and `smb_app_state_sync`; start synchronization within 24 hours; verify the received one-to-one history window, edited/revoked messages, and live Business App echoes; prove group chats and unsupported companion-device messages are labeled as coverage gaps. The provider documents up to six months of one-to-one history, not group history. These checks require an authorized Meta test environment and remain unrun.

## Open decisions and owners

| Dependency | Owner role | Blocks |
| --- | --- | --- |
| Gmail restricted-scope verification, Google Limited Use assessment, processor/hosting decision and any security assessment | Product/security lead with Gmail connector owner | Any Gmail live pilot beyond credential-free fixtures; all hosted Gmail ingestion |
| Gmail OAuth consent, session and mailbox binding, sent/received paging, plain-text handling and restart | I02 connector owner plus pilot mailbox owner | Gmail live connector acceptance |
| Calendar OAuth project and profile, selected calendar ACLs, private visibility, bounded recurrence and cancellation | I03 connector owner plus pilot calendar owner | Calendar live connector acceptance |
| Personal-pilot local evidence encryption, 30-day deletion job, Git exclusion, token store and local model logging config | F01/platform owner with product/security lead | Processing any live provider payload locally |
| Granola plan entitlement, key scope, selected/shared note permissions, edit/delete and transcript access | C01 owner plus Granola workspace admin | Granola API mode |
| Meet API eligibility, artifact readiness, participant access, OAuth scopes and 30-day transcript entry behavior | C02 owner plus Workspace admin | Meet artifact mode |
| Drive Picker per-file access, chosen collection/shared drive, exports and permission-removal reconciliation | C03 owner plus file/drive owner | Google Drive connector mode |
| `wacli` release review, linked-device account-policy fit, selected-chat consent, history coverage, bounded sync and local archive retention | C04 owner plus WhatsApp account owner | WhatsApp CLI live mode |
| Telegram CLI security/release review, API credential/session storage, selected-chat consent, backfill/edit/delete behavior and wrapper allowlist | C05 owner plus Telegram account owner | Telegram CLI live mode |
| WhatsApp Business Cloud API/coexistence eligibility, webhook subscription, permitted inbound coverage, Meta app review/advanced access and media permissions | C04 owner plus Meta Business admin | Separate official WhatsApp business mode |
| Hosted vault isolation, Google restricted-data security assessment, model processor agreement, backup deletion and clone-holder notification process | Product/security and platform leads | Any hosted/team provider ingestion |

No person names or provider accounts have been supplied, so these roles remain unassigned. F04 acceptance is public documentation and proposed flows; the above account-specific checks remain explicit pre-live gates.
