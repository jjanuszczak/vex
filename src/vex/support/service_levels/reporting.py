"""CS03 support reporting: attainment, percentiles, backlog, missed updates, reopen rate.

Every figure states its numerator, denominator, exclusions, and unknown coverage.
Duration percentiles use observed closed cycles only. Attainment is measured among
eligible due or terminal cycles. The reopen rate uses cases resolved in the
selected observation period with the window and cutoff stated. Account filtering
is allowed only for authorized audiences.
"""

from __future__ import annotations

import math
from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator

REPORT_CONTRACT_VERSION = 1

AGING_BUCKETS = ("<24h", "1-3d", "3-7d", ">7d")
TERMINAL_STATUSES = {"resolved", "closed"}


class ReportingError(ValueError):
    """A reporting request violates the CS03 reporting contract."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


def nearest_rank_percentile(values: list[float], percentile: float) -> float | None:
    """Nearest-rank percentile; empty input yields None, never a fabricated zero."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(percentile / 100.0 * len(ordered)))
    return ordered[rank - 1]


def summarize_durations(values: list[float]) -> dict:
    """Median and nearest-rank p90 over observed closed cycles; counts always stated."""
    if not values:
        return {"count": 0, "median": None, "p90": None}
    ordered = sorted(values)
    middle = len(ordered) // 2
    median = ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
    return {"count": len(ordered), "median": median, "p90": nearest_rank_percentile(ordered, 90)}


def _is_eligible(clock_result: dict) -> bool:
    """Eligible cycles are due or terminal; not-yet-due, pending, and unknown are excluded."""
    return clock_result.get("state") in {"completed", "breached"}


def _exclusion_reason(clock_result: dict) -> str | None:
    state = clock_result.get("state")
    if state in {"completed", "breached"}:
        return None
    if state == "pending":
        return "pending_entitlement"
    if state == "unknown_coverage":
        return "unknown_coverage"
    if state in {"on_track", "warning"}:
        return "not_yet_due"
    return "not_applicable"


def _attainment(clocks: list[dict]) -> dict:
    eligible = [clock for clock in clocks if _is_eligible(clock)]
    met = [clock for clock in eligible if clock.get("state") == "completed"]
    exclusions: dict[str, int] = {}
    unknown_coverage = 0
    for clock in clocks:
        reason = _exclusion_reason(clock)
        if reason is None:
            continue
        exclusions[reason] = exclusions.get(reason, 0) + 1
        if reason == "unknown_coverage":
            unknown_coverage += 1
    denominator = len(eligible)
    return {
        "numerator": len(met),
        "denominator": denominator,
        "rate": (len(met) / denominator) if denominator else None,
        "exclusions": exclusions,
        "unknown_coverage": unknown_coverage,
    }


def _age_bucket(age_seconds: float) -> str:
    if age_seconds < 86400:
        return AGING_BUCKETS[0]
    if age_seconds < 3 * 86400:
        return AGING_BUCKETS[1]
    if age_seconds < 7 * 86400:
        return AGING_BUCKETS[2]
    return AGING_BUCKETS[3]


def service_level_report(
    case_results: list[dict],
    *,
    evaluated_at: datetime,
    audience_authorized: bool = False,
    account_id: str | None = None,
    observation_start: datetime | None = None,
    observation_end: datetime | None = None,
    reopen_cutoff: datetime | None = None,
) -> dict:
    """Aggregate support metrics over evaluated case results.

    ``case_results`` are the outputs of ``vex.support.service_levels.clocks.evaluate_case``
    enriched with case metadata. Account filtering is honored only for authorized
    audiences; an unauthorized account filter is a forbidden request, not a silent
    full-vault answer.
    """
    if account_id is not None and not audience_authorized:
        raise ReportingError("forbidden", "Account filter requires an authorized audience")
    selected = [result for result in case_results
                if account_id is None or result.get("account_id") == account_id]

    response_durations: list[float] = []
    resolution_durations: list[float] = []
    response_attainment_clocks: list[dict] = []
    resolution_attainment_clocks: list[dict] = []
    missed_updates = 0
    aging: dict[str, int] = {bucket: 0 for bucket in AGING_BUCKETS}
    by_priority: dict[str, int] = {}
    by_channel: dict[str, int] = {}
    resolved_in_window: list[dict] = []
    reopened_in_window = 0

    for result in selected:
        clocks = result.get("clocks", {})
        first = clocks.get("first_response", {})
        resolution = clocks.get("restoration_resolution", {})
        if first.get("state") == "completed" and first.get("duration_seconds") is not None:
            response_durations.append(float(first["duration_seconds"]))
        # Every response clock enters attainment accounting; non-eligible states
        # become stated exclusions rather than silently vanishing.
        response_attainment_clocks.append(first)
        # Resolution attainment uses observed cycles only; the measure-level state
        # describes the newest cycle and would double-count earlier completed ones.
        for cycle in resolution.get("cycles", []):
            if cycle.get("outcome") == "completed":
                if cycle.get("duration_seconds") is not None:
                    resolution_durations.append(float(cycle["duration_seconds"]))
                resolution_attainment_clocks.append({"state": "completed"})
            elif cycle.get("outcome") == "breached":
                resolution_attainment_clocks.append({"state": "breached"})
        if not resolution.get("cycles") and resolution.get("state") in {
            "pending", "unknown_coverage"
        }:
            resolution_attainment_clocks.append({"state": resolution["state"]})
        for cycle in clocks.get("next_update", {}).get("cycles", []):
            if cycle.get("outcome") == "breached":
                missed_updates += 1
        if result.get("status") not in TERMINAL_STATUSES:
            received = result.get("received_at")
            if received:
                age = (evaluated_at - datetime.fromisoformat(received)).total_seconds()
                aging[_age_bucket(max(age, 0.0))] += 1
        priority = result.get("priority") or "unassessed"
        by_priority[priority] = by_priority.get(priority, 0) + 1
        channel = result.get("intake_channel") or "unknown"
        by_channel[channel] = by_channel.get(channel, 0) + 1
        # Reopen rate counts cases resolved in the window regardless of their current
        # status: a reopened case is no longer terminal, but its resolution is observed.
        if result.get("resolved_at"):
            resolved_at = datetime.fromisoformat(result["resolved_at"])
            if observation_start and observation_end:
                if observation_start <= resolved_at <= observation_end:
                    resolved_in_window.append(result)
                    cutoff = reopen_cutoff or observation_end
                    if result.get("reopened_after") and resolved_at <= cutoff:
                        reopened_in_window += 1

    report: dict = {
        "contract_version": REPORT_CONTRACT_VERSION,
        "evaluated_at": evaluated_at.isoformat(),
        "cases_considered": len(selected),
        "response": {
            "percentiles": summarize_durations(response_durations),
            "attainment": _attainment(response_attainment_clocks),
        },
        "resolution": {
            "percentiles": summarize_durations(resolution_durations),
            "attainment": _attainment(resolution_attainment_clocks),
        },
        "aging_backlog": aging,
        "missed_updates": missed_updates,
        "reopen_rate": {
            "window": {
                "start": observation_start.isoformat() if observation_start else None,
                "end": observation_end.isoformat() if observation_end else None,
            },
            "cutoff": reopen_cutoff.isoformat() if reopen_cutoff else None,
            "resolved_in_window": len(resolved_in_window),
            "reopened_after_resolution": reopened_in_window,
            "rate": (reopened_in_window / len(resolved_in_window)) if resolved_in_window else None,
        },
        "by_priority": by_priority,
        "by_intake_channel": by_channel,
        "notes": [
            "percentiles use observed closed cycles only",
            "attainment counts eligible due or terminal cycles; exclusions and unknown coverage are stated",
            "reopen rate uses cases resolved in the stated window with the stated cutoff",
        ],
    }
    return report


class ReportRequest(BaseModel):
    """Typed reporting request; audiences authorize Account filtering explicitly."""

    model_config = ConfigDict(extra="forbid")

    audience_authorized: bool = False
    account_id: str | None = None
    observation_start: datetime | None = None
    observation_end: datetime | None = None
    reopen_cutoff: datetime | None = None

    @field_validator("observation_start", "observation_end", "reopen_cutoff")
    @classmethod
    def require_offset(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("reporting window timestamps must include a UTC offset")
        return value