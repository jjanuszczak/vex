# K03 → G03 handoff: pilot evaluation suite

K03 is complete. This handoff gives G03 (team pilot gate: remote integration and
recovery) the scenario IDs, the scorecard with limits and open actions, and safe
reproduction instructions. Raw observations stay local under the approved retention
rules; nothing here carries live ledger data, raw source text, provider identifiers,
private paths, or sensitive terms.

## Scenario IDs for G03

| G03 area | Evaluation scenarios | Case IDs |
| --- | --- | --- |
| Remote review | Ambiguous identity, material commercial signals, policy refusal | ev-0005, ev-0002, ev-0011 |
| Local convergence | Duplicate delivery, repeated commitments, no-action replay | ev-0004, ev-0006, ev-0003 |
| Recovery and isolation | Stale evidence, insufficient context, two-vault canary | ev-0007, ev-0010, ev-0012 |
| Citation and retrieval | Citation quality, keyword-vs-hybrid comparison | ev-0013, ev-0017 |
| Fixture ports | K02 research effect, O01 task lifecycle, O02 scheduling | ev-0014, ev-0015, ev-0016 |

G03 must prove concurrent edits, cross-vault isolation, and recovery from accepted
Git history on top of these scenarios; the deterministic suite covers the single-user
slice and the labels G03 extends.

## Scorecard with limits and open actions

| Measure | Result (deterministic suite) | Limit / open action |
| --- | --- | --- |
| Accepted without manual entry | Warranted effects approved unchanged: all apply cases | Live operator share pending G03 walkthrough |
| Closed-loop quality | Zero duplicate canonical effects, lost writes, disclosures | Live verification pending G03 |
| Active review time | Unavailable — no human session measured | Follow-up owner: G03 operator session |
| Timely coverage | Sanitized scorecard input available from the O02 credential-free suite; live scheduled cadence not yet observed | Follow-up owner: O02 live cadence run across both Google transports |
| Citation quality | 100% support (no-model and configured runs), target ≥90% met | Maintain on live runs |
| Retrieval comparison | Keyword runs; hybrid explicitly unavailable without embeddings | Follow-up owner: provisioned embeddings in CI or G03 |

G02's 3/3 warranted effects and ~40-minute session remain a labeled historical
bounded stratum with different units; they are not merged into computed
denominators and do not imply a full coverage denominator or a crm-logic comparison.

## G03 outcomes against this handoff (2026-12-27)

Recorded in `docs/g03-deployed-build.md` and the G03 spec/tracker; details there.

| Scorecard open action | Status after G03 deployed-build work |
| --- | --- |
| Live operator share pending G03 walkthrough | Pending — browser walkthrough is the operator session item. |
| Live verification pending G03 | Partially closed — deployed-build proofs for isolation, recovery, stale→renewed review, revocation, replay dedup, and a 72-surface privacy scan (zero findings) are recorded; browser live verification pending. |
| Active review time | Open — human measurement in the operator browser session. |
| Timely coverage | Partially closed — O02 provides the schedule, health view, and sanitized scorecard input; the live scheduled observation across both Google transports remains an operator item. |
| Citation quality | Maintained — credential-free suite and deployed reads stay supported. |
| Retrieval comparison (hybrid) | Open — hybrid embeddings still unavailable; unchanged. |

Concurrent-edit, cross-vault-isolation, and recovery-from-accepted-history invariants are
proven credential-free (`tests/integration/test_team_pilot.py`) and reinforced on the deployed
build; the two-live-identity walkthrough remains optional pending a second GitHub account.

## Safe reproduction

```sh
uv lock --check
uv sync --locked --all-groups
uv run --locked ruff check src tests
uv run --locked pytest tests/evaluation   # deterministic, credential-free
uv run --locked pytest                    # full suite
```

Configured-mode brief run (operator-provisioned model, optional):

```sh
VEX_MODEL_BASE_URL=... VEX_MODEL_ID=... VEX_MODEL_API_KEY=... \
  uv run --locked pytest tests/evaluation
```

The dataset, runner, and scorecard live in `src/vex/evaluation/`; versioned cases
in `tests/fixtures/evaluation/v1/`. The runner validates itself with known passing
and failing results before scoring candidates.