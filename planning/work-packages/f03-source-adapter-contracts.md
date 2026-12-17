# F03 Source and adapter contracts

Define the boundary between a provider adapter and shared intake. Deliver typed source inputs, an adapter interface, and executable fixtures. Gmail, Calendar and later chat adapters should be able to implement their provider logic against this package while the production queue is still being built.

Read the [source ingestion design](../source-ingestion.md), especially the source types, per-message provenance, thread behavior and gold standard examples.

## G02 local evidence handoff

Adapters in G02 use I01's injected restricted writer and return only a scoped opaque reference in the typed source envelope. Use the existing F03 evidence reference and keep canonical projection and replay semantics compatible. If an adapter must report content availability, keep that delivery metadata local and out of canonical projection. Direct adapter callers and fake clients must have a metadata-only path. Test that the reference and captured text cannot reach the canonical projection.

## Ownership and dependencies

Own `src/vex/source_contract/`, `tests/source_contract/`, `tests/fixtures/sources/` and `docs/contracts/sources-v1.md`. Use the Python baseline, Pydantic v2 and PyYAML supplied by [F01](f01-repository-ci.md). Build against self-contained fixtures before F01 or F02 merges. [F02](f02-crm-command-contracts.md) owns the common record envelope. F03 owns fields added to the envelope for a Source Artifact. I01 owns durable storage and queue execution. I02 and I03 own the first live provider adapters. I04 owns CRM thread and meeting correlation.

## Source input contract

Implement a discriminated Pydantic model for the following fields. Publish a JSON schema and field glossary alongside fixtures. Keep provider SDKs and credentials out of this package.

| Field | Contract |
| --- | --- |
| `intake_version`, `operation`, `source_kind` | Required. Version `1`. Operation is `upsert` or `delete`. Kind is one of the six source variants below. |
| `origin` | Required provider, pseudonymous connection ID, native object kind and object ID. Include a provider revision, source update time and URL when available and safe to retain. |
| `captured_at` | Required timestamp in RFC 3339 with an offset. Distinct from provider update time and observed event or message time. |
| `details` | Required typed payload for an upsert. A deletion can supply identity alone. |
| `evidence_ref` | Optional opaque reference to restricted evidence storage. The contract carries metadata and approved fields. Raw provider payloads and file bytes are stored separately. |

Use the following fields for the six payloads. Document required and optional keys. Keep attachment references as opaque IDs or validated upstream references. Use synthetic data in all fixtures.

| Kind | Required fields for initial upserts | Optional fields |
| --- | --- | --- |
| `email_message` | `sent_at`, `direction` relative to the mailbox, `subject`, `sender`, `recipients` | `thread_ref`, `reply_to_ref`, `cc`, `attachment_refs` |
| `chat_message` | `sent_at`, `conversation_ref`, `sender` | `thread_ref`, `reply_to_ref`, `attachment_refs` |
| `calendar_event` | `starts_at`, `ends_at`, `all_day`, `status` | `organizer`, `attendees`, `meeting_ref`, `series_ref`, `occurrence_ref` |
| `meeting_note` | `note_kind` such as `notes`, `summary` or `transcript` | `meeting_ref`, `participants`, `observed_at`, `backing_file_ref` |
| `file` | `name`, `media_type` | `container_ref`, `checksum` |
| `app_entry` | `entry_kind`, `fields` validated against that kind | `collection_ref`, `submitter` |

Timed events require offset timestamps. All-day events use dates and an exclusive end date. For a provider cancellation with no event times, allow a distinct sparse cancellation variant with `status: cancelled` and stable occurrence identity. Preserve the last known dates when I01 projects that revision. Reserve `delete` for actual upstream deletion. Support sent and received email with `direction: sent` or `received`. Messages remain individual records. A native thread key includes provider, connection and conversation or mailbox plus the thread ID. For reply-only messaging, retain the explicit reply reference.

Build a separate `SourceArtifactFields` model with `source_kind`, `origin`, `captured_at`, `visibility: vault` and the approved typed `details`. Its Markdown wrapper is F02's common record envelope. Persisted source fields exclude `operation`, delivery IDs, cursors and restricted queue evidence pointers. Use policy-approved material for the Markdown summary.

## Adapter handoff

Define a small typed boundary and exercise it with a fake adapter. Use explicit dataclasses or Pydantic models for connection configuration and batches, and a Python protocol for the adapter. Inject provider clients, clock and fixtures into adapters. Avoid requiring a provider login to import or test the contract.

- A connector declares its provider, source kinds and available capabilities such as polling, webhook intake, backfill, edits, deletions and attachments. A connection is scoped to one vault and a configured account or collection.
- A polling adapter reads a batch using an opaque checkpoint or cursor supplied by the runner. It returns normalized inputs and a proposed next checkpoint. Support pagination without advancing the resumable checkpoint before the page or batch is durably accepted. An expired cursor produces a typed reset signal so the runner can initiate the provider's reconciliation path.
- A webhook adapter maps a verified delivery to the same input batch. The runner acknowledges once the batch is durable. The provider delivery ID supports retries at the transport layer and is separate from the native object ID.
- Document retryable failures, authorization failures and expired cursors. Per-connection retries and backoff belong to I01 and live adapters. The fake test harness records the order of persist, checkpoint and acknowledgment calls.

## Identity, replay and acceptance fixtures

Use `(vault_id, provider, connection_id, object_kind, object_id)` as the identity tuple. The native ID includes any mailbox, calendar, chat or occurrence scope needed for uniqueness. A revision is separate from identity. Use a provider revision where available, or a stable digest of the normalized object fields that excludes delivery and capture metadata. Treat provider revisions as opaque unless that adapter documents their ordering. For conflicting or older deliveries, use comparable provider change metadata or refetch the current object when ordering is unavailable. Exact replay should resolve to the same identity and revision. Leave proof of durable replay behavior to I01.

Add the following fixtures and tests:

1. Validate all six source types and the gold standard Source Artifact examples. Include invalid version, missing origin, wrong detail variant, timezone-free timestamp and malformed all-day interval.
2. Include a sent Gmail reply, a received reply with quoted text, a duplicate delivery, a later revision, an older replay, and an event cancellation. Preserve message and occurrence identity across these inputs. Use the same thread ID only within its scope.
3. Include two native Google Chat threads in one space and a Telegram or WhatsApp message linked by reply ID alone. Check that their raw mappings expose the references I04 needs. Model a Granola note, a Meet note and a Drive document with both shared meeting lineage and a known backing file ID.
4. In the fake adapter harness, simulate a write failure before acknowledgment. Verify that the prior checkpoint remains in use and the batch can be replayed. Verify a successful paginated batch advances only after persistence.
5. Run `uv run --locked pytest tests/source_contract`. Hand the interface, fixture index and replay cases to I01 through I04 and the connector owners. Identify any cases that need a live provider check.
