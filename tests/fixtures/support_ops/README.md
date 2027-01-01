# CS02 support-operations fixtures

Published contract for CS03 (service levels), CS04 (support intake), and CS05 (shared queue).
Owned by CS02 "Manual case operations". Everything here is synthetic; no credentials, no live
providers, no private vaults.

## Layout

- `commands/` — typed request fixtures with expected outcomes. Each file carries `scenario`,
  `proves`, `seed_profile`, optional `prior_requests`/`expected_prior`, `request`, and `expected`.
- `mapping.yaml` — scenario to entry point, outcome code, and diagnostic fragment (CS01 style).
- `events/production.yaml` — the event shapes this service produces for every event kind.
- `snapshots/get_view.json` — the read-view shape for `case get`.

## Request envelope

Every mutation request carries:

```json
{
  "contract_version": 1,
  "operation": "<open|assign|classify|log_contact|wait|resume|link_external|record_restoration|resolve|close|reopen|amend>",
  "operation_id": "<stable id; exact repeat is idempotent, reuse for different intent is operation_conflict>",
  "case_id": "<stable case id (mutations)>",
  "expected_revision": "<case revision before the operation (mutations)>",
  "account_scope": "<optional operator account scope; mismatch with the case Account is forbidden>",
  "occurred_at": "<RFC 3339 offset-bearing occurrence time (event-producing operations)>"
}
```

`expected_revision: "sha256:current"` is a fixture sentinel: the test driver substitutes the
case's live revision before validation. Static fixtures cannot pin content revisions.

`open` requests may carry `account_id` (explicit match) or `account_hint` (unresolved match).
An unresolved or ambiguous Account match stays private: it stages through I05 (`pending`) or
returns `review_required` with candidates; nothing is published.

## Response outcomes

| outcome | meaning | stable keys |
| --- | --- | --- |
| `accepted` | the one-batch write succeeded | `operation_id`, `case_id`, `status`, `affected_records`, `event_kind` (when an event was produced), `replayed` (exact repeat), plus per-operation fields (`activity_present`, `contact_counted`, `incident_handoff`) |
| `pending` | staged through I05, awaiting review | `operation_id`, `proposal_id`, `reason` |
| `review_required` | nothing committed; a human decides | `operation_id`, `reason`, `candidates` |
| `error` | standard denial codes from the vault boundary | `code`, `message` (`message_contains` in fixtures) |

Error codes: `invalid_record`, `forbidden`, `record_not_found`, `stale_revision`,
`operation_conflict`, `stale_snapshot`. Denied or stale outcomes leave the prior state intact.

## Idempotency

- Derived record IDs are deterministic: events `evt_<sha256(operation_id)[:20]>`, activities
  `act_<sha256(operation_id)[:20]>`, next-action tasks `task_<sha256(operation_id + ':next:' + i)[:20]>`,
  proposals `proposal_<sha256(operation_id)[:20]>`.
- Each event carries an `intent: <sha256>` line in its body: the digest of the request minus
  `contract_version` and `expected_revision`. An exact repeat of an operation ID returns the
  canonical first result (`replayed: true`); the same ID with a different intent raises
  `operation_conflict`. A human editing an event body drops the intent line, which turns a later
  replay into `operation_conflict` (safe default).
- Non-event operations (external link) are idempotent at the field level: re-applying the same
  link produces no changes and returns the accepted result; a different link under the same
  operation ID is `operation_conflict` via the vault receipt.

## Seed profiles

`seed_profile` names a synthetic record set (accounts, contacts, evidence note, and where needed
a case in a given state with its events). Profiles: `base`, `case_new`, `case_new_unknown`,
`case_in_progress`, `case_in_progress_notified`, `case_resolved`, `case_waiting`, `case_critical`.
All cases belong to Account `acct-northwind` (title "Northwind Traders"), reporter
`contact-priya` (verified relationship), queue `cs-tier1`.

## Notes for CS03, CS04, CS05

- Service entry point: `vex.support.case_operations.CaseOperationsService(vault)`; dispatch via
  `service.execute(request, actor_id=...)` or the per-operation methods. Requests validate with
  `vex.support.case_contract.validate_case_operation(data)`.
- Event production: every mutation appends one immutable case event in the same vault batch as
  the state change and any Activity/Task effects. Events follow the CS01 sequence and
  transition rules in `tests/fixtures/cases/mapping.yaml`; CS02 does not re-derive them.
- Activity and Task effects reuse O01 shapes (`vex.operations.contract.NextAction`,
  `ActivityLogRequest` validation rules) and O01 id conventions; status changes alone never
  complete Tasks.
- `account_scope` on mutation requests is the operator's Account context; a mismatch is
  `forbidden`. CS05 queue views should treat `queue_key` plus `assignee_state` as the ownership
  surface; CS03 service-level evaluation owns clock-based review deadlines (`next_review_at`).