"""I02 Gmail acceptance matrix: credential-free transport, eligibility, mapping and durable flow."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from vex.connectors.gmail import (
    GmailAdapter,
    GmailClientError,
    GmailProtocolError,
    GwsCliGmailClient,
    RetryableError,
)
from vex.connectors.gmail.mapper import map_message
from vex.intake import IntakeFailure, IntakeService, PolicyRule
from vex.source_contract import ConnectionConfig, PollRequest
from vex.vault import initialize_vault, load_snapshot

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests/fixtures/connectors/gmail"
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
CLI_VERSION = "1.0.6.1026726559"
GRANTED = b"Granted the following scopes:\n  - https://www.googleapis.com/auth/gmail.messages.readonly\n"
AFTER = int(datetime(2026, 12, 1, tzinfo=UTC).timestamp())
BEFORE = int(datetime(2026, 12, 12, tzinfo=UTC).timestamp())
WINDOW = f"after:{AFTER} before:{BEFORE} -in:drafts"
MID_MS = int(datetime(2026, 12, 11, 10, 0, tzinfo=UTC).timestamp()) * 1000


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


def vault_connection(vault_id: str) -> ConnectionConfig:
    return ConnectionConfig(vault_id=vault_id, provider="gmail",
        connection_id="conn_pilot_mail", account_ref="pilot@example.test")


def policy_for(vault_id: str, **overrides: Any) -> PolicyRule:
    fields = dict(
        vault_id=vault_id, provider="gmail", connection_id="conn_pilot_mail",
        source_kinds=frozenset({"email_message"}), owner_id="owner_local", version="capture-v2",
        confirm_audience=True,
        allowed_fields=frozenset({"sent_at", "direction", "subject", "sender", "recipients",
                                  "thread_ref", "cc", "attachment_refs", "action_strings",
                                  "commercial_signals", "message_url"}),
    )
    fields.update(overrides)
    return PolicyRule(**fields)


class FakeGmailClient:
    def __init__(self) -> None:
        self.message_pages: list[dict[str, Any] | Exception] = []
        self.messages: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, Any]] = []

    def list_messages(self, *, query: str, page_token: str | None, page_size: int) -> dict[str, Any]:
        self.calls.append(("list", page_token))
        result = self.message_pages.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def get_message(self, message_id: str) -> dict[str, Any]:
        self.calls.append(("get", message_id))
        return self.messages[message_id]


def thread_message(message_id: str, internal_date_ms: int, labels: list[str] | None = None,
                   **extra: Any) -> dict[str, Any]:
    message = {
        "id": message_id, "sender": "a@example.test", "toRecipients": ["b@example.test"],
        "ccRecipients": [], "date": "2026-12-11T10:00:00Z",
        "internalDate": str(internal_date_ms), "labelIds": labels if labels is not None else ["INBOX"],
    }
    message.update(extra)
    return message


def make_client(monkeypatch: Any, messages_by_thread: dict[str, dict[str, Any]],
                *, content_messages: dict[str, dict[str, Any]] | None = None,
                **client_kwargs: Any) -> GwsCliGmailClient:
    client = GwsCliGmailClient("/opt/google/bin/gwscli", allow_thread_metadata_reads=True,
                               **client_kwargs)

    def fake_invoke(args: list[str]) -> bytes:
        tail = args[1:]
        if tail == ["version"]:
            return f"gwscli version {CLI_VERSION}".encode()
        if tail == ["auth", "status"]:
            return GRANTED
        if "search_threads" in tail:
            return json.dumps({"threads": [{"id": tid} for tid in messages_by_thread]}).encode()
        if "get_thread" in tail:
            thread_id = tail[tail.index("--threadId") + 1]
            return json.dumps(messages_by_thread[thread_id]).encode()
        if "get_message" in tail:
            message_id = tail[tail.index("--messageId") + 1]
            return json.dumps((content_messages or {})[message_id]).encode()
        raise AssertionError(f"unexpected invocation {tail[:3]}")

    monkeypatch.setattr(client, "_invoke", fake_invoke)
    return client


# --- Transport: documented empty results, stalls, drift, limits, confirmation ---


def test_zero_match_empty_object_is_terminal_without_body_calls() -> None:
    client = FakeGmailClient()
    client.message_pages = [{}]
    gmail = GmailAdapter(client, vault_connection("vault_gmail_test"),
        policy_version="capture-v2", clock=lambda: NOW)
    result = gmail.poll(PollRequest(connection=vault_connection("vault_gmail_test")))
    assert result.batch.items == []
    assert result.has_more is False
    checkpoint = gmail._checkpoint(result.proposed_checkpoint, vault_connection("vault_gmail_test"))
    assert checkpoint.state == "ready"
    assert client.calls == [("list", None)]


def test_repeated_page_token_stalls_the_window() -> None:
    client = FakeGmailClient()
    client.message_pages = [
        {"messages": [], "nextPageToken": "tok-1"},
        {"messages": [], "nextPageToken": "tok-1"},
    ]
    connection = vault_connection("vault_gmail_test")
    gmail = GmailAdapter(client, connection, policy_version="capture-v2", clock=lambda: NOW)
    first = gmail.poll(PollRequest(connection=connection))
    assert first.has_more is True
    with pytest.raises(GmailProtocolError, match="page_token_stalled"):
        gmail.poll(PollRequest(connection=connection, checkpoint=first.proposed_checkpoint))


def test_continuation_fingerprint_drift_is_reported(monkeypatch: Any) -> None:
    stable = [thread_message(f"msg-{i}", MID_MS) for i in range(3)]
    flipped = [thread_message(f"msg-{i}", MID_MS) for i in range(2)] + [thread_message("msg-9", MID_MS)]
    state = {"data": stable}
    client = GwsCliGmailClient("/opt/google/bin/gwscli", allow_thread_metadata_reads=True)

    def fake_invoke(args: list[str]) -> bytes:
        tail = args[1:]
        if tail == ["version"]:
            return f"gwscli version {CLI_VERSION}".encode()
        if tail == ["auth", "status"]:
            return GRANTED
        if "search_threads" in tail:
            return json.dumps({"threads": [{"id": "t1"}]}).encode()
        if "get_thread" in tail:
            return json.dumps({"id": "t1", "messages": state["data"]}).encode()
        raise AssertionError(f"unexpected invocation {tail[:3]}")

    monkeypatch.setattr(client, "_invoke", fake_invoke)
    first = client.list_messages(query=WINDOW, page_token=None, page_size=2)
    assert len(first["messages"]) == 2 and "nextPageToken" in first
    state["data"] = flipped
    with pytest.raises(GmailClientError, match="continuation_page_drift"):
        client.list_messages(query=WINDOW, page_token=first["nextPageToken"], page_size=2)


def _cli_script(tmp_path: Path, name: str, body: str) -> str:
    script = tmp_path / name
    script.write_text("#!/usr/bin/env python3\nimport sys\n" + body)
    script.chmod(0o755)
    return str(script)


_PREFLIGHT = (
    "args = sys.argv[1:]\n"
    "if args == ['version']:\n"
    f"    print('gwscli version {CLI_VERSION}')\n"
    "elif args[:2] == ['auth', 'status']:\n"
    "    print('Granted the following scopes:\\n  - https://www.googleapis.com/auth/gmail.messages.readonly')\n"
)


def test_cli_timeout_maps_to_retryable(tmp_path: Path) -> None:
    script = _cli_script(tmp_path, "slow_cli.py", "import time\ntime.sleep(5)\nprint('done')\n")
    client = GwsCliGmailClient(script, timeout_seconds=1)
    with pytest.raises(RetryableError, match="cli_timeout"):
        client.list_messages(query=WINDOW, page_token=None, page_size=10)


def test_cli_output_limit_exceeded_fails_closed(tmp_path: Path) -> None:
    script = _cli_script(tmp_path, "chatty_cli.py", _PREFLIGHT + "else:\n    print('x' * 5000)\n")
    client = GwsCliGmailClient(script, max_output_bytes=1024)
    with pytest.raises(GmailClientError, match="cli_output_limit_exceeded"):
        client.list_messages(query=WINDOW, page_token=None, page_size=10)


def test_interactive_confirmation_required_is_reported_safely(tmp_path: Path) -> None:
    script = _cli_script(tmp_path, "confirm_cli.py",
        _PREFLIGHT + "else:\n    print('Confirmation required before reading', file=sys.stderr)\n    sys.exit(1)\n")
    client = GwsCliGmailClient(script)
    with pytest.raises(GmailClientError, match="interactive_confirmation_required"):
        client.list_messages(query=WINDOW, page_token=None, page_size=10)


# --- Eligibility and mapping ---


def test_archived_and_alias_messages_remain_eligible(monkeypatch: Any) -> None:
    archived = thread_message("msg-archived", MID_MS, labels=["ARCHIVED"])
    alias = thread_message("msg-alias", MID_MS, labels=["INBOX"],
        sender="operator+deal@example.test", toRecipients=["alias-list@example.test"])
    client = make_client(monkeypatch, {"t1": {"id": "t1", "messages": [archived, alias]}})
    page = client.list_messages(query=WINDOW, page_token=None, page_size=10)
    assert {m["id"] for m in page["messages"]} == {"msg-archived", "msg-alias"}


def test_boundary_timestamps_are_inclusive_of_after_and_exclusive_of_before(monkeypatch: Any) -> None:
    messages = [
        thread_message("msg-after", AFTER * 1000),
        thread_message("msg-before", BEFORE * 1000),
        thread_message("msg-inside", MID_MS),
    ]
    client = make_client(monkeypatch, {"t1": {"id": "t1", "messages": messages}})
    page = client.list_messages(query=WINDOW, page_token=None, page_size=10)
    assert {m["id"] for m in page["messages"]} == {"msg-after", "msg-inside"}


def test_spam_trash_and_draft_labels_are_excluded(monkeypatch: Any) -> None:
    ineligible = [thread_message(f"msg-{name}", MID_MS, labels=[label])
                  for name, label in (("draft", "DRAFT"), ("spam", "SPAM"), ("trash", "TRASH"))]
    client = make_client(monkeypatch,
        {"t1": {"id": "t1", "messages": ineligible + [thread_message("msg-ok", MID_MS)]}})
    page = client.list_messages(query=WINDOW, page_token=None, page_size=10)
    assert [m["id"] for m in page["messages"]] == ["msg-ok"]


def test_wrong_thread_and_message_identity_fail_closed(monkeypatch: Any) -> None:
    client = make_client(monkeypatch,
        {"t1": {"id": "t1-OTHER", "messages": [thread_message("msg-1", MID_MS)]}})
    with pytest.raises(GmailClientError, match="thread_identity_mismatch"):
        client.list_messages(query=WINDOW, page_token=None, page_size=10)

    content_client = make_client(monkeypatch,
        {"t1": {"id": "t1", "messages": [thread_message("msg-1", MID_MS)]}},
        content_messages={"msg-1": {"id": "msg-OTHER"}}, content_mode=True)
    content_client._message_cache["msg-1"] = content_client._normalize_message(
        "t1", thread_message("msg-1", MID_MS))
    with pytest.raises(GmailClientError, match="message_identity_mismatch"):
        content_client.get_message("msg-1")


def test_secret_view_urls_fall_back_to_the_thread_view() -> None:
    received = fixture("received-message.json")
    fallback = f"https://mail.google.com/mail/u/0/#all/{received['threadId']}"
    cases = {
        "https://user:pass@mail.google.com/mail/u/0/#all/t1": fallback,
        "https://mail.google.com.evil.example/mail/u/0/#all/t1": fallback,
        "http://mail.google.com/mail/u/0/#all/t1": fallback,
        "https://mail.google.com/mail/u/0/#all/t1?access_token=abc": fallback,
        "https://mail.google.com/mail/u/0/#all/t1?sig=deadbeef": fallback,
        "https://mail.google.com/mail/u/0/#all/t1": "https://mail.google.com/mail/u/0/#all/t1",
    }
    for view_url, expected in cases.items():
        source = map_message({**received, "viewUrl": view_url},
                             connection_id="conn_pilot_mail", clock=lambda: NOW)
        assert str(source.details.message_url) == expected


# --- Durable flow ---


def test_failure_before_durable_acceptance_keeps_the_watermark(tmp_path: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault_gmail_restart")
    connection = vault_connection(vault.vault_id)
    policy = policy_for(vault.vault_id)
    received = fixture("received-message.json")

    def build_intake() -> IntakeService:
        intake = IntakeService(vault, state_path=tmp_path / "intake.sqlite3")
        intake.configure(connection, policy)
        return intake

    def fresh_adapter() -> GmailAdapter:
        client = FakeGmailClient()
        client.messages[received["id"]] = received
        client.message_pages = [{"messages": [{"id": received["id"]}]}]
        return GmailAdapter(client, connection, policy_version="capture-v2", clock=lambda: NOW)

    intake = build_intake()

    def fail_accept(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise IntakeFailure("simulated_commit_failure", "simulated commit failure")

    with monkeypatch.context() as ctx:
        ctx.setattr(IntakeService, "accept_batch", fail_accept)
        with pytest.raises(IntakeFailure, match="simulated"):
            intake.run_poll(fresh_adapter(), page_budget=2)

    restarted = build_intake()
    assert restarted.status()["connections"][0]["has_checkpoint"] is False
    assert restarted.status()["counts"] == {}
    result = restarted.run_poll(fresh_adapter(), page_budget=2)
    assert result == {"pages": 1, "accepted": 1, "status": "ready"}
    assert restarted.status()["counts"] == {"queued": 1}


def test_committed_page_retry_is_idempotent_and_legacy_cursor_fails_closed(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault_gmail_retry")
    connection = vault_connection(vault.vault_id)
    intake = IntakeService(vault, state_path=tmp_path / "intake.sqlite3")
    intake.configure(connection, policy_for(vault.vault_id))
    received = fixture("received-message.json")
    client = FakeGmailClient()
    client.messages[received["id"]] = received
    client.message_pages = [{"messages": [{"id": received["id"]}]}]
    gmail = GmailAdapter(client, connection, policy_version="capture-v2", clock=lambda: NOW)
    result = intake.run_poll(gmail, page_budget=2)
    assert result["accepted"] == 1
    # The committed page does not re-accept: the watermark holds and no provider call happens.
    client.messages.clear()
    retry = intake.run_poll(gmail, page_budget=2)
    assert retry["accepted"] == 0
    assert intake.status()["counts"] == {"queued": 1}
    # A legacy raw-token cursor fails closed instead of guessing bounds.
    with pytest.raises(GmailProtocolError, match="checkpoint_malformed"):
        gmail.poll(PollRequest(connection=connection, checkpoint="legacy-raw-cursor"))


def test_raw_canaries_never_reach_queue_vault_or_status(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault_gmail_canary")
    connection = vault_connection(vault.vault_id)
    intake = IntakeService(vault, state_path=tmp_path / "intake.sqlite3")
    intake.configure(connection, policy_for(vault.vault_id))
    received = fixture("received-message.json")
    client = FakeGmailClient()
    client.messages[received["id"]] = {**received,
        "plaintextBody": "Body canary SENTINEL_RAW_BODY here. Please review the attachment."}
    client.message_pages = [{"messages": [{"id": received["id"]}]}]
    gmail = GmailAdapter(client, connection, policy_version="capture-v2", clock=lambda: NOW,
        action_extractor=lambda text: ["Review the attached requirements"])
    intake.run_poll(gmail, page_budget=2)
    processed = intake.process_next()
    assert processed and processed["status"] == "processed"

    tracked = b"".join(p.read_bytes() for p in vault.root.rglob("*") if p.is_file())
    for canary in (b"SENTINEL_RAW", b"private-bcc@example.test", b"SENTINEL_RAW_BODY"):
        assert canary not in tracked
    state_text = (tmp_path / "intake.sqlite3").read_text(errors="ignore")
    assert "SENTINEL_RAW" not in state_text
    assert "private-bcc@example.test" not in json.dumps(intake.status())

    sources = [doc for doc in load_snapshot(vault).documents.values() if doc.source_fields]
    assert len(sources) == 1  # exactly one artifact per native message
    details = sources[0].source_fields.details
    assert details.attachment_refs == ["opaque_attachment_001"]  # metadata reference is retained
    assert details.action_strings == ["Review the attached requirements"]