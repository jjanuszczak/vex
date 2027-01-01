# CS05 Shared case queue and account context

Planned. Start after CS01. Accept after CS02, CS03, L03, T01, T02 and K01. Own the hosted case routes and action-grant mapping, browser Cases view, safe search projections and Account context extension. Coordinate changes in `src/vex/hosted`, `src/vex/web`, `src/vex/search` and `src/vex/context` with the corresponding owners. Consume CS02 and CS03 fixtures before wiring real services. Read [T01](t01-hosted-api-vault-access.md), [T02](t02-web-dashboard.md), [L03](l03-lancedb-projection-search.md) and [K01](k01-relationship-briefs-cited-answers.md).

## Shared read and write behavior

- The case list supports active, unassigned, my cases, waiting, approaching deadline and breached views, with Account, owner, queue, priority, status and product filters. Provide stable ordering by priority and next deadline with case ID as a tie-breaker. Return counts, cursor, evaluation instant and snapshot from the same accepted view. Restart pagination when the snapshot changes. Use a bounded accepted-snapshot read where supported if the projection is stale, or show degraded coverage and the indexed revision.
- A case detail shows current status, responsibility, service clock source and freshness, relevant Activity, open Tasks, timeline, outcome and safe external references. Render only verified links with approved systems and safe identifiers. Keep internal summaries distinct from recorded customer communications. Case commands call CS02 through T01's versioned authorization and operation status path. Display pending, accepted, denied and stale states with refresh and re-review behavior.
- Map existing authenticated roles to case read, operator and supervisor capabilities using T01 action grants. Vault membership gates access before details, counts, search hits, citations or external reference resolution. Ownership and queue membership never grant another vault's access. Do not offer a narrower access promise for cloneable records. Show private-review work only through its existing authorized mechanism.
- Extend K01 Account context with open cases, highest known impact, impending commitments, and material recent outcomes with revision-pinned citations. Use accepted shared fields for hosted context and show working-tree citation state locally. Return partial context explicitly when coverage or projection freshness is unknown. Keep tenant and customer identifiers out of indexing diagnostics and preserve the same audience rules for search excerpts, counts and exports.

## Acceptance and handoff

Exercise two vaults, two actors and overlapping display names. Verify filters, ordering, pagination and counts at a fixed revision and clock. Demonstrate permitted operator updates and a supervisor-only denial through the hosted API and browser. Exercise pending recovery, stale submissions, revocation, index lag, fresh clone and cited readback. Use canaries for restricted source text, attachment names and case existence in the wrong vault across list, detail, search, brief, error and log surfaces. Test keyboard use and narrow screens. Publish fixtures, the API and queue operator docs, and the integrated walkthrough inputs for CS06.

## Status and evidence (CS05 implementation)

Implemented pending integration review; accepted after CS02/CS03 land with real
services wired into the injected boundaries.

- Queue reads (`case_list`) serve active, unassigned, my-cases, waiting,
  approaching-deadline, and breached views with Account/owner/queue/priority/
  status/product filters, stable ordering by priority then next deadline with
  the case ID tie-breaker, per-view counts, cursor, evaluation instant, and
  snapshot fingerprint from the same accepted view. The cursor embeds the
  snapshot fingerprint; a changed snapshot restarts pagination. A stale or
  missing projection still serves the bounded accepted-snapshot read, marked
  `coverage: degraded` with the indexed generation reported.
- Case detail gates on vault membership before details, counts, citations, or
  external reference resolution; renders only approved-system links with opaque
  IDs (withheld counts reported); keeps internal summaries distinct from
  recorded customer communications; and shows the CS03 clock evaluation with
  policy source, due instant, state, and evidence IDs.
- Case commands (`submit_case_command`) route through T01 versioned
  authorization and the operation-status path: capability is resolved from the
  authenticated grant (`apply_edit` for operators, additive `case_supervise`
  for admins), pending/accepted/denied/stale outcomes are recorded and pollable,
  exact replay is idempotent, and reused IDs conflict. CS02 mutations are
  consumed through the injected `CaseOperations` protocol; CS03 clocks through
  `ServiceClockEvaluator`. Neither service is implemented here; the consumed
  shapes are documented in `src/vex/hosted/case_queue.py`.
- Browser: a keyboard-accessible Cases view (skip link, live regions, tab-order
  buttons, narrow-screen stacking) over `/api/cases`, `/api/cases/<id>`, and
  `/api/case-commands`, reusing the existing write-state machine for pending
  recovery, stale re-review, and denied states.
- Search: case queue metadata (`queue_key`, `priority`, `severity`,
  `classification`) is searchable; deployment/tenant labels, restricted source
  text, and attachment names stay out of excerpts and indexing diagnostics.
- K01 Account context: additive sections for open cases, highest known impact,
  impending commitments, and material recent outcomes with revision-pinned
  citations; explicit partial context when projection freshness is unknown;
  working-tree citation state reported locally; same audience rules for search
  excerpts, counts, and exports.
- Fixtures: `tests/fixtures/case_queue/` publishes the response wire shapes and
  the scenario map; the deterministic two-vault, two-actor fixture builder with
  canaries lives in `tests/support/case_queue_fixtures.py`.
- Checks: `uv run --locked pytest tests/support tests/hosted tests/web
  tests/search tests/context tests/cases -q` — 195 passed, 2 skipped;
  `uv run --locked pytest -q` — 728 passed, 2 skipped; `uv run --locked ruff
  check src tests` clean. The tracker row is owned by the integration owner.
- CS06 walkthrough inputs: the fixture pair and scenario map above; the grant
  mapping (admin carries `case_supervise`); canary results show zero leaks
  across list, detail, search, brief, error, and log surfaces.
