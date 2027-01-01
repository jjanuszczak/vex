# CS01 Case contract and vault integrity

Implemented pending integration review. Start after F02. Accept after L01 and L02. Own the additions to the F02 record and command models, generated schemas and CRM fixtures, and the L01/L02 graph and candidate validation changes required by them. Coordinate these patches with the respective owners. Read [F02](f02-crm-command-contracts.md), [L01](l01-vault-engine-validation.md), [L02](l02-git-sync-conflicts.md) and the [current CRM contract](../../docs/contracts/crm-v1.md).

## Canonical contract

Add `case` under `Cases/` and `case_event` under `Case-Events/` using the existing record envelope and opaque IDs. The case ID is the stable operator reference. Extend schema v1 additively for existing records. Before enabling creation on a shared vault, update its validator and active clients to a build that understands both types. Include a mixed-version refusal and upgrade recovery example. Preserve existing record bytes during upgrade.

| Case field | Required behavior |
| --- | --- |
| Account and reporter | Require a same-vault `account_id`. Optional `reporter_contact_id` points to a Contact, together with a verified relationship or reviewed authorization decision for the Account. Store a safe reporter role and authority state. Unknown authority blocks customer communication and keeps disputed links in review. |
| Service and impact | Optional Product and Engagement IDs and an audience-approved deployment or environment label. Validate typed links and available Account-to-Engagement lineage. Capture extent of impact, workaround availability and urgency as typed inputs or explicit unknowns. |
| Classification | Use `question`, `service_request`, `suspected_defect`, `enhancement` and `unclassified`. Keep severity and priority independent. Severity is critical, high, moderate, low or unknown. Priority is P1 to P4 or unassessed. |
| Ownership | Require a queue key and keep the common `owner_id` as the responsible principal. New unassigned cases use the queue's configured steward as owner and an explicit unassigned state. In-progress and waiting cases require a named assignee. Authority comes from authenticated grants. |
| Time and origin | Require timezone-aware `received_at` and record how it was verified. Preserve separate capture and acceptance times. Store the approved intake channel and safe evidence IDs. Historical capture with unverified receipt time records that uncertainty and defers contractual calculation. |
| External links | Use typed provider namespace, kind and opaque ID for incident, defect, enhancement, or external help-desk case. Multiple cases may share an incident or defect ID. The same external help-desk case ID can identify only one Vex case per authorized source scope. |
| Status | New, in progress, waiting for customer, waiting internally, resolved or closed. Waiting requires a reason and next review timestamp. Resolution requires a reason code, approved outcome summary, and a customer notification event or explicit supervisor exception. |

An immutable event references exactly one Case. Include event kind, event ID, authenticated actor attribution for managed operations, occurred and recorded timestamps, and only the safe fields needed for that event. Define events for opening, assignment, classification or material amendment, waiting and resuming, acknowledged and substantive customer contact, restoration, resolution, closure, reopening, and corrections. Use a contiguous per-case sequence to replay accepted state and detect competing transitions. Carry a correction link to the event being superseded. The recorded sequence determines accepted state. Verified occurrence time determines milestone timing. Preserve event attribution from trusted action receipts across local and hosted writes. Direct file edits may change approved narrative and non-governed fields. Governed fields require a matching validated, attributable event batch at acceptance.

Use the existing metadata-only Source Artifact and evidence linkage. Define a primary inbound claim by accepted Source Artifact identity, stable across provider revisions, and unique to one case per vault. Repeat attachments and explicitly reviewed secondary references may reuse that evidence without making a second primary claim. Represent multiple requests in one message through reviewed secondary cases. Do not store raw provider IDs as visible case numbers or persist restricted evidence handles in case records.

## Transition and acceptance rules

- New can be assigned and moved to in progress. In progress can wait or resolve. A waiting case can resume or resolve with the same resolution evidence. Resolve before closing. Reopening a resolved or closed case requires a reason and starts a new work cycle. Preserve original receipt, response, and prior outcomes.
- Allow an invalid or duplicate intake to close through a reason-coded resolution with a supervisor exception where notification is inapplicable. Link a duplicate to its surviving case in the same Account. Preserve events and prohibit self-links and duplicate cycles.
- Apply state changes, events and associated effects in one vault batch. At shared acceptance, compare the candidate with the current accepted tree. Reject modified or removed events, inconsistent state, conflicting sequences, orphan references and competing source claims. Keep competing versions through the existing sync conflict flow. Define case deletion and event-retention behavior explicitly for the pilot, with managed deletion disabled and exceptional retention actions escalated to the existing owner.
- Publish synthetic valid and rejected examples for all event classes and transitions, including legacy vaults with no cases, cross-vault or wrong-kind links, unauthorized material edits, and two offline clones making competing transitions. Verify exact replay, rollback and rejection through the vault and Git entry points. Publish the fixtures and error/result mapping before CS02–CS05 integration.

## Implementation evidence

- `case` under `Cases/` and `case_event` under `Case-Events/` extend the F02 envelope
  additively; `docs/contracts/crm-v1.schema.json` was regenerated and every pre-existing
  definition is byte-identical (only `CaseRecord`, `CaseEventRecord`, `ExternalCaseLink` added).
- Vault graph validation enforces same-vault typed links, Account-to-Engagement lineage,
  waiting/resolution requirements, duplicate-link cycles and self-links, correction
  same-case rules, sequence contiguity and duplicate-sequence competing transitions,
  primary inbound claim uniqueness, help-desk ID uniqueness, raw-provider-ID case numbers,
  and governed-field/event matching against a baseline. Restricted evidence handles are
  rejected by the envelope's extra-field rule.
- Managed deletion of cases and case events raises `forbidden` with the escalation note;
  accepted events cannot be modified or removed; reopening preserves the receipt time and
  requires a reason-bearing event.
- Mixed-version refusal is proven for a validator build without case support (create and
  parse both fail with `invalid_record`); the legacy-vault fixture proves existing record
  bytes survive the upgrade, locally and through Git acceptance.
- Fixtures under `tests/fixtures/cases/` cover 11 cases (all statuses), 30 events (all 12
  event kinds), 15 rejected single-diagnostic trees, a legacy vault, and the error/result
  mapping in `mapping.yaml`. The suite runs the mapping through both the vault batch entry
  point and the Git candidate/gate/conflict entry points, including two offline clones
  making competing transitions (recoverable status conflict; rejected duplicate sequence).
- Checks: `uv run --locked pytest tests/cases` 63 passed; `uv run --locked ruff check src tests`
  clean; full suite 694 passed, 2 skipped; `uv lock --check` and `uv build` pass. The
  implementation tracker row is owned by the integration owner.
