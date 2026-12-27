# G03 Team pilot gate

G03 is the team pilot gate. It consumes the K03 evaluation handoff and the accepted G02
gate decision, and proves the team and web surfaces work together on the deployed
boundaries. Its deliverable is remote integration and recovery tests: concurrent edits,
cross-vault isolation, and recovery from accepted Git history, plus the live team pilot
walkthrough. G03 depends on T02 and requires G02 and K03.

## Scope

- Prove concurrent edits: two actors editing the same record resolve to one accepted
  revision and one stale decision that requires renewed review against the current record.
- Prove cross-vault isolation: two authorized vaults stay separate; a revoked actor is
  denied consistently; a canary in one vault never appears in another.
- Prove recovery from accepted Git history: a fresh clone of the accepted branch validates
  and opens, and a pending operation recovers after an interruption.
- Exercise the hosted pilot acceptance with authenticated actors and the web dashboard on
  the deployed build.
- Require zero unauthorized metadata or excerpts across the deployed boundaries.

## Ownership and boundaries

- Hosted data access and accepted writes belong to T01; the browser client and transport
  belong to T02. G03 exercises them together and adds the remote integration and recovery
  proofs; it does not re-implement authorization or acceptance.
- Keep provider, model, clock, filesystem, and network behavior behind injected boundaries
  so credential-free tests need no live accounts. Use synthetic or sanitized fixtures.

## Credential-free integration

Run `tests/integration/test_team_pilot.py` with a Git-backed vault and a bare remote,
scoped membership and operation state, fake token verification, and synthetic records.
Prove the concurrent-edit, cross-vault-isolation, and recovery invariants without network
or live accounts. Keep the proofs runnable in CI.

## Live gate steps (operator session)

1. Record the tested commit, dependency acceptance evidence, operator, audience, separate
   state and vault paths, and the deployed-build configuration.
2. Run the hosted pilot acceptance with authenticated actors: an authorized member applies
   a change; a revoked member is denied; two vaults stay isolated.
3. Exercise concurrent edits and a network interruption on the deployed build; confirm the
   stale decision requires renewed review and the pending operation recovers.
4. Clone the accepted branch into a separate checkout; validate and open it.
5. Run the browser exercises on the deployed build: keyboard-only review, small viewport,
   empty vault, pending and delayed projection, session expiry, and rejected or stale
   proposals.
6. Reconcile outcomes against the K03 scenarios; record the score, denominator breakdown,
   review effort, quality counts, privacy and recovery results, and limits of the evidence.
7. Require zero unauthorized metadata or excerpts across the deployed boundaries.

## Acceptance and handoff

G03 is accepted only when the credential-free integration proofs pass, the live team pilot
walkthrough is completed with authenticated actors, and the recovery and isolation invariants
hold on the deployed boundaries. Update the G03 tracker row with the evidence links, exact
results, open dependencies, and gate decision. Keep incomplete runs pending and identify the
failed or missing condition.

See [K03 → G03 handoff](../../docs/k03-g03-handoff.md), [hosted API](../../docs/t01-hosted-api.md),
and [web dashboard](../../docs/t02-web-dashboard.md).
## Implementation evidence

Credential-free integration slice complete 2026-12-27. Commands and results:

- **Concurrent edits**: `tests/integration/test_team_pilot.py::test_concurrent_edit_stale_requires_review` —
  actor A applies an edit; actor B still holding the pre-edit revision is rejected with
  `stale_revision`, reloads the current record, and re-submits against the new revision.
  One accepted revision, one stale decision requiring renewed review. Passes.
- **Cross-vault isolation and revocation**: `test_cross_vault_isolation_and_revocation` —
  a canary created in vault A never appears in vault B's listing; revoking a member from
  vault A denies them consistently with `AuthorizationError`. Passes.
- **Recovery from accepted Git history**: `test_recovery_from_accepted_history` — the
  accepted branch is published to a bare remote; a fresh clone validates via
  `validate_candidate` and opens via `open_vault` with the recovered record present. Passes.
- Full suite 372 passed; ruff clean; build OK.

The live gate remains open pending the operator session: deployed-build hosted pilot
acceptance with authenticated actors, browser exercises on the deployed build, and the
recovery/isolation walkthrough against the deployed boundaries. Those steps are recorded
above and in `docs/k03-g03-handoff.md`; they require a human operator and the deployed
build, so they are not inferable from the credential-free suite.

## Deployed-build evidence (2026-12-27)

The deployed build was stood up on two private GitHub vault repositories
(`jjanuszczak/vex-g03-vault-a`, `jjanuszczak/vex-g03-vault-b`), each a valid Vex vault on
the `accepted` branch with the Actions verify-and-revert enforcement workflow and
`.vex/allowed_signers`. The hosted service signs accepted commits (`commit-tree -S`) with
the `Vex-Operation: <operation_id>` trailer and pushes to the remote.

- **Signing proof**: `tests/hosted/test_hosted_api.py::test_signed_commits_when_signing_enabled`
  verifies an accepted commit is signed by the configured key and carries the trailer.
- **Live hosted acceptance**: `create_record` submitted as `github:2819290` (jjanuszczak)
  through the multi-vault dashboard was accepted; accepted commit `57c51e7` advanced the
  `accepted` ref and pushed to the remote.
- **Enforcement verification**: the `enforce-accepted-ref` workflow logged **`push verified`**
  for the service-signed commit.
- **Cross-vault isolation**: `note-g03-live` appears in vault A and is absent from vault B.
- **Recovery**: a fresh clone of vault A's `accepted` branch validates and contains the record.
- Full suite 373 passed; ruff clean; build OK. Runbook: `docs/g03-deployed-build.md`.

G03 remains open pending the operator session: two-actor concurrent-edit walkthrough on the
deployed build, browser exercises, active review-time measurement, deployed-boundary privacy
scan, and membership revocation. Those require a human operator and are recorded as open
actions in the runbook.

## Operator-session deployed proofs (2026-12-27, continued)

Executed against the live deployed build with the operator's authenticated GitHub session and
the installed CLI; recorded in `docs/g03-deployed-build.md`:

- **Session expiry / non-enumerating denial**: no token, expired token, and a valid token on
  an unknown vault all return the identical `403 access_denied`.
- **Stale decision requires renewed review**: applying the stale `proposal-update-opportunity`
  is rejected `stale_revision` with a reload hint; reloading the record and resubmitting the
  same change against the current revision is accepted (signed commit `ae763e5`, pushed;
  enforcement run logged accepted).
- **Replay recovery**: identical resubmission under an accepted `operation_id` returns the
  prior outcome without a second mutation; a changed payload under the same ID returns
  `operation_conflict`.
- **Pending crash recovery**: a pending operation staged as an interruption artifact survives
  a full server restart and is reconstructed on poll; on revocation it is cancelled
  `membership_revoked`.
- **Membership lifecycle**: offboarding vault A cancels the pending operation, denies reads and
  writes identically, keeps vault B isolated, and re-onboarding restores access.
- **Privacy scan**: 72 deployed surfaces (API, vault trees, state DBs, request log) scanned —
  zero unauthorized metadata or excerpts; search hits carry no text; canary isolated across
  vaults.
- **Local-clone sync**: the recovery clone fast-forwards to the new accepted commit and
  validates (`valid: true`).

The exercises found and fixed three defects at their owning layers: the `CommandError.code`
Literal omitted codes the executors emit (F02/T01 — extended and pinned by a contract test);
the web transport dropped the connection on unexpected internal failures (T02 — now a safe
`500` with operator logging); and shared-membership discovery listed each vault once per
service (T02 — deduped). Regression tests added for each; full suite 379 passed, ruff clean,
build OK.

G03 remains open pending the operator browser session (open each vault, keyboard-only review,
small viewport, empty-vault state, pending/delayed projection display, stale-proposal review in
the UI), active review-time measurement, and the optional second-identity walkthrough. The
privacy scan, membership lifecycle, pending recovery, and stale→renewed-review items now have
deployed-build evidence.
