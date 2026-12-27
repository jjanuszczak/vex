# T01 deployment spike: protected ref and authenticated actor capabilities

Run 2026-12-27 against the live GitHub account `jjanuszczak`. The spike sandbox is
`github.com/jjanuszczak/vex-t01-spike` (private, Free plan; enforcement workflow
`.github/workflows/enforce-accepted.yml` active; deploy key id 174610768 with write
access). Ruleset capability was first proven while the sandbox was public, then the
Actions enforcement path was proven in the private Free configuration. Findings below
drive the hosting and identity decisions for hosted work.

## Capability 1: provider-enforced protected ref

Configured a GitHub ruleset on the `accepted` ref: `pull_request` (0 approving
reviews required), `required_linear_history`, `non_fast_forward`, with **no bypass
actors**. Observed behavior:

| Path | Result |
| --- | --- |
| User direct push (HTTPS, account token) | **Declined**: "push declined due to repository rule violations" |
| Deploy key direct push (SSH, write access) | **Declined**: same rule violation |
| PR creation + merge via API (squash) | **Accepted**: `accepted` ref advanced to the merged commit |

Conclusions:

- Direct bypass is refused for both user and deploy-key credentials; only the
  provider-mediated PR-merge path updates the protected ref.
- The hosted API can accept writes by creating and merging a PR (atomic ref update;
  a diverged base yields an actionable merge failure). This path needs no GitHub App.
- For direct git pushes by the service with full tip control (`--force-if-includes`
  lease against the observed tip), add a **GitHub App** to the ruleset's bypass
  actors. App creation requires the GitHub web UI (Settings → Developer settings →
  GitHub Apps); the API cannot create apps with the current token scope.

## Capability 2: authenticated actor identity

- Verified runtime identity: the OAuth token resolves through GitHub's API to a
  principal (`login` + numeric `id`). The API resolves the principal from this
  verified token, maps it to vault membership in host-scoped private state, and
  ignores request-supplied `actor_id` and Git author strings (fixture demonstration).
- A principal without vault membership receives the same non-enumerating response as
  an unknown vault; no record revision or conflict detail leaks to unauthorized actors.
- **Identity decision: GitHub OAuth** for user principals (the operator and team
  already have GitHub accounts; token verification is the GitHub API). Service
  identity: GitHub App or fine-grained PAT held in host secret storage.

## Plan decision: stay on GitHub Free with Actions enforcement (option 2)

GitHub **Free** allows rulesets and branch protection only on **public** repositories;
private repositories require **GitHub Pro or Team** (observed HTTP 403 on both for the
private sandbox). The operator chose to stay on Free and enforce the accepted ref with a
GitHub Actions workflow instead of provider-native rulesets.

### Proof on the private Free sandbox (2026-12-27)

The sandbox was returned to private and the ruleset removed. Enforcement is
`.github/workflows/enforce-accepted.yml`, triggered on every push to `accepted`:

- Each new commit must carry a **commit signature** verifying against
  `.vex/allowed_signers` (the service SSH key; users cannot forge it without the private
  key) and a **`Vex-Operation` trailer**, and history must stay linear from the previous tip.
- On violation the workflow force-pushes the ref back to `github.event.before`.
- A bootstrap grace applies until `.vex/allowed_signers` exists at the previous tip, so
  the enforcement config can land without enforcing itself.

Observed results:

| Push | Result |
| --- | --- |
| Unsigned user edit, no trailer | Landed, then **reverted** to the pre-push tip; logs: "not signed by the service key", "lacks the Vex-Operation trailer" |
| Service-signed commit with `Vex-Operation` trailer | **"push verified"**; ref stays at the service commit |

### Consequences of eventual enforcement

- An invalid push lands for seconds before the revert; the hosted API rechecks the accepted
  tip at acceptance, so consistency is preserved at the acceptance layer (L02 reconciliation).
- A revert can race a concurrent valid push; the API's tip recheck and actionable-conflict
  path handle it.
- The signing private key lives in host secret storage for the API; the public key and
  allowed principals live in the repository.
- The workflow needs `contents: write` for the revert push (GITHUB_TOKEN, repo-scoped).

## Deployment configuration recorded for T01

- Hosting: GitHub Free. Accepted ref enforced by the Actions verify-and-revert workflow
  (signature + trailer + linear lineage); no rulesets on private Free repositories.
- API write path: direct signed pushes with a `Vex-Operation` trailer; on ref advance,
  revalidate the whole candidate or return an actionable conflict (L02 reconciliation).
  The PR-merge API path remains available as a ruleset-based fallback if the plan changes.
- Identity: GitHub OAuth token verification → principal → vault membership grants;
  request-supplied actor IDs and Git author strings carry no authority.
- Non-enumerating responses for inaccessible vaults and resources.
- Spike artifacts remain in `vex-t01-spike` (private, Free plan, enforcement workflow
  active). Production vault repos stay private.

## Remaining T01 work after this spike

Publish versioned HTTP fixtures (membership discovery, record list/read/search,
projection status, proposal list/detail/preview/decision, command submission,
operation polling), implement principal resolution and protected-ref acceptance,
hosted projection, membership lifecycle, and the onboarding/offboarding runbook.
Credential-free tests in CI; a separate hosted pilot acceptance is recorded later.