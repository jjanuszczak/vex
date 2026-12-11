"""Calendar token polling with durable recurrence expansion continuations."""
from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Callable

from pydantic import ValidationError
from vex.source_contract import (AdapterBatch, AdapterCapabilities, AdapterDescriptor,
    AuthorizationAdapterError, ConnectionConfig, CursorExpired, PollBatch, PollRequest,
    RetryableAdapterError, SourceInput)
from .client import (AuthorizationError, CalendarClient, CalendarClientError,
    RetryableError, SyncTokenExpiredError)
from .mapper import MalformedEvent, map_event

MAX_PAGE_SIZE = 250


class CalendarProtocolError(ValueError):
    """Unknown provider shape or invalid checkpoint; no progress is committed."""


@dataclass(frozen=True)
class CalendarCheckpoint:
    version: int
    scope: str
    mode: str
    sync_token: str | None = None
    page_token: str | None = None
    pending_token: str | None = None
    pending_page: str | None = None
    masters: tuple[dict[str, Any], ...] = ()
    master_index: int = 0
    instance_token: str | None = None
    full_page: bool = False


def _encode(cp: CalendarCheckpoint) -> str:
    raw = json.dumps(asdict(cp), sort_keys=True, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode(token: str) -> dict[str, Any]:
    try:
        value = json.loads(base64.urlsafe_b64decode((token + "=" * (-len(token) % 4)).encode()))
    except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise CalendarProtocolError("checkpoint_malformed") from exc
    if not isinstance(value, dict):
        raise CalendarProtocolError("checkpoint_malformed")
    return value


class CalendarAdapter:
    """Poll one configured calendar. Each calendar has an independent opaque cursor."""

    def __init__(self, client: CalendarClient, connection: ConnectionConfig, *,
                 calendar_ids: set[str] | frozenset[str], policy_version: str,
                 time_min: datetime, time_max: datetime, clock: Callable[[], datetime] | None = None,
                 page_size: int = MAX_PAGE_SIZE, expansion_pages_per_poll: int = 1):
        if connection.provider != "google_calendar":
            raise ValueError("Calendar adapter requires google_calendar connection")
        if not calendar_ids or not connection.collection_ref or connection.collection_ref not in calendar_ids:
            raise ValueError("connection collection_ref must be an explicitly selected calendar ID")
        if time_min.tzinfo is None or time_max.tzinfo is None or time_max <= time_min:
            raise ValueError("finite timezone-aware capture window is required")
        if not 1 <= page_size <= MAX_PAGE_SIZE or expansion_pages_per_poll < 1:
            raise ValueError("invalid provider work bound")
        self.client, self.connection, self.calendar_ids = client, connection, frozenset(calendar_ids)
        self.policy_version, self.time_min, self.time_max = policy_version, time_min, time_max
        self.clock, self.page_size, self.expansion_pages_per_poll = clock or (lambda: datetime.now(UTC)), page_size, expansion_pages_per_poll

    @property
    def calendar_id(self) -> str:
        return self.connection.collection_ref or ""

    @property
    def descriptor(self) -> AdapterDescriptor:
        return AdapterDescriptor(provider="google_calendar", source_kinds=["calendar_event"],
            capabilities=AdapterCapabilities(polling=True, backfill=True, edits=True))

    def _scope(self, connection: ConnectionConfig) -> str:
        data = {"vault_id": connection.vault_id, "provider": connection.provider,
            "connection_id": connection.connection_id, "collection_ref": connection.collection_ref,
            "policy_version": self.policy_version, "time_min": self.time_min.isoformat(), "time_max": self.time_max.isoformat()}
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _checkpoint(self, token: str | None) -> CalendarCheckpoint | None:
        if token is None:
            return None
        obj = _decode(token)
        if set(obj) != set(CalendarCheckpoint.__dataclass_fields__) or obj.get("version") != 1 or obj.get("scope") != self._scope(self.connection):
            raise CalendarProtocolError("checkpoint_scope_mismatch")
        if obj.get("mode") not in {"collection", "expand"} or not isinstance(obj.get("masters"), list) or not isinstance(obj.get("master_index"), int):
            raise CalendarProtocolError("checkpoint_malformed")
        try:
            return CalendarCheckpoint(**{**obj, "masters": tuple(obj["masters"])})
        except (TypeError, ValueError) as exc:
            raise CalendarProtocolError("checkpoint_malformed") from exc

    def poll(self, request: PollRequest) -> PollBatch | CursorExpired:
        if request.connection != self.connection:
            raise CalendarProtocolError("connection_scope_mismatch")
        if request.connection.collection_ref not in self.calendar_ids:
            raise AuthorizationAdapterError("Calendar is outside the configured allowlist")
        cp = self._checkpoint(request.checkpoint)
        if cp is None:
            cp = CalendarCheckpoint(1, self._scope(self.connection), "collection", full_page=True)
        if cp.mode == "expand":
            return self._expand(cp)
        return self._collection(cp)

    def _call(self, fn: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            value = fn(*args, **kwargs)
        except SyncTokenExpiredError:
            raise
        except AuthorizationError as exc:
            raise AuthorizationAdapterError("Calendar authorization is unavailable") from exc
        except RetryableError as exc:
            raise RetryableAdapterError("Calendar read can be retried") from exc
        except CalendarClientError as exc:
            raise CalendarProtocolError(f"calendar_{exc.code}") from exc
        if not isinstance(value, dict):
            raise CalendarProtocolError("response_not_object")
        return value

    def _collection(self, cp: CalendarCheckpoint) -> PollBatch | CursorExpired:
        try:
            page = self._call(self.client.list_events, self.calendar_id, sync_token=cp.sync_token,
                page_token=cp.page_token, page_size=self.page_size, show_deleted=True, single_events=False)
        except SyncTokenExpiredError:
            if cp.sync_token is None:
                raise
            return CursorExpired(connection_id=self.connection.connection_id, expired_checkpoint=cp.sync_token, reason="google_calendar_sync_token_expired")
        events, next_page = self._events(page)
        next_sync = page.get("nextSyncToken")
        if next_page is not None and next_page == cp.page_token:
            raise CalendarProtocolError("collection_page_token_stalled")
        if next_page is None and (not isinstance(next_sync, str) or not next_sync):
            raise CalendarProtocolError("sync_token_missing")
        masters = tuple(e for e in events if isinstance(e.get("recurrence"), list) and e.get("recurrence"))
        direct = [e for e in events if e not in masters and self._eligible(e)]
        items = self._map_many(direct)
        if masters:
            expansion = CalendarCheckpoint(1, cp.scope, "expand", cp.sync_token, cp.page_token,
                next_sync if next_page is None else None, next_page, masters, 0, None, next_page is None)
            return self._expand(expansion, initial_items=items)
        if next_page is not None:
            next_cp = CalendarCheckpoint(1, cp.scope, "collection", cp.sync_token, next_page)
            more = True
        else:
            next_cp = CalendarCheckpoint(1, cp.scope, "collection", next_sync)
            more = False
        return self._batch(items, next_cp, more)

    def _expand(self, cp: CalendarCheckpoint, initial_items: list[SourceInput] | None = None) -> PollBatch:
        items = list(initial_items or [])
        calls = 0
        index, instance_token = cp.master_index, cp.instance_token
        while index < len(cp.masters) and calls < self.expansion_pages_per_poll:
            master = cp.masters[index]
            event_id = master.get("id")
            if not isinstance(event_id, str) or not event_id:
                raise CalendarProtocolError("series_master_id_missing")
            page = self._call(self.client.list_instances, self.calendar_id, event_id,
                time_min=self.time_min.isoformat(), time_max=self.time_max.isoformat(),
                page_token=instance_token, page_size=self.page_size)
            occurrences, next_token = self._events(page)
            items.extend(self._map_many([e for e in occurrences if self._eligible(e)]))
            calls += 1
            if next_token is not None:
                if next_token == instance_token:
                    raise CalendarProtocolError("instance_page_token_stalled")
                instance_token = next_token
                break
            index += 1
            instance_token = None
        if index < len(cp.masters):
            next_cp = CalendarCheckpoint(1, cp.scope, "expand", cp.sync_token, cp.page_token,
                cp.pending_token, cp.pending_page, cp.masters, index, instance_token, cp.full_page)
            return self._batch(items, next_cp, True)
        if cp.full_page:
            # Only now may the collection page's sync token advance.
            next_cp = CalendarCheckpoint(1, cp.scope, "collection", cp.pending_token)
            more = False
        else:
            next_cp = CalendarCheckpoint(1, cp.scope, "collection", cp.sync_token, cp.pending_page)
            more = True
        return self._batch(items, next_cp, more)

    def _eligible(self, event: dict[str, Any]) -> bool:
        if event.get("status") == "cancelled":
            return True
        start, end = event.get("start"), event.get("end")
        if not isinstance(start, dict) or not isinstance(end, dict):
            return False
        if isinstance(start.get("date"), str):
            try:
                event_start = datetime.fromisoformat(start["date"]).replace(tzinfo=UTC)
                event_end = datetime.fromisoformat(end["date"]).replace(tzinfo=UTC)
                return event_start < self.time_max.astimezone(UTC) and event_end > self.time_min.astimezone(UTC)
            except (ValueError, TypeError):
                return False
        try:
            event_start = datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00"))
            event_end = datetime.fromisoformat(end["dateTime"].replace("Z", "+00:00"))
            if event_start.tzinfo is None or event_end.tzinfo is None:
                return False
            return event_start < self.time_max and event_end > self.time_min
        except (KeyError, ValueError, TypeError):
            return False

    @staticmethod
    def _events(page: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
        events = page.get("items", [])
        if not isinstance(events, list) or any(not isinstance(e, dict) for e in events):
            raise CalendarProtocolError("events_malformed")
        token = page.get("nextPageToken")
        if token is not None and (not isinstance(token, str) or not token):
            raise CalendarProtocolError("next_page_token_malformed")
        return events, token

    def _map_many(self, events: list[dict[str, Any]]) -> list[SourceInput]:
        result = []
        for event in events:
            try:
                source = map_event(event, calendar_id=self.calendar_id, connection_id=self.connection.connection_id, clock=self.clock)
            except (MalformedEvent, ValidationError) as exc:
                raise CalendarProtocolError("event_metadata_invalid") from exc
            if source is not None:
                result.append(source)
        return result

    def _batch(self, items: list[SourceInput], cp: CalendarCheckpoint, more: bool) -> PollBatch:
        return PollBatch(batch=AdapterBatch(connection_id=self.connection.connection_id, items=items),
                         proposed_checkpoint=_encode(cp), has_more=more)
