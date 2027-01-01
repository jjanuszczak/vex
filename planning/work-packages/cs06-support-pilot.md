# CS06 Customer service pilot

Planned. Start after CS02. Accept after CS03, CS04, CS05, G03 and O02. Own the integration suite, support operating runbook, pilot scorecard and rollout decision. Confirm team readiness from [G03](g03-team-pilot-gate.md), scheduling behavior from [O02](o02-intake-health-scheduling.md), and the vault audience and revocation procedure with T01. Require a named support lead, engineering contact and security or compliance contact for live operation.

## Rehearsal and pilot

1. Run credential-free scenarios through installed CLI and hosted browser. Cover a manual question, one reviewed mailbox defect, a multi-Account outage, an enhancement with an independent product disposition, and an end-user report with unverified authority. Exercise duplicate intake, evidenced contact, customer and internal waiting, restoration, closure, reopen, policy ambiguity and offboarding of an assigned operator. Include a time-critical escalation when Vex or its runner is unavailable.
2. Prove browser write to accepted Git to second authorized clone. Show the same case, timeline and citations and validate offline. Create a conflicting transition before reconnection and exercise explicit reconciliation with no lost prior event. Rebuild the index and recompute clock results. Verify unauthorized state stays absent from a second vault. Run a privacy canary scan across Git, diagnostics and projections.
3. Before live use, record the approved mailbox and window, clone audience, authorized published fields, restricted evidence owner, retention procedure, service calendar and policy version. Name the system that owns each clock and communication. Define contract-specific notification ownership with the institution. Route suspected fraud, complaints, security or privacy events through existing approved channels, with explicit escalation and fallback contacts. Test the fallback without sending a real customer or regulator notification.
4. Run manual operation first. Enable reviewed mailbox polling only after the support lead confirms the capture flow and a trained backup operator can take over. Track health, delayed or missed capture and runner outages. Keep the approved support inbox and incident process available if Vex is offline. Pause polling on a permission or disclosure incident, preserve receipts and reconcile through I01 before resuming.
5. Collect a bounded pilot scorecard with coverage window and denominators. Record first response, update adherence, reopen rate, aging, review corrections, duplicate or wrong-case commits, and lag. Compare managed timing against a manual replay of the selected sample. During linked-summary mode, reconcile with the authoritative help desk. Record which workflows the lead approves, residual issues and rollback criteria.

## Gate evidence

Publish the sanitized walkthrough, linked revisions, commands, scorecard and owner decisions. Require zero cross-vault leaks, wrong-Account published links, duplicate canonical effects on replay, and unreconciled audit gaps in the tested scenarios. Require sample agreement on service clocks and an observed manual fallback before signing off. Label fixture, authorized live and blocked criteria individually. Fixture success permits integration review. Live rollout and CS07 require the gate decision and evidence from the actual approved workflow.

## Status and evidence

2027-01-01, branch `cs06-support-pilot` (base `cs-integration`): the credential-free
integration rehearsal is implemented and passing. `tests/integration/test_support_pilot.py`
exercises all item 1 scenarios (manual question, reviewed mailbox defect, multi-Account
outage, enhancement with independent product disposition, end-user report with unverified
authority, duplicate intake, evidenced contact, customer/internal waiting, restoration,
closure, reopen, policy ambiguity, offboarding, and time-critical escalation with the
runner unavailable) plus the item 2 proofs (browser write to accepted Git to a second
authorized clone, offline validation, conflicting transition with explicit reconciliation,
index rebuild and identical clock recomputation, cross-vault isolation, and the privacy
canary scan). The real CS02/CS03/CS04 services are wired through the thin adapters in
`src/vex/support/integration_wiring.py`; the adapters add no new rules and no governed
contract field changed except the additive `primary_source_id` on `CaseOpenRequest`.
One CS02 defect was found and fixed minimally in the owning module (`link_external`
idempotent-repeat path read `case.body` instead of `case_doc.body`).

Evidence: `uv run --locked pytest tests/integration/test_support_pilot.py` → 12 passed;
full suite → 859 passed, 2 skipped; `uv run --locked ruff check src tests` → clean.
The [runbook](../../docs/support-pilot-runbook.md) and [scorecard](../../docs/support-pilot-scorecard.md)
record the operator sequence, known limitations, and the fixture / authorized-live /
blocked labels.

Items 3–5 live criteria remain pending operator action: approved mailbox and window,
clone audience, published fields, restricted-evidence owner, retention, service calendar
and policy version, clock and notification ownership, named contacts, and the pilot
decision. **Live rollout is BLOCKED** on the G03 gate decision; fixture success permits
integration review only.
