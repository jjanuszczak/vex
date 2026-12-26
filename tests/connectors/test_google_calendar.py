from __future__ import annotations

import base64
import json
from datetime import UTC, datetime

import pytest

from vex.connectors.google_calendar import CalendarAdapter, CalendarProtocolError, SyncTokenExpiredError, RetryableError
from vex.connectors.google_calendar.mapper import MalformedEvent, map_event
from vex.source_contract import ConnectionConfig, PollRequest


NOW = datetime(2026, 12, 11, 12, tzinfo=UTC)


def timed(event_id: str, start: str = "2026-12-12T10:00:00+08:00", **extra):
    return {"id": event_id, "etag": '"rev1"', "updated": "2026-12-01T00:00:00Z",
            "start": {"dateTime": start}, "end": {"dateTime": "2026-12-12T11:00:00+08:00"},
            "status": "confirmed", **extra}


class FakeCalendar:
    def __init__(self):
        self.pages = []
        self.instance_pages = {}
        self.list_calls = []
        self.fail = False
        self.expired = False
        self.retry = False

    def list_events(self, calendar_id, **kwargs):
        self.list_calls.append((calendar_id, kwargs))
        if self.fail:
            raise RuntimeError("bad page")
        if self.expired:
            raise SyncTokenExpiredError("410")
        if self.retry:
            raise RetryableError("429")
        return self.pages.pop(0)

    def list_instances(self, calendar_id, event_id, **kwargs):
        key = (calendar_id, event_id, kwargs["page_token"])
        return self.instance_pages[key].pop(0)

    def get_event(self, calendar_id, event_id):
        raise AssertionError("unexpected targeted read")


def adapter(client, calendar="cal-A"):
    conn = ConnectionConfig(vault_id="v", provider="google_calendar", connection_id="conn_" + calendar,
                            collection_ref=calendar)
    return CalendarAdapter(client, conn, calendar_ids={"cal-A", "cal-B"}, policy_version="p1",
                           time_min=datetime(2026, 12, 1, tzinfo=UTC), time_max=datetime(2027, 1, 1, tzinfo=UTC),
                           clock=lambda: NOW, page_size=2)


def poll(ad, checkpoint=None):
    return ad.poll(PollRequest(connection=ad.connection, checkpoint=checkpoint))


def test_maps_timed_all_day_and_scoped_overlap():
    e = timed("same", organizer={"email": "private@example.invalid"})
    a = map_event(e, calendar_id="cal-A", connection_id="c", captured_at=NOW)
    b = map_event(e, calendar_id="cal-B", connection_id="c", captured_at=NOW)
    assert a.origin.object_id != b.origin.object_id
    assert a.details.organizer is None
    assert a.details.attendees == []
    assert a.details.starts_at.utcoffset().total_seconds() == 8 * 3600
    allday = map_event({"id": "d", "start": {"date": "2026-12-11"},
                        "end": {"date": "2026-12-12"}}, calendar_id="cal-A", connection_id="c", captured_at=NOW)
    assert allday.details.ends_at.isoformat() == "2026-12-12"
    assert allday.details.all_day is True


def test_summary_is_captured_as_title_metadata():
    mapped = map_event(timed("evt", summary="  Weekly sync  "), calendar_id="cal-A", connection_id="c", captured_at=NOW)
    assert mapped.details.summary == "Weekly sync"
    missing = map_event(timed("evt2"), calendar_id="cal-A", connection_id="c", captured_at=NOW)
    assert missing.details.summary is None
    blank = map_event(timed("evt3", summary="   "), calendar_id="cal-A", connection_id="c", captured_at=NOW)
    assert blank.details.summary is None
    long = map_event(timed("evt4", summary="x" * 600), calendar_id="cal-A", connection_id="c", captured_at=NOW)
    assert long.details.summary == "x" * 500
    cancelled = map_event({"id": "evt5", "status": "cancelled", "summary": "Cancelled sync",
                           "originalStartTime": {"dateTime": "2026-12-12T10:00:00+08:00"},
                           "recurringEventId": "series-1"}, calendar_id="cal-A", connection_id="c", captured_at=NOW)
    assert cancelled.details.summary == "Cancelled sync"
    with pytest.raises(MalformedEvent):
        map_event(timed("evt6", summary=42), calendar_id="cal-A", connection_id="c", captured_at=NOW)


def test_recurring_expansion_delays_sync_token_and_paginates():
    client = FakeCalendar()
    master = {"id": "series", "recurrence": ["RRULE:FREQ=DAILY"]}
    client.pages = [{"items": [timed("one"), master], "nextPageToken": "collection-2"},
                    {"items": [timed("two")], "nextSyncToken": "sync-final"}]
    client.instance_pages[("cal-A", "series", None)] = [{"items": [timed("instance", recurringEventId="series",
        originalStartTime={"dateTime": "2026-12-12T10:00:00+08:00"})], "nextPageToken": "i2"}]
    client.instance_pages[("cal-A", "series", "i2")] = [{"items": [timed("instance-2", recurringEventId="series",
        originalStartTime={"dateTime": "2026-12-13T10:00:00+08:00"})]}]
    ad = adapter(client)
    first = poll(ad)
    assert first.has_more and len(first.batch.items) == 2
    second = poll(ad, first.proposed_checkpoint)
    assert second.has_more and len(second.batch.items) == 1
    state = json.loads(base64.urlsafe_b64decode(second.proposed_checkpoint + "=" * (-len(second.proposed_checkpoint) % 4)))
    assert state["sync_token"] is None
    third = poll(ad, second.proposed_checkpoint)
    assert not third.has_more and len(third.batch.items) == 1
    state = json.loads(base64.urlsafe_b64decode(third.proposed_checkpoint + "=" * (-len(third.proposed_checkpoint) % 4)))
    assert state["sync_token"] == "sync-final"
    assert client.list_calls[0][1]["single_events"] is False
    assert client.list_calls[0][1]["show_deleted"] is True


def test_moved_occurrence_cancel_keeps_original_lineage_and_is_sparse():
    event = {"id": "move", "status": "cancelled", "recurringEventId": "s",
             "originalStartTime": {"dateTime": "2026-12-12T10:00:00+08:00"}}
    source = map_event(event, calendar_id="cal-A", connection_id="c", captured_at=NOW)
    assert source.details.status == "cancelled"
    assert "2026-12-12T10:00:00+08:00" in source.details.occurrence_ref
    assert source.details.starts_at is None


def test_two_calendars_keep_separate_progress_and_allowlist_is_checked_first():
    client = FakeCalendar()
    client.pages = [{"items": [], "nextSyncToken": "token-A"}, {"items": [], "nextSyncToken": "token-B"}]
    a, b = adapter(client), adapter(client, "cal-B")
    token_a = poll(a).proposed_checkpoint
    token_b = poll(b).proposed_checkpoint
    assert token_a != token_b
    def read(token):
        return json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
    assert read(token_a)["sync_token"] == "token-A" and read(token_b)["sync_token"] == "token-B"
    outside = ConnectionConfig(vault_id="v", provider="google_calendar", connection_id="bad", collection_ref="cal-X")
    with pytest.raises(ValueError, match="explicitly selected calendar ID"):
        CalendarAdapter(client, outside, calendar_ids={"cal-A"}, policy_version="p1",
            time_min=datetime(2026, 12, 1, tzinfo=UTC), time_max=datetime(2027, 1, 1, tzinfo=UTC))
    assert len(client.list_calls) == 2


def test_bad_middle_page_does_not_propose_progress():
    client = FakeCalendar()
    client.pages = [{"items": [timed("one")], "nextPageToken": "p2"}, {"items": "bad"}]
    ad = adapter(client)
    first = poll(ad)
    with pytest.raises(CalendarProtocolError, match="events_malformed"):
        poll(ad, first.proposed_checkpoint)


def test_time_without_offset_is_rejected():
    from vex.connectors.google_calendar.mapper import MalformedEvent
    with pytest.raises(MalformedEvent, match="offset_missing"):
        map_event(timed("x", "2026-12-12T10:00:00"), calendar_id="c", connection_id="x", captured_at=NOW)


def test_expired_token_and_retryable_read_are_typed():
    from vex.source_contract import CursorExpired, RetryableAdapterError
    client = FakeCalendar()
    client.pages = [{"items": [], "nextSyncToken": "saved"}]
    ad = adapter(client)
    saved = poll(ad)
    client.expired = True
    assert isinstance(poll(ad, saved.proposed_checkpoint), CursorExpired)
    client.expired = False
    client.retry = True
    with pytest.raises(RetryableAdapterError):
        poll(ad, saved.proposed_checkpoint)
