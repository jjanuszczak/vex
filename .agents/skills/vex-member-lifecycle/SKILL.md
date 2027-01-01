---
name: vex-member-lifecycle
description: "Offboard a teammate or replace a device: revoke hosted and Git access under authenticated authority, transfer outstanding work, verify denials and successor access, and recover the replacement device through clone, index rebuild, provider reconnect, and bounded smoke checks."
---

# Offboard a teammate or replace a device

Use this skill when a team member leaves a vault, when access is revoked for security reasons, or when a runner device is replaced. This package owns the runbooks. It composes existing services and does not reimplement them:

- Hosted membership, grants, and offboarding operations belong to [T01](../../../planning/work-packages/t01-hosted-api-vault-access.md) (`TeamMembership`, `MembershipStore`, `HostedVaultService`).
- Vault cloning and validation belong to U01 ([vex-join-vault](../vex-join-vault/SKILL.md)) and L01.
- Runner reassignment and recovery handoff belong to U07 ([vex-team-intake](../vex-team-intake/SKILL.md); `RecoveryHandoff`).
- Relationship and responsibility transfer belong to U09 (the relationship-handoff section of [vex-daily-operations](../vex-daily-operations/SKILL.md)).
- Provider reconnection belongs to U04 ([vex-setup](../vex-setup/SKILL.md)) and the provider owners.
- The disposable local index rebuild belongs to L03.

Keep private source text, credentials, tokens, and evidence paths out of ordinary output. Use synthetic or sanitized fixtures for rehearsals; record deployed admin evidence separately once G03 is available.

## Offboarding runbook

1. **Resolve the member, target vault, and admin authority.** Identify the departing member's verified principal (hosted subject, Git identity), the exact target vault, and the acting admin. The admin must hold `membership_admin` on the target vault through the T01 hosted interface; Git author strings and displayed record owners carry no authority. An admin of one vault holds no authority over another vault.
2. **Inventory what the member holds.** Before revoking anything, list:
   - Git access: repository deploy keys, team memberships, and collaborator access on the target vault's remote.
   - Hosted membership: role and action grants on the target vault and on any other vault the member touches.
   - Observer/operator assignments: roster entries where the member is `responsible_operator`, `designated_runner`, `primary_reviewer`, or `escalation_contact` (U07 roster).
   - Member-owned provider sessions and service credentials: gwscli/wacli sessions, connection files, Keychain secrets, and evidence stores owned by the member's account.
   - Pending work: queued intake items, pending hosted operations, open Tasks, and outstanding relationship responsibilities.
3. **Preview each affected grant, runner, and responsibility.** Show exactly which hosted grants will be revoked, which Git access will be removed, which roster entries and schedules will change, which provider sessions and service credentials are member-owned, and which outstanding work needs a new owner. Distinguish pending or cancelled operations from previously accepted edits: accepted edits stay in canonical history and are never silently undone.
4. **Confirm revocation and destructive cleanup individually.** Revoke hosted membership, remove Git access, and retire roster entries each as their own confirmed action. Handle member-owned provider sessions and service credentials according to policy: a member-owned session is revoked or reassigned by its owner or the operator, never copied silently to another device. Destructive cleanup (queue purge, credential deletion, evidence purge) is confirmed per item, not bundled.
5. **Reassign outstanding work.** Transfer relationship and record responsibilities through U09 (`vex ops transfer-preview` then `transfer-apply` on the approved subset, with the reviewed snapshot fingerprint and a stable operation ID). Reassign intake runner duties through U07: pause the old schedule, record exactly one designated runner for each scope, and record the `RecoveryHandoff` disposition, coverage, and cursor consequence. Verify the incoming owner's access separately; an owner change carries no permission grant.
6. **Revoke through supported interfaces under authenticated authority.** Use the supported GitHub admin interfaces (deploy keys, team/collaborator membership) and the hosted admin interface (`TeamMembership.offboard`, which removes API, Git, and service credentials as applicable, cancels pending unauthorized operations, and invalidates affected sessions and caches). Revoke only the intended vault access: a member's access to other vaults, other repositories, and other scopes stays intact unless separately confirmed.
7. **Verify the outcome.** Confirm the former principal cannot make new reads or writes on the target vault (identical non-enumerating denial for reads and writes), that the successor can perform permitted actions, and that other vaults are untouched. Record a sanitized receipt: the offboarding result carries subject, vault, removed credential kinds, cancelled-operation count, invalidated-session and cleared-cache counts — never tokens, credentials, or evidence paths. List residual manual actions (for example, a provider session only its owner can unbind) explicitly.
8. **Explain retained history and device custody.** Prior local clones retain published history; shares are not undone and this is explained to the operator, not silently reverted. Coordinate any device custody or retention action (keep, wipe, or return the departing member's device) with the authorized operator.

### Immediate security revocation

When revocation is urgent (compromised credential, departed member without handover), reverse the order: revoke access first (hosted membership, Git access, sessions), then transfer remaining work through an authorized admin. Pending operations are cancelled on revoke and poll as `membership_revoked`. The admin then reassigns outstanding work and re-onboards the successor with least access. Never delay a security revocation to finish a clean handover.

## Replacement-device runbook

1. **Clone the accepted vault through U01.** Follow [vex-join-vault](../vex-join-vault/SKILL.md): clone the credential-free URL into a fresh destination outside the source tree, verify marker, vault ID, branch, upstream, and HEAD, then validate:

   ```sh
   vex --vault PATH --json validate
   ```

2. **Rebuild the disposable local index where needed.** The local index is device-local and never travels with Git. Rebuild it through the supported L03 path:

   ```sh
   vex --vault PATH index rebuild
   vex --vault PATH index status
   ```

3. **Reconnect approved providers through U04.** Rebind each approved connection on the replacement device through [vex-setup](../vex-setup/SKILL.md): verify the active session mailbox/calendar, the exact read grant, and the account binding before the first bounded poll. Do not copy the old device's secrets, session stores, or connection files; re-authorize under the intended account.
4. **Handle the old runner through U07.** Pause the old schedule. If the old runner is paused but available, use the ordinary handover path: verify replacement access, run a bounded smoke test, and record the handoff. If the old device is unavailable or the transfer is unverified, mark the gap, avoid copying secrets or queue files, and use the existing takeover only when its prerequisites apply: it quarantines expired coverage and resets the cursor.
5. **Reopen private queue and evidence only through a documented authorized backup/restore procedure, when one exists.** Intake state, checkpoints, and restricted evidence live outside Git on the authorized device; the documented procedure keeps that directory in the device's encrypted backup, and Git alone cannot restore it. When a supported restore path exists, reopen the private queue through it and verify replay creates no duplicate. Otherwise identify the unavailable pending items, state the allowed replay window (the takeover resets the cursor, so replay resumes from the last accepted head within the bounded window), and report any coverage gap in the `RecoveryHandoff` (`coverage="unknown"` until a bounded smoke test verifies it).
6. **Verify before enabling the schedule.** From the replacement device, retrieve one cited record (`vex --vault PATH --json get RECORD_ID` or a cited search) and run one bounded smoke poll:

   ```sh
   vex --vault PATH intake poll --provider PROVIDER --page-budget 1
   ```

   Only after the cited record and the smoke poll pass, update roster ownership to the replacement runner, set a last verification date, and enable the designated schedule. A roster scope never carries two active schedules, and a schedule never enables without a verification date.

## Decisions and limits

- The operator chooses the successor, approves each revocation and destructive cleanup, decides device custody and retention, and authorizes publication.
- Revocation targets exactly the confirmed vault and repository access; other vaults and scopes are untouched unless separately confirmed.
- Pending or cancelled operations are distinct from accepted edits: accepted edits stay in canonical history and clones.
- This skill owns the runbooks only. Missing admin or recovery capabilities are filed against their owning packages: hosted admin gaps against T01, provider session and service-credential gaps against the provider owners, queue/evidence restore gaps against I01, and roster/schedule gaps against U07.
- Credential-free rehearsals use synthetic identities and remotes; deployed hosted offboarding evidence is recorded separately after G03 and is not claimed from fixtures.

## Fixtures

Credential-free rehearsals live in `tests/integration/test_u10_member_device_lifecycle.py`: two vaults, two identities plus a successor, a pending operation, a revoked member, an unavailable old runner, and a replacement clone that rebuilds its index and smoke-polls before its schedule is enabled. The deployed admin slice (separate admin and test member on the deployed build) is gated on G03 and remains pending.