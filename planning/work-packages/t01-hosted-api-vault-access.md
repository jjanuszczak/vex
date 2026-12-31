# T01 Hosted API and vault access

Planned. Start after F02 against transport-neutral fixtures. Accept after L01, L02, L03 and I05. Own authenticated API transport, per-vault authorization, protected Git acceptance, hosted projection and team access operations. T02 consumes this API. G03 exercises the deployed boundaries and recovery. Choose the hosting and identity providers after a deployment spike proves the required protected-ref and authenticated actor capabilities.

## Access contract

Resolve the principal from verified runtime identity. Resolve vault membership and grants before opening record, search, proposal, receipt or event stores. The request may select a vault and an operation. Git author fields, displayed record owners and request-supplied actor IDs carry no authority. Define action grants for read/search, propose, apply/edit and membership administration. Give connectors separate bounded capture grants and default remote agents to the minimum needed. Publish a matrix for users, service accounts and revoked identities. Bind pagination, operation status and citation lookups to vault and current authorization. Use a consistent non-enumerating response for inaccessible vaults and resources. Return a current record revision or conflict detail only to actors who can read it.

## API and write acceptance

Publish versioned HTTP fixtures for membership discovery, record list/read/search, projection status, proposal list/detail/preview/decision, command submission and operation polling. Preserve the F02 command envelope, expected revisions, stable operation IDs and safe errors. For a queued mutation return pending and an operation reference. A terminal accepted response includes the authoritative commit and affected revisions. A rejected response includes a safe reason and what the authorized client can reload.

1. Authenticate, authorize the exact operation, and admit an operation ID with its canonical payload fingerprint. Scope operation deduplication to the vault and check actor permissions before returning any prior outcome. A changed payload under the same ID conflicts.
2. Prepare the candidate against the current accepted ref through L01/L02 or I05 as appropriate. Preserve multi-effect atomicity, the exact reviewed diff, unrelated Markdown and audit provenance. Keep pre-acceptance details private.
3. Recheck identity and current authorization at acceptance. Recheck the accepted tip and expected revisions. Validate the whole final candidate from Git objects and update the accepted ref atomically against the observed tip. If the ref advanced, apply L02's supported reconciliation path and revalidate, or return an actionable conflict. Approval for one diff cannot silently authorize a changed material diff.
4. Persist acceptance and reconstruct pending outcomes after crashes around ref update and receipt persistence. Keep canonical history authoritative. Store required host membership, audit and operation recovery metadata in separately backed-up, scoped state. Exercise identical retry after accept and lost response.

Use provider enforcement on the protected ref for both API writes and authorized local submissions. Prove direct bypass is refused. CI's test hook supplies a fixture boundary only. Allow published proposals through the same I05 review path. Device-private candidate state and evidence remain on the authorized local device.

## Projection and membership lifecycle

Use isolated per-vault projection directories and published generations. Build from the accepted Git ref, watch hints and poll for missed events. Atomically publish compatible record and chunk tables. Report accepted commit, indexed commit, age and degraded mode. Serve the last authorized good generation on an ordinary index failure. Withhold results if current access or content restrictions cannot be enforced on that generation. Clear affected cached views on entitlement changes. Rebuild a lost projection from approved history and verify equivalent authorized results.

Provide a tested team onboarding and offboarding runbook. Grant the least access, verify the target vault and clone audience, and distinguish record ownership from grants. On revoke, remove API, Git and service credentials as applicable, cancel pending unauthorized operations, and invalidate affected sessions and caches. Verify future reads and writes are refused. Explain to the operator that prior clones can retain published history. Capture audit metadata without source excerpts, tokens or private paths.

## Delivery and acceptance

- Publish fixtures and integration interfaces early enough for T02 to build against fakes. Include stale revision, validation, access denial, retry, pending, recovery and projection lag.
- Prove hosted acceptance with authenticated actors and a protected ref. Run same-field and independent concurrent local/API edits, failed whole-tree validation, invalid audit receipt and interrupted acceptance. Verify independent edits converge, conflicts stay reviewable and replay emits one accepted mutation.
- Exercise two vaults, different roles, role revocation during pending apply, pagination and citation lookup across vaults, and a separate restore from accepted history and operational backups. Require zero unauthorized metadata or excerpts.
- Hand deployment configuration, approved recovery commands, access matrix and evidence to G03. Run credential-free tests in CI and record a separate hosted pilot acceptance.

## Deployment spike evidence

Run 2026-12-27 against the live GitHub account; recorded in `docs/t01-deployment-spike.md`.

- **Protected-ref capability proven**: a ruleset on the `accepted` ref (pull_request with 0 approvals, required linear history, no fast-forward, no bypass actors) declined both user direct pushes and deploy-key direct pushes, and accepted the PR-merge API path with an atomic ref advance.
- **Authenticated-actor capability proven**: the OAuth token resolves through GitHub's API to a verified principal; request-supplied actor IDs and Git author strings carry no authority; non-membership principals get non-enumerating responses.
- **Decisions**: hosting stays GitHub; identity is GitHub OAuth. The operator chose to stay on GitHub Free with Actions-based verify-and-revert enforcement (option 2), proven in the private Free configuration: an unsigned user push was reverted and a signed service push carrying a `Vex-Operation` trailer was accepted. A GitHub App bypass actor and the PR-merge API path remain available fallbacks.
- **Enforcement properties**: commit signature verified against in-repo allowed signers, operation trailer, linear lineage from the previous tip; eventual (post-push) revert; bootstrap grace until the enforcement config lands; the acceptance layer rechecks the tip so consistency is preserved (L02 reconciliation).

## Implementation evidence

Complete 2026-12-27. Commands and results:

- **Contract and fixtures**: `src/vex/hosted/contract.py` publishes versioned,
  transport-neutral HTTP shapes preserving the F02 command envelope, expected revisions,
  stable operation IDs, and safe errors. `tests/fixtures/hosted/v1/` publishes requests,
  responses, and scenarios (stale revision, validation, access denial, retry, pending,
  recovery, projection lag) early so T02 builds against fakes.
- **Access contract**: `src/vex/hosted/auth.py` resolves the principal from verified
  runtime identity (GitHub OAuth with injected transport), scopes membership and grants
  before opening any store, publishes the role→action matrix, and returns a consistent
  non-enumerating denial for inaccessible vaults and resources.
- **Write acceptance**: `src/vex/hosted/service.py` admits an operation ID with its
  canonical payload fingerprint scoped to the vault, checks actor permissions before
  returning any prior outcome, conflicts a changed payload under the same ID, prepares
  the candidate, rechecks identity and authorization at acceptance, validates the whole
  candidate from Git objects, and advances the accepted ref atomically against the
  observed tip with L02 reconciliation or an actionable conflict. Pending outcomes are
  reconstructed after crashes around the ref update.
- **Projection and membership**: projection status reports accepted/indexed commit, age,
  and degraded mode with last-good serving; `src/vex/hosted/membership.py` implements the
  onboarding/offboarding runbook (least access, credential removal, pending cancellation,
  session/cache invalidation, verified denial, prior-clone explanation).
- **Credential-free CI**: `uv run --locked pytest tests/hosted` — 17 passed; full suite
  358 passed; ruff clean; build OK.
- **Live hosted acceptance**: against `vex-t01-spike` (private, Free, enforcement active)
  a signed service push with a `Vex-Operation` trailer was accepted and the ref advanced;
  an unsigned push was reverted ("not signed by the service key", "lacks the
  Vex-Operation trailer"). Direct bypass refused.
- **Handoff**: `docs/t01-hosted-api.md` records deployment configuration, the access
  matrix, approved recovery commands, and the G03 open actions.

Unresolved and owned: projection generation reporting and hybrid embeddings are owned by
L03/provisioning; the deployed-boundary concurrent-edit and recovery exercises and the
hosted pilot acceptance with authenticated actors are owned by G03.

## Scoped source search evidence (2026-12-30)

- Added optional `source_kind`, `provider`, `connection_id`, and `object_id` search filters while preserving the existing contract version and unfiltered behavior.
- Added additive search-hit provenance metadata for approved Drive file name/media type and source identity. Raw provider payloads and bodies are not returned.
- Existing `read_search` authorization, vault membership, and non-enumerating denial checks remain mandatory. Hosted and outsider tests pass, including scoped Drive results and denial cases.
- Full repository verification passed (536 passed, 2 skipped), with Ruff, lock check, and build green. This does not grant live Drive access.
