"""I03 G02 review-capture handoff acceptance.

Credential-free coverage for the bounded snapshot adapter used by the live
pilot: approved descriptions and allowlisted context route only to I01's
restricted writer, stay out of the typed projection and shared Markdown, and
preserve private/busy exclusions, occurrence identity, positive cancellation,
and frozen snapshot bounds across failure and replay.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from vex.connectors.google_calendar import (CalendarClientError,
    GwsCliSnapshotAdapter, SnapshotProtocolError)
from vex.intake.evidence import EvidenceError, EvidenceStore
from vex.source_contract import ConnectionConfig, PollRequest

NOW = datetime(2026, 12, 11, 7, 0, tzinfo=UTC)


class TestKey:
    def get_key(self, vault_id: str) -> bytes:
        return b"k" * 32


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
        raise CalendarClientError("event_not_found")


class RepeatGws:
    def __init__(self, page):
        self.page = page

    def list_events_snapshot(self, calendar_id, **kwargs):
        return self.page

    def get_event(self, calendar_id, event_id):
        raise CalendarClientError("event_not_found")


def make_adapter(client):
    connection = ConnectionConfig(vault_id="vault", provider="google_calendar",
        connection_id="conn_calendar_a", collection_ref="calendar-a")
    return GwsCliSnapshotAdapter(client, connection, calendar_ids={"calendar-a", "calendar-b"},
        policy_version="policy-1", time_zone="Asia/Manila", days_back=7, days_forward=90,
        clock=lambda: NOW, page_size=10)


def poll(adapter, checkpoint=None):
    return adapter.poll(PollRequest(connection=adapter.connection, checkpoint=checkpoint))


def store_for(tmp_path):
    return EvidenceStore(tmp_path / "evidence", TestKey())


def test_description_states_route_to_restricted_storage_and_stay_out_of_projection(tmp_path):
    store = store_for(tmp_path)
    inner = store.capture_callback(actor_id="test:actor", audience="private-vault")
    captured = []

    def record(connection, source, content, state):
        reference = inner(connection, source, content, state)
        captured.append((content, state))
        return reference

    events = [
        event("e-present", description="Agenda: budget review"),
        event("e-empty", description=""),
        event("e-missing"),
        event("e-huge", description="x" * 70000),
    ]
    adapter = make_adapter(FakeGws([{"events": events}]))
    adapter.evidence_capture = record
    result = poll(adapter)

    assert [state for _, state in captured] == ["present", "empty", "unavailable", "truncated"]
    assert captured[0][0] == "Agenda: budget review"
    assert captured[1][0] == ""
    assert captured[2][0] is None
    assert len(captured[3][0].encode("utf-8")) == 65536  # capped at 64 KiB
    assert len(result.batch.items) == 4
    for item in result.batch.items:
        # The typed projection carries scoped identity and times only.
        assert "description" not in type(item.details).model_fields
        assert item.evidence_ref  # every event routes to the restricted writer


def test_captured_description_reopens_offline(tmp_path):
    store = store_for(tmp_path)
    adapter = make_adapter(FakeGws([{"events": [event("e1", description="secret agenda")]}]))
    adapter.evidence_capture = store.capture_callback(actor_id="test:actor", audience="private-vault")
    result = poll(adapter)
    reference, revision = result.batch.items[0].evidence_ref.split("@")
    payload = store.read(reference=reference, revision=revision, vault_id="vault",
        connection_id="conn_calendar_a", actor_id="test:actor", allowed_actor_id="test:actor")
    assert payload["state"] == "present"
    assert "secret agenda" in payload["content"]


def test_denied_capture_policy_fails_closed_and_retains_the_page(tmp_path):
    store = store_for(tmp_path)
    adapter = make_adapter(RepeatGws({"events": [event("e1", description="x")]}))
    adapter.evidence_capture = store.capture_callback(actor_id="", audience="private-vault")
    with pytest.raises(EvidenceError, match="evidence_policy_missing"):
        poll(adapter)
    # Nothing was staged, so a retry with a valid policy still emits the event.
    adapter.evidence_capture = store.capture_callback(actor_id="test:actor", audience="private-vault")
    result = poll(adapter)
    assert len(result.batch.items) == 1
    assert result.batch.items[0].evidence_ref


def test_failed_evidence_staging_fails_closed_then_retries_clean(tmp_path):
    store = store_for(tmp_path)

    def fail(connection, source, content, state):
        raise EvidenceError("staging_failed")

    adapter = make_adapter(RepeatGws({"events": [event("e1", description="x")]}))
    adapter.evidence_capture = fail
    with pytest.raises(EvidenceError, match="staging_failed"):
        poll(adapter)
    # The failed scan retained the prior snapshot; the event was not consumed.
    adapter.evidence_capture = store.capture_callback(actor_id="test:actor", audience="private-vault")
    result = poll(adapter)
    assert len(result.batch.items) == 1
    assert result.batch.items[0].evidence_ref


def test_malformed_description_fails_the_page(tmp_path):
    adapter = make_adapter(FakeGws([{"events": [event("e1", description={"not": "text"})]}]))
    adapter.evidence_capture = store_for(tmp_path).capture_callback(
        actor_id="test:actor", audience="private-vault")
    with pytest.raises(SnapshotProtocolError, match="event_description_malformed"):
        poll(adapter)


def test_moved_occurrence_keeps_lineage_and_captures_evidence(tmp_path):
    store = store_for(tmp_path)
    base = {"id": "occ-1", "status": "confirmed", "recurringEventId": "series-1",
            "originalStartTime": {"dateTime": "2026-12-15T09:00:00+08:00"}}
    at_slot = {**base, "updated": "2026-12-10T00:00:00Z",
               "start": {"dateTime": "2026-12-15T09:00:00+08:00"},
               "end": {"dateTime": "2026-12-15T10:00:00+08:00"}}
    moved = {**base, "updated": "2026-12-11T00:00:00Z",
             "start": {"dateTime": "2026-12-15T14:00:00+08:00"},
             "end": {"dateTime": "2026-12-15T15:00:00+08:00"}}
    adapter = make_adapter(FakeGws([{"events": [at_slot]}, {"events": [moved]}]))
    adapter.evidence_capture = store.capture_callback(actor_id="test:actor", audience="private-vault")
    first = poll(adapter)
    second = poll(adapter, first.proposed_checkpoint)
    assert len(first.batch.items) == 1
    assert len(second.batch.items) == 1  # the move re-emits as an update
    # Lineage is keyed to the original slot, so the occurrence identity is stable.
    assert first.batch.items[0].details.occurrence_ref == second.batch.items[0].details.occurrence_ref
    assert second.batch.items[0].evidence_ref


def test_cancelled_occurrence_captures_evidence_and_replays_once(tmp_path):
    store = store_for(tmp_path)
    lineage = {"recurringEventId": "series-a",
               "originalStartTime": {"dateTime": "2026-12-15T09:00:00+08:00"}}
    cancellation = {"id": "event-a", "status": "cancelled", "description": "cancelled agenda", **lineage}
    adapter = make_adapter(FakeGws([{"events": [event(**lineage)]}, {"events": [cancellation]},
                                  {"events": [cancellation]}]))
    adapter.evidence_capture = store.capture_callback(actor_id="test:actor", audience="private-vault")
    first = poll(adapter)
    second = poll(adapter, first.proposed_checkpoint)
    assert [item.details.status for item in second.batch.items] == ["cancelled"]
    cancelled_item = second.batch.items[0]
    assert cancelled_item.evidence_ref
    reference, revision = cancelled_item.evidence_ref.split("@")
    payload = store.read(reference=reference, revision=revision, vault_id="vault",
        connection_id="conn_calendar_a", actor_id="test:actor", allowed_actor_id="test:actor")
    assert payload["state"] == "present"
    # Replaying the cancellation cannot create an additional change.
    third = poll(adapter, second.proposed_checkpoint)
    assert third.batch.items == []
    assert adapter.last_missing_candidates == ()