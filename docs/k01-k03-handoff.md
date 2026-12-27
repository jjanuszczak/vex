# K01 → K03 handoff: fixtures, retrieval comparison, and model/coverage limits

This handoff transfers K01's published read-contract fixtures, the keyword-versus-hybrid
retrieval comparison, and the documented model/coverage limits to K03 (pilot evaluation
suite). K01 is otherwise tracked in `planning/work-packages/k01-relationship-briefs-cited-answers.md`
and the implementation tracker.

## Published fixtures

- Location: `tests/fixtures/context/v1/` (requests and responses, versioned per its README).
- Eight scenarios: `relationship`, `ambiguous-subject`, `contradictory-sources`,
  `absent-model`, `meeting`, `daily`, `answer`, `out-of-coverage`.
- Contract module: `src/vex/context/contract.py`. Every fixture validates; the response
  model enforces claim→citation referential integrity, unique claim IDs, and snapshot
  identity consistency.
- K03 should evaluate these views against its labeled set; the fixture scenarios define
  the degraded states (absent model, ambiguous subject, contradictory sources,
  out-of-coverage) that K03's scorecard must distinguish from unsupported answers.

## Retrieval comparison (keyword vs hybrid)

Measured 2026-12-27 on the synthetic `tests/fixtures/local_vault` vault plus one
commitment note, question: "what does Jane owe and by when".

| Mode | Adapter | Results returned | Behavior |
| --- | --- | --- | --- |
| keyword | none (default) | 1 record (`note-commitments`, exact term match) | High precision, low recall; no network, no model download. |
| hybrid | provisioned `BAAI/bge-small-en-v1.5` (384-dim local ONNX) | 20 records (semantic expansion to related activity, contact, lead, opportunity, and source records) | Higher recall for narrative questions; requires the separately provisioned `semantic` extra. |

Both modes cite exact byte revisions pinned to one snapshot fingerprint. Keyword mode is
the supported floor; hybrid is optional and degrades to keyword with a reason when the
embedding adapter is missing or fails. The comparison shows hybrid materially widens
candidate coverage for relationship questions — K03 should measure precision and recall
separately for each mode rather than treating them as interchangeable.

## Model and coverage limits

- Synthesis route: OpenAI-compatible chat completions, configured via `VEX_MODEL_BASE_URL`,
  `VEX_MODEL_ID`, and optionally `VEX_MODEL_API_KEY`. The operator's provisioned model for
  the walkthrough was `tanarchy/Qwen4-35B-A3B-Uncensored-GSQ-RCO-GGUF:IQ3_XXS` hosted on
  another machine (Tailscale), temperature 0, max 2048 output tokens, at most 20 passages
  per request, each truncated to the request's passage budget.
- The walkthrough produced observation, inference, and suggested_action claims; every
  synthesized claim cited a selected passage, and uncitable claims were dropped with a
  coverage note. When the model route is unavailable or unsuitable, views return
  extractive evidence with a `degraded_reason` and a `partial` status.
- Coverage limits K03 must not score as failures: stakeholder roles are not supported by
  the current record contract; missing pre-reads and missing attendee lists are reported
  as missing evidence, not negative findings; scheduled, cancelled, and completed items
  stay distinct; moved occurrences resolve to the latest capture by ID.
- Privacy: private queue data, expired evidence, unpublished proposals, and hidden records
  are excluded from ordinary context. Brief output never prints captured source text,
  credentials, raw provider responses, or local evidence paths.
- Not covered by K01: live provider coverage, team/multi-actor authorization (T01), and
  hosted deployment. Fixtures are synthetic; passing them does not prove live coverage.