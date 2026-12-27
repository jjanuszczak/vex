# K01 context read contract fixtures (version 1)

Published versioned request and response fixtures for the K01 context read
contract (`src/vex/context/contract.py`). CLI and web clients (L04, T01, T02)
must build against these fixtures; breaking changes require a new version
directory.

- `requests/` — one file per scenario. Every request selects one vault, one
  view (`relationship`, `meeting`, `daily`, `answer`), an explicit as-of time
  with offset, and bounded limits. The session supplies actor identity and
  policy outside the payload.
- `responses/` — the matching published example for each request. Responses
  identify the snapshot (working-tree fingerprint or accepted Git commit),
  projection revision, retrieval mode, and coverage. Claims carry text, a
  classification (observation, inference, suggested_action), and citation IDs;
  citations pin record ID, exact byte revision, snapshot identity, relative
  path, heading or line span, and source date.

Scenarios: `relationship`, `ambiguous-subject`, `contradictory-sources`,
`absent-model`, `meeting`, `daily`, `answer`, `out-of-coverage`. Fingerprint
and revision values are illustrative contract examples, not byte-exact golden
outputs; tests validate schema and referential integrity and assert behavior
against synthetic vaults.