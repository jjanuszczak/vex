# G03 deployed-build runbook

This runbook records the deployed G03 team-pilot build and the proofs collected on it.
Hosted data access and accepted writes belong to T01; the browser surface belongs to T02.
G03 exercises them together and adds the remote integration and recovery proofs.

## Deployed build

Two private GitHub vault repositories, each a valid Vex vault on the `accepted` branch with
the Actions verify-and-revert enforcement workflow and `.vex/allowed_signers`:

- `jjanuszczak/vex-g03-vault-a` (primary pilot vault)
- `jjanuszczak/vex-g03-vault-b` (second vault for cross-vault isolation)

A third local-only vault, `g03-vault-empty` (Git-backed, no remote), is configured for the
empty-vault browser exercise. The hosted service signs each accepted commit with the service
key (`commit-tree -S`, `gpg.format ssh`) and attaches the `Vex-Operation: <operation_id>`
trailer, then pushes to `origin`. The enforcement workflow verifies the signature, the
trailer, and linear lineage and reverts any invalid push to the previous tip.

Run the multi-vault dashboard with a config file. Request observation is optional and off
unless `VEX_WEB_DIAG_LOG` names a file; the log records method, path, and token presence
only — never bodies, tokens, or record text:

```sh
export VEX_WEB_CONFIG=/path/to/g03-config.json
export VEX_WEB_HOST=0.0.0.0            # optional; operator browser access
export VEX_WEB_DIAG_LOG=/tmp/g03-deploy/requests.log   # optional request observation
python -m vex.web
```

The config lists both vault roots, the membership state, the operations state, the grants,
and `sign_commits: true` per vault. Identity resolves through GitHub OAuth; the client
supplies the bearer token.

## Proofs collected on the deployed build (2026-12-27)

| Proof | Result |
| --- | --- |
| Hosted acceptance with authenticated actor | `create_record` submitted as `github:2819290` (jjanuszczak) was accepted; accepted commit `57c51e7` advanced the `accepted` ref and pushed to the remote. |
| Enforcement verification | The `enforce-accepted-ref` workflow logged **`push verified`** for the service-signed commit with the `Vex-Operation` trailer. |
| Cross-vault isolation | The new record `note-g03-live` appears in vault A's record listing and is absent from vault B's. |
| Recovery from accepted history | A fresh clone of vault A's `accepted` branch validates (`valid: true`) and contains `note-g03-live`. |

Credential-free proofs (concurrent edits, cross-vault isolation, recovery) live in
`tests/integration/test_team_pilot.py`; the signing proof is
`tests/hosted/test_hosted_api.py::test_signed_commits_when_signing_enabled`. Full suite
373 passed; ruff clean; build OK.

## Operator-session proofs on the deployed build (2026-12-27, continued)

These ran against the live deployed build with the operator's authenticated GitHub session
(`github:2819290`) and the installed CLI. Full suite after the fixes below: 379 passed;
ruff clean; build OK.

| Proof | Result |
| --- | --- |
| Session expiry / non-enumerating denial | No token, an expired/invalid token, and a valid token against an unknown vault all return the identical `403 access_denied`; an authorized read succeeds. |
| Stale proposal → renewed review | Applying `proposal-update-opportunity` (staged directly as Markdown, lacking current review metadata) is rejected `stale_revision` with a reload hint; the proposal stays pending and requires renewed review. |
| Renewed review → accepted | Reloading `opp-advisory-mandate` and resubmitting the same change against the current revision is accepted (commit `ae763e5`, service-signed, pushed); the enforcement run logged **accepted** for the signed push. |
| Replay recovery / fingerprint dedup | Resubmitting an accepted `operation_id` with an identical payload returns the prior accepted outcome (same commit, no second mutation); the same ID with a different payload returns `operation_conflict`. |
| Pending crash recovery | A pending operation staged as an interruption artifact survives a full server restart; polling reconstructs it from durable state. On revocation it is cancelled `membership_revoked`. |
| Membership lifecycle | `TeamMembership.offboard` on vault A cancels the pending operation, denies reads and writes with the identical `403`, leaves vault B isolated and unaffected, and re-onboarding restores access. |
| Projection state | `/api/projection` honestly reports `indexed_commit: null`, `degraded: true`, `serving_last_good: false`, reason "index lagging accepted ref" (L03 projection wiring pending). |
| Local-clone sync to the shared repo | The recovery clone fast-forwards to the new accepted commit `ae763e5`; `vex validate` returns `valid: true` with both records present. |
| Privacy scan on deployed boundaries | 72 surfaces scanned (every API endpoint, both vault trees, state DBs, request log): **zero findings** — no credentials, no local paths, no bearer values, no body leaks on list/search/projection surfaces; search hits carry only `record_id`, `score`, and a null `excerpt_path`; canary `note-g03-live` is in vault A and absent from vault B. |

### Contract and transport defects found and fixed by these exercises

- **Error-code Literal gap (F02/T01).** `cancel_pending` writes `membership_revoked` into
  operation state, but the `CommandError.code` Literal covered only six codes and omitted
  codes the vault, triage, and hosted executors actually emit (`unsupported_operation`,
  `invalid_vault`, `recovery_required`, `stale_snapshot`, `membership_revoked`). Polling or
  submitting such an operation crashed the response and dropped the connection. Fixed by
  extending the Literal to the full emitted set, aligning the hosted `ErrorCode`, and pinning
  the Literal to the emitted set in `tests/record_contract/test_commands.py`.
- **Unsafe internal failures (T02).** The web transport returned nothing on an unexpected
  internal exception (connection closed, no status). It now logs the traceback for the
  operator and returns a minimal `500 internal_error` without internals; regression-tested.
- **Duplicate vault discovery (T02).** Services sharing one membership store listed each
  vault once per service in member discovery; now deduped by `vault_id`.

Regression tests added: hosted poll of a `membership_revoked` operation, the safe 500, and
member-discovery dedup; a `membership-revoked.json` command fixture; `docs/contracts/crm-v1.md`
updated to the emitted error-code set. Verified on the deployed build after the fix.

## Open actions for the G03 operator session

These require a human operator and the deployed build; they are not inferable from the
credential-free or API-level proofs:

1. **Browser exercises** on the deployed build: open each vault (A, B, and the empty vault)
   to confirm isolation in the UI; keyboard-only review; small viewport; empty-vault state;
   pending/delayed projection display; review of the stale proposal in the UI.
2. **Active review-time measurement** — the human session K03 left open.
3. **Two-actor identity walkthrough (optional)** — a second GitHub account on the deployed
   build. Revision-level concurrency is already proven credential-free
   (`test_concurrent_edit_stale_requires_review`) and at the API level above (stale → renewed
   review → accepted); this item adds a second live identity.

Record outcomes against the K03 scenarios in `docs/k03-g03-handoff.md`. G03 is accepted
only when these operator-session items have evidence.