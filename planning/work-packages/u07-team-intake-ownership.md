# U07 Assign team intake ownership

Deliver `.agents/skills/vex-team-intake/SKILL.md` and a roster template in its references. Start against O02. Accept with U04 and T01. Read [intake operations](../../docs/intake.md), [T01 roles](../../docs/t01-hosted-api.md), and the installed takeover command before authoring steps.

## Roster and workflow

- Use the team's authorized admin channel for the roster. Each entry records vault ID, provider, sanitized scope label, responsible operator, designated runner label, primary reviewer, escalation contact if different, schedule mode, last verification date, and status. Keep raw account and collection IDs, credentials, config files, archives, queue and checkpoints on the authorized device. A roster entry coordinates work. Technical authority is checked separately through the provider connection, Vex grants, and hosted membership.
- For a proposed source, verify who can capture and who can see the private candidate. Default review to the authorized operator on the capture device. A remote reviewer receives the approved shareable record or narrowly scoped handoff permitted by policy. Show overlap for an already covered source and coordinate one runner before enabling a schedule. Lease/coalescing guarantees apply only within their documented state scope.
- For a planned reassignment, pause the old schedule, inspect outstanding work and the last known capture window, verify replacement access, run a bounded smoke test and verify deduplication where supported. Use existing takeover only when its prerequisites apply and the operator has approved the coverage and cursor consequences. For unavailable old device or unverified transfer, mark the gap, avoid copying secrets or queue files, and use approved bounded catch-up or escalate. Update ownership and enable the designated schedule once responsibilities and coverage are clear.

## Acceptance

Rehearse a second operator claiming the same scope, a reviewer who lacks local evidence access, an ordinary handover, and an interrupted handover. Record one designated runner, the pending work disposition and any unknown coverage. Use O02 fixture outcomes and `tests/intake` if integration changes. A shared scheduler, routing engine and monitored cross-device leases are separate platform changes. Publish roster and recovery handoff inputs for U08 and U10.
