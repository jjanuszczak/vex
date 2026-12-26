"""Normalize Calendar events and recurrence identity into F03 inputs."""
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Callable
from urllib.parse import quote

from vex.source_contract import validate_source_input


class MalformedEvent(ValueError):
    """Provider event lacks an unambiguous supported shape."""


def _instant(value: Any) -> datetime:
    if not isinstance(value, str):
        raise MalformedEvent("event_time_missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MalformedEvent("event_time_malformed") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise MalformedEvent("event_time_offset_missing")
    return parsed


def _scope(calendar_id: str, event_id: str) -> str:
    # Preserve the established simple IDs while escaping delimiter-bearing IDs reversibly.
    return f"{quote(calendar_id, safe='')}::{quote(event_id, safe='')}"


def _lineage_start(value: dict[str, Any], all_day: bool) -> str:
    key = "date" if all_day else "dateTime"
    raw = value.get(key)
    if not isinstance(raw, str):
        raise MalformedEvent("original_start_missing")
    if all_day:
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError as exc:
            raise MalformedEvent("original_start_malformed") from exc
    return _instant(raw).isoformat()


def map_event(event: dict[str, Any], *, calendar_id: str, connection_id: str,
              captured_at: datetime | None = None,
              clock: Callable[[], datetime] | None = None) -> Any:
    if not isinstance(event, dict):
        raise MalformedEvent("event_not_object")
    event_id = event.get("id")
    if not isinstance(event_id, str) or not event_id:
        # Busy-only rows do not carry a usable event identity and are intentionally skipped.
        return None
    status = event.get("status", "confirmed")
    if status not in {"confirmed", "tentative", "cancelled"}:
        raise MalformedEvent("event_status_invalid")
    summary = event.get("summary")
    if summary is not None:
        if not isinstance(summary, str):
            raise MalformedEvent("event_summary_malformed")
        summary = summary.strip()
        if len(summary) > 500:
            summary = summary[:500]
    else:
        summary = None
    original = event.get("originalStartTime")
    recurring_id = event.get("recurringEventId")
    start = event.get("start")
    end = event.get("end")
    # Sparse cancellation may have no interval; preserve its stable occurrence lineage.
    if status == "cancelled" and isinstance(original, dict):
        all_day = "date" in original
        occurrence = f"{_scope(calendar_id, recurring_id)}@{_lineage_start(original, all_day)}" if recurring_id else f"{_scope(calendar_id, event_id)}@{_lineage_start(original, all_day)}"
        details: dict[str, Any] = {"all_day": all_day, "status": "cancelled", "occurrence_ref": occurrence}
        series = f"{calendar_id}::{recurring_id}" if recurring_id else None
        if series:
            details["series_ref"] = series
        if isinstance(start, dict) and isinstance(end, dict):
            if all_day and isinstance(start.get("date"), str) and isinstance(end.get("date"), str):
                details.update(starts_at=start["date"], ends_at=end["date"])
            elif not all_day and isinstance(start.get("dateTime"), str) and isinstance(end.get("dateTime"), str):
                details.update(starts_at=_instant(start["dateTime"]).isoformat(), ends_at=_instant(end["dateTime"]).isoformat())
    else:
        if not isinstance(start, dict) or not isinstance(end, dict):
            raise MalformedEvent("event_interval_missing")
        all_day = "date" in start and "date" in end
        if all_day:
            starts, ends = start.get("date"), end.get("date")
            if not isinstance(starts, str) or not isinstance(ends, str):
                raise MalformedEvent("all_day_interval_malformed")
            try:
                if date.fromisoformat(ends) <= date.fromisoformat(starts):
                    raise MalformedEvent("event_interval_invalid")
            except ValueError as exc:
                raise MalformedEvent("all_day_interval_malformed") from exc
        else:
            starts = _instant(start.get("dateTime")).isoformat()
            ends = _instant(end.get("dateTime")).isoformat()
            if _instant(end.get("dateTime")) <= _instant(start.get("dateTime")):
                raise MalformedEvent("event_interval_invalid")
        details = {"starts_at": starts, "ends_at": ends, "all_day": all_day, "status": status}
        if recurring_id:
            if not isinstance(original, dict):
                raise MalformedEvent("original_start_missing")
            lineage = _lineage_start(original, all_day)
            details["series_ref"] = f"{calendar_id}::{recurring_id}"
            details["occurrence_ref"] = f"{_scope(calendar_id, recurring_id)}@{lineage}"
        else:
            details["occurrence_ref"] = _scope(calendar_id, event_id)
    # Organizer identities, attendee lists, descriptions and links can reveal
    # private event details. The approved intake contract keeps only scoped
    # identity, event title metadata, time/status, revision and approved
    # provenance. Descriptions remain restricted evidence.
    if summary:
        details["summary"] = summary
    revision = event.get("etag")
    updated = event.get("updated")
    origin: dict[str, Any] = {"provider": "google_calendar", "connection_id": connection_id,
                              "object_kind": "event", "object_id": _scope(calendar_id, event_id)}
    if isinstance(revision, str) and revision:
        origin["revision"] = revision
    if isinstance(updated, str):
        try:
            origin["source_updated_at"] = _instant(updated).isoformat()
        except MalformedEvent:
            pass
    if captured_at is None:
        captured_at = (clock or (lambda: datetime.now(UTC)))()
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise MalformedEvent("capture_clock_requires_timezone")
    return validate_source_input({"intake_version": 1, "operation": "upsert", "source_kind": "calendar_event",
                                  "origin": origin, "captured_at": captured_at.isoformat(), "details": details})
