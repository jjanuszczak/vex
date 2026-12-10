# Vex connector and source record contract

Status: Proposed version 1 contract. Examples use synthetic data.

## Connector boundary

A connector handles one provider's authorization, discovery, polling or webhook delivery, pagination, cursor recovery, and mapping into a normalized input. One connector can emit several source types. Several connectors can emit the same type. For example, Google Drive can emit a file or a meeting note, and WhatsApp, Telegram, Slack and Google Chat can all emit chat messages.

The connector registers its supported types and capabilities, including live sync, backfill, edits, deletions, and attachments. Delivery IDs and cursors stay in operational state. Shared intake validates and durably queues each normalized input before acknowledging delivery or advancing its checkpoint. The same contract supports a manual import adapter and replayable test fixtures.

Shared intake decides what to retain, resolves identities, correlates evidence, and stages or applies CRM updates under workspace policy. The CLI workflows and agent skills consume normalized records and CRM entities. A new provider for an existing type should require a new adapter and fixtures with no changes to the existing review workflow.

## Canonical source types

| Type | Unit of capture | Type-specific fields |
| --- | --- | --- |
| `email_message` | One sent or received email | Sender, recipients, direction relative to the connected mailbox, subject, mailbox thread reference, optional reply and attachment references |
| `chat_message` | One message in a direct chat, group or channel | Conversation ID, sender, optional thread or reply reference, attachment references |
| `calendar_event` | One event or recurring occurrence | Start and end, all-day flag, event status, organizer, attendees, optional series and occurrence references |
| `meeting_note` | One notes, summary or transcript artifact | Meeting reference when available, note kind, observed meeting time and participants where available |
| `file` | One document or binary file | Name, media type, optional parent container, revision and content checksum where available |
| `app_entry` | One record or submission from a structured app | Entry kind, optional collection and submitter, allowlisted typed fields specific to the entry kind |

Participants are source-level identities. Use labeled provider IDs, email addresses, or display names as observed and retain the evidence used to resolve a CRM Contact. For all-day events use calendar dates and an exclusive end date. Use RFC 3339 timestamps with offsets for timed events and distinguish event time, provider update time and capture time. Capture contact or form entries as typed app entries until there is a demonstrated need for a dedicated source type. A contact entry can supply evidence for a proposed Contact.

## Identity and revision

The envelope includes the intake schema version, source type, provider, connection ID, native object kind and ID, and capture time. It also carries a source URL, upstream revision, observed time, update time, retention classification and type-specific fields where applicable. The adapter declares whether an input is an upsert or an upstream deletion. Use stable pseudonymous connection IDs in shared records.

Here is a normalized upsert from the Telegram adapter. Shared intake applies policy before creating the corresponding vault record. The evidence reference is an opaque pointer to restricted storage.

```json
{
  "intake_version": 1,
  "operation": "upsert",
  "source_kind": "chat_message",
  "origin": {
    "provider": "telegram",
    "connection_id": "conn_sales_telegram",
    "object_kind": "message",
    "object_id": "tg_chat_004/329"
  },
  "captured_at": "2026-12-08T11:15:00+08:00",
  "details": {
    "sent_at": "2026-12-08T11:14:00+08:00",
    "conversation_ref": "tg_chat_004",
    "sender": "tg_party_013"
  },
  "evidence_ref": "evidence_example_329"
}
```

Deduplicate deliveries within a vault by provider, connection, native object kind and scoped object ID. Preserve that object identity across edits. Use the provider's revision or a stable digest of normalized content when revision metadata is unavailable. An identical replay produces no new canonical record or activity. A late replay cannot replace a newer revision. Where the upstream API lacks reliable change ordering, fetch the current object before reconciling conflicting revisions. A calendar cancellation updates event status. Upstream deletion triggers the retention policy and preserves accurately labeled CRM history where permitted.

Cross-source correlation is a separate step. Link a Calendar occurrence, Meet notes and Granola notes to one Activity when a shared meeting reference or reviewed match supports it. Preserve the distinct notes as evidence. When both Meet and Drive see the same underlying Google document, use the verified Drive file ID to recognize the duplicate artifact within the vault, retaining both provenance paths. Keep unrelated items separate even if titles match.

## Message threads across providers

Keep one Source Artifact per eligible email or chat message. Adapters map the provider's conversation, thread and explicit reply identifiers where available. Group by native thread identity scoped to the provider, connection and parent conversation or mailbox. With an explicit reply link and no thread ID, use the known reply chain as context. For messages with neither, use the authorized conversation history as context and preserve individual message citations.

Gmail ingestion includes sent and received mail. A message seen through multiple labels in the same mailbox remains one record. Across mailboxes, preserve both provenance paths and link copies when there is evidence they represent the same message. Google Chat maps the space to the conversation and the native thread to the thread reference. Separate threads in one space remain separate. [Gmail messages](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages), [Gmail threads](https://developers.google.com/workspace/gmail/api/guides/threads), [Google Chat messages](https://developers.google.com/workspace/chat/api/reference/rest/v1/spaces.messages)

Build a chronological thread view from the message records. When a reply arrives, retrieve the relevant prior messages and permitted attachments. Extract the new contribution separately from quoted history and signatures. Use the full context to identify changes, open commitments and who owes the next action. Cite the individual messages behind each proposed change. A reply that supplies a requested document can suggest closing a waiting task. A reply that only acknowledges the request leaves it open.

Refresh the existing thread brief when a message arrives. Consolidate active proposals about the same commitment and preserve separately actionable requests. A late backfill can add context without recreating a task or reviving a dismissed proposal. If earlier messages are unavailable, mark the thread context as partial. A shared subject, channel or space alone is insufficient to join separate threads.

## Canonical records in the vault

All retained source types use the existing `source_artifact` record with a versioned `source_kind` and typed `details`. Source Artifacts keep approved metadata, provenance and a Markdown summary. An Inbox item is work to review. An Activity is what happened. A Note is interpreted relationship knowledge. One Activity can cite several Source Artifacts.

Raw provider payloads, message bodies, transcripts, file bytes, credentials and cursors live outside Git. Commit only material approved for the vault audience. Index only the accepted metadata, summaries and permitted content. A source URL preserves provenance while access to the upstream object remains subject to its own permissions.

## Gold standard examples

Each block is a standalone Source Artifact fixture. Values, links and identifiers are synthetic. The Calendar event and meeting notes show shared meeting lineage. The two messaging fixtures have the same shape and require the same CRM review workflow.

### Gmail email

```markdown
---
schema_version: 1
id: src_gmail_proposal
type: source_artifact
title: Request for a product proposal
owner_id: user_operator
source_kind: email_message
origin:
  provider: gmail
  connection_id: conn_sales_mail
  object_kind: message
  object_id: msg_001
  revision: "1"
captured_at: "2026-12-08T09:02:00+08:00"
visibility: vault
details:
  sent_at: "2026-12-08T09:00:00+08:00"
  direction: received
  subject: Request for a product proposal
  sender: buyer@example.com
  recipients: [sales@example.com]
  thread_ref: thread_010
---
The buyer requested a proposal for 25 licenses.
```

### Google Calendar occurrence

```markdown
---
schema_version: 1
id: src_calendar_diligence
type: source_artifact
title: Diligence review
owner_id: user_operator
source_kind: calendar_event
origin:
  provider: google_calendar
  connection_id: conn_sales_calendar
  object_kind: event
  object_id: calendar_sales/event_027
  revision: "3"
captured_at: "2026-12-08T10:40:00+08:00"
visibility: vault
details:
  starts_at: "2026-12-08T10:00:00+08:00"
  ends_at: "2026-12-08T10:30:00+08:00"
  all_day: false
  status: confirmed
  organizer: sales@example.com
  attendees: [buyer@example.com]
  meeting_ref: meeting_027
---
The calendar records a scheduled diligence review.
```

### Granola meeting note

```markdown
---
schema_version: 1
id: src_granola_diligence
type: source_artifact
title: Diligence review notes
owner_id: user_operator
source_kind: meeting_note
origin:
  provider: granola
  connection_id: conn_operator_notes
  object_kind: note
  object_id: granola_027
  revision: "1"
captured_at: "2026-12-08T10:45:00+08:00"
visibility: vault
details:
  note_kind: summary
  meeting_ref: meeting_027
  participants: [sales@example.com, buyer@example.com]
---
The meeting summary records a request for a security questionnaire.
```

### Google Meet smart note

```markdown
---
schema_version: 1
id: src_meet_diligence
type: source_artifact
title: Diligence review smart notes
owner_id: user_operator
source_kind: meeting_note
origin:
  provider: google_meet
  connection_id: conn_sales_meet
  object_kind: smart_note
  object_id: conference_027/note_001
captured_at: "2026-12-08T10:52:00+08:00"
visibility: vault
details:
  note_kind: summary
  meeting_ref: meeting_027
  backing_file_ref: drive_doc_027
---
The meeting summary records a request to share the deployment timeline.
```

A transcript uses `note_kind: transcript`. When Meet exposes the backing Drive document ID, retain it for exact artifact deduplication. [Google Meet artifact guide](https://developers.google.com/workspace/meet/api/guides/artifacts)

### Google Drive file

```markdown
---
schema_version: 1
id: src_drive_product_sheet
type: source_artifact
title: Product specification
owner_id: user_operator
source_kind: file
origin:
  provider: google_drive
  connection_id: conn_sales_drive
  object_kind: file
  object_id: drive_file_045
  revision: "12"
captured_at: "2026-12-08T11:00:00+08:00"
visibility: vault
details:
  name: Product specification.pdf
  media_type: application/pdf
  container_ref: drive_folder_product
---
The product sheet describes the supported deployment options.
```

### WhatsApp and Telegram messages

```markdown
---
schema_version: 1
id: src_whatsapp_delivery
type: source_artifact
title: Requested delivery date
owner_id: user_operator
source_kind: chat_message
origin:
  provider: whatsapp
  connection_id: conn_sales_whatsapp
  object_kind: message
  object_id: wa_msg_088
captured_at: "2026-12-08T11:12:00+08:00"
visibility: vault
details:
  sent_at: "2026-12-08T11:10:00+08:00"
  conversation_ref: wa_conversation_001
  sender: wa_party_006
---
The buyer asked whether delivery was possible this month.
```

```markdown
---
schema_version: 1
id: src_telegram_delivery
type: source_artifact
title: Delivery location confirmed
owner_id: user_operator
source_kind: chat_message
origin:
  provider: telegram
  connection_id: conn_sales_telegram
  object_kind: message
  object_id: tg_chat_004/329
captured_at: "2026-12-08T11:15:00+08:00"
visibility: vault
details:
  sent_at: "2026-12-08T11:14:00+08:00"
  conversation_ref: tg_chat_004
  sender: tg_party_013
---
The buyer confirmed the delivery location.
```

### Structured app entry

```markdown
---
schema_version: 1
id: src_form_interest
type: source_artifact
title: Product interest form submitted
owner_id: user_operator
source_kind: app_entry
origin:
  provider: example_forms
  connection_id: conn_sales_forms
  object_kind: submission
  object_id: form_interest/response_001
captured_at: "2026-12-08T11:30:00+08:00"
visibility: vault
details:
  entry_kind: product_interest
  collection_ref: form_interest
  submitter: buyer@example.com
  fields:
    product_code: SKU-012
    quantity: 25
---
A prospective buyer submitted a product inquiry for 25 units.
```

## Adapter acceptance

Fixtures cover a normal capture, retry after interruption, replay of the same input, an updated revision, and an out-of-order replay. Test deletion, resync and attachment handling where the provider supports them. Verify scope enforcement, provenance and failure isolation. Validate each gold standard fixture against the schema once the validator ships. An adapter must document exactly which accounts, conversations, history and permissions it supports.
