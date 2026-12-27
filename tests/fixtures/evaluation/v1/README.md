# Evaluation dataset v1

Labeled cases for the K03 pilot evaluation suite. Labels are written
independently of the models being scored. Tuning and held-out strata stay
distinct; pending cases are fixture ports awaiting their owning package.

Cases never carry live ledger data, raw source text, provider identifiers,
private paths, or sensitive terms. Canary terms are synthetic markers used
only for disclosure checks.

Run the suite with `tests/evaluation/test_suite.py` (no-model mode) or the
configured-mode run recorded in the K03 spec evidence.
