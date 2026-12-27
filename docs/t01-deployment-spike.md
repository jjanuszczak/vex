# T01 deployment spike: protected ref and authenticated actor capabilities

Run 2026-12-27 against the live GitHub account `jjanuszczak`. The spike sandbox is
`github.com/jjanuszczak/vex-t01-spike` (public; ruleset id 30602209 on `accepted`;
deploy key id 174610768 with write access). Findings below drive the hosting and
identity decisions for hosted work.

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

## Plan constraint (decision required)

GitHub **Free** allows rulesets and branch protection only on **public** repositories;
private repositories require **GitHub Pro or Team** (observed HTTP 403 on both classic
branch protection and rulesets for the private sandbox before it was made public).
The production accepted ref lives in a private vault repository, so the operator must
choose:

1. **Upgrade to GitHub Pro/Team** and use rulesets on the private vault repository
   (recommended: simplest, keeps the existing GitHub host, enforcement proven here).
2. Stay on Free and use an Actions-based revert enforcement (eventual, not push-time).
3. Use a different Git host with free private-repo protected branches (for example
   self-hosted Gitea or GitLab Free).

## Deployment configuration recorded for T01

- Hosting: GitHub. Accepted ref protected by ruleset (pull_request + linear history +
  no fast-forward; no bypass actors unless a GitHub App is added for direct pushes).
- API write path: PR creation + merge API; on ref advance, revalidate the whole
  candidate or return an actionable conflict (L02 reconciliation).
- Identity: GitHub OAuth token verification → principal → vault membership grants;
  request-supplied actor IDs and Git author strings carry no authority.
- Non-enumerating responses for inaccessible vaults and resources.
- Spike artifacts remain in `vex-t01-spike`; the sandbox repo is public so the free
  plan supports the ruleset. Production vault repos stay private.

## Remaining T01 work after this spike

Publish versioned HTTP fixtures (membership discovery, record list/read/search,
projection status, proposal list/detail/preview/decision, command submission,
operation polling), implement principal resolution and protected-ref acceptance,
hosted projection, membership lifecycle, and the onboarding/offboarding runbook.
Credential-free tests in CI; a separate hosted pilot acceptance is recorded later.