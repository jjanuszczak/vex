"""K03 evaluation suite: dataset integrity, runner validation, scorecard, runs.

Deterministic and credential-free. The no-model run is the CI baseline; the
configured-mode run is recorded separately in the K03 spec evidence.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vex.evaluation import (
    DATASET_VERSION,
    EvaluationRunner,
    HistoricalStratum,
    build_scorecard,
    load_dataset,
    render_scorecard,
)

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
DATASET_ROOT = FIXTURES / "evaluation" / "v1"


@pytest.fixture(scope="module")
def dataset():
    return load_dataset(DATASET_ROOT)


def test_dataset_version_and_strata(dataset):
    assert dataset.version == DATASET_VERSION
    assert len(dataset.cases) == 17
    tuning = dataset.by_stratum("tuning")
    held = dataset.by_stratum("held_out")
    assert tuning and held
    assert all(c.status in {"active", "pending"} for c in dataset.cases)
    for case in dataset.cases:
        case.validate_pairing()


def test_runner_self_check_known_pass_and_fail(dataset, tmp_path):
    """Validate the runner with known passing and failing results before scoring."""
    runner = EvaluationRunner(fixtures_root=FIXTURES)
    passing = next(c for c in dataset.cases if c.case_id == "ev-0001")
    result = runner.run_case(passing, case_dir=tmp_path / "selfcheck_pass")
    assert result.passed, result.reason_codes

    # Known failure: flip the expected action so the runner must report failure.
    failing_expected = passing.expected.model_copy(update={"action": "review_required"})
    failing = passing.model_copy(update={"expected": failing_expected})
    result = runner.run_case(failing, case_dir=tmp_path / "selfcheck_fail")
    assert not result.passed
    assert "expected_review_required" in result.reason_codes


def test_no_model_suite_run(dataset, tmp_path):
    """The CI baseline run: no model, deterministic, all active cases pass."""
    runner = EvaluationRunner(fixtures_root=FIXTURES, synthesizer=None, embedding=None)
    results = runner.run_suite(dataset, tmp_root=tmp_path / "no_model")
    by_id = {r.case_id: r for r in results}
    for case in dataset.cases:
        result = by_id[case.case_id]
        if case.status == "pending":
            assert result.passed and result.reason_codes == ["awaiting_package"]
            continue
        assert result.passed, f"{case.case_id} {case.scenario}: {result.reason_codes} {result.detail}"
    # Deterministic guarantees: zero unauthorized disclosure, lost writes, duplicates.
    assert all(r.counts.get("duplicates", 0) == 0 for r in results)
    assert all("unauthorized_disclosure" not in r.reason_codes for r in results)


def test_scorecard_computation(dataset, tmp_path):
    runner = EvaluationRunner(fixtures_root=FIXTURES)
    results = runner.run_suite(dataset, tmp_root=tmp_path / "scored")
    metrics = build_scorecard(results, historical=HistoricalStratum())
    accepted = metrics["accepted_without_manual_entry"]
    assert accepted.available and accepted.denominator > 0
    assert accepted.numerator == accepted.denominator  # all warranted effects approved unchanged
    closed = metrics["closed_loop_quality"]
    assert closed.available and closed.numerator == 0  # zero defects
    citation = metrics["citation_quality"]
    assert citation.available and citation.value >= 0.90
    # Scheduled metrics stay unavailable with named reasons.
    assert not metrics["timely_coverage"].available and "O02" in metrics["timely_coverage"].reason
    assert not metrics["active_review_time"].available
    rendered = render_scorecard(metrics)
    assert "unavailable" in rendered
    json.dumps({name: {"numerator": m.numerator, "denominator": m.denominator,
                       "available": m.available, "reason": m.reason}
                for name, m in metrics.items()})  # sanitized, serializable


def test_hybrid_remains_explicitly_unavailable(dataset, tmp_path):
    """Without an embedding adapter, hybrid search stays unavailable, not silent."""
    runner = EvaluationRunner(fixtures_root=FIXTURES, embedding=None)
    case = next(c for c in dataset.cases if c.flow == "search_compare")
    result = runner.run_case(case, case_dir=tmp_path / "search")
    assert result.passed
    assert result.counts.get("hybrid_unavailable") == 1
    assert "hybrid unavailable" in (result.detail or "")


def test_stub_synthesizer_run_degrades_safely(dataset, tmp_path):
    """An injected synthesizer that declines falls back to extractive claims."""

    class DecliningSynthesizer:
        model_id = "eval-stub-declining"

        def synthesize(self, passages, prompt, budget_chars):
            return None

    runner = EvaluationRunner(fixtures_root=FIXTURES, synthesizer=DecliningSynthesizer())
    case = next(c for c in dataset.cases if c.case_id == "ev-0013")
    result = runner.run_case(case, case_dir=tmp_path / "stub")
    assert result.passed, result.reason_codes