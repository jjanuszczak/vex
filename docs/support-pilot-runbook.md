# Support pilot runbook (CS06)

This runbook covers the CS06 customer-service pilot rehearsal: the credential-free
integration suite, the operator sequence for live use, and the current rollout status.
The [pilot scorecard](support-pilot-scorecard.md) records the bounded metrics and the
fixture / authorized-live / blocked labels. The [CS06 spec](../planning/work-packages/cs06-support-pilot.md)
defines acceptance; the implementation tracker is the status source.

Everything below runs without credentials, network access, live mailbox content, or
customer contact. No alerts or notifications are sent by any scenario.

## Running the rehearsal

```sh
uv run --locked pytest tests/integration/test_support_pilot.py -q
```

The suite is 12 scenarios, all credential-free. It wires the REAL services through the
thin adapters in `src/vex/support/integration_wiring.py`:

- `HostedCaseOperations` — the CS05 hosted `CaseOperations.submit` boundary over the
  real CS02 `CaseOperationsService.execute`. Hosted operation names (`case_assign`,
  `case_close_with_exception`, ...) map to CS02 operations; payloads are validated by
  `validate_case_operation`; CS02 `review_required`/`pending` outcomes surface as hosted
  `pending`.
- `IntakeCaseOperations` — the CS04 injected protocol over the real CS02 service.
  Documented mapping decisions: CS04 direction `received` maps to CS02 `inbound`
  (internal-audience summary, no customer-contact event, so receipt-only auto-replies
  never become first-response events); CS04 reopen uses basis `verified_reply`; an
  escalation link applies as a follow-on `link_external` with a derived operation id;
  transport-only intake fields (`captured_at`, `evidence_confirmed_by_reviewer`, the
  escalation `note`) are dropped. `primary_source_id` rides in `evidence_ids` and the
  new `CaseOpenRequest` field.
- `ServiceLevelsClockEvaluator` — the CS05 clock-view boundary over the real CS03
  evaluator: it loads the case, resolves the policy binding at the evaluation instant,
  and calls `evaluate_case`; an unbound Account yields `None` (no clock view at all).

The adapters add no new rules. CS04 mailbox delivery and CS05 identity use the same fake
transports the existing suites use.

## Scenario matrix

| # | Scenario | What it proves |
| --- | --- | --- |
| 1 | Manual question lifecycle through the installed CLI | Manual operation first; full open → assign → acknowledge → resolve → close → reopen trail; receipt preserved |
| 2 | One reviewed mailbox defect through CS04 → real CS02 | Duplicate intake stays one case with one primary claim; the customer reply attaches as evidenced inbound contact |
| 3 | Multi-Account outage | Incident-channel handoff recorded ("Recorded, not sent"); independent per-Account dispositions |
| 4 | Enhancement with independent product disposition | Referral denied without the product team disposition; delivery commitment stages through I05 and applies only on review; the defect case on the same Account keeps its own state |
| 5 | End-user report, unverified authority | Outbound blocked until review; amendment through I05; unbound policy yields no clock view; unverified receipt stays unknown coverage |
| 6 | Customer/internal waiting, restoration, closure, reopen | Waiting states, restoration, closure, reopen; receipt preserved across the cycle |
| 7 | Browser write → accepted Git → second authorized clone | Same case, timeline and citations on the clone; offline validation; index rebuild; identical clock recomputation; unauthorized state absent from the second vault |
| 8 | Conflicting transition before reconnection | Stale denial with reload hint; explicit reconciliation; no lost prior event; second clone fast-forwards with every event |
| 9 | Replay idempotency, audit, canaries | No duplicate canonical effect on replay; every operation reaches a terminal audit status; zero wrong-Account published links; privacy canary scan across Git, diagnostics, projections and search |
| 10 | Offboarding an assigned operator | Revocation, pending cancellation, denial of late commands, reassignment; second vault unaffected |
| 11 | Runner unavailable, time-critical escalation | O02 health/delayed tracking; pause on a permission incident with receipts preserved; I01 reconciliation; manual fallback recorded, nothing sent |
| 12 | Bounded scorecard sample | Coverage window and denominators; managed timing reconciled against the manual event trail; deterministic reporting |

Gate evidence for these scenarios: zero cross-vault leaks, zero wrong-Account published
links, zero duplicate canonical effects on replay, and zero unreconciled audit gaps.

## Before live use (spec item 3)

Record all of the following before live operation; each is currently pending operator
action:

- The approved mailbox and bounded window, clone audience, and authorized published fields.
- The restricted-evidence owner and retention procedure.
- The service calendar and policy version; the system that owns each clock.
- Contract-specific notification ownership agreed with the institution.
- A named support lead, engineering contact, and security-or-compliance contact.
- Routing for suspected fraud, complaints, security and privacy events through existing
  approved channels, with explicit escalation and fallback contacts.
- A tested fallback that sends no real customer or regulator notification. Scenario 3
  and scenario 11 exercise the manual fallback: the incident-channel handoff is recorded
  on the case and nothing is sent.

## Operating sequence (spec item 4)

1. Run manual operation first. The installed CLI (`vex case ...`) is the manual path;
   scenario 1 exercises it end to end.
2. Enable reviewed mailbox polling only after the support lead confirms the capture flow
   and a trained backup operator can take over. Polling health, delayed or missed capture,
   and runner outages are tracked through the installed O02 commands (`vex intake health`,
   schedule state).
3. Keep the approved support inbox and incident process available while Vex is offline.
   The manual fallback records the handoff on the case and sends nothing.
4. On a permission or disclosure incident, pause polling, preserve receipts, and
   reconcile through I01 before resuming. Scenario 11 exercises this: the refused
   connection reports `reauthorization_required`, receipts stay intact, reauthorization
   is operator action, and the durable queue survives the incident.

## Known limitations

- **No typed "approved routing to Product" event field** in the record contract.
  Enhancement disposition is signaled through `acknowledged` plus
  `classification_amended` with `classification=enhancement`; the product team
  disposition rides in the External work body and the staged delivery commitment.
  `record_contract` is unchanged.
- **No service-tier field on Cases.** Tier distinction is policy-side: the bound
  `ServicePolicy` target determines the clocks; the case record does not carry a tier.
- **Filed I01 re-enable gap.** Re-running activation does not re-authorize a refused
  connection on its own; the operator re-enables the connection (the route the I01
  acceptance suite uses). Health reports `reauthorization_required` until then.
- **CS02 defect fixed during the rehearsal.** `link_external` compared the disposition
  line against `case.body` (a `CaseRecord`, which has no body) instead of `case_doc.body`
  on the idempotent-repeat path. Fixed minimally in the owning module and disclosed here.
- CS04 and CS05 unit suites still exercise their injected protocols with fakes; the real
  adapters replace those fakes only in this integration suite.

## Rollout status

**Live rollout: BLOCKED.** G03 is still in progress and the operator's pilot decision is
pending. Fixture success permits integration review only; live rollout and CS07 require
the gate decision and evidence from the actual approved workflow. See the
[G03 gate](g03-team-pilot-gate.md) and the [scorecard](support-pilot-scorecard.md).

## Evidence note

2027-01-01, branch `cs06-support-pilot`: the 12-scenario credential-free suite passes
(`12 passed`), the full suite passes (`859 passed, 2 skipped`), and `ruff check src tests`
is clean. Wiring is proven through the real CS02/CS03/CS04 services; no governed contract
field changed except the additive `primary_source_id` on `CaseOpenRequest`.

## Internal reminders and engineering observation (CS07)

CS07 adds internal operator reminders and ONE read-only engineering observation on top of
the pilot stack. Everything below is credential-free in rehearsal: fake internal
destination transports, a fake engineering transport, and the real CS03 clock evaluator
and CS02 case service through injected boundaries. Reminders never page — critical
paging stays with the staffed incident process — and nothing is sent to a customer.

### Operating reminders

- Rules are versioned documents (`src/vex/support/automation/`, durable state under the
  vault's `.vex-local/automation/`). An authorized reviewer (existing T01 `apply_edit`
  grant) activates or rolls back an exact version; overlapping activation at equal
  precedence is refused; saving a newer version leaves it pending until activated.
- Preview (`ReminderService.preview`) is a dry run: target IDs, reasons, policy
decisions, exclusions, proposed action keys, recipients, and the approved payload. It
  creates no jobs and delivers nothing.
- A reminder is scheduled work with a stable action key built from case, milestone
  cycle, rule version, and threshold. Delivery re-confirms the recipient grant and the
  current case revision first; scheduled state, bounded retries, and destination
  idempotency are durable across restarts and concurrent workers.
- An uncertain delivery to a destination without deduplication is held for operator
  reconciliation (`reconcile`: resend re-binds to the current revision; dismiss records
  the decision) before resending. With destination deduplication the retry is safe and
  reuses the same idempotency key.
- Missed jobs are visible (`missed_jobs` / `mark_missed`); the manual fallback is
  recorded, not sent: the operator follows up through the approved staffed channel and
  records it with `record_manual_fallback`. There is no automatic paging and no
  customer-facing send in this slice.
- Live enablement requires operator sign-off on top of activation. Until sign-off, jobs
  are held `awaiting_signoff` and the rule is listed as pending with the recorded
  awaiting reason.

### Operating the engineering observation

- One approved engineering system is observed read-only through an injected fake
  transport tied to an approved credential; observations preserve freshness (stale
  observations are flagged), provenance (system, observed time, observation ID), and
  safe errors (raw provider payloads never escape).
- A status change suggests an internal follow-up; it can never close the Vex case, mark
  a customer informed, or broadcast to other Accounts. Later create/outbound actions
  require their own authorization, destination qualification, and explicit scope; the
  slice records the gate and never sends.

### Pending scope-confirmation gate (CS07)

Live enablement of any rule is BLOCKED pending operator action; fixture success permits
integration review only. Before a live rule:

- The support lead confirms the automation scope selection (due-soon/breached reminders
  to authorized operators, one internal destination, one read-only engineering system).
- The internal destination is qualified and recorded as approved in the destination
  registry; an unlisted or unapproved destination is prohibited.
- An authorized reviewer records operator sign-off (`enable_live`) for the exact rule
  version; pending sign-off is visible in the administration metrics.
- X09 (workflow administration) is not started. This slice consumes the X09 model inside
  its own package (versioned rules, dry run, authorized activation/rollback, pause,
  stable action keys) and does not claim X09 complete. It uses the existing `apply_edit`
  grant for administration instead of a dedicated workflow-admin grant; default-owner
  routing, capacity limits, and weekly-review use-case selection remain with X09.

### Running the CS07 suite

```sh
uv run --locked pytest tests/support/test_support_automation.py -q
```

The suite is 32 credential-free tests covering reviewed preview, activation, deduplication
across concurrent workers, restart, pause, bounded retry, revoked grants, rollback,
uncertain-delivery holds with operator recovery, missed jobs, manual fallback, stable
action IDs, aggregate outcomes without leaks, the single engineering issue linked to two
institution cases, prohibited destinations, outbound scope gates, and sign-off pending.

## CS07 evidence note

2027-01-01, branch `cs07-support-automation`: the 32-test credential-free suite passes,
the full suite passes (`891 passed, 2 skipped`), and `ruff check src tests` is clean.
Clock results come from the real CS03 evaluator; case reads/revisions from the real CS02
service; actors from the existing T01 grant model. No governed contract field changed;
no sibling module was edited. Live enablement remains pending the support lead's scope
confirmation, destination qualification, and operator sign-off.