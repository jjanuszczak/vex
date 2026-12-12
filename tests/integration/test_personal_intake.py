"""Credential-free G02 path from provider adapters through cited retrieval."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from vex.connectors.gmail import GmailAdapter
from vex.connectors.google_calendar import GwsCliCalendarClient, GwsCliSnapshotAdapter, SnapshotProtocolError
from vex.intake import IntakeService, PolicyRule
from vex.search import search
from vex.source_contract import ConnectionConfig, PollRequest
from vex.vault import initialize_vault, load_snapshot

ROOT = Path(__file__).parents[2]
NOW = datetime(2026, 12, 11, 12, tzinfo=UTC)


class FakeGmail:
    def __init__(self, received: dict, sent: dict):
        self.pages = [
            {"messages": [{"id": received["id"]}], "nextPageToken": "page-2"},
            {"messages": [{"id": sent["id"]}]},
        ]
        self.messages = {received["id"]: received, sent["id"]: sent}

    def list_messages(self, *, query, page_token, page_size):
        return self.pages.pop(0)

    def get_message(self, message_id):
        return self.messages[message_id]


class FakeCalendar:
    def __init__(self, event):
        self.pages = [
            {"events": [], "nextPageToken": "page-2"},
            {"isError": True, "content": [{"text": "DLP rejected private-calendar-canary"}]},
            {"events": [event]},
        ]
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        return subprocess.CompletedProcess(args, 0, json.dumps(self.pages.pop(0)), "")


def _fixture(path: str) -> dict:
    return json.loads((ROOT / path).read_text())


def test_personal_intake_polls_and_publishes_bounded_sources(tmp_path: Path, monkeypatch):
    """Pages commit through intake; retries remain idempotent and sources searchable."""
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "search"))
    vault = initialize_vault(tmp_path / "vault", "vault_g02_pilot")
    state = tmp_path / "state"
    intake = IntakeService(vault, state_path=state / "intake.sqlite3")
    gmail_config = ConnectionConfig(vault_id=vault.vault_id, provider="gmail",
                                   connection_id="conn_g02_mail", account_ref="pilot@example.test")
    calendar_config = ConnectionConfig(vault_id=vault.vault_id, provider="google_calendar",
                                       connection_id="conn_g02_calendar", collection_ref="cal-A")
    for config, kinds in ((gmail_config, {"email_message"}),
                          (calendar_config, {"calendar_event"})):
        intake.configure(config, PolicyRule(vault_id=vault.vault_id, provider=config.provider,
            connection_id=config.connection_id, source_kinds=frozenset(kinds), owner_id="owner_local",
            version="g02-fixture-v1", confirm_audience=True))

    received = _fixture("tests/fixtures/connectors/gmail/received-message.json")
    sent = _fixture("tests/fixtures/connectors/gmail/sent-message.json")
    gmail = GmailAdapter(FakeGmail(received, sent), gmail_config, policy_version="g02-fixture-v1",
                         clock=lambda: NOW, lookback_days=30, page_size=1)
    checkpoint = None
    for page in range(2):
        polled = gmail.poll(PollRequest(connection=gmail_config, checkpoint=checkpoint))
        intake.accept_batch(gmail_config.connection_id, polled.batch,
                            expected_checkpoint=checkpoint,
                            next_checkpoint=polled.proposed_checkpoint)
        while intake.process_next():
            pass
        checkpoint = polled.proposed_checkpoint
    assert checkpoint

    event = {"id": "g02-event", "etag": '"r1"', "updated": "2026-12-10T00:00:00Z",
             "summary": "G02 synthetic review", "start": {"dateTime": "2026-12-12T10:00:00+08:00"},
             "end": {"dateTime": "2026-12-12T11:00:00+08:00"}, "status": "confirmed"}
    runner = FakeCalendar(event)
    client = GwsCliCalendarClient("/usr/local/bin/gwscli", runner=runner)
    calendar = GwsCliSnapshotAdapter(client, calendar_config, calendar_ids={"cal-A"},
        policy_version="g02-fixture-v1", time_zone="Asia/Manila",
        clock=lambda: NOW, page_size=1)
    assert intake.run_poll(calendar, page_budget=1)["accepted"] == 0
    with pytest.raises(SnapshotProtocolError, match="provider_policy_blocked") as exc:
        intake.run_poll(calendar, page_budget=1)
    assert "private-calendar-canary" not in str(exc.value)
    resumed = IntakeService(vault, state_path=state / "intake.sqlite3")
    assert resumed.run_poll(calendar, page_budget=1)["accepted"] == 1
    assert runner.calls[1] == runner.calls[2] == [*runner.calls[0], "--pageToken", "page-2"]
    while resumed.process_next():
        pass

    snapshot = load_snapshot(vault)
    sources = [doc for doc in snapshot.documents.values() if doc.source_fields]
    assert len(sources) == 3
    assert {doc.source_fields.source_kind for doc in sources} == {"email_message", "calendar_event"}
    assert all(doc.source_fields.origin.connection_id in {"conn_g02_mail", "conn_g02_calendar"}
               for doc in sources)
    assert intake.status()["counts"].get("processed") == 3
    calendar_source = next(doc for doc in sources if doc.source_fields.source_kind == "calendar_event")
    hit = next(result for result in search(vault, calendar_source.id).results
               if result.record_id == calendar_source.id)
    assert hit.citation.revision == calendar_source.revision
    assert not search(vault, "private-calendar-canary").results
