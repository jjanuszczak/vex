"""CS03 clock evaluation: business time, evidence acceptance, and the service clocks.

Every evaluation is a pure function of the canonical snapshot (or case + events),
the pinned policy versions carried by the binding, and a supplied evaluation
instant. Local and hosted callers holding the same snapshot and instant get
identical results, so projections and caches are rebuildable from canonical
events plus pinned policy versions. Schedule and ingestion freshness are reported
separately from the service clock, which always measures verified occurrence
times.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from vex.record_contract.models import CaseEventRecord, CaseRecord

from .policy import PolicyBinding, PolicyStore, ServiceCalendar, ServicePolicy, resolve_binding

CLOCK_CONTRACT_VERSION = 1
MAX_CYCLES = 200
HORIZON_DAYS = 730

VERIFIED_RECEIPT_PROVENANCE = {"verified_provider", "verified_message_header"}

_MEASURE_FIRST_RESPONSE = "first_response"
_MEASURE_NEXT_UPDATE = "next_update"
_MEASURE_RESOLUTION = "restoration_resolution"
_MEASURE_ENHANCEMENT = "enhancement_goal"


class ClockError(ValueError):
    """A clock evaluation cannot proceed with the supplied inputs."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


# Business time -----------------------------------------------------------------

def _day_windows_utc(calendar: ServiceCalendar, local_day) -> list[tuple[datetime, datetime]]:
    """UTC instants for one local calendar day's windows, honoring holidays.

    Window boundaries convert with fold=0: a nonexistent local time (DST gap)
    resolves with the pre-transition offset, and an ambiguous local time (DST
    repeat) resolves to its first occurrence. Fixed-clock fixtures pin the
    resulting real-time lengths.
    """
    if calendar.continuous:
        return []
    if local_day.isoformat() in set(calendar.holidays):
        return []
    weekday = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][local_day.weekday()]
    tz = ZoneInfo(calendar.timezone)
    windows: list[tuple[datetime, datetime]] = []
    for window in calendar.weekly_windows:
        if window.weekday != weekday:
            continue
        hour, minute = (int(part) for part in window.start.split(":"))
        start_local = datetime(local_day.year, local_day.month, local_day.day, hour, minute, tzinfo=tz)
        hour, minute = (int(part) for part in window.end.split(":"))
        end_local = datetime(local_day.year, local_day.month, local_day.day, hour, minute, tzinfo=tz)
        windows.append((start_local.astimezone(UTC), end_local.astimezone(UTC)))
    return windows


def open_intervals_utc(calendar: ServiceCalendar, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Service-time intervals clipped to [start, end], in chronological order."""
    if end <= start:
        return []
    if calendar.continuous:
        return [(start, end)]
    tz = ZoneInfo(calendar.timezone)
    day = start.astimezone(tz).date()
    last_day = end.astimezone(tz).date()
    intervals: list[tuple[datetime, datetime]] = []
    while day <= last_day:
        for window_start, window_end in _day_windows_utc(calendar, day):
            clipped_start = max(window_start, start)
            clipped_end = min(window_end, end)
            if clipped_end > clipped_start:
                intervals.append((clipped_start, clipped_end))
        day += timedelta(days=1)
    return intervals


def add_service_time(start: datetime, seconds: int, calendar: ServiceCalendar) -> datetime:
    """The due instant ``seconds`` of service time after ``start``."""
    if calendar.continuous:
        return start + timedelta(seconds=seconds)
    remaining = seconds
    cursor = start
    day = start.astimezone(ZoneInfo(calendar.timezone)).date()
    horizon = day + timedelta(days=HORIZON_DAYS)
    while remaining > 0:
        if day > horizon:
            raise ClockError("no_service_time", "calendar has no remaining service windows")
        for window_start, window_end in _day_windows_utc(calendar, day):
            if window_end <= cursor:
                continue
            segment_start = max(window_start, cursor)
            available = int((window_end - segment_start).total_seconds())
            if available >= remaining:
                return segment_start + timedelta(seconds=remaining)
            remaining -= available
            cursor = window_end
        day += timedelta(days=1)
    return start + timedelta(seconds=seconds)  # unreachable; keeps the loop total


def service_seconds_between(start: datetime, end: datetime, calendar: ServiceCalendar) -> int:
    """Service-time seconds elapsed between two UTC instants."""
    if end <= start:
        return 0
    if calendar.continuous:
        return int((end - start).total_seconds())
    total = 0
    for interval_start, interval_end in open_intervals_utc(calendar, start, end):
        total += int((interval_end - interval_start).total_seconds())
    return total


# Evidence acceptance -----------------------------------------------------------

@dataclass
class AcceptedEvidence:
    """Deduplicated, correction-applied events plus the flags and trace CS03 requires."""

    effective: list[CaseEventRecord] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)


def accepted_events(
    events: list[CaseEventRecord], *, evaluated_at: datetime
) -> AcceptedEvidence:
    """Ignore duplicated events, flag contradictory timestamps, apply corrections.

    A correction event carries the verified occurrence content of the event it
    supersedes; the original stays in the trace and corrections are exposed.
    Events occurring after the evaluation instant are flagged and excluded from
    completion decisions until they are no longer in the future.
    """
    evidence = AcceptedEvidence()
    by_id: dict[str, CaseEventRecord] = {}
    order: list[str] = []
    for event in events:
        if event.id in by_id:
            evidence.flags.append(f"duplicate_event:{event.id}")
            continue
        by_id[event.id] = event
        order.append(event.id)
    corrections: dict[str, CaseEventRecord] = {}
    for event_id in order:
        event = by_id[event_id]
        if event.event_kind == "correction" and event.corrects_event_id:
            corrections[event.corrects_event_id] = event
    content_fields = (
        "occurred_at", "recorded_at", "assignee_id", "waiting_reason", "next_review_at",
        "resolution_reason_code", "outcome_summary", "reopening_reason",
        "supervisor_exception", "classification", "severity", "priority",
    )
    superseded_by: dict[str, str] = {}
    for corrected_id, correction in corrections.items():
        superseded_by[corrected_id] = correction.id
    for event_id in order:
        event = by_id[event_id]
        if event.occurred_at > evaluated_at:
            evidence.flags.append(f"future_event:{event.id}")
        if event.occurred_at > event.recorded_at:
            evidence.flags.append(f"contradictory_timestamp:{event.id}")
        effective = event
        correction = corrections.get(event_id)
        if correction is not None:
            updates = {name: getattr(correction, name) for name in content_fields
                       if getattr(correction, name) is not None}
            effective = event.model_copy(update=updates)
            evidence.flags.append(f"corrected_event:{event_id}")
        evidence.effective.append(effective)
        entry = {
            "event_id": event.id,
            "kind": event.event_kind,
            "sequence": event.sequence,
            "occurred_at": event.occurred_at.isoformat(),
            "recorded_at": event.recorded_at.isoformat(),
            "superseded_by": superseded_by.get(event_id),
            "corrects": event.corrects_event_id,
        }
        if event_id in corrections:
            entry["corrected_content"] = {
                name: getattr(corrections[event_id], name).isoformat()
                if isinstance(getattr(corrections[event_id], name), datetime)
                else getattr(corrections[event_id], name)
                for name in ("occurred_at", "recorded_at")
                if getattr(corrections[event_id], name) is not None
            }
        evidence.trace.append(entry)
    evidence.effective.sort(key=lambda item: item.sequence)
    return evidence


def receipt_is_verified(case: CaseRecord) -> bool:
    return case.received_at_provenance in VERIFIED_RECEIPT_PROVENANCE


# Clock evaluation --------------------------------------------------------------

def _policy_source(binding: PolicyBinding, policy: ServicePolicy | None) -> dict:
    if policy is None or binding.state in {"pending_entitlement", "ambiguous"}:
        return {
            "policy_id": binding.policy_id,
            "version": binding.policy_version,
            "calendar_version": binding.calendar_version,
            "source": binding.source,
            "binding_state": binding.state,
        }
    return {
        "policy_id": policy.policy_id,
        "version": policy.version,
        "calendar_version": policy.calendar.version,
        "source": binding.source,
        "binding_state": binding.state,
    }


def _state_for_open_cycle(due: datetime, evaluated_at: datetime, target_seconds: int,
                          warning_fraction: float) -> tuple[str, int | None]:
    remaining = int((due - evaluated_at).total_seconds())
    if remaining < 0:
        return "breached", remaining
    warning_seconds = int(target_seconds * (1.0 - warning_fraction))
    if remaining <= warning_seconds:
        return "warning", remaining
    return "on_track", remaining


def _customer_wait_spans(events: list[CaseEventRecord], reasons: set[str],
                         evaluated_at: datetime) -> list[dict]:
    """Documented customer waits with recorded start and end; internal waits never qualify."""
    spans: list[dict] = []
    open_wait: CaseEventRecord | None = None
    for event in sorted(events, key=lambda item: item.sequence):
        if event.event_kind == "waiting" and event.waiting_reason in reasons:
            open_wait = event
        elif event.event_kind == "resuming" and open_wait is not None:
            spans.append({
                "started_event_id": open_wait.id,
                "ended_event_id": event.id,
                "started_at": open_wait.occurred_at.isoformat(),
                "ended_at": event.occurred_at.isoformat(),
                "paused_seconds": int((event.occurred_at - open_wait.occurred_at).total_seconds()),
            })
            open_wait = None
    if open_wait is not None:
        spans.append({
            "started_event_id": open_wait.id,
            "ended_event_id": None,
            "started_at": open_wait.occurred_at.isoformat(),
            "ended_at": evaluated_at.isoformat(),
            "paused_seconds": int((evaluated_at - open_wait.occurred_at).total_seconds()),
            "open": True,
        })
    return spans


def evaluate_first_response(
    case: CaseRecord,
    evidence: AcceptedEvidence,
    binding: PolicyBinding,
    policy: ServicePolicy | None,
    *,
    evaluated_at: datetime,
) -> dict:
    """First meaningful response: verified receipt to the first qualifying customer response.

    Receipt-only acknowledgments are excluded. The first result is kept across
    reopenings, and an unknown receipt time is distinguished from a missed target.
    The first response clock is never paused in the pilot.
    """
    result: dict = {
        "measure": _MEASURE_FIRST_RESPONSE,
        "policy_source": _policy_source(binding, policy),
        "clock_owner": "vex",
        "clock": None,
        "target": None,
        "start_at": None,
        "receipt_time_known": receipt_is_verified(case),
        "due_at": None,
        "completed_at": None,
        "completed_by_event_id": None,
        "duration_seconds": None,
        "remaining_seconds": None,
        "state": "unknown_coverage",
        "breached": False,
        "pause_allowed": False,
        "pause_history": [],
        "evidence_ids": [],
        "evaluated_at": evaluated_at.isoformat(),
    }
    if binding.external is not None and policy is not None and policy.target.clock_owner:
        result["clock_owner"] = f"external:{policy.target.clock_owner.system}"
        result["clock"] = {"kind": "external", "observed_at": binding.external.observed_at.isoformat()}
        result["due_at"] = binding.external.deadline_at.isoformat()
        stop = _first_stop(evidence, {"substantive_contact"}, evaluated_at)
        if stop is not None:
            result.update(_completion_fields(stop, binding, case))
            result["state"] = "completed"
        else:
            remaining = int((binding.external.deadline_at - evaluated_at).total_seconds())
            result["remaining_seconds"] = remaining
            result["state"] = "breached" if remaining < 0 else "on_track"
            result["breached"] = remaining < 0
        return result
    if policy is None or binding.state in {"pending_entitlement", "ambiguous"}:
        result["state"] = "pending"
        return result
    if not receipt_is_verified(case):
        result["flags_note"] = "receipt time unverified; contractual calculation deferred"
        return result
    calendar = policy.calendar
    result["clock"] = {
        "kind": "continuous" if calendar.continuous else "business",
        "calendar_id": calendar.calendar_id,
        "calendar_version": calendar.version,
    }
    target = policy.clocks.first_response
    result["target"] = {"target_seconds": target.target_seconds, "pause_allowed": False}
    result["start_at"] = case.received_at.isoformat()
    due = add_service_time(case.received_at, target.target_seconds, calendar)
    result["due_at"] = due.isoformat()
    stop = _first_stop(evidence, {"substantive_contact"}, evaluated_at)
    if stop is not None and stop.occurred_at <= due:
        result.update(_completion_fields(stop, binding, case))
        result["state"] = "completed"
        result["duration_seconds"] = service_seconds_between(case.received_at, stop.occurred_at, calendar)
        result["remaining_seconds"] = 0
        return result
    if stop is not None:
        # The first qualifying response arrived after the due instant: the cycle is
        # breached, and the late response is recorded as the completion evidence.
        result.update(_completion_fields(stop, binding, case))
        result["state"] = "breached"
        result["breached"] = True
        result["duration_seconds"] = service_seconds_between(case.received_at, stop.occurred_at, calendar)
        return result
    state, remaining = _state_for_open_cycle(
        due, evaluated_at, target.target_seconds, target.warning_fraction
    )
    result["state"] = state
    result["remaining_seconds"] = remaining
    result["breached"] = state == "breached"
    return result


def _completion_fields(stop: CaseEventRecord, binding: PolicyBinding, case: CaseRecord) -> dict:
    return {
        "completed_at": stop.occurred_at.isoformat(),
        "completed_by_event_id": stop.id,
        "evidence_ids": sorted({stop.id, *(case.evidence_ids or [])}),
    }


def _first_stop(evidence: AcceptedEvidence, kinds: set[str], evaluated_at: datetime) -> CaseEventRecord | None:
    candidates = [
        event for event in evidence.effective
        if event.event_kind in kinds and event.occurred_at <= evaluated_at
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda item: item.occurred_at)


def evaluate_next_update(
    case: CaseRecord,
    evidence: AcceptedEvidence,
    binding: PolicyBinding,
    policy: ServicePolicy | None,
    *,
    evaluated_at: datetime,
) -> dict:
    """Next customer update: recurring cycles from the last qualifying update.

    Each completed or breached cycle is recorded. Documented customer waits pause
    the clock only where the pinned policy allows it; internal or engineering wait
    never pauses. An overdue open cycle is recorded as breached even when no poll
    or UI was running at the breach instant.
    """
    result: dict = {
        "measure": _MEASURE_NEXT_UPDATE,
        "policy_source": _policy_source(binding, policy),
        "clock_owner": "vex",
        "clock": None,
        "target": None,
        "start_at": None,
        "receipt_time_known": receipt_is_verified(case),
        "due_at": None,
        "state": "unknown_coverage",
        "breached": False,
        "pause_allowed": False,
        "pause_history": [],
        "cycles": [],
        "evidence_ids": [],
        "evaluated_at": evaluated_at.isoformat(),
    }
    if policy is None or binding.state in {"pending_entitlement", "ambiguous"}:
        result["state"] = "pending"
        return result
    if not receipt_is_verified(case):
        result["state"] = "unknown_coverage"
        return result
    calendar = policy.calendar
    clocks = policy.clocks
    target = clocks.next_update
    result["clock"] = {
        "kind": "continuous" if calendar.continuous else "business",
        "calendar_id": calendar.calendar_id,
        "calendar_version": calendar.version,
    }
    result["target"] = {"target_seconds": target.target_seconds, "pause_allowed": target.pause_allowed}
    result["pause_allowed"] = target.pause_allowed
    pause_reasons = set(policy.clocks.next_update.customer_wait_reasons)
    result["pause_history"] = _customer_wait_spans(evidence.effective, pause_reasons, evaluated_at)
    qualifying = set(clocks.qualifying_update_kinds)
    updates = sorted(
        (event for event in evidence.effective
         if event.event_kind in qualifying and event.occurred_at <= evaluated_at),
        key=lambda item: item.occurred_at,
    )
    cursor = case.received_at
    result["start_at"] = cursor.isoformat()
    for _ in range(MAX_CYCLES):
        due = add_service_time(cursor, target.target_seconds, calendar)
        if target.pause_allowed:
            paused = sum(
                span["paused_seconds"]
                for span in result["pause_history"]
                if datetime.fromisoformat(span["started_at"]) >= cursor
                and datetime.fromisoformat(span["started_at"]) <= due
            )
            due = due + timedelta(seconds=paused)
        stop = next(
            (event for event in updates if cursor < event.occurred_at <= due),
            None,
        )
        if stop is not None:
            result["cycles"].append({
                "outcome": "completed",
                "started_at": cursor.isoformat(),
                "due_at": due.isoformat(),
                "completed_at": stop.occurred_at.isoformat(),
                "completed_by_event_id": stop.id,
                "duration_seconds": service_seconds_between(cursor, stop.occurred_at, calendar),
            })
            cursor = stop.occurred_at
            continue
        state, remaining = _state_for_open_cycle(
            due, evaluated_at, target.target_seconds, target.warning_fraction
        )
        result["cycles"].append({
            "outcome": "breached" if state == "breached" else "open",
            "started_at": cursor.isoformat(),
            "due_at": due.isoformat(),
            "completed_at": None,
            "completed_by_event_id": None,
        })
        result["due_at"] = due.isoformat()
        result["state"] = state
        result["remaining_seconds"] = remaining
        result["breached"] = state == "breached"
        result["evidence_ids"] = sorted({cycle.get("completed_by_event_id") for cycle in result["cycles"]
                                         if cycle.get("completed_by_event_id")} | set(case.evidence_ids or []))
        return result
    result["state"] = "on_track"
    return result


def evaluate_resolution(
    case: CaseRecord,
    evidence: AcceptedEvidence,
    binding: PolicyBinding,
    policy: ServicePolicy | None,
    *,
    evaluated_at: datetime,
) -> dict:
    """Restoration or resolution: receipt (or contracted milestone) to verified completion.

    Reopening creates a new cycle and keeps prior breaches and outcomes.
    """
    result: dict = {
        "measure": _MEASURE_RESOLUTION,
        "policy_source": _policy_source(binding, policy),
        "clock_owner": "vex",
        "clock": None,
        "target": None,
        "start_at": None,
        "receipt_time_known": receipt_is_verified(case),
        "due_at": None,
        "state": "unknown_coverage",
        "breached": False,
        "pause_allowed": False,
        "pause_history": [],
        "cycles": [],
        "evidence_ids": [],
        "evaluated_at": evaluated_at.isoformat(),
    }
    if policy is None or binding.state in {"pending_entitlement", "ambiguous"}:
        result["state"] = "pending"
        return result
    if not receipt_is_verified(case):
        result["state"] = "unknown_coverage"
        return result
    calendar = policy.calendar
    target = policy.clocks.resolution
    result["clock"] = {
        "kind": "continuous" if calendar.continuous else "business",
        "calendar_id": calendar.calendar_id,
        "calendar_version": calendar.version,
    }
    result["target"] = {"target_seconds": target.target_seconds, "pause_allowed": target.pause_allowed}
    result["pause_allowed"] = target.pause_allowed
    completion_kinds = set(policy.clocks.completion_kinds)
    reopenings = sorted(
        (event for event in evidence.effective
         if event.event_kind == "reopening" and event.occurred_at <= evaluated_at),
        key=lambda item: item.occurred_at,
    )
    stops = sorted(
        (event for event in evidence.effective
         if event.event_kind in completion_kinds and event.occurred_at <= evaluated_at),
        key=lambda item: item.occurred_at,
    )
    cycle_starts = [case.received_at] + [event.occurred_at for event in reopenings]
    result["start_at"] = cycle_starts[0].isoformat()
    for index, start in enumerate(cycle_starts):
        boundary = reopenings[index].occurred_at if index < len(reopenings) else None
        stop = next(
            (event for event in stops if start <= event.occurred_at
             and (boundary is None or event.occurred_at < boundary)),
            None,
        )
        due = add_service_time(start, target.target_seconds, calendar)
        if stop is not None:
            result["cycles"].append({
                "outcome": "completed",
                "started_at": start.isoformat(),
                "due_at": due.isoformat(),
                "completed_at": stop.occurred_at.isoformat(),
                "completed_by_event_id": stop.id,
                "duration_seconds": service_seconds_between(start, stop.occurred_at, calendar),
            })
            continue
        if boundary is not None:
            # Reopened while the cycle was still open: the prior cycle ends as a
            # kept breach, and the reopening starts the new cycle.
            outcome = "breached" if boundary >= due else "reopened_without_completion"
            result["cycles"].append({
                "outcome": outcome,
                "started_at": start.isoformat(),
                "due_at": due.isoformat(),
                "completed_at": boundary.isoformat(),
                "completed_by_event_id": None,
            })
            continue
        state, remaining = _state_for_open_cycle(
            due, evaluated_at, target.target_seconds, target.warning_fraction
        )
        result["cycles"].append({
            "outcome": "breached" if state == "breached" else "open",
            "started_at": start.isoformat(),
            "due_at": due.isoformat(),
            "completed_at": None,
            "completed_by_event_id": None,
        })
    last = result["cycles"][-1]
    result["due_at"] = last["due_at"]
    result["breached"] = any(cycle["outcome"] == "breached" for cycle in result["cycles"])
    if last["outcome"] == "completed":
        result["state"] = "completed"
    elif last["outcome"] == "breached":
        result["state"] = "breached"
    elif last["outcome"] == "open":
        state, remaining = _state_for_open_cycle(
            datetime.fromisoformat(last["due_at"]), evaluated_at,
            target.target_seconds, target.warning_fraction,
        )
        result["state"] = state
        result["remaining_seconds"] = remaining
    else:
        result["state"] = last["outcome"]
    result["evidence_ids"] = sorted(
        {cycle.get("completed_by_event_id") for cycle in result["cycles"]
         if cycle.get("completed_by_event_id")} | set(case.evidence_ids or [])
    )
    return result


def evaluate_enhancement_goal(
    case: CaseRecord,
    evidence: AcceptedEvidence,
    binding: PolicyBinding,
    policy: ServicePolicy | None,
    *,
    evaluated_at: datetime,
) -> dict:
    """Pilot enhancement disposition goal measured by an internal milestone.

    The milestone completes when an operator acknowledges the request and records
    its approved routing to Product. A mailbox auto-reply satisfies neither
    condition. The goal is excluded from contractual attainment unless the
    approved service policy defines it as contractual.
    """
    result: dict = {
        "measure": _MEASURE_ENHANCEMENT,
        "policy_source": _policy_source(binding, policy),
        "clock_owner": "vex",
        "clock": {"kind": "internal_disposition"},
        "target": None,
        "start_at": None,
        "due_at": None,
        "state": "unknown_coverage",
        "contractual": False,
        "evidence_ids": [],
        "evaluated_at": evaluated_at.isoformat(),
    }
    if policy is None or binding.state in {"pending_entitlement", "ambiguous"}:
        result["state"] = "pending"
        return result
    goal = policy.clocks.enhancement_goal
    result["contractual"] = goal.contractual
    if goal.target_seconds:
        result["target"] = {"target_seconds": goal.target_seconds}
    acknowledged = next(
        (event for event in evidence.effective
         if event.event_kind == "acknowledged" and event.occurred_at <= evaluated_at),
        None,
    )
    routed = next(
        (event for event in evidence.effective
         if event.event_kind == "classification_amended"
         and event.classification == "enhancement" and event.occurred_at <= evaluated_at),
        None,
    )
    if acknowledged is None or routed is None:
        result["state"] = "open"
        result["missing_milestone"] = [
            name for name, present in (("acknowledged", acknowledged), ("approved_routing", routed))
            if present is None
        ]
        return result
    milestone_at = max(acknowledged.occurred_at, routed.occurred_at)
    result["state"] = "completed"
    result["completed_at"] = milestone_at.isoformat()
    result["completed_by_event_ids"] = sorted([acknowledged.id, routed.id])
    if goal.target_seconds and case.received_at is not None:
        due = case.received_at + timedelta(seconds=goal.target_seconds)
        result["due_at"] = due.isoformat()
        if milestone_at > due:
            result["state"] = "breached"
            result["breached"] = True
    result["evidence_ids"] = sorted(
        [acknowledged.id, routed.id, *(case.evidence_ids or [])]
    )
    return result


def evaluate_case(
    case: CaseRecord,
    events: list[CaseEventRecord],
    binding: PolicyBinding,
    policy: ServicePolicy | None,
    *,
    evaluated_at: datetime,
) -> dict:
    """All three contractual clocks plus the enhancement goal for one case.

    Pure function of the case, its accepted events, the frozen binding, the pinned
    policy, and the supplied evaluation instant.
    """
    evidence = accepted_events(events, evaluated_at=evaluated_at)
    resolved_at = next(
        (event.occurred_at for event in evidence.effective if event.event_kind == "resolution"),
        None,
    )
    reopened_after = any(
        event.event_kind == "reopening"
        and resolved_at is not None
        and event.occurred_at > resolved_at
        for event in evidence.effective
    )
    clocks = {
        "first_response": evaluate_first_response(case, evidence, binding, policy,
                                                 evaluated_at=evaluated_at),
        "next_update": evaluate_next_update(case, evidence, binding, policy,
                                            evaluated_at=evaluated_at),
        "restoration_resolution": evaluate_resolution(case, evidence, binding, policy,
                                                      evaluated_at=evaluated_at),
        "enhancement_goal": evaluate_enhancement_goal(case, evidence, binding, policy,
                                                      evaluated_at=evaluated_at),
    }
    return {
        "contract_version": CLOCK_CONTRACT_VERSION,
        "case_id": case.id,
        "account_id": case.account_id,
        "priority": case.priority,
        "intake_channel": case.intake_channel,
        "status": case.status,
        "received_at": case.received_at.isoformat(),
        "resolved_at": resolved_at.isoformat() if resolved_at else None,
        "reopened_after": reopened_after,
        "binding": binding.model_dump(mode="json"),
        "clocks": clocks,
        "evidence_flags": evidence.flags,
        "trace": evidence.trace,
        "evaluated_at": evaluated_at.isoformat(),
        # Freshness is shown separately from the service clock: the clock measures
        # verified occurrence times, not when events were recorded or indexed.
        "evidence_freshness": {
            "latest_recorded_at": max((event.recorded_at for event in evidence.effective),
                                      default=None).isoformat() if evidence.effective else None,
        },
    }


def evaluate_snapshot(
    snapshot: object,
    store: PolicyStore,
    *,
    evaluated_at: datetime,
    ingestion_freshness: dict | None = None,
    schedule_freshness: dict | None = None,
) -> dict:
    """Evaluate every case in one vault snapshot against activated policy versions.

    The result is a pure function of the snapshot, the pinned policy versions in
    the store, and the supplied evaluation instant, so local and hosted callers
    holding the same snapshot and instant get identical results. Schedule and
    ingestion freshness are reported separately from the service clock.
    """
    cases = sorted(
        (doc.record for doc in snapshot.documents.values() if doc.record.type == "case"),
        key=lambda record: record.id,
    )
    events_by_case: dict[str, list] = {}
    for doc in snapshot.documents.values():
        if doc.record.type == "case_event":
            events_by_case.setdefault(doc.record.case_id, []).append(doc.record)
    results = []
    for case in cases:
        events = events_by_case.get(case.id, [])
        binding = resolve_binding(case, store, bound_at=evaluated_at)
        policy = None
        if binding.policy_id is not None and binding.policy_version is not None:
            policy = store.get_policy(binding.policy_id, binding.policy_version)
        results.append(evaluate_case(case, events, binding, policy, evaluated_at=evaluated_at))
    return {
        "contract_version": CLOCK_CONTRACT_VERSION,
        "vault_id": snapshot.vault_id,
        "evaluated_at": evaluated_at.isoformat(),
        "cases": results,
        "freshness": {
            "ingestion": ingestion_freshness,
            "schedule": schedule_freshness,
            "note": "freshness is shown separately from the service clock",
        },
    }