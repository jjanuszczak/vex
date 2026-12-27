# Vex CRM record and command contracts, v1

This contract defines the parsed YAML frontmatter shared by the vault engine, migration, CLI, API and search packages. It does not parse Markdown files or resolve references across a vault. Those operations belong to L01. All examples in `tests/fixtures/crm/` are synthetic.

The machine-readable schemas are [crm-v1.schema.json](crm-v1.schema.json) and [command-v1.schema.json](command-v1.schema.json). They are generated from the Pydantic v2 models in `src/vex/record_contract/`. Validate fixture contracts with:

```sh
uv run --locked pytest tests/record_contract
```

## Common record envelope

Every record has `schema_version: 1`, a stable `id`, a `type`, a display `title`, and an `owner_id`. `created_at` and `updated_at` are optional RFC 3339 timestamps and must include an offset. `primary_parent_id`, `related_ids`, and `evidence_ids` are stable ID references. Omitted relationship lists default to empty lists. `legacy` may retain migration fields that have not yet been reconciled. Canonical field names use `snake_case`.

IDs are opaque and case-sensitive. They must be nonempty, contain no whitespace, and contain no slash or backslash path separators. Legacy hyphenated IDs and new underscore IDs are both valid. Titles, filenames, and Markdown wikilinks are not identities. A workspace's configured identity supplies membership and does not belong in each record.

An unsupported schema version reports the `unsupported_schema_version` validation error. The record schema accepts version 1 only; version evolution requires an explicit contract update.

## Entity types and directories

| `type` | Canonical directory | Contract fields and rules |
| --- | --- | --- |
| `organization` | `Organizations/` | Optional `domain` and `external_references` (`system`, `external_id`). Represents legal or operating entity identity. |
| `account` | `Accounts/` | Required `organization_id`. Represents this workspace's relationship to an Organization. |
| `contact` | `Contacts/` | Optional `email_addresses`, `phone_identifiers`, and `organization_ids`. A Contact can exist without an Account. |
| `lead` | `Leads/` | Required status: `new`, `prospect`, `engaged`, `qualified`, `deferred`, `converted`, or `disqualified`; requires `contact_id` or `organization_id`. Optional `lead_score` (integer 0–100) and `lead_score_method` (versioned method ID) must appear together. |
| `opportunity` | `Opportunities/` | Required stage: `discovery`, `qualified`, `proposal`, `negotiation`, `paused`, `closed-won`, or `closed-lost`; requires a buyer link (`organization_id`, `account_id`, or `contact_id`). Optional `commercial_value` and `product_lines`. |
| `product` | `Products/` | Required nonempty `category` and `availability_status` (`available`, `unavailable`, `archived`). Optional `sku`, `issuer_or_seller_id`, `listed_price`, and typed investment-offering `attributes` (sector, stage, target raise, valuation cap, traction, location, deck/data-room URLs, and linked record IDs). |
| `activity` | `Activities/` | Required nonempty `activity_kind`; status `scheduled`, `completed`, or `cancelled`. Optional `occurred_at` (offset timestamp) or `occurred_on` date. |
| `task` | `Tasks/` | Status `todo`, `waiting`, or `completed`; optional ISO `due_on` and `review_on`. A waiting Task requires `review_on`. |
| `note` | `Notes/` | Optional `note_kind`; interpretation and knowledge belong in the Markdown body, with supporting `evidence_ids`. |
| `inbox_item` | `Inbox/` | Status `new`, `processing`, `processed`, or `ignored`; optional offset timestamp `captured_at`. |
| `source_artifact` | `Source-Artifacts/` | Common envelope plus optional `source_system`, `source_type`, `source_ref`, `url`, `external_id`, and `revision`. F03 owns typed provider payloads and the normalized intake envelope. |
| `proposal` | `Proposals/` | Status `pending`, `applied`, `dismissed`, or `superseded`; requires `rationale`, `evidence_ids` by convention, and one or more typed `suggested_commands`. Suggested create commands validate their nested record; suggested update commands require an expected revision and a change. |
| `engagement` | `Engagements/` | Minimal retained delivery record. Status `active`, `paused`, `completed`, or `cancelled`; optional won `opportunity_id`, `contracted_value`, `start_date`, and `end_date`. |
| `workstream` | `Workstreams/` | Requires `engagement_id`. Status `planned`, `active`, `waiting`, `paused`, `completed`, or `cancelled`. |
| `retainer` | `Retainers/` | Requires `engagement_id`, `amount`, `cadence` (`weekly`, `monthly`, `quarterly`, `custom`), and status (`planned`, `active`, `completed`, `cancelled`). Optional period dates. |
| `invoice` | `Invoices/` | Requires `engagement_id`, `amount`, `issue_date`, `due_date`, and status (`draft`, `issued`, `partially-paid`, `paid`, `void`, `overdue`). |
| `payment` | `Payments/` | Requires one or more `invoice_ids`, `amount`, `payment_method` (`bank-transfer`, `wire`, `cash`, `check`, `other`), and status (`expected`, `received`, `reconciled`, `failed`). Optional `received_date`. |

Filenames are a storage concern. Implementations use the stable ID to find a record, so renaming a title does not rewrite references. The compatibility mapping for legacy fundraising `Deal-Flow/` records is `product` with category `investment_offering`, preserving raise target, stage, valuation, traction, organization, opportunity links and evidence in typed fields or `legacy` until reconciled. It must not become an Opportunity: a Product is reusable inventory and an Opportunity is a buyer-specific pursuit.

## Typed values and validation boundary

Money is `{ "amount": "1250.00", "currency": "USD" }`. Amounts use finite, nonnegative decimal values, never binary floating-point semantics. Currency is a three-letter uppercase code. An Opportunity's `product_lines` each require `product_id` and may include buyer-specific `quantity`, `unit_price`, and `terms`. The Product can be reused by multiple Opportunities with different terms.

Dates use ISO calendar dates (`YYYY-MM-DD`). Timestamps keep their UTC offset. The models validate field shape, enum values, stable IDs, required links, and waiting-task review dates. They do not determine whether a reference exists or points to the right entity type. For example, an Opportunity with `organization_id: org-missing` has valid shape but fails vault graph validation. Likewise, a Workstream pointing to a Contact instead of an Engagement, or a product line pointing to a missing Product, is an L01 graph error. A title change does not invalidate any ID reference.

The connected synthetic vault at `tests/fixtures/crm/vault/` contains each entity type. Both Opportunities reference `product-series-a-offering` with different proposed terms. Its legacy-style investment offering metadata demonstrates the migration mapping without using private CRM data.

Invalid shape examples covered by `tests/record_contract/test_records.py` include:

```yaml
# Unsupported schema version
schema_version: 2

# Path-like ID
id: ../outside

# Opportunity stage outside the published lifecycle
type: opportunity
stage: prospecting

# A waiting task without its reminder date
type: task
status: waiting
review_on: null

# Naive timestamp without an offset
created_at: "2026-12-01T09:00:00"
```

Other invalid shapes include an Account with no `organization_id`, a Lead with neither `contact_id` nor `organization_id`, and an Opportunity with no buyer link.

## Managed command envelope

The JSON contracts are transport-neutral. L04 and T01 choose CLI flags and HTTP routes. Each request has `command_version: 1`, `operation`, `vault_id`, `operation_id`, and an operation-specific `payload`. The service supplies actor identity from execution context, not from the request.

| Operation | Required payload |
| --- | --- |
| `create_record` | Valid `record` plus Markdown `body`. |
| `update_record` | `record_id`, opaque `expected_revision`, and nonempty `field_changes` or `body_replacement`. |
| `read_record` | `record_id`. |
| `propose_changes` | Rationale, evidence IDs, and one or more typed create/update suggestions. |
| `apply_proposal` | `proposal_id` and opaque `expected_revision` for the Proposal. |

Success results return the same `operation_id`, an `outcome` of `succeeded` or `pending`, and affected record IDs with opaque revision tokens. Read results can also include the validated `record` and Markdown `body`. A pending result means a shared write is waiting for Git acceptance. Consumers must treat revisions as opaque observations of record versions, not as hashes they can calculate from Markdown bytes.

Errors contain `code`, `message`, and optional `issues` with a field `path` and `source_file` where known. `stale_revision` may include `current_revision` only if the actor can read the current record. `forbidden` remains distinct from `record_not_found` and `stale_revision` so the service can enforce access without leaking record state. The `code` Literal covers every outcome the executors emit: `invalid_record`, `unsupported_schema_version`, `record_not_found`, `stale_revision`, `operation_conflict`, `forbidden`, `unsupported_operation`, `invalid_vault`, `recovery_required`, `stale_snapshot`, and `membership_revoked` (an operation cancelled by revocation). A code written into operation state but absent from the Literal crashes submit and poll responses, so the contract test pins the Literal to the emitted set.

An identical retry with the same `operation_id` returns the original outcome. Reusing that ID with a changed payload returns `operation_conflict`. The command fixtures include create, update, read, propose, apply, succeeded and pending results, plus error fixtures for representative codes including the revocation outcome. They are under `tests/fixtures/crm/commands/`.

## F02 and integration ownership

F02 owns these Pydantic models, schemas, shape tests, and fixtures. L01 owns YAML frontmatter parsing, file round-tripping, ID lookup, graph validation, lifecycle cross-record rules, and mutation execution. L04 owns the executable CLI. I05 owns proposal review policy and execution. F03 adds typed source variants. F02's full acceptance command is `uv run --locked pytest tests/record_contract`; the full integration suite is `uv run --locked pytest`.
