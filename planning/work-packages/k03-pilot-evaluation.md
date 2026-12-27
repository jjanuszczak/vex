# K03 Pilot evaluation suite

Planned. Start after F02. Accept after G02, K01 and K02. Own the labeled evaluation set, runner, metric definitions and scorecard used by G03. Consume O01 and O02 cases as they land. Keep G02's final operator decision and historical results intact.

## Dataset and runner

Create versioned synthetic vault snapshots, provider pages, scripted clocks, expected decisions, authorized actors and independent labels. Cover routine and material intake, no action, duplicate delivery, ambiguous contacts, repeated commitments, stale evidence, recurring event update, missing pre-read, insufficient context, policy refusal and a two-vault canary. Include K02 research and O01 task and lifecycle cases. Each case declares input revision, eligible interaction/effect IDs, expected allowed links, expected action or abstention, evidence spans, and measurable time boundaries. Keep tuning and held-out cases distinct. Never publish a live ledger, raw source text, provider identifiers, private paths or sensitive terms. Use de-identified aggregates for authorized live runs.

Run deterministic fixtures through installed CLI or public services with fixed clocks, injected providers and models, real storage and receipt checks. Compare keyword and hybrid on identical snapshots, question sets, budgets and authorizations. Record dataset, commit, policy, prompt, model, mode and projection versions and configuration hashes, plus counts by provider and scenario. Record failures with safe case IDs and reason codes. Keep human claim adjudication independent of the model being scored.

## Scorecard

| Measure | Rule |
| --- | --- |
| Accepted without manual entry | Warranted effects approved unchanged with fields filled from evidence divided by independently labeled warranted effects. Show corrected, missed, pending and rejected counts separately. |
| Closed-loop quality | Count false links, unsupported effects, missed material follow-ups, duplicate canonical effects, lost accepted writes and access disclosures. Compare typed effects and receipts against expected identities and terminal states. |
| Active review time | Measure human reading, checking, correcting and approving time separately from passive waits. Report median daily time, days, spread and workload. A 30% reduction claim requires a comparable one-week baseline and no increase in missed material follow-ups. |
| Timely coverage | Count labeled in-scope interactions durably logged or queued within 15 minutes from source availability during the defined healthy scheduled window. Report total coverage, outage exclusions, capture lag, backlog age and accepted-write-to-index lag. Apply the PRD's 90% target only when scheduling is exercised. |
| Citation quality | Check citation ID, authorization, revision and span for every material claim. Score supported claims over all material claims in the reviewed sample. Report invalid citations, misleading excerpts, contradictions and incorrect abstentions separately. Require valid citations for all material claims and at least 90% support. |
| Retrieval comparison | Report evidence recall at the same rank cutoff, citation support, latency and failure modes for both retrieval modes. Keep unavailable hybrid results explicitly unavailable. |

A zero denominator yields unavailable, with the reason. Report numerator and denominator for each rate. Label G02's 3/3 warranted effects and approximate 40-minute session as historical bounded observations. Its manual polling, operator labels and queue dispositions have different units. Preserve those strata and avoid inferring a full coverage denominator or crm-logic comparison. Validate the runner with known passing and failing results before scoring candidate implementations.

## Acceptance and G03 handoff

- Publish reproducible fixture commands, dataset version, scorecard, metric definitions and a sanitized comparison. Include one run with no model and one with the evaluated configured mode.
- Run an authorized operator walkthrough using the current brief and lead review. Capture review time, missed actions and correction effort. Mark a baseline or scheduled metric unavailable if its prerequisite is absent and name the follow-up owner before claiming that target.
- Require zero unauthorized disclosure, lost writes or canonical duplicate effects on the deterministic suite. Record a defect and an explicit gate decision for any failed required criterion.
- Give G03 scenario IDs for remote review, local convergence and recovery, the scorecard with limits and open actions, and the safe reproduction instructions. Keep raw observations local under the approved retention rules.

## Implementation evidence

Complete 2026-12-27. Commands and results:

- **Dataset v1** published at `tests/fixtures/evaluation/v1/`: 17 versioned cases
  covering routine and material intake, no action, duplicate delivery, ambiguous
  contacts, repeated commitments, stale evidence, recurring event update, missing
  pre-read, insufficient context, policy refusal, two-vault canary, K02 research,
  O01 task lifecycle, O02 scheduling (pending port), citation quality, and
  keyword-vs-hybrid retrieval. Tuning and held-out strata are distinct; labels are
  written independently of the models being scored. No live ledger, raw source text,
  provider identifiers, private paths, or sensitive terms.
- **Runner** (`src/vex/evaluation/runner.py`) runs cases through installed public
  services with real storage, receipt checks, isolated state, and safe case IDs and
  reason codes. Validated with known passing and failing results before scoring.
- **Scorecard** (`src/vex/evaluation/scorecard.py`) computes the six measures with
  numerator/denominator; zero denominators yield unavailable with the reason. G02's
  3/3 and ~40-minute observations are preserved as a labeled historical stratum.
- **No-model run** (CI baseline): `uv run --locked pytest tests/evaluation` — 6 passed;
  all active cases pass; zero unauthorized disclosure, lost writes, or duplicate
  canonical effects; hybrid stays explicitly unavailable.
- **Configured-mode run**: brief cases against the operator-provisioned hosted model —
  meeting occurrence resolves with 4/4 cited observations (status ok); relationship
  brief 11/11 cited (status ok); missing-occurrence brief degrades to extractive with
  a degraded reason. Citation support 100% in both runs (target ≥90% met).
- **Operator walkthrough**: installed CLI `vex brief relationship|meeting|daily|answer`
  against the fixture vault with the configured model — all four exit 0, ~29s total
  wall time, synthesis live (status ok, no degraded_reason). Review time is command
  latency; the human session is not measured, so active review time stays unavailable
  with follow-up owner G03. Correction effort: 0 corrections in the final suite;
  4 dataset-label corrections during construction (policy auto-log, two status sets,
  acceptable-status set), recorded here.
- **G03 handoff**: `docs/k03-g03-handoff.md` — scenario IDs for remote review, local
  convergence, and recovery; scorecard with limits and open actions; safe reproduction.

Unresolved and owned: timely coverage awaits O02 scheduling; hybrid retrieval in CI
awaits provisioned embeddings; live operator share and human review time await the
G03 session. Full suite: `uv run --locked pytest` — 341 passed; ruff clean.
