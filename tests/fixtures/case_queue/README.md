# CS05 case queue fixtures — public contract for CS06 and integration review

Synthetic fixtures only. No private vault data, credentials, or restricted
evidence handles appear here. The queue test vaults are built deterministically
by `tests/support/case_queue_fixtures.py` at the fixed evaluation instant
`2026-12-28T12:00:00+00:00`; this directory publishes the wire shapes and the
acceptance scenario map.

## Layout

- `responses/case-list-response.json` — a valid `CaseListResponse` wire shape:
  ordered cases, per-view counts, cursor, evaluation instant, snapshot
  fingerprint, and degraded-coverage fields. Validates against the hosted case
  contract in `tests/support/test_case_queue.py`.
- `responses/case-detail-response.json` — a valid `CaseDetailResponse` wire
  shape: responsibility, service clock evaluation, internal summaries distinct
  from customer communications, timeline, outcome, and safe external
  references with withheld-link counts.
- `scenarios.md` — each acceptance scenario mapped to the test that proves it.

## Canaries

- `CANARY-RESTRICTED-7391` — restricted source body text; must never appear in
  search excerpts, list, detail, brief, error, or log surfaces.
- `CANARY-attachment-5582.pdf` — attachment name; approved source metadata
  only, never case text or queue surfaces.
- `CANARY-BETA-4412` / `case-beta-secret` — case existence in the wrong vault;
  must not appear across list, detail, search, brief, error, and log surfaces
  for the other vault.
- `TENANT-CANARY-9317` — deployment/tenant label; excluded from indexing
  metadata and diagnostics.

## Actors

Two actors share the display name "Sam Rivera" (`agent-one`, `agent-two`) so
identity resolves from verified subjects, never display names. `agent-one` is
an admin on vault A and viewer on vault B; `agent-two` is a contributor on
vault A only, proving queue ownership never grants another vault's access.
