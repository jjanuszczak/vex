# G03 deployed-build runbook

This runbook records the deployed G03 team-pilot build and the proofs collected on it.
Hosted data access and accepted writes belong to T01; the browser surface belongs to T02.
G03 exercises them together and adds the remote integration and recovery proofs.

## Deployed build

Two private GitHub vault repositories, each a valid Vex vault on the `accepted` branch with
the Actions verify-and-revert enforcement workflow and `.vex/allowed_signers`:

- `jjanuszczak/vex-g03-vault-a` (primary pilot vault)
- `jjanuszczak/vex-g03-vault-b` (second vault for cross-vault isolation)

The hosted service signs each accepted commit with the service key (`commit-tree -S`,
`gpg.format ssh`) and attaches the `Vex-Operation: <operation_id>` trailer, then pushes to
`origin`. The enforcement workflow verifies the signature, the trailer, and linear lineage
and reverts any invalid push to the previous tip.

Run the multi-vault dashboard with a config file:

```sh
export VEX_WEB_CONFIG=/path/to/g03-config.json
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

## Open actions for the G03 operator session

These require a human operator and the deployed build; they are not inferable from the
credential-free or single-actor deployed proofs:

1. **Concurrent-edit walkthrough** with two authenticated actors on the deployed build;
   confirm the stale decision reloads and requires renewed review.
2. **Browser exercises** on the deployed build: keyboard-only review, small viewport,
   empty vault, pending and delayed projection, session expiry, and rejected or stale
   proposals.
3. **Active review-time measurement** — the human session K03 left open.
4. **Privacy scan on the deployed boundaries** — zero unauthorized metadata or excerpts.
5. **Membership lifecycle** — revoke an actor on the deployed build and confirm consistent
   denial across reads and writes.

Record outcomes against the K03 scenarios in `docs/k03-g03-handoff.md`. G03 is accepted
only when these operator-session items have evidence.