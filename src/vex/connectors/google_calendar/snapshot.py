"""Windowed, paginated snapshot polling for the gwscli Calendar surface."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError
from vex.source_contract import (AdapterBatch, AdapterCapabilities, AdapterDescriptor,
    AuthorizationAdapterError, ConnectionConfig, PollBatch, PollRequest,
    RetryableAdapterError, SourceInput)
from .client import AuthorizationError, CalendarClientError, RetryableError
from .mapper import MalformedEvent, map_event

MAX_PAGE_SIZE = 250
MAX_STATE_BYTES = 4 * 1024 * 1024
MAX_SNAPSHOT_EVENTS = 20_000


class SnapshotProtocolError(ValueError):
    """Invalid snapshot checkpoint or malformed gwscli response."""


class SnapshotCalendarClient(Protocol):
    def list_events_snapshot(self, calendar_id: str, *, start_time: str, end_time: str,
                             time_zone: str, page_token: str | None,
                             page_size: int) -> dict[str, Any]: ...
    def get_event(self, calendar_id: str, event_id: str) -> dict[str, Any]: ...


@dataclass(frozen=True)
class SnapshotCheckpoint:
    version: int
    scope: str
    mode: str
    window_start: str | None
    window_end: str | None
    page_token: str | None
    previous: dict[str, dict[str, str]]
    current: dict[str, dict[str, str]]
    missing_candidates: tuple[str, ...] = ()


def _pack(value: dict[str, Any]) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_STATE_BYTES:
        raise SnapshotProtocolError("snapshot_state_too_large")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unpack(token: str) -> dict[str, Any]:
    try:
        raw = base64.urlsafe_b64decode((token + "=" * (-len(token) % 4)).encode("ascii"))
        if len(raw) > MAX_STATE_BYTES:
            raise SnapshotProtocolError("snapshot_state_too_large")
        value = json.loads(raw)
    except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise SnapshotProtocolError("snapshot_checkpoint_malformed") from exc
    if not isinstance(value, dict):
        raise SnapshotProtocolError("snapshot_checkpoint_malformed")
    return value


class GwsCliSnapshotAdapter:
    """Poll a fixed rolling window and diff normalized metadata per calendar.

    Incomplete scans never replace the prior complete snapshot. Missing IDs are
    retained as reconciliation candidates; absence alone never emits F03 delete.
    """

    def __init__(self, client: SnapshotCalendarClient, connection: ConnectionConfig, *,
                 calendar_ids: set[str] | frozenset[str], policy_version: str,
                 time_zone: str, days_back: int = 7, days_forward: int = 90,
                 evidence_capture: Callable[[ConnectionConfig, SourceInput, str | None, str], str] | None = None,
                 clock: Callable[[], datetime] | None = None, page_size: int = 10):
        if connection.provider != "google_calendar":
            raise ValueError("Calendar snapshot adapter requires google_calendar connection")
        if not calendar_ids or not connection.collection_ref or connection.collection_ref not in calendar_ids:
            raise ValueError("connection collection_ref must be an explicitly selected calendar ID")
        try:
            self.zone = ZoneInfo(time_zone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("time_zone must be a valid IANA zone") from exc
        if days_back < 0 or days_forward < 1:
            raise ValueError("snapshot window must include a positive future horizon")
        if not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError("page_size out of range")
        self.client, self.connection, self.calendar_ids = client, connection, frozenset(calendar_ids)
        self.policy_version, self.time_zone = policy_version, time_zone
        self.days_back, self.days_forward = days_back, days_forward
        self.clock, self.page_size = clock or (lambda: datetime.now(UTC)), page_size
        self.evidence_capture = evidence_capture
        self.last_missing_candidates: tuple[str, ...] = ()

    @property
    def calendar_id(self) -> str:
        return self.connection.collection_ref or ""

    @property
    def descriptor(self) -> AdapterDescriptor:
        return AdapterDescriptor(provider="google_calendar", source_kinds=["calendar_event"],
            capabilities=AdapterCapabilities(polling=True, backfill=True, edits=True))

    def _scope(self) -> str:
        material = {"vault_id": self.connection.vault_id, "provider": self.connection.provider,
            "connection_id": self.connection.connection_id, "calendar_id": self.calendar_id,
            "policy_version": self.policy_version, "time_zone": self.time_zone,
            "days_back": self.days_back, "days_forward": self.days_forward}
        return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _decode_checkpoint(self, token: str | None) -> SnapshotCheckpoint | None:
        if token is None:
            return None
        obj = _unpack(token)
        fields = set(SnapshotCheckpoint.__dataclass_fields__)
        if set(obj) != fields or obj.get("version") != 1 or obj.get("scope") != self._scope():
            raise SnapshotProtocolError("snapshot_checkpoint_scope_mismatch")
        if obj.get("mode") not in {"idle", "scan"}:
            raise SnapshotProtocolError("snapshot_checkpoint_malformed")
        if not isinstance(obj.get("previous"), dict) or not isinstance(obj.get("current"), dict):
            raise SnapshotProtocolError("snapshot_checkpoint_malformed")
        if obj["mode"] == "scan" and not all(isinstance(obj.get(key), str) for key in ("window_start", "window_end")):
            raise SnapshotProtocolError("snapshot_checkpoint_malformed")
        try:
            return SnapshotCheckpoint(**{**obj, "missing_candidates": tuple(obj["missing_candidates"])})
        except (TypeError, ValueError) as exc:
            raise SnapshotProtocolError("snapshot_checkpoint_malformed") from exc

    def poll(self, request: PollRequest) -> PollBatch:
        if request.connection != self.connection:
            raise SnapshotProtocolError("connection_scope_mismatch")
        if request.connection.collection_ref not in self.calendar_ids:
            raise AuthorizationAdapterError("Calendar is outside the configured allowlist")
        cp = self._decode_checkpoint(request.checkpoint)
        if cp is None or cp.mode == "idle":
            previous = cp.previous if cp else {}
            start, end = self._new_window()
            cp = SnapshotCheckpoint(1, self._scope(), "scan", start, end, None,
                                    previous, {}, cp.missing_candidates if cp else ())
        return self._scan_page(cp, min(request.limit or self.page_size, self.page_size))

    def _new_window(self) -> tuple[str, str]:
        now = self.clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise SnapshotProtocolError("capture_clock_requires_timezone")
        local = now.astimezone(self.zone)
        start = local - timedelta(days=self.days_back)
        end = local + timedelta(days=self.days_forward)
        # gwscli's list_events accepts local wall time plus an explicit IANA zone.
        return start.replace(tzinfo=None).isoformat(timespec="seconds"), end.replace(tzinfo=None).isoformat(timespec="seconds")

    def _scan_page(self, cp: SnapshotCheckpoint, page_size: int) -> PollBatch:
        assert cp.window_start is not None and cp.window_end is not None
        try:
            page = self.client.list_events_snapshot(self.calendar_id, start_time=cp.window_start,
                end_time=cp.window_end, time_zone=self.time_zone, page_token=cp.page_token,
                page_size=page_size)
        except AuthorizationError as exc:
            raise AuthorizationAdapterError("Calendar authorization is unavailable") from exc
        except RetryableError as exc:
            raise RetryableAdapterError("Calendar read can be retried") from exc
        except CalendarClientError as exc:
            raise SnapshotProtocolError(f"calendar_{exc.code}") from exc
        if not isinstance(page, dict):
            raise SnapshotProtocolError("response_not_object")
        events = page.get("events")
        if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
            raise SnapshotProtocolError("events_malformed")
        next_token = page.get("nextPageToken")
        if next_token is not None and (not isinstance(next_token, str) or not next_token or next_token == cp.page_token):
            raise SnapshotProtocolError("page_token_invalid_or_stalled")
        current = dict(cp.current)
        previous = cp.previous
        items: list[SourceInput] = []
        for event in events:
            try:
                source = map_event(event, calendar_id=self.calendar_id,
                    connection_id=self.connection.connection_id, clock=self.clock)
            except (MalformedEvent, ValidationError) as exc:
                raise SnapshotProtocolError("event_metadata_invalid") from exc
            if source is None:
                continue
            if self.evidence_capture is not None:
                description = event.get("description")
                if description is not None and not isinstance(description, str):
                    raise SnapshotProtocolError("event_description_malformed")
                if description is not None and len(description.encode("utf-8")) > 65536:
                    description = description.encode("utf-8")[:65536].decode("utf-8", errors="ignore")
                    state = "truncated"
                else:
                    state = "present" if description else "empty" if description == "" else "unavailable"
                reference = self.evidence_capture(self.connection, source, description, state)
                source = source.model_copy(update={"evidence_ref": reference})
            key = source.origin.object_id
            fingerprint, interval = self._fingerprint(source)
            current[key] = {"fingerprint": fingerprint, **interval,
                            "event_id": str(event.get("id", ""))}
            if previous.get(key, {}).get("fingerprint") != fingerprint:
                items.append(source)
            if len(current) > MAX_SNAPSHOT_EVENTS:
                raise SnapshotProtocolError("snapshot_event_limit_exceeded")
        if next_token is not None:
            next_cp = SnapshotCheckpoint(1, cp.scope, "scan", cp.window_start, cp.window_end,
                next_token, previous, current, cp.missing_candidates)
            more = True
        else:
            missing = self._missing_candidates(previous, current, cp.window_start, cp.window_end)
            if len(missing) > 100:
                raise SnapshotProtocolError("missing_reconciliation_limit_exceeded")
            unresolved: list[str] = []
            for key in missing:
                event_id = previous.get(key, {}).get("event_id")
                if not event_id:
                    unresolved.append(key)
                    continue
                try:
                    event = self.client.get_event(self.calendar_id, event_id)
                    source = map_event(event, calendar_id=self.calendar_id,
                        connection_id=self.connection.connection_id, clock=self.clock)
                except AuthorizationError as exc:
                    raise AuthorizationAdapterError("Calendar authorization is unavailable") from exc
                except RetryableError as exc:
                    raise RetryableAdapterError("Calendar read can be retried") from exc
                except CalendarClientError as exc:
                    if exc.code == "event_not_found":
                        unresolved.append(key)
                        continue
                    raise SnapshotProtocolError(f"reconciliation_{exc.code}") from exc
                except (MalformedEvent, ValidationError) as exc:
                    raise SnapshotProtocolError("reconciliation_event_invalid") from exc
                if source is None:
                    unresolved.append(key)
                    continue
                fingerprint, interval = self._fingerprint(source)
                if previous.get(key, {}).get("fingerprint") != fingerprint:
                    items.append(source)
                if source.details is not None and (
                    source.details.status == "cancelled"
                    or self._overlaps_window(interval, cp.window_start, cp.window_end)
                ):
                    current[key] = {"fingerprint": fingerprint, **interval, "event_id": event_id}
            self.last_missing_candidates = tuple(sorted(unresolved))
            retained = {key: previous[key] for key in unresolved if key in previous}
            next_cp = SnapshotCheckpoint(1, cp.scope, "idle", None, None, None,
                {**current, **retained}, {}, tuple(sorted(unresolved)))
            more = False
        return PollBatch(batch=AdapterBatch(connection_id=self.connection.connection_id, items=items),
                         proposed_checkpoint=_pack(asdict(next_cp)), has_more=more)

    def _fingerprint(self, source: SourceInput) -> tuple[str, dict[str, str]]:
        content = source.model_dump(mode="json", exclude_none=True)
        content.pop("captured_at", None)
        # evidence_ref is intake routing metadata: the restricted writer mints a
        # fresh revision on every poll, so it must not masquerade as a content change.
        content.pop("evidence_ref", None)
        fingerprint = hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        details = source.details.model_dump(mode="json", exclude_none=True) if source.details else {}
        return fingerprint, {"starts_at": str(details.get("starts_at", "")),
                             "ends_at": str(details.get("ends_at", "")),
                             "status": str(details.get("status", "")),
                             "all_day": str(bool(details.get("all_day", False)))}

    def _missing_candidates(self, previous: dict[str, dict[str, str]],
                            current: dict[str, dict[str, str]],
                            window_start: str, window_end: str) -> tuple[str, ...]:
        start = datetime.fromisoformat(window_start).replace(tzinfo=self.zone)
        end = datetime.fromisoformat(window_end).replace(tzinfo=self.zone)
        missing: list[str] = []
        for key, old in previous.items():
            if key in current or old.get("status") == "cancelled":
                continue
            try:
                old_start, old_end = self._interval_in_zone(old)
            except (KeyError, ValueError):
                # Without a prior interval, absence cannot distinguish aging out.
                continue
            if old_start < end and old_end > start:
                missing.append(key)
        return tuple(sorted(missing))

    def _interval_in_zone(self, interval: dict[str, str]) -> tuple[datetime, datetime]:
        if interval.get("all_day") == "True":
            return (datetime.fromisoformat(interval["starts_at"]).replace(tzinfo=self.zone),
                    datetime.fromisoformat(interval["ends_at"]).replace(tzinfo=self.zone))
        return (datetime.fromisoformat(interval["starts_at"].replace("Z", "+00:00")).astimezone(self.zone),
                datetime.fromisoformat(interval["ends_at"].replace("Z", "+00:00")).astimezone(self.zone))

    def _overlaps_window(self, interval: dict[str, str], window_start: str,
                         window_end: str) -> bool:
        try:
            event_start, event_end = self._interval_in_zone(interval)
            start = datetime.fromisoformat(window_start).replace(tzinfo=self.zone)
            end = datetime.fromisoformat(window_end).replace(tzinfo=self.zone)
            return event_start < end and event_end > start
        except (KeyError, ValueError):
            return False


def decode_snapshot_checkpoint(token: str) -> dict[str, Any]:
    """Expose sanitized checkpoint diagnostics to local callers; never log raw state."""
    value = _unpack(token)
    return {"mode": value.get("mode"), "page_pending": value.get("page_token") is not None,
            "snapshot_size": len(value.get("previous", {})),
            "missing_candidates": len(value.get("missing_candidates", []))}
