# O01 operation contract fixtures

Published request and response shapes for the versioned operations contract
(`src/vex/operations/contract.py`). `tests/operations/test_contract_fixtures.py`
validates every file against the contract models before any CLI or web client is
built against them. T02 and K01 consume these shapes; K03 consumes the pipeline
exception view for missed-action measurement.

- `requests/` — command payloads: task reuse, activity closeout, lead conversion,
  opportunity staging and closeout, and owner transfer apply.
- `responses/` — read views: the grouped task list and pipeline exceptions.

All fixtures are synthetic. Dates are ISO calendar dates compared in the operator
time zone; every command carries exactly one operation ID.