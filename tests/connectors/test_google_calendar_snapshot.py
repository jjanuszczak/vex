from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime

import pytest

from vex.connectors.google_calendar import (GwsCliCalendarClient, GwsCliSnapshotAdapter,
    CalendarClientError, RetryableError, SnapshotProtocolError, decode_snapshot_checkpoint)
from vex.source_contract import ConnectionConfig, PollRequest


NOW = datetime(2026, 12, 11, 7, 0, tzinfo=UTC)


def event(event_id="event-a", updated="2026-12-10T00:00:00Z", **extra):
    return {"id": event_id, "status": "confirmed", "updated": updated,
            "start": {"dateTime": "2026-12-15T09:00:00+08:00"},
            "end": {"dateTime": "2026-12-15T10:00:00+08:00"}, **extra}


class FakeGws:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []

    def list_events_snapshot(self, calendar_id, **kwargs):
        self.calls.append((calendar_id, kwargs.copy()))
        return self.pages.pop(0)

    def get_event(self, calendar_id, event_id):
        from vex.connectors.google_calendar import CalendarClientError
        raise CalendarClientError("event_not_found")


def make_adapter(client):
    connection = ConnectionConfig(vault_id="vault", provider="google_calendar",
        connection_id="conn_calendar_a", collection_ref="calendar-a")
    return GwsCliSnapshotAdapter(client, connection, calendar_ids={"calendar-a", "calendar-b"},
        policy_version="policy-1", time_zone="Asia/Manila", days_back=7, days_forward=90,
        clock=lambda: NOW, page_size=10)


def poll(adapter, checkpoint=None):
    return adapter.poll(PollRequest(connection=adapter.connection, checkpoint=checkpoint))


def test_snapshot_paginates_with_frozen_window_and_promotes_only_after_last_page():
    client = FakeGws([{"events": [event()], "nextPageToken": "page-2"},
                      {"events": [event("event-b", recurringEventId="series-b",
                          originalStartTime={"dateTime": "2026-12-15T09:00:00+08:00"})]}])
    adapter = make_adapter(client)
    first = poll(adapter)
    assert first.has_more and len(first.batch.items) == 1
    first_state = decode_snapshot_checkpoint(first.proposed_checkpoint)
    assert first_state["mode"] == "scan" and first_state["snapshot_size"] == 0
    second = poll(adapter, first.proposed_checkpoint)
    assert not second.has_more and len(second.batch.items) == 1
    second_state = decode_snapshot_checkpoint(second.proposed_checkpoint)
    assert second_state["mode"] == "idle" and second_state["snapshot_size"] == 2
    assert client.calls[0][1]["start_time"] == client.calls[1][1]["start_time"]
    assert client.calls[0][1]["end_time"] == client.calls[1][1]["end_time"]
    assert client.calls[1][1]["page_token"] == "page-2"


def test_unchanged_snapshot_emits_no_duplicate_inputs_then_changed_revision_emits():
    client = FakeGws([{"events": [event()]}, {"events": [event()]},
                      {"events": [event(updated="2026-12-11T06:00:00Z")] }])
    adapter = make_adapter(client)
    first = poll(adapter)
    second = poll(adapter, first.proposed_checkpoint)
    assert len(first.batch.items) == 1
    assert second.batch.items == []
    third = poll(adapter, second.proposed_checkpoint)
    assert len(third.batch.items) == 1
    assert third.batch.items[0].origin.source_updated_at.isoformat() == "2026-12-11T06:00:00+00:00"


def test_absence_is_recorded_as_candidate_not_emitted_as_delete():
    client = FakeGws([{"events": [event()]}, {"events": []}])
    adapter = make_adapter(client)
    first = poll(adapter)
    second = poll(adapter, first.proposed_checkpoint)
    assert second.batch.items == []
    assert adapter.last_missing_candidates == ("calendar-a::event-a",)
    assert decode_snapshot_checkpoint(second.proposed_checkpoint)["missing_candidates"] == 1


def test_out_of_window_aged_event_is_not_a_deletion_candidate():
    old = event()
    old["start"] = {"dateTime": "2025-01-01T09:00:00+08:00"}
    old["end"] = {"dateTime": "2025-01-01T10:00:00+08:00"}
    client = FakeGws([{"events": [old]}, {"events": []}])
    adapter = make_adapter(client)
    first = poll(adapter)
    second = poll(adapter, first.proposed_checkpoint)
    assert adapter.last_missing_candidates == ()
    assert decode_snapshot_checkpoint(second.proposed_checkpoint)["missing_candidates"] == 0


def test_malformed_page_does_not_advance_checkpoint():
    client = FakeGws([{"events": [event()], "nextPageToken": "p2"}, {"events": "bad"}])
    adapter = make_adapter(client)
    first = poll(adapter)
    with pytest.raises(SnapshotProtocolError, match="events_malformed"):
        poll(adapter, first.proposed_checkpoint)


def test_gwscli_client_uses_fixed_read_action_and_normalizes_page_shape():
    seen = []
    def runner(args, **kwargs):
        seen.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0,
            json.dumps({"events": [event()], "nextPageToken": "n"}), "")
    client = GwsCliCalendarClient("/usr/local/bin/gwscli", runner=runner)
    response = client.list_events_snapshot("calendar-a", start_time="2026-12-04T15:00:00",
        end_time="2027-03-11T15:00:00", time_zone="Asia/Manila", page_token="p",
        page_size=25)
    assert response["nextPageToken"] == "n"
    args = seen[0][0]
    assert args[1:3] == ["calendar", "list_events"]
    assert "--pageToken" in args and "--pageSize" in args
    assert "create_event" not in args and "delete_event" not in args


def test_gwscli_dlp_failure_is_sanitized():
    def runner(args, **kwargs):
        return subprocess.CompletedProcess(args, 1,
            json.dumps({"isError": True, "content": [{"text": "DLP denied private event title"}]}), "")
    client = GwsCliCalendarClient("/usr/local/bin/gwscli", runner=runner)
    from vex.connectors.google_calendar import CalendarClientError
    with pytest.raises(CalendarClientError) as exc:
        client.list_events_snapshot("calendar-a", start_time="s", end_time="e",
            time_zone="UTC", page_token=None, page_size=10)
    assert exc.value.code == "provider_policy_blocked"
    assert "private event title" not in str(exc.value)


@pytest.mark.parametrize(("payload", "exit_code", "error_type", "code"), [
    ({"error": {"code": 403, "message": "permission denied by DLP"}}, 0,
     CalendarClientError, "provider_policy_blocked"),
    ({"isError": True, "content": [{"text": 123}, {"text": "confirmation required"}]}, 0,
     CalendarClientError, "interactive_confirmation_required"),
    ({"error": {"code": 429}}, 1, RetryableError, "provider_temporarily_unavailable"),
    ({"events": [], "accessRole": "freeBusyReader"}, 0,
     CalendarClientError, "calendar_event_access_unavailable"),
    ({}, 0, CalendarClientError, "events_malformed"),
])
def test_gwscli_failure_never_becomes_empty_page(payload, exit_code, error_type, code):
    def runner(args, **kwargs):
        return subprocess.CompletedProcess(args, exit_code, json.dumps(payload), "")

    client = GwsCliCalendarClient("/usr/local/bin/gwscli", runner=runner)
    with pytest.raises(error_type) as exc:
        client.list_events_snapshot("calendar-a", start_time="2026-12-04T15:00:00",
            end_time="2026-12-18T15:00:00", time_zone="Asia/Manila", page_token=None,
            page_size=10)
    assert exc.value.code == code


def test_gwscli_targeted_lookup_rejects_a_different_event():
    def runner(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, json.dumps(event("other")), "")

    client = GwsCliCalendarClient("/usr/local/bin/gwscli", runner=runner)
    with pytest.raises(CalendarClientError) as exc:
        client.get_event("calendar-a", "event-a")
    assert exc.value.code == "event_identity_mismatch"


def test_explicit_cancellation_replays_once_without_missing_candidate():
    lineage = {"recurringEventId": "series-a",
               "originalStartTime": {"dateTime": "2026-12-15T09:00:00+08:00"}}
    cancellation = {"id": "event-a", "status": "cancelled", **lineage}
    adapter = make_adapter(FakeGws([{"events": [event(**lineage)]}, {"events": [cancellation]},
                                  {"events": [cancellation]}, {"events": []}]))
    first = poll(adapter)
    second = poll(adapter, first.proposed_checkpoint)
    assert [item.details.status for item in second.batch.items] == ["cancelled"]
    assert adapter.last_missing_candidates == ()
    third = poll(adapter, second.proposed_checkpoint)
    assert third.batch.items == []
    fourth = poll(adapter, third.proposed_checkpoint)
    assert fourth.batch.items == []
    assert adapter.last_missing_candidates == ()
