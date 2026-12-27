"""K03 scorecard: metric definitions, numerators/denominators, unavailable handling.

Zero denominators yield unavailable with the reason. G02's bounded pilot
observations are preserved as a labeled historical stratum and never merged
into computed denominators; their units differ (manual polling, approximate
operator session, manual dispositions).
"""

from __future__ import annotations

from dataclasses import dataclass

from vex.evaluation.runner import CaseResult

CITATION_SUPPORT_TARGET = 0.90
TIMELY_COVERAGE_TARGET = 0.90
ACTIVE_TIME_REDUCTION_TARGET = 0.30


@dataclass(frozen=True)
class Metric:
    name: str
    numerator: int | None
    denominator: int | None
    value: float | None
    available: bool
    reason: str | None = None

    def render(self) -> str:
        if not self.available:
            return f"{self.name}: unavailable ({self.reason})"
        if self.denominator in (None, 0):
            return f"{self.name}: unavailable (zero denominator)"
        return f"{self.name}: {self.numerator}/{self.denominator} = {self.value:.1%}"


@dataclass(frozen=True)
class HistoricalStratum:
    """G02 bounded pilot observations, preserved intact with their units."""

    warranted_effects: int = 3
    warranted_accepted_unchanged: int = 3
    active_minutes_approx: int = 40
    sessions: int = 1
    scheduling: str = "manual bounded polls only"
    crm_logic_comparison: bool = False
    note: str = "Historical bounded observation; different units than computed metrics."


def build_scorecard(results: list[CaseResult], *,
                    historical: HistoricalStratum | None = None) -> dict[str, Metric]:
    metrics = {
        "accepted_without_manual_entry": _accepted_without_manual_entry(results),
        "closed_loop_quality": _closed_loop_quality(results),
        "active_review_time": _active_review_time(historical),
        "timely_coverage": _timely_coverage(results),
        "citation_quality": _citation_quality(results),
        "retrieval_comparison": _retrieval_comparison(results),
    }
    return metrics


def _accepted_without_manual_entry(results: list[CaseResult]) -> Metric:
    warranted = [r for r in results if r.flow == "proposal_apply"
                 and r.expected_action == "apply"]
    denom = len(warranted)
    if denom == 0:
        return Metric("accepted_without_manual_entry", None, None, None, False,
                      "no independently labeled warranted apply cases ran")
    unchanged = [r for r in warranted if r.passed and r.counts.get("proposal_status") == 1]
    numerator = len(unchanged)
    return Metric("accepted_without_manual_entry", numerator, denom, numerator / denom, True)


def _closed_loop_quality(results: list[CaseResult]) -> Metric:
    defects = 0
    categories = {"duplicate_canonical_effect", "lost_write", "unauthorized_disclosure",
                  "false_link", "unsupported_effect", "missed_material_follow_up"}
    for r in results:
        defects += sum(1 for code in r.reason_codes if code in categories)
    denominator = len(results)
    if denominator == 0:
        return Metric("closed_loop_quality", None, None, None, False, "no cases ran")
    return Metric("closed_loop_quality", defects, denominator, defects / denominator, True)


def _active_review_time(historical: HistoricalStratum | None) -> Metric:
    if historical is None:
        return Metric("active_review_time", None, None, None, False,
                      "no human session measured; follow-up owner: G03 operator walkthrough")
    return Metric("active_review_time", historical.active_minutes_approx, None, None, False,
                  f"historical bounded observation: ~{historical.active_minutes_approx} active minutes "
                  f"in {historical.sessions} session(s); {historical.scheduling}; no baseline yet")


def _timely_coverage(results: list[CaseResult]) -> Metric:
    scheduled = [r for r in results if r.counts.get("scheduled_window")]
    if not scheduled:
        return Metric("timely_coverage", None, None, None, False,
                      "no scheduled cadence exercised (O02 pending); G02 used manual bounded polls only")
    covered = sum(1 for r in scheduled if r.counts.get("logged_within_15_min"))
    denom = len(scheduled)
    return Metric("timely_coverage", covered, denom, covered / denom, True)


def _citation_quality(results: list[CaseResult]) -> Metric:
    briefs = [r for r in results if r.flow == "brief" and r.counts.get("material_claims")]
    if not briefs:
        return Metric("citation_quality", None, None, None, False, "no brief cases with material claims ran")
    material = sum(r.counts["material_claims"] for r in briefs)
    cited = sum(r.counts.get("cited_claims", 0) for r in briefs)
    if material == 0:
        return Metric("citation_quality", None, None, None, False, "zero material claims in sample")
    value = cited / material
    available = value >= CITATION_SUPPORT_TARGET and all(
        r.counts.get("cited_claims") == r.counts.get("material_claims") for r in briefs)
    reason = None if available else "below 90% support or missing citations on material claims"
    return Metric("citation_quality", cited, material, value, available, reason)


def _retrieval_comparison(results: list[CaseResult]) -> Metric:
    comparisons = [r for r in results if r.flow == "search_compare"]
    if not comparisons:
        return Metric("retrieval_comparison", None, None, None, False, "no search comparison cases ran")
    keyword = sum(r.counts.get("keyword_hits", 0) for r in comparisons)
    hybrid = sum(r.counts.get("hybrid_hits", 0) for r in comparisons)
    hybrid_unavailable = any(r.counts.get("hybrid_unavailable") for r in comparisons)
    denom = max(keyword, hybrid)
    if denom == 0:
        return Metric("retrieval_comparison", None, None, None, False, "no retrieval hits at rank cutoff")
    value = hybrid / keyword if keyword else None
    reason = "hybrid explicitly unavailable (embedding adapter absent)" if hybrid_unavailable and hybrid == 0 else None
    return Metric("retrieval_comparison", hybrid, keyword, value, not hybrid_unavailable or hybrid > 0, reason)


def render_scorecard(metrics: dict[str, Metric]) -> str:
    return "\n".join(metric.render() for metric in metrics.values())


__all__ = [
    "ACTIVE_TIME_REDUCTION_TARGET",
    "CITATION_SUPPORT_TARGET",
    "HistoricalStratum",
    "Metric",
    "TIMELY_COVERAGE_TARGET",
    "build_scorecard",
    "render_scorecard",
]