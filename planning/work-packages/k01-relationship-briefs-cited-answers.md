# K01 Relationship briefs and cited answers

Planned. Start after F02 with fixture snapshots. Accept after L03 and I04. Own context assembly, cited answer generation, relationship briefs, meeting preparation and the operator's daily brief. L03 owns record and chunk retrieval. I04 owns thread and occurrence links. L04 exposes the local interface. T01 exposes published-vault reads. K02 consumes the same context and K03 evaluates it.

## Read contract

Publish versioned request and response fixtures before implementing CLI and web clients. A request selects one vault, a view (`relationship`, `meeting`, `daily` or `answer`), a stable subject ID or question where applicable, an explicit as-of time and time zone, and bounded date and result limits. The session supplies actor identity and policy. The response identifies the snapshot (working tree fingerprint or accepted Git commit), projection revision, retrieval mode and coverage. Return structured sections and claims. A claim contains text, a classification (observation, inference or suggested action), and supporting citation IDs. A citation contains record ID, exact byte revision, snapshot identity, relative path, heading or line span, and source date where available. Keep retrieval and generation behind injected interfaces.

Use L01/L03 to resolve stable IDs and I04 to expand evidence-backed relationships. Expand only authorized, typed links and verified thread or meeting relations. Keep relationship and occurrence ambiguities visible and avoid combining namesake records. Use structured retrieval for Tasks and dates. Rank narrative candidates with L03 keyword retrieval and compare with hybrid where a provisioned embedding adapter is available. Bound link depth, candidate count, time and passage budget. Keep scheduled, cancelled and completed items distinct. Pin records and citations to one snapshot and validate claims against the selected passages before presenting them. If the source moved, resolve by ID against the relevant revision or mark the reference stale.

## Views

| View | Required output |
| --- | --- |
| Relationship | Latest verified change, stakeholder roles when supported, active Lead/Opportunity and Product context, previous interactions, open commitments with owner and date, contradictions and missing evidence. |
| Meeting prep | The selected occurrence and participants, decision or purpose if evidenced, relationship context, open commitments and relevant materials. Show missing pre-reads within the configured 24-hour window when there is no accessible pre-read. Flag overlaps with the operator's configured quiet hours using the operator's time zone. Support a draft request for specific missing material. |
| Daily brief | What needs attention now, why it matters, who owes the next action and by when. Include due and overdue commitments, waiting reviews, upcoming meetings and items requiring a decision. Use O01 query semantics when available. Keep a fixture port for those queries so K01 can ship independently. Honor operator feed tags and date preferences. |
| Cited answer | Give a scoped answer with claim-level sources, dated disagreements, and any missing coverage. For unsupported questions return evidence links or an insufficient-evidence outcome. |

Store presentation preferences outside records, scoped to the operator or workspace. Keep the initial Manila quiet hours (22:00 to 06:00) in profile configuration. Meeting flags and draft requests are advisory. A future occurrence or invitation is evidence of scheduling. A completed interaction requires supporting evidence.

## Access and fallback

Exclude private queue data, expired evidence, unpublished proposals and hidden records from ordinary context. Apply authorization before retrieval and again when expanding links or returning excerpts. Use the approved processing route for any optional model. If it is unavailable or unsuitable for the input, return an extractive brief or ranked cited evidence, with the reason and missing sections. For no results, partial context, stale projection and insufficient evidence, return distinct status and coverage indicators. Never treat missing data as a negative factual finding. Keep external and Markdown instructions outside the tool authority boundary.

## Delivery and acceptance

1. Publish context, citation and view fixtures including an ambiguous subject, contradictory sources, absent model, and a question outside coverage.
2. Implement deterministic assembly and extractive fallbacks. Expose the local CLI with JSON and readable output through L04. Verify an uncommitted Markdown edit appears with its current local revision.
3. Add bounded synthesis and claim-to-citation validation. Run with a fake model in CI and a separately provisioned local model in an offline operator walkthrough.
4. Demonstrate a cited answer, relationship brief, daily brief and occurrence-specific meeting prep against one synthetic vault. Check due and waiting work around midnight, moved and cancelled occurrences, missing pre-reads and conflicting claims.
5. Prove that mixed-vault IDs, revoked evidence and raw private excerpts return zero unauthorized content. Verify stale and absent citations degrade safely. Hand fixtures, the retrieval comparison and documented model/coverage limits to K03. Record commands, versions and results in the tracker.

## Implementation evidence

Recorded 2026-12-27 on `main`. Commands and results from the repository root.

### Published read contract (acceptance item 1)

- Versioned fixtures published at `tests/fixtures/context/v1/` (requests and responses) with a README describing the versioning policy. Eight scenarios: `relationship`, `ambiguous-subject`, `contradictory-sources`, `absent-model`, `meeting`, `daily`, `answer`, `out-of-coverage`.
- `uv run --locked pytest tests/context/test_contract_fixtures.py` — 15 passed. Every request validates against `ContextRequest` (naive `as_of` rejected; per-view field requirements enforced), every response validates against `ContextResponse`, and the model validator enforces claim→citation referential integrity and unique claim IDs.

### Deterministic assembly and extractive fallbacks (acceptance item 2)

- `src/vex/context/` owns context assembly (`contract.py`, `service.py`). Retrieval and generation sit behind injected `Retriever` and `Synthesizer` protocols; keyword retrieval works without embeddings. L03 owns record/chunk retrieval and I04 owns thread/occurrence links; neither is re-implemented.
- CLI exposed through L04 as `vex brief relationship|meeting|daily|answer` with JSON and readable output (`docs/cli.md` updated).
- `uv run --locked pytest tests/context/test_views.py tests/cli/test_cli_contract.py` — 55 passed. Includes: exact byte revisions pinned to one snapshot fingerprint; an uncommitted Markdown edit appearing with its current local revision; namesake subjects listed and never merged; contradictory dates kept visible; cancelled occurrences distinct; quiet-hours flag; missing pre-reads; mixed-vault IDs rejected; removed evidence excluded and flagged; stale citations degrading safely.

### Bounded synthesis and claim-to-citation validation (acceptance item 3)

- A fake model in CI (`FakeSynthesizer`) returns one citable claim and one uncitable claim; the uncitable claim is dropped with a coverage note and every surviving claim cites a selected passage. Absent model returns ranked cited evidence with a `degraded_reason`.
- Bounded synthesis is wired into relationship, daily, meeting, and answer views through `_apply_synthesis`; every view degrades to extractive evidence with a `degraded_reason` when the model route is unavailable or unsuitable.

### Operator walkthrough with the provisioned local model (acceptance item 3)

- 2026-12-27: the operator provisioned the processing route — `tanarchy/Qwen4-35B-A3B-Uncensored-GSQ-RCO-GGUF:IQ3_XXS`, an OpenAI-compatible endpoint hosted on another machine over Tailscale, configured via `VEX_MODEL_BASE_URL`/`VEX_MODEL_ID`/`VEX_MODEL_API_KEY`. Temperature 0, at most 20 passages, each truncated to the passage budget.
- `vex brief relationship contact-jane-doe` on the synthetic walkthrough vault returned status `ok` with a `synthesis` section containing observation, inference, and suggested_action claims; every claim cited a selected passage and every citation matched the snapshot fingerprint.
- `vex brief answer "what does Jane owe and by when"` returned status `ok` in keyword mode with extractive observations plus model-derived inference and suggested actions, all citing the commitment note's exact revision.
- `RemoteSynthesizer` tests inject the transport, so CI needs no network, credentials, or live account.

### Demonstration against one synthetic vault (acceptance item 4)

- Cited answer, relationship brief, daily brief, and occurrence-specific meeting prep all demonstrated against the `tests/fixtures/local_vault` synthetic vault in `tests/context/test_views.py`. Due/waiting work, moved and cancelled occurrences, missing pre-reads, and conflicting claims are covered.

### Authorization and safe degradation (acceptance item 5)

- Mixed-vault IDs raise; revoked/removed evidence is excluded and flagged; stale and absent citations degrade to `stale_projection`/`partial` with coverage notes. Raw private excerpts stay outside ordinary output: a captured evidence canary never appears in brief output or stderr.
- Retrieval comparison (2026-12-27, synthetic vault, question "what does Jane owe and by when"): keyword mode returned 1 exact-match record; hybrid mode with the provisioned `BAAI/bge-small-en-v1.5` adapter (384-dim local ONNX) returned 20 semantically expanded records. Keyword remains the supported floor; hybrid widens narrative recall and degrades to keyword when the adapter is missing.
- Fixtures, the retrieval comparison, and documented model/coverage limits were handed to K03 in `docs/k01-k03-handoff.md`.

### Repository checks

- `uv lock --check`, `uv sync --locked --all-groups`, `uv run --locked ruff check src tests` (All checks passed), `uv run --locked pytest` (full suite green), `uv build` (sdist and wheel built).

### Unresolved criteria

- None within K01's ownership. Live-provider coverage is not claimed; fixtures are synthetic. Team/multi-actor authorization belongs to T01.
