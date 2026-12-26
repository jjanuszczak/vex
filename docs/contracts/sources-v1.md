# Vex source and adapter contracts, v1

This contract defines the provider-neutral boundary between connector adapters and shared intake. Adapters authorize provider access, fetch or receive changes, and map approved metadata into typed source inputs. Shared intake owns durable queueing, retention policy, identity resolution, replay handling, evidence correlation, and CRM proposals. The contract uses synthetic examples and needs no provider credentials.

Machine-readable schemas:

- [sources-v1.schema.json](sources-v1.schema.json) validates normalized intake requests.
- [source-artifact-fields-v1.schema.json](source-artifact-fields-v1.schema.json) validates the approved source fields persisted alongside F02's record envelope.
- The models and helpers live in `src/vex/source_contract/`.

Run the F03 suite with `uv run --locked pytest tests/source_contract`. Run every repository test with `uv run --locked pytest`.

## Normalized source input

Every input has `intake_version: 1`, `operation` (`upsert` or `delete`), `source_kind`, `origin`, and offset-aware `captured_at`. An upsert requires a typed `details` payload. A delete can carry only object identity and revision. `evidence_ref` may point to restricted evidence storage, but the value is not copied into the durable source artifact.

`origin` carries:

| Field | Type and meaning |
| --- | --- |
| `provider` | Nonempty provider key, such as `gmail`, `google_calendar`, `google_chat`, `telegram`, `granola`, `google_meet`, `google_drive`, or an approved app connector. |
| `connection_id` | Pseudonymous local connection key. Do not use an email address or provider account name. |
| `object_kind` | Provider-native object class such as `message`, `event`, `note`, `file`, or `submission`. |
| `object_id` | Opaque native ID, including any provider scope needed to make one object unique. It can contain provider punctuation such as `/`. |
| `revision` | Optional opaque upstream revision. The contract does not infer order from its spelling. |
| `source_updated_at` | Optional provider update time as an offset timestamp. It is separate from source event time and capture time. |
| `url` | Optional HTTP(S) URL when policy allows it to be retained. |

`captured_at`, message `sent_at`, event timestamps, note `observed_at`, and `origin.source_updated_at` use RFC 3339 timestamps with offsets. All-day events use ISO dates and an exclusive end date. URLs, raw message bodies, transcripts, file bytes, credentials, cursors, and delivery IDs do not belong in normalized source details.

## Six source kinds

| `source_kind` | Required upsert details | Optional details |
| --- | --- | --- |
| `email_message` | `sent_at`, `direction` (`sent` or `received`), `subject`, `sender`, one or more `recipients` | `thread_ref`, `reply_to_ref`, `cc`, `attachment_refs` |
| `chat_message` | `sent_at`, `conversation_ref`, `sender` | `thread_ref`, `reply_to_ref`, `attachment_refs` |
| `calendar_event` | `starts_at`, `ends_at`, `all_day`, `status` (`confirmed`, `tentative`, `cancelled`) | `summary`, `organizer`, `attendees`, `meeting_ref`, `series_ref`, `occurrence_ref` |
| `meeting_note` | `note_kind` (`notes`, `summary`, `transcript`) | `meeting_ref`, `participants`, `observed_at`, `backing_file_ref` |
| `file` | `name`, `media_type` | `container_ref`, `checksum` |
| `app_entry` | Allowlisted `entry_kind` and fields validated for that kind | `collection_ref`, `submitter` |

Email messages may carry up to 20 concise single-line `action_strings` (maximum 500 characters each) and a `message_url` linking to the Gmail record. Content-mode adapters must obtain the body only for an explicitly configured local extractor, then remove it before creating `SourceInput`. The raw body is never part of this contract's durable payload.

Calendar events may carry an optional `summary` (the event title, at most 500 characters) so review can identify an event without opening evidence. Event descriptions remain restricted evidence captured through the approved content path, never part of the normalized payload.

The first app-entry allowlist includes `product_interest` (`product_code`, positive integer `quantity`) and `contact_intake` (`full_name`, optional `email` and `organization_name`). A new form kind requires a model and schema update. Unknown form fields are rejected; adapters must not forward arbitrary provider form payloads.

Calendar events validate their interval as well as their types. Timed events need offset-aware datetimes and an end after the start. All-day events need dates and an exclusive end after the start. A sparse cancellation can omit event times only when it carries `status: cancelled` and a stable `occurrence_ref`. This is an upsert of the cancelled event. Reserve `operation: delete` for actual upstream deletion. I01 must retain the last known dates when it projects a sparse cancellation.

## Source Artifact fields and F02 envelope

The persisted `SourceArtifactFields` model contains only `source_kind`, `origin`, `captured_at`, `visibility: vault`, and the approved typed `details`. F02's common `source_artifact` record supplies `schema_version`, `id`, `type`, `title`, `owner_id`, timestamps, relationship IDs, evidence IDs, and `legacy`. `validate_source_artifact()` validates both layers from full frontmatter. The file writer combines their serialized fields while preserving the Markdown body.

The durable projection intentionally drops `operation`, `intake_version`, `evidence_ref`, webhook `delivery_id`, and polling checkpoints. The source artifact stores only policy-approved metadata and summaries. Raw provider content and restricted evidence remain outside Git and outside this package.

The gold examples are Markdown Source Artifacts under `tests/fixtures/sources/gold/`. A received reply fixture points at a synthetic restricted-evidence reference indicating quoted history. The quoted content itself is absent from the normalized fixture and repository.

## Identity, revision, replay and correlation

Shared intake identifies one source by:

```text
(vault_id, provider, connection_id, object_kind, object_id)
```

The revision does not change object identity. `source_identity()` returns that tuple. `source_revision()` returns the upstream opaque `revision` when supplied. Otherwise it hashes canonical normalized details, source kind, and operation. Capture timestamps, evidence pointers, webhook delivery IDs, and cursors are excluded from that fallback digest.

`compare_source_freshness()` first recognizes an identical revision. If revisions differ, it compares `source_updated_at` only when both revisions have a timestamp. Otherwise it returns `unknown`; intake must refetch or stage the conflict for reconciliation. Never compare opaque revision strings lexically. Durable idempotency and storage of accepted revisions belong to I01.

`thread_context_key()` scopes native thread grouping by vault, provider, connection, and the mailbox or chat conversation. Distinct Google Chat thread IDs in one space stay separate. If an explicit `reply_to_ref` exists without a native thread ID, the helper returns a reply-chain key. Messages without either reference return no group key. Each email and chat message remains an individual source record.

`meeting_lineage_key()` exposes an explicit shared `meeting_ref` for I04 correlation. `google_drive_file_key()` exposes the Drive file ID from a Drive file or a Meet note's `backing_file_ref`, so exact duplicates can be joined while retaining both provenance paths. A shared title or channel alone is not a correlation key.

## Adapter handoff

`AdapterDescriptor` declares one provider, supported source kinds, and capabilities for polling, webhooks, backfill, edits, deletions, and attachments. `ConnectionConfig` scopes a pseudonymous connection to one vault and optional account or collection references. It carries no credentials. Inject provider clients and credentials into a concrete adapter.

The `SourceAdapter` protocol has two entry points:

- `poll(PollRequest)` returns a `PollBatch` or typed `CursorExpired` signal.
- `normalize_webhook(connection, verified_delivery)` returns the same normalized `AdapterBatch` shape used by polling.

A poll page carries normalized inputs, `proposed_checkpoint`, and `has_more`. The runner persists the page before saving its proposed checkpoint. On a persistence failure, it retries from the previous checkpoint. Webhook `delivery_id` is transport metadata; acknowledge only after the normalized batch is durable. Construct `VerifiedWebhookDelivery` only after provider signature or authenticity checks.

`RetryableAdapterError` represents temporary provider or transport failures. `AuthorizationAdapterError` represents an authorization failure requiring connection-level attention. A cursor expiry is returned as a typed result so I01 can start the provider-specific reconciliation path. I01 owns retry limits, backoff, checkpoint storage, pagination execution, and durable acknowledgment behavior.

## Fixtures and provider checks

`tests/fixtures/sources/valid/` covers all six types and all-day events. `replay/` covers sent and received Gmail replies, quoted-history provenance, duplicate delivery, later revision, older replay, sparse event cancellation, two threads in one Google Chat space, a Telegram reply-only message, and an upstream deletion. Granola, Meet, and Drive fixtures share meeting and file lineage. `invalid/` covers unsupported version, missing origin, wrong detail variant, missing timezone offset, invalid all-day interval, and unapproved app fields.

The fake adapter tests verify a failed persistence leaves the previous checkpoint in use, a batch replays, a webhook is not acknowledged before persistence, and a successful paginated page advances only after persistence.

F03 uses no live provider accounts. I02 must verify actual Gmail message/thread identifiers, sent and received capture, timestamp-window pagination, overlap replay and deduplication. Its current search-polling mode does not capture older-message edits or deletions. I03 must verify Calendar recurring occurrence identity and cancellation shape and the requested OAuth scopes. I04 must verify native Google Chat thread IDs and how its provider maps reply-only messages. Connector owners must verify each selected account's coverage, history limits, attachment references, webhook authenticity, and provider URL retention policy before live capture.
