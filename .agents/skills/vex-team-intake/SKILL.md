---
name: vex-team-intake
description: "Assign team intake ownership: maintain the team roster, coordinate one designated runner per scope, and rehearse handovers and recovery using existing intake health, schedule, takeover, and catch-up commands."
---

# Assign team intake ownership

Use when a teammate joins a team running shared Vex intake, when a source
changes hands, or when a device must be replaced. Coordinate work with the
roster; enforce technical authority with the existing commands. U07 accepts
against O02 scheduling and T01 grants; provider connection quality depends on
U04, which is still landing.

## Roster

Maintain the roster through the team's authorized admin channel. Use the
[roster template](references/roster-template.md). Each entry records:

- vault ID and provider
- sanitized scope label (never raw account or collection IDs)
- responsible operator and designated runner (exactly one runner per scope)
- primary reviewer, and escalation contact when different
- schedule mode (`none`, `manual`, `scheduled`, `paused`)
- last verification date and status (`active`, `verifying`, `gap`, `retired`)

Raw account and collection IDs, credentials, connection config files,
archives, queue state, and checkpoints stay on the authorized device. The
roster coordinates work only. Technical authority is checked separately
through the provider connection (`vex intake health`), Vex grants
(`PolicyRule` on the connection), and hosted membership (T01 role grants).
`vex.vault` intake roster models (`RosterEntry`, `RecoveryHandoff`) validate
these shapes and reject extra fields so secrets cannot ride along.

## Proposed source handling

For a proposed source, verify who can capture and who can see the private
candidate before assigning work:

- Capture authority: the connection's provider grant and the policy's
  capture actor/audience. Check with `vex --vault PATH intake health` and
  `vex --vault PATH intake status`.
- Private candidate visibility: restricted evidence is device-local and
  actor-scoped. `vex --vault PATH evidence open REF --revision REV
  --connection ID` works only on the capture device for the allowed actor.
  A remote reviewer cannot open it; they receive the approved shareable
  record or a narrowly scoped handoff permitted by policy.
- Default review to the authorized operator on the capture device. Record
  that operator as `primary_reviewer` unless policy permits a remote review.
- Show overlap for an already covered source before adding a second runner.
  Coordinate exactly one designated runner before enabling a schedule;
  `validate_roster` rejects a scope with two designated runners or two
  active schedules.
- Lease and coalescing guarantees apply only within their documented state
  scope: one device's intake state and its I01 connection lease. Overlapping
  triggers coalesce through the existing lease; a second device claiming the
  same scope does not gain a shared lease.

## Planned reassignment

Run these steps in order with the existing commands; do not reimplement
scheduling, takeover, or health:

1. Pause the old schedule: `vex --vault PATH intake schedule pause
   --connection ID`. Confirm with `vex --vault PATH intake schedule show`
   and `vex --vault PATH intake health` (health reports `paused`).
2. Inspect outstanding work and the last known capture window:
   `vex --vault PATH intake status` for queue counts and checkpoint
   presence, `vex --vault PATH intake health` for actionable counts, oldest
   item age, and coverage gap.
3. Verify replacement access: provider connection, Vex grants, and hosted
   membership on the replacement device. Record the verification date in the
   roster entry.
4. Run a bounded smoke test: `vex --vault PATH intake poll
   --connection-file FILE --page-budget 1`, then `vex --vault PATH intake
   run-schedule`. Verify deduplication where supported: replayed deliveries
   and identical source revisions do not create duplicate queued items.
5. Use `vex --vault PATH intake takeover --connection-id ID` only when its
   prerequisites apply and the operator approved the coverage and cursor
   consequences: it quarantines expired queued items (`coverage_expired`),
   resets the cursor, and marks the connection `reconciliation_required`.
6. For an unavailable old device or unverified transfer, mark the roster
   entry `gap` with coverage `unknown`. Do not copy secrets or queue files
   to the replacement device. Use approved bounded catch-up
   (`vex --vault PATH intake catch-up --connection ID --max-pages N`) or
   escalate through the recorded escalation contact.
7. Update ownership in the roster and enable the designated schedule
   (`vex --vault PATH intake schedule enable --connection ID`) once
   responsibilities and coverage are clear. Record one designated runner,
   the pending work disposition (`none`, `drained`, `quarantined`,
   `escalated`, `unknown`), and any unknown coverage in the handoff input.

## Handoff inputs

Publish the roster entry and `RecoveryHandoff` record for every handover.
U08 (daily intake and failure recovery) consumes the health, schedule, and
disposition fields; U10 (teammate offboarding and device replacement)
consumes the ownership, cursor consequence, and escalation fields. Shapes
are documented in the [U07 spec](../../../planning/work-packages/u07-team-intake-ownership.md).

## Boundaries

- A shared scheduler, a routing engine, and monitored cross-device leases are
  separate platform changes; file against their owning packages rather than
  building them here.
- Live provider verification stays with the authorized operator; U04 is still
  landing, so acceptance of provider-connected scopes depends on it.
- Never print credentials, raw account or collection IDs, private source
  text, or evidence paths in roster entries, handoffs, or diagnostics.