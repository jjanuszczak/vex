# F02 CRM record and command contracts

Define Vex's first version of the Markdown record schema and the JSON objects that the CLI and API will exchange. Developers should be able to build the vault engine, migration, CLI and search against these fixtures before any of those implementations is available.

Read the [record model](../prd.md#record-model), [architecture](../architecture.md#canonical-record-contract), and the linked crm-logic project's `docs/schema-spec.md`, `docs/crm-journey-spec.md` and `examples/`.

## Ownership and dependencies

Own `src/vex/record_contract/`, `tests/record_contract/`, `tests/fixtures/crm/` and `docs/contracts/crm-v1.md`. Use the Python baseline and dependencies declared by [F01](f01-repository-ci.md). Author models and fixtures before it lands. Run the integrated suite after it lands.

F02 owns the common record envelope and command contracts. [F03](f03-source-adapter-contracts.md) owns provider source fields and the normalized intake envelope. F02's fixtures can reference a synthetic Source Artifact with the agreed common envelope, while F03 provides the authoritative payload cases. L01 owns vault file I/O, graph validation and mutation execution. L04 owns the executable CLI. I05 owns proposal execution and review policy.

## Record envelope

Implement Pydantic v2 validation for the frontmatter data. Publish the schema, field types and valid and invalid examples. The file consists of UTF-8 YAML frontmatter between `---` lines, followed by the human-editable Markdown body. The model takes parsed data and leaves file parsing and round-trip editing to L01.

| Field | Contract |
| --- | --- |
| `schema_version` | Required integer. Accept `1` and give a version error for unsupported versions. |
| `id`, `type`, `title`, `owner_id` | Required. ID and owner ID are stable nonempty strings. Type chooses the record model. Title is display text. |
| `created_at`, `updated_at` | Optional RFC 3339 timestamps with offsets for hand-authored and migrated records. Managed writers populate them. |
| `primary_parent_id`, `related_ids`, `evidence_ids` | Optional stable ID references. Each entity declares any specific required relationship. Empty collection defaults are valid. |
| `legacy` | Optional mapping for allowlisted migration information and fields pending reconciliation. Canonical fields use snake case. |

A vault's configured identity supplies workspace membership. Keep it out of the required frontmatter so a record can be authored in Obsidian without repeating the vault ID. Identifiers are case-sensitive and may include legacy hyphens or new underscores. Reject empty, whitespace-containing or path-like IDs. References resolve by ID, and titles, filenames and wikilinks can change independently. Keep local display wikilinks in the Markdown body.

Document the canonical type and directory mapping. L01 will implement lookup by ID and recursive discovery. Map legacy aliases and paths in the migration rules so Vex can preserve the original IDs and evidence.

## Entity models

Implement the first-release fields below. Document additional optional fields when they directly map canonical crm-logic data. Keep entity fields typed and use `legacy` for unmapped import data. Include a minimal readable model for each retained delivery and finance type. Later packages deliver their workflows.

| Type and directory | V1 fields and invariants |
| --- | --- |
| `organization` in `Organizations/` | Common fields, optional domain and stable external references. Represents the legal or operating entity. |
| `account` in `Accounts/` | Required `organization_id`. Holds the workspace's relationship to that organization. |
| `contact` in `Contacts/` | Common fields, optional email addresses, phone identifiers and organization references. Contact can exist without an Account. |
| `lead` in `Leads/` | `status` and at least one of `contact_id` or `organization_id`. Use crm-logic states `new`, `prospect`, `engaged`, `qualified`, `deferred`, `converted`, `disqualified`. Optional `lead_score` (integer 0–100) and `lead_score_method` (versioned method ID) must be set together. Existing unscored Leads remain valid. |
| `opportunity` in `Opportunities/` | Required `stage` and a buyer link via `organization_id`, `account_id` or `contact_id`. Keep crm-logic stages `discovery`, `qualified`, `proposal`, `negotiation`, `paused`, `closed-won`, `closed-lost`. Include optional `commercial_value` and zero or more `product_lines`. |
| `product` in `Products/` | Required `category` and `availability_status`. Start with `available`, `unavailable` and `archived`. Optional `sku`, `issuer_or_seller_id`, `listed_price` and typed category attributes. Preserve fundraising data on imported investment offerings. |
| `activity` in `Activities/` | Required `activity_kind` and `status`. Include an observed time or date where known, contextual links and source evidence. Model `scheduled`, `completed` and `cancelled` separately. |
| `task` in `Tasks/` | Required `status` using `todo`, `waiting` and `completed`. Optional `due_on` for a commitment and `review_on` for a check-back. A waiting task requires `review_on`. |
| `note` in `Notes/` | Common fields, optional `note_kind`, with knowledge or interpretation in the body and supporting evidence links. |
| `inbox_item` in `Inbox/` | `status` using `new`, `processing`, `processed`, `ignored`. Carries review context and any captured source links. |
| `source_artifact` in `Source-Artifacts/` | Common fields plus the source variant owned by F03. Integration validates both layers. |
| `proposal` in `Proposals/` | `status`, typed suggested commands, rationale and evidence. Use `pending`, `applied`, `dismissed`, `superseded`. Commands carry the target's expected revision where applicable. |
| `engagement`, `workstream` | Use `Engagements/` and `Workstreams/`. Engagement can link to the won Opportunity. Workstream requires `engagement_id`. |
| `retainer`, `invoice`, `payment` | Use `Retainers/`, `Invoices/` and `Payments/`. Retainer and Invoice require `engagement_id`. Payment links at least one Invoice. Preserve amounts, currencies, statuses and dates needed to open migrated records. |

Each product line includes `product_id` and optional buyer-specific `quantity`, `unit_price` and `terms`. Represent money as `{amount: "1250.00", currency: "USD"}` and validate amounts as decimal values. Use ISO calendar dates for due dates and retain offsets for timestamps. Document which link and transition rules require the full candidate vault and belong to L01. For example, the Workstream parent must resolve to an Engagement and each product line must resolve to a Product. A title rename preserves every reference.

## Managed commands and results

Publish versioned JSON fixtures for create record, update record, read record, propose changes and apply a proposal. Include validation and conflict examples. The public CLI and API should consume the same field and result semantics. Treat these as transport-neutral payloads. L04 and T01 choose the specific flags and routes.

- A mutation request carries `command_version`, `operation`, `vault_id`, `operation_id` and a typed `payload`. Create includes the requested record fields and Markdown body. Update includes the record ID, opaque `expected_revision` and explicit field changes or body replacement. Apply includes the proposal ID and expected proposal revision. The service derives actor identity from execution context.
- A success result carries `operation_id`, outcome, affected record IDs and their new revision tokens. Support a pending outcome for a shared write awaiting Git acceptance. Revision is an observation of a record version, external to the Markdown bytes. Document the opaque-token requirement for consumers.
- A structured error carries `code`, `message` and optional `issues` with field paths and source file where known. Define examples for `invalid_record`, `unsupported_schema_version`, `record_not_found`, `stale_revision`, `operation_conflict` and `forbidden`. A stale result can include the current revision only when the actor has read access. Identical retries keep the same operation ID and outcome. A changed payload with an already used ID is an operation conflict.

## Fixture and acceptance checks

1. Add a connected synthetic vault with Organization, Account, Contact, Lead, Product, two Opportunities, a source reference, an Activity, a waiting Task, a Note and a Proposal. Both Opportunities use the same Product. One can have different proposed price or terms from the other.
2. Include a valid fixture for each remaining entity in the table. Cover a legacy investment offering and enough metadata to demonstrate its mapping to Product without losing evidence.
3. Verify that models reject an unknown version, malformed ID, missing required link field, invalid date, invalid stage, and waiting Task without a review date. Include documented graph-level examples for missing and wrong-type references. Run shape tests in F02 and leave graph execution to L01.
4. Assert that command fixtures validate, require an expected revision for managed updates, and distinguish stale, forbidden and duplicate operation outcomes. Exercise serialization back to JSON and round-trip IDs, decimals and dates.
5. Run `uv run --locked pytest tests/record_contract`. Hand the schema and fixture paths to L01, L02, L03, L04, L05, I05 and T01.
