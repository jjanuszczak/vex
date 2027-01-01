# Team onboarding and daily use

These packages deliver the skills and diagnostics for a teammate joining an existing Vex vault and an operator connecting and reviewing sources. The [implementation tracker](../../outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx) owns assignments and status. Each package has one owner and its own acceptance criteria.

## Work packages

| ID | Work package | Start after | Accept after |
| --- | --- | --- | --- |
| U01 | [Join or open a shared vault](u01-join-shared-vault.md) | L04 | L01, L03 |
| U02 | [Sync a vault and resolve conflicts](u02-sync-vault.md) | L02 | U01 |
| U03 | [Diagnose a Vex installation](u03-vex-doctor.md) | L04 | O02 |
| U04 | [Install tools and connect providers](u04-provider-setup.md) | L04 | U01, U03, F04, I02, I03, C04 |
| U05 | [Find source evidence](u05-source-search.md) | L03 | F04, I02, I03, C04 |
| U06 | [Complete the first intake review](u06-first-intake-review.md) | I05 | U02, U04, U05 |
| U07 | [Assign team intake ownership](u07-team-intake-ownership.md) | O02 | U04, T01 |
| U08 | [Run daily intake and recover failures](u08-daily-intake.md) | O02 | U03, U05, U06, U07 |
| U09 | [Hand off a relationship](u09-relationship-handoff.md) | O01 | K01, U02 |
| U10 | [Offboard a teammate or replace a device](u10-member-device-lifecycle.md) | T01 | U01, U07, U09, G03 |

The start dependency is the first stable interface an implementer needs. Acceptance dependencies apply to the package outcomes listed in each spec. U04 and U05 have a separately qualified Drive slice. U10 has separate local recovery and deployed offboarding checks.

## Dispatch and integration

1. **First assignments:** Run U01, U02, U03 and U05 in parallel. U02 uses a fixture checkout until U01 lands. U03 publishes its report contract before CLI wiring. U05 starts with canonical source search and adds provider routes individually as qualification permits.
2. **Next assignments:** Start U04 as soon as a slot is free, using fixture doctor output. U06 can build its walkthrough against I05 fixtures while U02, U04 and U05 finish. U07 can draft its roster against O02, and U09 can build the handoff against O01/K01 without waiting for the intake packages.
3. **Daily use and lifecycle:** Start U08 with O02 fixtures and U10 with test identities when slots open. Integrate U08 once the diagnostics, search, review and ownership workflows are available. Verify U10’s deployed slice after G03 and verify the recovery slice independently.
4. **Release walkthrough:** The orchestrator runs the scenarios below on the integrated branch, records the results in the owning specs and tracker, and links G03 evidence where it is directly applicable.

Give each subagent its work-package spec, prerequisite commits or fixtures, explicit file ownership and an isolated worktree. Tell each agent that other agents are working concurrently and to preserve their changes. Ask for the commit or PR, commands and results, acceptance evidence, and open dependencies. Keep live account steps and review or publication decisions with the authorized operator. Use synthetic remotes, identities and evidence by default.

The orchestrator owns the tracker, implementation plan, skill map, user manual, and other shared documentation edits. Package owners can supply focused doc patches. U08 and U09 own separate sections of `vex-daily-operations`. Stage them independently and merge the shared file in sequence. U02 owns its receive-only sync behavior in L02, and U03 owns its diagnostic module in L04. Land their small parser changes in sequence after the C03 CLI diff settles. U04 owns setup, U06 owns the first-run review entry, and U05 owns search guidance. Keep vault validation, Git sync, source authorization, checkpointing, and proposal writes at their existing owning layers. Bring any required new shared command or contract back to its owner before dependent wiring.

## Existing tracker work

| Existing item | Decision |
| --- | --- |
| L01–L04, I01–I05, K01, O01–O02, T01–T02 | Use the delivered interfaces. No new package needs these rebuilt. File a focused owning-package change if fixture implementation exposes a missing interface. |
| C03 Drive, in progress | Continue in parallel. Gate only the Drive slices of U04 and U05 on the applicable merged and qualified capabilities. Canonical Drive search can use fixtures while provider discovery, selection, and ingestion settle. U06 can use another supported provider. |
| C04 WhatsApp | Use the qualified bounded capture mode and documented store controls. Verify text lookup capability and data flow independently before offering it. Remaining provider edge cases only gate the affected mode. |
| G03 team pilot, in progress | Close the outstanding live pilot checks in parallel. Hosted offboarding sign-off depends on G03. Joining, syncing and practicing with a private Git vault, fixture-based development, and the local device recovery workflow can proceed. |
| C01, C02, C05 and G04 | Defer for this milestone or staff independently. Their existing release criteria still apply to their broader connector release. |
| X01–X09 | Defer or run separately. U07 uses a roster and existing grants instead of a routing engine. U09 uses O01 relationship and Task workflows independently of the X03 Opportunity-to-Engagement workflow. Leave reporting, data cleanup, retention automation, and workflow administration with their existing packages. |

## Integrated acceptance

- **New teammate:** From a separate authorized machine or a synthetic second clone, join the intended vault, run a cited search for a prior commitment, make one reviewed edit, and verify the accepted revision from another clone. Repeat with concurrent edits and resolve one preserved conflict. Record repo access and hosted access results separately.
- **Intake operator:** Connect a supported source, run a bounded poll, approve a sourced CRM update and find it from a second clone. Prove that local evidence, queue state, secrets and connection settings do not travel with the published change. Add a bounded retry or restart and verify replay creates no duplicate.
- **Operating team:** Confirm the runner and reviewer for one scope, diagnose a paused or revoked connection, hand off a live responsibility, and rehearse replacement of an unavailable device. Record deployed revocation evidence separately once G03 is available.

Run focused suites during implementation, then the repository lock, sync, Ruff, full pytest and build checks from [AGENTS.md](../../AGENTS.md) on the integrated branch. Record any live criteria still open. Update the tracker from the integrated evidence and keep package ownership unambiguous.

## First-wave results (2026-12-31)

U01, U02, U03 and U05 ran concurrently in isolated worktrees against the committed C03 scoped-search checkpoint. Each owner returned changed files, focused test results, acceptance evidence, and open criteria; the orchestrator reviewed each patch at its owning layer, landed the U02/U03 parser changes in sequence, and integrated in dispatch order. Repository checks on the integrated branch: `uv lock --check`, locked sync, Ruff clean, full pytest **591 passed, 2 skipped**, `uv build` green.

Integrated walkthrough (synthetic remotes, no network, scratch state):

- Joined a synthetic second clone from a bare remote: marker, vault identity, branch/upstream, and revision verified; a cited search retrieved a prior commitment (record, path, byte revision).
- Receive-only sync received teammate changes without changing the remote; a zero-push proof is asserted in the U02 suites for stale upstream refs, deleted remote branches, and divergent history.
- An explicitly approved change was published from the first clone and verified from the second clone at an identical revision after receive-only sync and validation.
- One same-field conflict preserved base/local/incoming, was resolved through a private temporary directory, revalidated, and left the competing edits inspectable; the resolution was received by the other clone.
- A divergent local commit was refused by receive-only sync (exit 4) and preserved; nothing was published.
- One diagnostic failure was exercised: a dirty worktree was reported independently by `vex doctor` with exit 0 and the ordered contract; an invalid vault selection was reported with dependents skipped.

Status: U01, U02, U03 and U05 are Complete on fixture evidence. Open live items stay with the authorized operator: the live private GitHub clone (U01), hosted-protected branch acceptance (U02, T01), live Drive lookup and provider discovery (U05, gated on C03), and WhatsApp text-search qualification (U05, C04). C03 remains In progress with its remaining live criteria; G03 remains In progress.

## Second-wave results (2026-12-31)

U04, U06, U07 and U09 ran concurrently in isolated worktrees. Ownership stayed disjoint; no package required a parser change, and U04's dispatch-only CLI pre-poll verification landed without sequencing conflicts. Repository checks on the integrated branch: lock check, locked sync, Ruff clean, full pytest **617 passed, 2 skipped**, build green.

- **U04** extends `vex-setup` with provider-specific setup and pre-poll verification (session mailbox, read grants, WhatsApp linked account and store health); 11 fixture walkthroughs cover the full acceptance matrix. Drive readiness is reported independently through the merged C03 path. Open: live account qualification (operator), and a filed I01 re-enable gap for revoked connections.
- **U06** adds the `vex-triage` first-run entry point and two installed-CLI walkthroughs (local-only and two-clone routes) over a synthetic referral with an existing Organization, a new Contact, and a reviewed Task; selected-effect apply, replay, stale renewal, denial, defer, and metadata/evidence separation are proven. Open: one live provider first-run review with operator decisions.
- **U07** delivers the `vex-team-intake` skill, roster template, and `vex.intake.roster` contract v1; four O02-fixture rehearsals cover same-scope claims, reviewers without evidence access, and ordinary/interrupted handovers. Roster and recovery handoff inputs are published for U08 and U10. Open: live takeover/scheduled observation and hosted-membership verification (T01/G03); roster CLI surface is a follow-up.
- **U09** adds the additive relationship-handoff section to `vex-daily-operations` and nine tests proving subset transfer, ambiguous identity, expired preview, absent grant, and second-clone retrieval after publication. Open: live operator handoff walkthrough; hosted revocation stays with T01/U10.

Status: U04, U06, U07 and U09 are Complete on fixture evidence; U06 and U07 acceptance dependencies (U04) are satisfied. Remaining U0x work: U08 (start after O02; accept after U03, U05, U06, U07 — all now Complete) and U10 (start after T01; recovery slice independent; deployed offboarding slice gated on G03; accept after U01, U07, U09 — now Complete — and G03).

## Third-wave results (2027-01-01)

U08 and U10 ran concurrently in isolated worktrees. Ownership stayed disjoint: U08 added its own marker-delimited daily-intake section after U09's block in `vex-daily-operations` (byte-preserving U09's section), and U10 created the new `vex-member-lifecycle` skill. Neither required a parser change. Repository checks on the integrated branch: lock check, locked sync, Ruff clean, full pytest **631 passed, 2 skipped**, build green.

- **U08** adds the daily intake routine: read-only survey (`intake health`, `schedule show`, `review`, optional `brief daily`), state routing for backoff/revocation/policy holds/stale runs to U03, U05, U06 and U07, and authorized bounded `run-schedule`/`catch-up` with the all-due-enabled-connections scope explained before invocation. Nine O02-fixture tests prove healthy/empty vs missed, overdue recovery, bounded backoff, operator reauthorization on revocation, connection-scoped expiring evidence, lease coalescing, checkpoint resume without loss or duplication, and zero provider calls/approval writes in read-only mode. Acceptance deps all Complete. Open: live operator recovery walkthrough; filed I01 re-enable gap stands.
- **U10** delivers the member lifecycle runbooks with five credential-free rehearsals: offboarding with intended-access revocation, other-vault isolation, preserved accepted history, and successor access; immediate security revocation with admin-transferred work; device replacement through the U01 clone route, L03 index rebuild on the replacement device's own state, cited-record verification, and U04 provider reconnect without old secrets; unavailable-old-device recovery replaying without duplicate capture and reporting the coverage gap. The **local recovery slice** is accepted on fixture evidence (U01, U07, U09 Complete); the **deployed hosted offboarding slice** remains pending on G03. Filed gaps: T01 hosted-admin CLI surface, I01 queue/evidence restore command, U07 roster CLI surface.

Status: all ten U packages (U01–U10) are implemented and Complete on fixture evidence, with U10's deployed slice pending G03. What remains across the package is operator live evidence — C03 live Drive criteria, G03 deployed sessions, live provider qualification, the live private GitHub clone, and the live operator walkthroughs recorded as placeholders — plus the filed cross-package proposals (I01 re-enable gap, I01 restore command, L03 source-date window filter, C04 WhatsApp text-search qualification, roster and hosted-admin CLI surfaces).
