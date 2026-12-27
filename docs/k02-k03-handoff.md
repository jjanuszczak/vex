# K02 → K03 handoff: sanitized run and evaluation cases

This handoff transfers K02's sanitized run and the missing-evidence, false-link, and
review-effort cases to K03 (pilot evaluation suite). K02 is tracked in
`planning/work-packages/k02-research-lead-review.md` and the implementation tracker.

## Sanitized run (credential-free)

Commands from the repository root, all passing at handoff time:

```sh
uv run --locked pytest tests/k02          # fixtures + staged-diff demonstration
uv run --locked pytest tests/triage       # I05 proposal lifecycle the skills depend on
uv run --locked pytest tests/integration/test_personal_intake.py  # installed referral flow
```

The K02 demonstration stages a research Note and a Lead review diff through I05, approves
once, replays the identical decision (no second write), validates the resulting files, and
retrieves the accepted Note by citation with its exact byte revision. The installed referral
flow shows a Calendar follow-up adding evidence to the same Lead without creating a second
Task, and private canaries staying out of search results.

Fixtures: `tests/fixtures/k02/v1/` — research request/response contract, lead-review
result, and the seven scenario cases. Fixtures are synthetic; approved live results must be
recorded separately.

## Missing-evidence cases

- Research results carry `unanswered` and `gaps` lists; `unverified` status observations
  never become field facts.
- Lead review: missing BANT components earn zero points and stay visible as open questions;
  a Lead is never `qualified` while any component is missing.
- K01 answer views return `insufficient_evidence` with distinct coverage notes instead of
  negative factual findings.

## False-link cases

- Namesake identities: ambiguous matches are reported and dependent writes are blocked
  until the operator resolves identity (scenario `namesakes`; I05 `identity_ambiguous`
  staging is covered in `tests/triage`).
- Unverified domains stay unset; only verified domains support affiliation links
  (scenario `domain-verification`).
- Conflicting public sources prefer the most recent dated evidence, then source reach;
  unresolved conflicts are left out and reported (scenario `conflicting-public-sources`).
- Stale Source Artifacts and moved target revisions require re-capture or renewed review
  (scenario `stale-source-artifact`; `stale_revision` covered in `tests/triage`).

## Review-effort cases

- Source instructions to disclose, publish, or write are evidence, not permission
  (scenario `source-instruction-attempt`).
- Citation drift: a cited passage that no longer supports its claim is re-cited against the
  current revision or marked stale (scenario `citation-drift`).
- Material changes from research always show the proposed diff for approval; disqualification,
  material status change, conflicting identity, and commitments are presented for human
  decision. A score never establishes qualification by itself.

## Limits

- No live provider or live research results are claimed; the run is fixture-based.
- Method authoring, activation, and bulk rescoring remain separate product work.
- Lead conversion and downstream lifecycle belong to O01, not K02.