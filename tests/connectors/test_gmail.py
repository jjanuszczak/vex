from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from vex.connectors.gmail import (
    AuthorizationError,
    GmailAdapter,
    GmailCheckpoint,
    GmailClientError,
    GmailProtocolError,
    GwsCliGmailClient,
    RetryableError,
)
from vex.connectors.gmail.extractor import LocalGmailActionExtractor
from vex.intake import IntakeService, PolicyRule
from vex.source_contract import (
    AdapterCapabilities,
    AdapterDescriptor,
    AuthorizationAdapterError,
    ConnectionConfig,
    PollRequest,
    RetryableAdapterError,
)
from vex.vault import initialize_vault, load_snapshot

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests/fixtures/connectors/gmail"
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


class FakeGmailClient:
    def __init__(self) -> None:
        self.message_pages: list[dict[str, Any] | Exception] = []
        self.messages: dict[str, dict[str, Any]] = {}
        self.last_query: str | None = None
        self.calls: list[tuple[str, Any]] = []

    def list_messages(self, *, query: str, page_token: str | None, page_size: int) -> dict[str, Any]:
        self.calls.append(("list", page_token))
        self.last_query = query
        result = self.message_pages.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def get_message(self, message_id: str) -> dict[str, Any]:
        self.calls.append(("get", message_id))
        return self.messages[message_id]


def config() -> ConnectionConfig:
    return ConnectionConfig(
        vault_id="vault_gmail_test",
        provider="gmail",
        connection_id="conn_pilot_mail",
        account_ref="pilot@example.test",
    )


def adapter(client: FakeGmailClient, *, clock: Any = None, **kwargs: Any) -> GmailAdapter:
    return GmailAdapter(
        client,
        config(),
        policy_version="capture-v2",
        clock=clock or (lambda: NOW),
        **kwargs,
    )


def ready_checkpoint(gmail: GmailAdapter, watermark: int) -> str:
    return gmail._encode(GmailCheckpoint(2, gmail._scope(config()), "ready", watermark))


def test_descriptor_declares_timestamp_polling_without_change_feed_claims() -> None:
    descriptor = adapter(FakeGmailClient()).descriptor
    assert descriptor == AdapterDescriptor(
        provider="gmail",
        source_kinds=["email_message"],
        capabilities=AdapterCapabilities(
            polling=True, backfill=True, edits=False, deletions=False
        ),
    )


def test_bootstrap_freezes_unix_window_pages_and_deduplicates_ids() -> None:
    client = FakeGmailClient()
    received = fixture("received-message.json")
    client.messages[received["id"]] = received
    client.message_pages = [
        {"messages": [{"id": received["id"]}, {"id": received["id"]}], "nextPageToken": "page-2"},
        {"messages": [], "resultSizeEstimate": 0},
    ]
    gmail = adapter(client, lookback_days=30, page_size=2)
    first = gmail.poll(PollRequest(connection=config()))
    assert len(first.batch.items) == 1
    assert first.has_more
    expected_after = int((NOW - timedelta(days=30)).timestamp())
    expected_before = int(NOW.timestamp())
    expected_query = f"after:{expected_after} before:{expected_before} -in:drafts"
    assert client.last_query == expected_query

    first_checkpoint = gmail._checkpoint(first.proposed_checkpoint, config())
    assert first_checkpoint and first_checkpoint.state == "window"
    assert first_checkpoint.window_after == expected_after
    assert first_checkpoint.window_before == expected_before
    second = gmail.poll(PollRequest(connection=config(), checkpoint=first.proposed_checkpoint))
    assert not second.has_more
    assert client.last_query == expected_query
    ready = gmail._checkpoint(second.proposed_checkpoint, config())
    assert ready and ready.state == "ready" and ready.watermark == expected_before
    assert [call for call in client.calls if call[0] == "get"] == [("get", received["id"])]


def test_incremental_poll_rewinds_overlap_and_freezes_current_upper_bound() -> None:
    client = FakeGmailClient()
    current = NOW + timedelta(minutes=12)
    def clock() -> datetime:
        return current
    gmail = adapter(client, clock=clock, overlap_seconds=300)
    ready = ready_checkpoint(gmail, int(NOW.timestamp()))
    client.message_pages = [{"messages": []}]
    result = gmail.poll(PollRequest(connection=config(), checkpoint=ready))
    assert not result.has_more
    expected_after = int(NOW.timestamp()) - 300
    expected_before = int(current.timestamp())
    assert client.last_query == f"after:{expected_after} before:{expected_before} -in:drafts"
    checkpoint = gmail._checkpoint(result.proposed_checkpoint, config())
    assert checkpoint and checkpoint.watermark == expected_before


def test_unchanged_clock_keeps_ready_checkpoint_without_provider_call() -> None:
    client = FakeGmailClient()
    gmail = adapter(client)
    token = ready_checkpoint(gmail, int(NOW.timestamp()))
    result = gmail.poll(PollRequest(connection=config(), checkpoint=token))
    assert result.batch.items == []
    assert result.proposed_checkpoint == token
    assert client.calls == []


def test_checkpoint_is_scoped_to_connection_policy_and_overlap() -> None:
    client = FakeGmailClient()
    gmail = adapter(client)
    token = ready_checkpoint(gmail, int(NOW.timestamp()))
    other_policy = GmailAdapter(client, config(), policy_version="capture-v3", clock=lambda: NOW)
    with pytest.raises(GmailProtocolError, match="scope"):
        other_policy.poll(PollRequest(connection=config(), checkpoint=token))
    unbound = ConnectionConfig(
        vault_id="vault_gmail_test", provider="gmail", connection_id="conn_pilot_mail"
    )
    with pytest.raises(ValueError, match="account_ref"):
        GmailAdapter(client, unbound, policy_version="capture-v2")


def test_transport_failures_map_to_f03_errors() -> None:
    client = FakeGmailClient()
    client.message_pages = [AuthorizationError("denied")]
    with pytest.raises(AuthorizationAdapterError):
        adapter(client).poll(PollRequest(connection=config()))
    client = FakeGmailClient()
    client.message_pages = [RetryableError("rate_limit")]
    with pytest.raises(RetryableAdapterError):
        adapter(client).poll(PollRequest(connection=config()))


def test_mapper_omits_body_bcc_and_snippet_but_keeps_safe_metadata() -> None:
    client = FakeGmailClient()
    received = fixture("received-message.json")
    client.messages[received["id"]] = received
    client.message_pages = [{"messages": [{"id": received["id"]}]}]
    source = adapter(client).poll(PollRequest(connection=config())).batch.items[0]
    encoded = source.model_dump_json()
    assert "Buyer <buyer@example.test>" not in encoded
    assert "observer@example.test" in encoded
    assert "private-bcc@example.test" not in encoded
    assert "SENTINEL_RAW" not in encoded
    assert "opaque_attachment_001" in encoded
    assert source.details.subject == "Project – Proposal"


def test_content_is_reduced_to_actions_and_message_link_before_batch_creation() -> None:
    client = FakeGmailClient()
    received = fixture("received-message.json")
    received["plaintextBody"] = "SENTINEL_RAW_BODY: send the revised deck by Friday"
    received["viewUrl"] = "https://mail.google.com/mail/u/0/#all/thread-001"
    client.messages[received["id"]] = received
    client.message_pages = [{"messages": [{"id": received["id"]}]}]
    seen: list[str] = []

    def extract(body: str) -> list[str]:
        seen.append(body)
        return ["Send the revised deck by Friday"]

    source = adapter(client, action_extractor=extract).poll(
        PollRequest(connection=config())
    ).batch.items[0]
    serialized = source.model_dump_json()
    assert seen == ["SENTINEL_RAW_BODY: send the revised deck by Friday"]
    assert source.details.action_strings == ["Send the revised deck by Friday"]
    assert str(source.details.message_url) == "https://mail.google.com/mail/u/0/#all/thread-001"
    assert "SENTINEL_RAW_BODY" not in serialized
    assert source.details.commercial_signals == []


def test_local_action_extractor_returns_task_candidates_and_commercial_signals() -> None:
    extractor = LocalGmailActionExtractor()
    body = "I will send the revised proposal by Friday. We should discuss the retainer and scope of work."
    actions = extractor(body)
    assert actions == ["I will send the revised proposal by Friday.",
                       "We should discuss the retainer and scope of work."]
    assert extractor.commercial_signals(body) == ["commercial_intent", "commitment"]


def test_mapper_accepts_cli_metadata_without_history_revision() -> None:
    client = FakeGmailClient()
    received = fixture("received-message.json")
    received.pop("historyId")
    client.messages[received["id"]] = received
    client.message_pages = [{"messages": [{"id": received["id"]}]}]
    source = adapter(client).poll(PollRequest(connection=config())).batch.items[0]
    assert source.origin.revision is None


def test_malformed_page_and_message_do_not_propose_checkpoint() -> None:
    client = FakeGmailClient()
    client.message_pages = [{"messages": "not-a-list"}]
    with pytest.raises(GmailProtocolError, match="not_list"):
        adapter(client).poll(PollRequest(connection=config()))

    client = FakeGmailClient()
    message = fixture("received-message.json")
    message["payload"]["headers"] = [{"name": "From", "value": "x@example.test"}]
    client.messages[message["id"]] = message
    client.message_pages = [{"messages": [{"id": message["id"]}]}]
    with pytest.raises(GmailProtocolError, match="metadata_invalid"):
        adapter(client).poll(PollRequest(connection=config()))


def test_fake_gmail_page_runs_through_durable_intake_and_vault(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault_gmail_intake")
    connection = ConnectionConfig(
        vault_id=vault.vault_id,
        provider="gmail",
        connection_id="conn_pilot_mail",
        account_ref="pilot@example.test",
    )
    intake = IntakeService(vault, state_path=tmp_path / "intake.sqlite3")
    intake.configure(
        connection,
        PolicyRule(
            vault_id=vault.vault_id,
            provider="gmail",
            connection_id=connection.connection_id,
            source_kinds=frozenset({"email_message"}),
            owner_id="owner_local",
            version="capture-v2",
            confirm_audience=True,
            allowed_fields=frozenset({"sent_at", "direction", "subject", "sender", "recipients", "thread_ref", "cc", "attachment_refs"}),
        ),
    )
    client = FakeGmailClient()
    received = fixture("received-message.json")
    client.messages[received["id"]] = received
    client.message_pages = [{"messages": [{"id": received["id"]}]}]
    gmail = GmailAdapter(client, connection, policy_version="capture-v2", clock=lambda: NOW)
    result = intake.run_poll(gmail, page_budget=2)
    assert result == {"pages": 1, "accepted": 1, "status": "ready"}
    processed = intake.process_next()
    assert processed and processed["status"] == "processed"
    snapshot = load_snapshot(vault)
    sources = [doc for doc in snapshot.documents.values() if doc.source_fields]
    assert len(sources) == 1
    assert sources[0].source_fields.details.direction == "received"
    assert "SENTINEL_RAW" not in sources[0].raw.decode()


def test_gwscli_transport_uses_read_only_ids_search_and_metadata_thread_read(monkeypatch: Any) -> None:
    current = {
        "id": "msg-current",
        "sender": "buyer@example.test",
        "toRecipients": ["pilot@example.test"],
        "ccRecipients": [],
        "date": "2026-12-11T11:00:00Z",
        "labelIds": ["INBOX"],
        "historyId": "222",
        "internalDate": "1796986800000",
    }
    old = {
        "id": "msg-old",
        "sender": "buyer@example.test",
        "toRecipients": ["pilot@example.test"],
        "ccRecipients": [],
        "date": "2026-11-01T11:00:00Z",
        "labelIds": ["INBOX"],
        "historyId": "111",
        "internalDate": "1793530800000",
    }
    calls: list[list[str]] = []
    client = GwsCliGmailClient("/opt/google/bin/gwscli", allow_thread_metadata_reads=True)

    def fake_invoke(args: list[str]) -> bytes:
        calls.append(args)
        if args[1:] == ["version"]:
            return b"gwscli version 1.0.6.1026726559\n"
        if args[1:] == ["auth", "status"]:
            return GWSCLI_GRANTED_SCOPES
        if "search_threads" in args:
            return json.dumps({"threads": [{"id": "thread-1"}]}).encode()
        if "get_thread" in args:
            return json.dumps({
                "id": "thread-1", "messageCount": 2, "messages": [old, current]
            }).encode()
        raise AssertionError(f"unexpected command {args[1:3]}")

    monkeypatch.setattr(client, "_invoke", fake_invoke)
    after = int(datetime(2026, 12, 1, tzinfo=UTC).timestamp())
    before = int(datetime(2026, 12, 12, tzinfo=UTC).timestamp())
    page = client.list_messages(
        query=f"after:{after} before:{before} -in:drafts",
        page_token=None,
        page_size=10,
    )
    assert page == {"messages": [{"id": "msg-current"}]}
    message = client.get_message("msg-current")
    assert message["threadId"] == "thread-1"
    assert message["payload"]["headers"][-1] == {"name": "Subject", "value": ""}
    assert message["historyId"] == "222"
    assert "plaintextBody" not in message and "snippet" not in message
    assert any("THREAD_VIEW_IDS_ONLY" in args for args in calls)
    assert any("METADATA_ONLY" in args for args in calls)
    assert not any("PLAIN_TEXT" in args or "FULL_CONTENT" in args for args in calls)
    search_args = next(args for args in calls if "search_threads" in args)
    assert search_args[search_args.index("--query") + 1] == "after:2026/11/30 before:2026/12/13 -in:drafts"


GWSCLI_GRANTED_SCOPES = (
    b"Granted the following scopes:\n"
    b"  - https://www.googleapis.com/auth/gmail.messages.readonly\n"
    b"  - https://www.googleapis.com/auth/gmail.send\n"
    b"  - https://www.googleapis.com/auth/calendar.events\n"
)


def test_gwscli_requires_read_grant_before_gmail_calls(monkeypatch: Any) -> None:
    client = GwsCliGmailClient("/opt/google/bin/gwscli")
    calls = []

    def invoke(args):
        calls.append(args[1:])
        if args[1:] == ["version"]:
            return b"gwscli version 1.0.6.1026726559"
        return (
            b"Granted the following scopes:\n"
            b"  - https://www.googleapis.com/auth/gmail.modify\n"
            b"\nLogged in as the following user:\n"
            b"  - https://www.googleapis.com/auth/gmail.messages.readonly\n"
        )

    monkeypatch.setattr(client, "_invoke", invoke)
    with pytest.raises(AuthorizationError, match="gmail_read_scope_missing"):
        client.list_messages(query="after:1796000000 before:1797000000 -in:drafts",
                             page_token=None, page_size=1)
    assert calls == [["version"], ["auth", "status"]]


def test_gwscli_content_mode_is_explicit_and_bounded() -> None:
    client = GwsCliGmailClient("/opt/google/bin/gwscli", allow_thread_metadata_reads=True,
                               content_mode=True)
    normalized = client._normalize_message("thread-1", {
        "id": "msg-1", "sender": "buyer@example.test", "toRecipients": ["pilot@example.test"],
        "date": "2026-12-11T11:00:00Z", "labelIds": ["INBOX"],
        "plaintextBody": "synthetic action", "viewUrl": "https://mail.google.com/mail/u/0/#all/thread-1",
    }, content_mode=True)
    assert normalized["plaintextBody"] == "synthetic action"
    assert normalized["viewUrl"].endswith("thread-1")
    with pytest.raises(GmailClientError, match="too_large"):
        client._normalize_message("thread-1", {
            "id": "msg-1", "sender": "buyer@example.test", "toRecipients": ["pilot@example.test"],
            "date": "2026-12-11T11:00:00Z", "labelIds": ["INBOX"],
            "plaintextBody": "x" * 512_001,
        }, content_mode=True)


def test_content_mode_fetches_only_selected_message_body(monkeypatch: Any) -> None:
    client = GwsCliGmailClient("/opt/google/bin/gwscli", allow_thread_metadata_reads=True,
                               content_mode=True)
    client._message_cache["msg-1"] = client._normalize_message("thread-1", {
        "id": "msg-1", "sender": "buyer@example.test", "toRecipients": ["pilot@example.test"],
        "date": "2026-12-11T11:00:00Z", "labelIds": ["INBOX"],
    })
    calls: list[list[str]] = []

    def fake_invoke(args: list[str]) -> bytes:
        calls.append(args)
        if args[1:] == ["version"]:
            return b"gwscli version 1.0.6.1026726559"
        if args[1:] == ["auth", "status"]:
            return GWSCLI_GRANTED_SCOPES
        return json.dumps({"id": "msg-1", "threadId": "thread-1", "sender": "buyer@example.test",
            "toRecipients": ["pilot@example.test"], "date": "2026-12-11T11:00:00Z",
            "internalDate": "1797073200000", "labelIds": ["INBOX"], "plaintextBody": "private body",
            "viewUrl": "https://mail.google.com/mail/u/0/#all/msg-1"}).encode()

    monkeypatch.setattr(client, "_invoke", fake_invoke)
    result = client.get_message("msg-1")
    assert result["plaintextBody"] == "private body"
    assert any("get_message" in call and "PLAIN_TEXT" in call for call in calls)
    assert not any("get_thread" in call and "PLAIN_TEXT" in call for call in calls)


def test_gwscli_transport_continues_empty_pages_with_cli_page_token(monkeypatch: Any) -> None:
    search_count = 0
    calls: list[list[str]] = []
    client = GwsCliGmailClient("/opt/google/bin/gwscli", allow_thread_metadata_reads=True)

    def fake_invoke(args: list[str]) -> bytes:
        nonlocal search_count
        calls.append(args)
        if args[1:] == ["version"]:
            return b"gwscli version 1.0.6.1026726559\n"
        if args[1:] == ["auth", "status"]:
            return GWSCLI_GRANTED_SCOPES
        if "search_threads" in args:
            search_count += 1
            if search_count == 1:
                return json.dumps({"threads": [], "nextPageToken": "page-2"}).encode()
            return json.dumps({"threads": [{"id": "thread-2"}]}).encode()
        if "get_thread" in args:
            return json.dumps({"id": "thread-2", "messageCount": 1, "messages": [{
                "id": "msg-1", "sender": "a@example.test",
                "toRecipients": ["b@example.test"], "ccRecipients": [],
                "date": "2026-12-11T10:00:00Z", "internalDate": "1796983200000",
                "historyId": "123", "labelIds": ["INBOX"],
            }]}).encode()
        raise AssertionError("unexpected gwscli invocation")

    monkeypatch.setattr(client, "_invoke", fake_invoke)
    after = int(datetime(2026, 12, 1, tzinfo=UTC).timestamp())
    before = int(datetime(2026, 12, 12, tzinfo=UTC).timestamp())
    query = f"after:{after} before:{before} -in:drafts"
    first = client.list_messages(query=query, page_token=None, page_size=1)
    assert first["messages"] == []
    assert "nextPageToken" in first
    second = client.list_messages(query=query, page_token=first["nextPageToken"], page_size=1)
    assert second == {"messages": [{"id": "msg-1"}]}
    assert search_count == 2
    search_calls = [args for args in calls if "search_threads" in args]
    assert search_calls[1][search_calls[1].index("--pageToken") + 1] == "page-2"


def test_gwscli_transport_splits_large_thread_page_and_resumes_within_page(monkeypatch: Any) -> None:
    calls: list[list[str]] = []
    client = GwsCliGmailClient("/opt/google/bin/gwscli", allow_thread_metadata_reads=True)
    messages = [{
        "id": f"msg-{index}", "sender": "a@example.test", "toRecipients": ["b@example.test"],
        "date": "2026-12-11T10:00:00Z", "internalDate": "1796983200000", "labelIds": ["INBOX"],
    } for index in range(3)]

    def fake_invoke(args: list[str]) -> bytes:
        calls.append(args)
        if args[1:] == ["version"]:
            return b"gwscli version 1.0.6.1026726559\n"
        if args[1:] == ["auth", "status"]:
            return GWSCLI_GRANTED_SCOPES
        if "search_threads" in args:
            return json.dumps({"threads": [{"id": "thread-1"}]}).encode()
        if "get_thread" in args:
            return json.dumps({"id": "thread-1", "messages": messages}).encode()
        raise AssertionError("unexpected gwscli invocation")

    monkeypatch.setattr(client, "_invoke", fake_invoke)
    query = "after:1796000000 before:1797000000 -in:drafts"
    first = client.list_messages(query=query, page_token=None, page_size=2)
    assert first["messages"] == [{"id": "msg-0"}, {"id": "msg-1"}]
    first_token = first["nextPageToken"]
    assert client.get_message("msg-0")["id"] == "msg-0"
    second = client.list_messages(query=query, page_token=first_token, page_size=2)
    assert second == {"messages": [{"id": "msg-2"}]}
    assert len([args for args in calls if "search_threads" in args]) == 2


def test_gwscli_requires_explicit_metadata_thread_read_setting(monkeypatch: Any) -> None:
    client = GwsCliGmailClient("/opt/google/bin/gwscli")
    calls: list[list[str]] = []

    def fake_invoke(args: list[str]) -> bytes:
        calls.append(args)
        if args[1:] == ["version"]:
            return b"gwscli version 1.0.6.1026726559\n"
        if args[1:] == ["auth", "status"]:
            return GWSCLI_GRANTED_SCOPES
        if "search_threads" in args:
            return json.dumps({"threads": [{"id": "thread-1"}]}).encode()
        raise AssertionError("get_thread must be blocked before CLI invocation")

    monkeypatch.setattr(client, "_invoke", fake_invoke)
    after = int(datetime(2026, 12, 1, tzinfo=UTC).timestamp())
    before = int(datetime(2026, 12, 12, tzinfo=UTC).timestamp())
    with pytest.raises(GmailClientError, match="explicit_cli_approval"):
        client.list_messages(
            query=f"after:{after} before:{before} -in:drafts",
            page_token=None,
            page_size=10,
        )
    assert not any("get_thread" in args for args in calls)


def test_gwscli_transport_fails_closed_for_bad_queries_output_and_omissions(monkeypatch: Any) -> None:
    client = GwsCliGmailClient("/opt/google/bin/gwscli")
    with pytest.raises(GmailClientError, match="query_not_allowlisted"):
        client.list_messages(query="newer_than:7d", page_token=None, page_size=5)

    monkeypatch.setattr(client, "_invoke", lambda _: b"not json")
    client._preflight_checked = True
    with pytest.raises(GmailClientError, match="json_invalid"):
        client._search_threads("after:100 before:200 -in:drafts", None, 5)

    monkeypatch.setattr(client, "_invoke", lambda _: json.dumps({"threads": [], "omittedContent": {}}).encode())
    with pytest.raises(GmailClientError, match="omitted"):
        client._search_threads("after:100 before:200 -in:drafts", None, 5)
