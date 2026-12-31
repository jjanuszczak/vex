# U10 Offboard a teammate or replace a device

Deliver `.agents/skills/vex-member-lifecycle/SKILL.md` with offboarding and replacement-device runbooks. Start from T01 with synthetic identities. Accept the local recovery slice after U01, U07 and U09. Accept the deployed hosted offboarding slice after G03 using a separate admin and test member. Read [T01](t01-hosted-api-vault-access.md), [G03](g03-team-pilot-gate.md), and [F04](f04-provider-access-data-flows.md).

## Offboarding

1. Resolve the member, target vault and admin authority. Inventory Git access, hosted membership, observer/operator assignments, provider sessions or service credentials owned by that member, and pending work. Preview each affected grant, runner and responsibility. Confirm revocation and destructive cleanup individually as needed.
2. Reassign outstanding work via U09 and coordinate runner reassignment via U07. For immediate security revocation, revoke access first and transfer remaining work through an authorized admin. Use supported GitHub and hosted admin interfaces under authenticated authority. Revoke only the intended vault access, handle target-owned services according to policy, and distinguish pending/cancelled operations from previously accepted edits.
3. Verify that the former test principal cannot make new reads or writes, and that the successor can perform permitted ones. Record a sanitized receipt and residual manual actions. Prior local clones can retain published history. Coordinate any device custody or retention action with the authorized operator.

## Device replacement

Clone the accepted vault through U01, validate, and rebuild the disposable local index through the supported L03 path where needed. Reconnect approved providers through U04 and use the U07 process for paused or unavailable old runners. Reopen private queue/evidence only through a documented authorized backup/restore procedure, when one exists. Otherwise identify unavailable pending items and the allowed replay window, and report any coverage gap. Verify a cited record and one bounded smoke poll from the replacement device before enabling its schedule.

## Acceptance

Rehearse two vaults, two identities, a pending request, and an old device that may be unavailable. Verify revocation of the intended hosted/Git access, other-vault isolation, preserved accepted history, successor access, and no duplicate capture on a supported recovery route. Separate credential-free rehearsals from deployed admin evidence. The package owns the runbooks. T01 and provider owners retain responsibility for missing admin or recovery capabilities.
