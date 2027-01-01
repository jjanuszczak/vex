# T01 hosted API and vault access

T01 is complete. This document records the deployment configuration, the access
matrix, approved recovery commands, and the live acceptance evidence handed to G03.
Raw observations stay local under the approved retention rules; nothing here carries
credentials, tokens, raw provider output, or private paths.

## Deployment configuration

- **Hosting**: GitHub Free (private vault repositories). The accepted ref is enforced by
  the Actions verify-and-revert workflow (`.github/workflows/enforce-accepted.yml`), not
  paid rulesets. Enforcement requires a commit signature verifying against the in-repo
  `.vex/allowed_signers`, a `Vex-Operation` trailer, and linear lineage from the previous
  tip. Invalid pushes are reverted post-push; the acceptance layer rechecks the tip so
  consistency is preserved (L02 reconciliation).
- **Identity**: GitHub OAuth. The token resolves through the GitHub API to a verified
  principal (`login` + numeric `id`). Request-supplied actor IDs, Git author strings, and
  displayed record owners carry no authority.
- **Service write identity**: an ed25519 signing key held in host secret storage; the
  public key and allowed principals live in the repository. The API signs accepted
  commits and adds the `Vex-Operation` trailer.
- **State**: membership and grants in separately backed-up scoped state; operation
  deduplication and recovery metadata in a scoped operation store; device-private
  candidate state and evidence remain on the authorized local device.
- **Projection**: isolated per-vault projection directories with published generations
  built from the accepted ref; the last authorized good generation is served on an
  ordinary index failure.

## Access matrix

Least access per role; connectors receive separate bounded capture grants and remote
agents default to the minimum needed. Record ownership is distinct from grants.

| Role | read_search | propose | apply_edit | membership_admin | capture |
| --- | --- | --- | --- | --- | --- |
| viewer | ✓ | | | | |
| contributor | ✓ | ✓ | ✓ | | ✓ |
| reviewer | ✓ | ✓ | ✓ | | |
| admin | ✓ | ✓ | ✓ | ✓ | ✓ |
| service | ✓ | ✓ | ✓ | | ✓ |
| revoked | | | | | |

Inaccessible vaults and resources return a consistent non-enumerating denial
(`access_denied`, "Access denied.") for both unknown vaults and non-members. Current
record revisions and conflict details are returned only to actors who can read them.

## Scoped source search

`/api/search` accepts optional `source_kind`, `provider`, `connection_id`, and
`object_id` query parameters. When any source filter is present, results are
restricted to canonical `source_artifact` records. Drive file hits may include an
additive `source` object containing approved provenance and file name/media type;
raw provider payloads and bodies are never returned. The existing `read_search`
grant and vault membership checks apply before any projection or record is read.
This is vault search, not live Drive discovery or a new provider authorization.

## Approved recovery commands

- **Pending outcome reconstruction**: the operation store records intent before the ref
  update; after a crash around the ref update or receipt persistence, identical retry
  after accept emits one accepted mutation and a lost response is reconstructed from the
  stored outcome. Canonical history stays authoritative.
- **Ref advanced during acceptance**: the atomic `update-ref` compare-and-swap against
  the observed tip either advances or returns an actionable conflict; L02's supported
  reconciliation path revalidates the whole candidate.
- **Projection rebuild**: a lost projection is rebuilt from approved history and verified
  to produce equivalent authorized results; affected cached views are cleared on
  entitlement changes.
- **Restore**: restore from accepted Git history and operational backups (membership,
  operation store); require zero unauthorized metadata or excerpts.

## Membership lifecycle

Onboard with least access, verify the target vault and clone audience, and distinguish
record ownership from grants. On revoke: remove API, Git, and service credentials as
applicable, cancel pending unauthorized operations, invalidate affected sessions and
caches, and verify future reads and writes are refused. Prior clones can retain
published history; that is explained to the operator, not silently undone.

## Live acceptance evidence (2026-12-27)

Run against `github.com/jjanuszczak/vex-t01-spike` (private, Free, enforcement active):

- **Signed service push accepted**: a service-signed commit carrying a `Vex-Operation`
  trailer advanced the accepted ref; the enforcement workflow reported "push verified".
- **Direct bypass refused**: an unsigned push without the trailer was reverted to the
  signed tip; logs recorded "not signed by the service key" and "lacks the Vex-Operation
  trailer".
- **Credential-free CI**: `uv run --locked pytest tests/hosted` — 17 passed against a
  local Git-backed vault, injected identity, and scoped state. Full suite 358 passed;
  ruff clean; build OK.

## G03 handoff

- Fixtures and integration interfaces are published early (`tests/fixtures/hosted/v1/`)
  so T02 builds against fakes; scenarios cover stale revision, validation, access denial,
  retry, pending, recovery, and projection lag.
- Open actions for G03: exercise concurrent edits and cross-vault isolation on the
  deployed boundaries; run the hosted pilot acceptance with authenticated actors and the
  protected ref; verify recovery from accepted history and operational backups; require
  zero unauthorized metadata or excerpts.
- Projection generation reporting and hybrid embeddings remain owned by L03/provisioning;
  timely coverage and human review time await O02 and the G03 session respectively.

## CS05 shared case queue (additive)

The hosted service exposes the shared case queue over the same authenticated,
versioned boundary as record access. Membership and action grants are resolved
before any case detail, count, search hit, citation, or external reference
resolution; inaccessible vaults and cases keep the identical non-enumerating
denial.

### Routes

- `GET /api/cases?vault_id=<id>&view=<active|unassigned|my_cases|waiting|approaching_deadline|breached>`
  with optional `account_id`, `owner_id`, `queue_key`, `priority`, `status`
  (repeatable), and `product_id` filters, plus `cursor` and `limit` (max 100).
  The response carries ordered cases, per-view counts, the evaluation instant,
  the snapshot fingerprint, and coverage state. Ordering is priority, then next
  deadline, with the case ID as tie-breaker. The cursor embeds the snapshot
  fingerprint; when the snapshot changes between pages, pagination restarts
  from the beginning instead of mixing revisions. When the projection is stale
  or missing, the bounded accepted-snapshot read still serves, marked
  `coverage: degraded` with the indexed generation reported.
- `GET /api/cases/<case_id>?vault_id=<id>` returns the case detail: status,
  responsibility, service clock source and freshness (CS03 evaluation with
  policy source, due instant, breach state, and evidence IDs), relevant
  Activity, open Tasks, the recorded event timeline, outcome, and safe external
  references. Only links whose namespace is an approved system render; opaque
  IDs are never re-used as visible case numbers. Internal summaries stay in a
  separate section from recorded customer communications.
- `POST /api/case-commands` submits case mutations through T01's versioned
  authorization and operation-status path. The command envelope carries
  `operation_id`, `operation`, and a payload with `case_id` and
  `expected_revision`; the mutation itself is owned by CS02, injected as
  `case_operations`. Outcomes are pending, accepted, denied, or stale, and are
  pollable through `GET /api/operations/<operation_id>` exactly like record
  commands. Exact replay under the same operation ID is idempotent; reusing an
  ID for a different payload conflicts.

### Action-grant mapping

Existing authenticated roles map to case capabilities additively:

- Case read: `read_search` (any non-revoked member).
- Case operator (routine mutations): `apply_edit`.
- Case supervisor: `case_supervise`, granted to the `admin` role. Supervisor-only
  operations (`case_resolve_without_notification`, `case_priority_override`,
  `case_cross_account_correction`, `case_close_with_exception`, or any payload
  flagging `supervisor_required`) are denied without it, and the denial is
  recorded so the operation-status path shows it.

Ownership and queue membership never grant another vault's access. Cloneable
records carry no narrower access promise than the published tree. Private-review
work surfaces only through the existing proposal mechanism (I05).