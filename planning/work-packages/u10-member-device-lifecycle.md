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

## Implementation evidence (2027-01-01)

Delivered `.agents/skills/vex-member-lifecycle/SKILL.md` (new skill; frontmatter description quoted and verified to parse as YAML with `yaml.safe_load`) with two runbooks and credential-free rehearsals in `tests/integration/test_u10_member_device_lifecycle.py` (5 tests, synthetic identities and remotes, no network, no live admin).

### Skill runbooks

- **Offboarding**: resolve member, target vault, and admin authority (`membership_admin` on the target vault; Git author strings carry no authority; admin authority is per vault). Inventory Git access (deploy keys/team/collaborator), hosted membership, observer/operator roster assignments (U07), member-owned provider sessions and service credentials, and pending work. Preview each affected grant, runner, and responsibility; distinguish pending/cancelled operations from accepted edits, which are never silently undone. Confirm revocation and destructive cleanup individually. Reassign outstanding work via U09 (`transfer-preview`/`transfer-apply` on the approved subset) and runner duties via U07 (one designated runner per scope, `RecoveryHandoff` disposition/coverage/cursor). Revoke through supported GitHub and hosted admin interfaces under authenticated authority, revoking only the intended vault access. Verify the former principal is denied new reads and writes and the successor can perform permitted ones; record a sanitized receipt (credential kinds and counts only) and residual manual actions. Explain that prior clones retain published history; coordinate device custody/retention with the operator.
- **Immediate security revocation**: revoke access first (hosted membership, Git access, sessions, pending operations cancelled with `membership_revoked`), then transfer remaining work through an authorized admin; never delay a security revocation for a clean handover.
- **Device replacement**: clone the accepted vault through U01 and validate; rebuild the disposable local index through the supported L03 path (`vex index rebuild`); reconnect approved providers through U04 without copying old secrets; pause the old runner and use the U07 process for paused/unavailable runners (takeover quarantines expired coverage and resets the cursor). Private queue/evidence reopen only through the documented encrypted-device-backup procedure; no installed restore command exists, so the runbook identifies unavailable pending items and the allowed replay window (replay resumes from the last accepted head) and reports the coverage gap in the `RecoveryHandoff` (`coverage="unknown"` until a bounded smoke test verifies it). Verify one cited record and one bounded smoke poll from the replacement device before enabling its schedule; the roster refuses a schedule without a last verification date.

### Rehearsal tests (credential-free)

- `test_offboarding_revokes_intended_access_isolates_other_vault_preserves_history` — two vaults, two identities, a pending request owned by the departing member: offboarding cancels the pending operation (polls as `membership_revoked`), invalidates sessions and caches, revokes only the intended repository's Git access while the other repository stays intact, denies the former principal's new reads and writes with the identical non-enumerating denial, keeps the other vault's access and tip untouched, and preserves accepted history (history length unchanged; a fresh clone opens, validates, and contains the member's accepted record). The receipt dump carries no tokens or local paths.
- `test_successor_gains_permitted_access_and_former_member_is_denied` — the successor is onboarded with least access and performs permitted reads and an accepted write as its own principal; the former member and an outsider are denied, with identical non-enumerating responses for unknown vaults and non-members.
- `test_immediate_security_revocation_revokes_first_and_admin_transfers_work` — urgent revocation revokes membership, sessions, the pending operation, and Git access before transfer; the authorized admin then onboards the successor; admin authority stops at the vault (denied on the other vault and an unrelated vault, identically).
- `test_device_replacement_clones_validates_and_rebuilds_index_with_cited_record` — the accepted vault is published to a synthetic bare remote; a fresh clone verifies marker/vault identity, validates via L01, rebuilds the disposable index on the replacement device's own state directory through the supported L03 path, and retrieves a cited record (`task-review-diligence`) with the exact working-tree revision. The old device's queue state was never copied; the provider connection is reconfigured on the replacement device through the U04 route.
- `test_unavailable_old_device_recovery_replays_without_duplicate_and_reports_gap` — the old device captured one item, aged past the coverage window, and became unavailable. The roster marks the gap; the intermediate `RecoveryHandoff` reports `coverage="unknown"`, `pending_work_disposition="unknown"`; the existing takeover quarantines the expired item and resets the cursor; approved bounded catch-up replays the same item with no duplicate (`queued=0`, `quarantined=1`); the final handoff records `quarantined`, verified coverage, and reset cursor; `validate_handoff` rejects verified coverage without a smoke test, and the roster refuses the designated schedule until a last verification date exists.

### Commands and results (repository root, Python 3.12, uv)

| Command | Result |
| --- | --- |
| `uv run --locked pytest tests/integration/test_u10_member_device_lifecycle.py` | 5 passed |
| `uv run --locked pytest tests/hosted tests/integration` | 34 passed |
| `uv run --locked ruff check src tests` | All checks passed |
| frontmatter YAML parse (`yaml.safe_load`) | Parses; name and quoted description verified |

No source or CLI changes were required: the runbooks compose existing T01 (`TeamMembership`, `MembershipStore`, `HostedVaultService`), L01 (`open_vault`, snapshot validation), L03 (`rebuild`/`search`), U07 (`RosterEntry`, `RecoveryHandoff`, `validate_roster`, `validate_handoff`, `IntakeService.takeover`, `ScheduledRunner`, `ScheduleStore`), and U04 connection configuration. No `src/vex/cli/main.py` change.

### Acceptance mapping

| Spec bullet | Evidence |
| --- | --- |
| Two vaults, two identities | `VAULT_A`/`VAULT_B` fixtures with admin, departing member, and successor identities |
| A pending request | `op-pending-001` cancelled on revoke; poll returns `membership_revoked`; distinct from the accepted edit |
| Revocation of the intended hosted/Git access | hosted denial (`verify_denied`, identical `access_denied`) and `FakeGitHubAccess` revokes only the intended repository |
| Other-vault isolation | member keeps vault B access; vault B tip untouched; admin authority denied across vaults |
| Preserved accepted history | history length unchanged; fresh clone opens, validates, contains the accepted record |
| Successor access | successor onboarded, reads, and performs an accepted write as its own principal |
| Old device that may be unavailable | gap-marked roster entry; no state or secrets copied; takeover quarantines and resets |
| No duplicate capture on a supported recovery route | bounded catch-up replay of the same item: `queued=0`, `quarantined=1`, zero accepted duplicates |
| Sanitized receipt and residual manual actions | receipt dump asserted token-free and path-free; residual actions listed in the runbook |
| Device custody/retention coordinated with the operator | runbook step; operator decision recorded in Decisions and limits |
| Clone through U01, validate, rebuild index through L03 | replacement-clone test (marker/identity check, `validate`, `rebuild`, cited record with exact revision) |
| Reconnect providers through U04 | connection reconfigured on the replacement device's own state |
| U07 process for paused/unavailable runners | takeover path with quarantined expired coverage and reset cursor |
| Private queue/evidence reopen | documented backup procedure noted; no installed restore command, so unavailable items, replay window, and coverage gap are reported |
| Cited record and bounded smoke poll before enabling schedule | cited-record assertion; roster refuses scheduled mode without a last verification date |
| Credential-free rehearsals separate from deployed evidence | this section is fixture-only; deployed slice recorded below as pending |

### Deployed-slice status (G03-gated): pending

The deployed hosted offboarding slice (separate admin and test member on the deployed build, authenticated GitHub identities, protected-ref revocation) is gated on G03, which remains In progress. It is recorded as pending and is not claimed from these fixture rehearsals. The local recovery slice is accepted after U01, U07, and U09 (all Complete) on the fixture evidence above.

### Runbook ownership boundary

This package owns the runbooks only. Missing capabilities remain with their owning packages and should be filed there:

- **T01**: no installed hosted-admin CLI surface for listing or revoking a member's grants across vaults (operations go through `TeamMembership` in hosted state); GitHub-side Git access removal is performed through the GitHub admin interfaces under the operator's authenticated session, not by Vex.
- **I01 (intake state owner)**: no installed restore command reopens a private queue/evidence store on a replacement device; the documented procedure is the device's encrypted backup, and the runbook reports the gap instead of copying secrets or queue files.
- **Provider owners (U04/I02/I03/C03/C04)**: member-owned provider sessions and service credentials are unbound or reassigned by their owner or the operator; Vex never copies session stores between devices.
- **U07**: the roster contract has no CLI surface yet; roster retirement on offboarding is coordinated through the authorized admin channel.

### Open criteria

- Deployed hosted offboarding slice with a separate admin and test member (G03-gated; pending).
- Live GitHub Git-access removal and live provider session handling for a real departing member (operator session).
- Live device-custody and retention coordination for the departed member's device (operator decision).
- A documented authorized queue/evidence restore command, if the team wants private pending work to travel to a replacement device, is a capability to file against I01 rather than build here.
