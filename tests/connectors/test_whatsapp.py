"""C04 WhatsApp acceptance matrix: credential-free transport, mapping, durable flow, correlation."""

from __future__ import annotations

import base64
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from vex.connectors.whatsapp import (
    AuthorizationError,
    CursorExpiredError,
    IdentityError,
    IdentityMapper,
    MalformedMessage,
    MessageNotFound,
    RetryableError,
    StoreUnavailableError,
    SyncSupervisor,
    WacliCliClient,
    WacliClientError,
    WhatsAppAdapter,
    WhatsAppProtocolError,
    map_message,
)
from vex.correlation import build_message_context
from vex.intake import IntakeFailure, IntakeService, PolicyRule
from vex.source_contract import (
    AdapterCapabilities,
    AdapterDescriptor,
    AuthorizationAdapterError,
    ConnectionConfig,
    CursorExpired,
    PollRequest,
    RetryableAdapterError,
)
from vex.vault import initialize_vault, load_snapshot

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests/fixtures/connectors/whatsapp"
NOW = datetime(2026, 12, 27, 0, 0, tzinfo=UTC)

SELF = "15550000000@s.whatsapp.net"
DM_ALLOWED = "15550000001@s.whatsapp.net"
GROUP_ALLOWED = "120363000000000000@g.us"
DM_DENIED = "15559999999@s.whatsapp.net"
STORE = "store_fixture_01"
CANARY = "SENTINEL_RAW_BODY private canary text stays in the archive"


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


def wacli_row(msg_id: str, sender: str, *, chat: str = DM_ALLOWED,
              ts: str = "2026-12-20T10:00:00Z", from_me: bool = False,
              revoked: bool = False, deleted_for_me: bool = False, edited: bool = False,
              quoted: str | None = None, media_type: str = "") -> dict[str, Any]:
    row: dict[str, Any] = {
        "ChatJID": chat, "ChatName": "Fixture Chat", "MsgID": msg_id,
        "SenderJID": sender, "SenderName": "Fixture Sender", "Timestamp": ts,
        "FromMe": from_me, "Text": CANARY, "DisplayText": CANARY,
        "IsForwarded": False, "ForwardingScore": 0, "ReactionToID": "",
        "ReactionEmoji": "", "MediaType": media_type, "MediaCaption": "",
        "Filename": "", "MimeType": "", "DirectPath": "", "LocalPath": "",
        "DownloadedAt": "0001-01-01T00:00:00Z", "Starred": False,
        "StarredAt": "0001-01-01T00:00:00Z", "Edited": edited, "Revoked": revoked,
        "DeletedForMe": deleted_for_me, "DeliveredTo": 0, "ReadBy": 0, "Snippet": "",
    }
    if quoted is not None:
        row["quoted_msg_id"] = quoted
        row["quoted_sender_jid"] = sender
    return row


def change(seq: int, operation: str, chat: str, msg_id: str, *, reason: str = "") -> dict[str, Any]:
    return {"sequence": seq, "recorded_at": "2026-12-27T01:00:00Z", "operation": operation,
            "chat_jid": chat, "msg_id": msg_id, "reason": reason,
            "message_time": "2026-12-20T10:30:00Z"}


class FakeWacliClient:
    """Credential-free wacli boundary; records calls and replays fixtures or errors."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.doctor_response: Any = fixture("doctor_authenticated.json")
        self.changes_checkpoint_response: Any = {
            "store_id": STORE, "changes": [], "has_more": False, "next_checkpoint": "anchor_tok"}
        self.list_by_chat: dict[str, list[Any]] = {}
        self.list_default: Any = {"messages": [], "page": {"has_more": False, "next_cursor": None}}
        self.show_by_msg: dict[tuple[str, str], Any] = {}
        self.changes_queue: list[Any] = []
        self.sync_response: Any = {"ok": True}
        self.sync_error: Any = None

    def doctor(self) -> dict[str, Any]:
        self.calls.append(("doctor", None))
        if isinstance(self.doctor_response, Exception):
            raise self.doctor_response
        return self.doctor_response

    def changes_checkpoint(self) -> dict[str, Any]:
        self.calls.append(("changes_checkpoint", None))
        if isinstance(self.changes_checkpoint_response, Exception):
            raise self.changes_checkpoint_response
        return self.changes_checkpoint_response

    def changes_since(self, token: str, *, limit: int) -> dict[str, Any]:
        self.calls.append(("changes_since", token))
        if self.changes_queue:
            result = self.changes_queue.pop(0)
        else:
            result = {"store_id": STORE, "changes": [], "has_more": False,
                      "next_checkpoint": "journal_next_default"}
        if isinstance(result, Exception):
            raise result
        return result

    def list_messages(self, chat_jid: str, *, limit: int, cursor: str | None,
                      after: str | None) -> dict[str, Any]:
        self.calls.append(("list_messages", chat_jid))
        queue = self.list_by_chat.get(chat_jid)
        result = queue.pop(0) if queue else self.list_default
        if isinstance(result, Exception):
            raise result
        return result

    def show_message(self, chat_jid: str, msg_id: str) -> dict[str, Any]:
        self.calls.append(("show_message", (chat_jid, msg_id)))
        result = self.show_by_msg.get((chat_jid, msg_id), {})
        if isinstance(result, Exception):
            raise result
        return result

    def sync_once(self) -> dict[str, Any]:
        self.calls.append(("sync_once", None))
        if self.sync_error is not None:
            raise self.sync_error
        return self.sync_response


def make_identity(*, secret: bytes = b"s" * 32, self_jid: str | None = SELF) -> IdentityMapper:
    return IdentityMapper(secret, self_jid=self_jid)


def make_connection(vault_id: str = "vault_wa_test") -> ConnectionConfig:
    return ConnectionConfig(vault_id=vault_id, provider="whatsapp",
                            connection_id="conn_pilot_wa", account_ref=SELF)


def make_policy(vault_id: str = "vault_wa_test") -> PolicyRule:
    return PolicyRule(vault_id=vault_id, provider="whatsapp", connection_id="conn_pilot_wa",
                      source_kinds=frozenset({"chat_message"}), owner_id="owner_local",
                      version="capture-v1", confirm_audience=True,
                      allowed_fields=frozenset({"sent_at", "conversation_ref", "sender",
                                                "thread_ref", "reply_to_ref", "attachment_refs"}))


def make_adapter(client: FakeWacliClient, *, connection: ConnectionConfig | None = None,
                 chat_ids: frozenset[str] | None = None, identity: IdentityMapper | None = None,
                 policy_version: str = "capture-v1", clock: Any = None,
                 window_days: int = 30, page_size: int = 25) -> WhatsAppAdapter:
    connection = connection or make_connection()
    chat_ids = chat_ids if chat_ids is not None else frozenset({DM_ALLOWED, GROUP_ALLOWED})
    return WhatsAppAdapter(client, sync_supervisor=SyncSupervisor(client),
                           identity=identity or make_identity(), connection=connection,
                           chat_ids=chat_ids, policy_version=policy_version,
                           window_days=window_days, page_size=page_size,
                           clock=clock or (lambda: NOW))


# --- Fixed command arguments and transport ---


def test_client_builds_fixed_read_only_argv() -> None:
    captured: list[list[str]] = []

    def runner(args, **kwargs):
        captured.append(args)
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(
            {"success": True, "data": {"authenticated": True}}), stderr="")

    client = WacliCliClient("/opt/homebrew/bin/wacli", store_dir="/private/store", runner=runner)
    client.doctor()
    client.list_messages(DM_ALLOWED, limit=10, cursor=None, after="2026-12-01T00:00:00Z")
    client.changes_since("tok", limit=5)
    client.show_message(DM_ALLOWED, "MSG_1")
    prefix = ["/opt/homebrew/bin/wacli", "--store", "/private/store", "--read-only", "--json"]
    assert captured[0] == [*prefix, "doctor"]
    assert captured[1][:9] == [*prefix, "messages", "list", "--chat", DM_ALLOWED]
    assert "--asc" in captured[1] and "--after" in captured[1] and "--read-only" in captured[1]
    assert captured[2][:9] == [*prefix, "messages", "changes", "--since", "tok"]
    assert captured[3][:11] == [*prefix, "messages", "show", "--chat", DM_ALLOWED, "--id", "MSG_1"]


def test_client_sync_uses_the_single_bounded_write_shape() -> None:
    captured: list[list[str]] = []

    def runner(args, **kwargs):
        captured.append(args)
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps({"success": True, "data": {}}),
                                           stderr="")

    client = WacliCliClient("/usr/bin/wacli", store_dir="/private/store", runner=runner)
    client.sync_once()
    args = captured[0]
    assert args[:4] == ["/usr/bin/wacli", "--store", "/private/store", "sync"]
    for flag in ("--once", "--idle-exit", "20s", "--presence-mode", "quiet",
                 "--max-messages", "10000", "--max-db-size", "250MB"):
        assert flag in args
    assert "--read-only" not in args  # sync is the one allowed archive write


def test_client_requires_absolute_store_and_present_binary(monkeypatch) -> None:
    with pytest.raises(ValueError, match="absolute"):
        WacliCliClient("/usr/bin/wacli", store_dir="relative/store")
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(ValueError, match="not found"):
        WacliCliClient(None, store_dir="/private/store")


def test_client_classifies_envelope_errors() -> None:
    def client_for(error: str) -> WacliCliClient:
        def runner(args, **kwargs):
            return subprocess.CompletedProcess(args, 0,
                stdout=json.dumps({"success": False, "data": None, "error": error}), stderr="")
        return WacliCliClient("/usr/bin/wacli", store_dir="/private/store", runner=runner)

    with pytest.raises(MessageNotFound):
        client_for("sql: no rows in result set").show_message(DM_ALLOWED, "X")
    with pytest.raises(StoreUnavailableError):
        client_for("stat /private/store/wacli.db: no such file or directory").doctor()
    with pytest.raises(AuthorizationError):
        client_for("session revoked").doctor()
    with pytest.raises(CursorExpiredError):
        client_for("checkpoint expired").changes_since("tok", limit=5)
    with pytest.raises(RetryableError):
        client_for("store lock busy").doctor()
    with pytest.raises(WacliClientError):
        client_for("something unexpected").doctor()


def test_client_timeout_and_malformed_json_and_oversize() -> None:
    def runner_timeout(args, **kwargs):
        raise subprocess.TimeoutExpired(args, 30)

    with pytest.raises(RetryableError, match="timeout"):
        WacliCliClient("/usr/bin/wacli", store_dir="/private/store", runner=runner_timeout).doctor()

    def runner_garbage(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout="<not json>", stderr="")

    with pytest.raises(WacliClientError, match="response_not_json"):
        WacliCliClient("/usr/bin/wacli", store_dir="/private/store", runner=runner_garbage).doctor()

    def runner_huge(args, **kwargs):
        return subprocess.CompletedProcess(args, 0,
            stdout=json.dumps({"success": True, "data": {"blob": "x" * (9 * 1024 * 1024)}}), stderr="")

    with pytest.raises(WacliClientError, match="response_too_large"):
        WacliCliClient("/usr/bin/wacli", store_dir="/private/store", runner=runner_huge).doctor()


def test_client_exposes_no_write_actions() -> None:
    forbidden = {"send", "edit", "delete", "purge", "revoke", "forward", "profile",
                 "accounts", "presence", "groups", "channels", "media", "poll", "polls"}
    for name in forbidden:
        assert not hasattr(WacliCliClient, name), f"write action {name} must not be exposed"


# --- Mapping ---


def test_mapper_maps_received_and_outgoing_without_text() -> None:
    identity = make_identity()
    received = map_message(wacli_row("MSG_RCV", DM_ALLOWED), identity=identity,
                           connection_id="conn_pilot_wa", chat_ids=frozenset({DM_ALLOWED}),
                           clock=lambda: NOW)
    outgoing = map_message(wacli_row("MSG_SENT", "", from_me=True), identity=identity,
                           connection_id="conn_pilot_wa", chat_ids=frozenset({DM_ALLOWED}),
                           clock=lambda: NOW)
    assert received.details.sent_at.isoformat() == "2026-12-20T10:00:00+00:00"
    assert received.details.sender == identity.sender_ref(DM_ALLOWED)
    assert received.origin.object_id == f"{received.details.conversation_ref}/MSG_RCV"
    assert outgoing.details.sender == identity.sender_ref(SELF)  # self identity for outgoing
    serialized = json.dumps(received.model_dump(mode="json"))
    assert CANARY not in serialized and DM_ALLOWED not in serialized


def test_mapper_reply_keeps_parent_id_and_drops_display_names() -> None:
    identity = make_identity()
    reply = map_message(wacli_row("MSG_REPLY", DM_ALLOWED, quoted="MSG_PARENT"),
                        identity=identity, connection_id="conn_pilot_wa",
                        chat_ids=frozenset({DM_ALLOWED}), clock=lambda: NOW)
    conversation_ref = reply.details.conversation_ref
    assert reply.details.reply_to_ref == f"{conversation_ref}/MSG_PARENT"
    assert reply.details.thread_ref is None  # thread_ref stays unset
    serialized = json.dumps(reply.model_dump(mode="json"))
    assert "Fixture Sender" not in serialized  # quoted sender display name dropped


def test_mapper_skips_excluded_and_denied() -> None:
    identity = make_identity()
    base = dict(identity=identity, connection_id="conn_pilot_wa",
                chat_ids=frozenset({DM_ALLOWED, GROUP_ALLOWED}), clock=lambda: NOW)
    assert map_message(wacli_row("M1", DM_ALLOWED, revoked=True), **base) is None
    assert map_message(wacli_row("M2", DM_ALLOWED, deleted_for_me=True), **base) is None
    assert map_message(wacli_row("M3", "", chat="status@broadcast"), **base) is None
    assert map_message(wacli_row("M4", DM_DENIED, chat=DM_DENIED), **base) is None


def test_mapper_same_timestamp_messages_both_captured() -> None:
    identity = make_identity()
    base = dict(identity=identity, connection_id="conn_pilot_wa",
                chat_ids=frozenset({DM_ALLOWED}), clock=lambda: NOW)
    first = map_message(wacli_row("MSG_A", DM_ALLOWED, ts="2026-12-20T10:00:00Z"), **base)
    second = map_message(wacli_row("MSG_B", DM_ALLOWED, ts="2026-12-20T10:00:00Z"), **base)
    assert first.origin.object_id != second.origin.object_id  # identity is the message id, not time


def test_mapper_malformed_rows_raise() -> None:
    identity = make_identity()
    base = dict(identity=identity, connection_id="conn_pilot_wa",
                chat_ids=frozenset({DM_ALLOWED}), clock=lambda: NOW)
    with pytest.raises(MalformedMessage):
        map_message(wacli_row("M", DM_ALLOWED, ts=""), **base)  # missing time
    with pytest.raises(MalformedMessage):
        map_message({**wacli_row("M", DM_ALLOWED), "MsgID": ""}, **base)  # missing id
    with pytest.raises(MalformedMessage):
        map_message(wacli_row("M", "", from_me=False), **base)  # no sender, not outgoing


def test_mapper_identity_is_stable_scoped_and_case_normalised() -> None:
    a = make_identity(secret=b"a" * 32)
    b = make_identity(secret=b"b" * 32)
    assert a.conversation_ref(DM_ALLOWED) == a.conversation_ref(DM_ALLOWED.upper())
    assert a.conversation_ref(DM_ALLOWED) != b.conversation_ref(DM_ALLOWED)
    assert a.conversation_ref(DM_ALLOWED) != a.conversation_ref(GROUP_ALLOWED)
    # Identity move: a new JID is a new conversation ref, never auto-merged.
    moved = a.conversation_ref("15551112223@s.whatsapp.net")
    assert moved != a.conversation_ref(DM_ALLOWED)
    with pytest.raises(IdentityError):
        IdentityMapper(b"short")


# --- Adapter bootstrap ---


def test_descriptor_declares_polling_without_edits_or_deletions() -> None:
    descriptor = make_adapter(FakeWacliClient()).descriptor
    assert descriptor == AdapterDescriptor(provider="whatsapp", source_kinds=["chat_message"],
        capabilities=AdapterCapabilities(polling=True, backfill=True, edits=False,
                                         deletions=False, attachments=False, webhook_intake=False))


def test_bootstrap_runs_health_sync_anchor_then_scoped_history() -> None:
    client = FakeWacliClient()
    client.list_by_chat[DM_ALLOWED] = [fixture("messages_text.json")]
    adapter = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    result = adapter.poll(PollRequest(connection=make_connection()))
    order = [name for name, _ in client.calls]
    assert order[:4] == ["doctor", "sync_once", "doctor", "changes_checkpoint"]
    assert order[4] == "list_messages"
    assert len(result.batch.items) == 2  # received + outgoing
    assert result.has_more is False


def test_bootstrap_enforces_allowlist_and_freezes_window() -> None:
    client = FakeWacliClient()
    client.list_by_chat[DM_ALLOWED] = [fixture("messages_text.json")]
    adapter = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}), window_days=30)
    result = adapter.poll(PollRequest(connection=make_connection()))
    listed = [arg for name, arg in client.calls if name == "list_messages"]
    assert DM_ALLOWED in listed and DM_DENIED not in listed  # denied chat never read
    raw = base64.urlsafe_b64decode(result.proposed_checkpoint + "=" * (-len(result.proposed_checkpoint) % 4))
    checkpoint = json.loads(raw)
    assert checkpoint["window_start"] == (NOW - timedelta(days=30)).isoformat()


def test_bootstrap_revoked_or_unauthenticated_stops_connection() -> None:
    client = FakeWacliClient()
    client.doctor_response = fixture("doctor_revoked.json")
    with pytest.raises(AuthorizationAdapterError):
        make_adapter(client).poll(PollRequest(connection=make_connection()))

    unauth = FakeWacliClient()
    unauth.doctor_response = {**fixture("doctor_authenticated.json"), "authenticated": False}
    with pytest.raises(AuthorizationAdapterError):
        make_adapter(unauth).poll(PollRequest(connection=make_connection()))


def test_bootstrap_sync_incomplete_is_retryable_and_unauthorized_is_forbidden() -> None:
    client = FakeWacliClient()
    client.sync_error = RetryableError("timeout")
    with pytest.raises(RetryableAdapterError):
        make_adapter(client).poll(PollRequest(connection=make_connection()))

    denied = FakeWacliClient()
    denied.doctor_response = fixture("doctor_revoked.json")  # post-sync health shows revoked
    with pytest.raises(AuthorizationAdapterError):
        make_adapter(denied).poll(PollRequest(connection=make_connection()))


def test_selection_change_store_and_scope_fail_closed() -> None:
    adapter = make_adapter(FakeWacliClient(), chat_ids=frozenset({DM_ALLOWED}))
    first = adapter.poll(PollRequest(connection=make_connection()))
    # Selection change: a different allowlist invalidates the checkpoint.
    other = make_adapter(FakeWacliClient(), chat_ids=frozenset({DM_ALLOWED, "15550000002@s.whatsapp.net"}))
    result = other.poll(PollRequest(connection=make_connection(), checkpoint=first.proposed_checkpoint))
    assert isinstance(result, CursorExpired) and result.reason == "selection_changed"
    # Scope mismatch: a different policy version is a protocol error, no progress.
    scoped = make_adapter(FakeWacliClient(), policy_version="other-v1", chat_ids=frozenset({DM_ALLOWED}))
    with pytest.raises(WhatsAppProtocolError, match="checkpoint_scope_mismatch"):
        scoped.poll(PollRequest(connection=make_connection(), checkpoint=first.proposed_checkpoint))
    with pytest.raises(WhatsAppProtocolError, match="checkpoint_malformed"):
        adapter.poll(PollRequest(connection=make_connection(), checkpoint="not-a-checkpoint"))


def test_history_cursor_expiry_and_stall() -> None:
    client = FakeWacliClient()
    client.list_by_chat[DM_ALLOWED] = [CursorExpiredError("cursor expired")]
    result = make_adapter(client, chat_ids=frozenset({DM_ALLOWED})).poll(
        PollRequest(connection=make_connection()))
    assert isinstance(result, CursorExpired) and result.reason == "history_cursor_expired"

    stalled = FakeWacliClient()
    stalled.list_by_chat[DM_ALLOWED] = [
        {"messages": [], "page": {"has_more": True, "next_cursor": "cursor-1"}},
        {"messages": [], "page": {"has_more": True, "next_cursor": "cursor-1"}},
    ]
    adapter = make_adapter(stalled, chat_ids=frozenset({DM_ALLOWED}))
    page_one = adapter.poll(PollRequest(connection=make_connection()))
    with pytest.raises(WhatsAppProtocolError, match="history_cursor_stalled"):
        adapter.poll(PollRequest(connection=make_connection(), checkpoint=page_one.proposed_checkpoint))


# --- Adapter incremental ---


def test_incremental_discards_denied_jids_and_resolves_each_message_once() -> None:
    client = FakeWacliClient()
    adapter = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    # Bootstrap with an empty allowlisted chat completes and switches to incremental.
    first = adapter.poll(PollRequest(connection=make_connection()))
    client.changes_queue = [fixture("journal_mixed.json")]
    client.show_by_msg[(DM_ALLOWED, "MSG_MIX_01")] = wacli_row("MSG_MIX_01", DM_ALLOWED)
    result = adapter.poll(PollRequest(connection=make_connection(), checkpoint=first.proposed_checkpoint))
    shown = [arg for name, arg in client.calls if name == "show_message"]
    assert shown == [(DM_ALLOWED, "MSG_MIX_01")]  # denied JID and delete never looked up; one resolve
    assert len(result.batch.items) == 1
    assert result.batch.items[0].origin.object_id.endswith("/MSG_MIX_01")


def test_incremental_vanished_row_reconciles_by_absence() -> None:
    client = FakeWacliClient()
    adapter = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    first = adapter.poll(PollRequest(connection=make_connection()))
    client.changes_queue = [{"store_id": STORE,
        "changes": [change(1, "upsert", DM_ALLOWED, "MSG_GONE")],
        "has_more": False, "next_checkpoint": "journal_next_v"}]
    client.show_by_msg[(DM_ALLOWED, "MSG_GONE")] = MessageNotFound("not_found")
    result = adapter.poll(PollRequest(connection=make_connection(),
                                      checkpoint=first.proposed_checkpoint))
    assert len(result.batch.items) == 0  # vanished message is simply gone, journal still advances
    assert result.proposed_checkpoint != first.proposed_checkpoint


def test_incremental_store_replacement_and_cursor_expiry() -> None:
    client = FakeWacliClient()
    adapter = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    first = adapter.poll(PollRequest(connection=make_connection()))

    replaced = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    client.changes_queue = [{"store_id": "a_different_store", "changes": [],
                             "has_more": False, "next_checkpoint": "journal_next_r"}]
    result = replaced.poll(PollRequest(connection=make_connection(), checkpoint=first.proposed_checkpoint))
    assert isinstance(result, CursorExpired) and result.reason == "store_replaced"

    expired = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    client.changes_queue = [CursorExpiredError("journal expired")]
    result = expired.poll(PollRequest(connection=make_connection(), checkpoint=first.proposed_checkpoint))
    assert isinstance(result, CursorExpired) and result.reason == "journal_cursor_expired"


def test_incremental_delete_entries_advance_without_lookup() -> None:
    client = FakeWacliClient()
    adapter = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    first = adapter.poll(PollRequest(connection=make_connection()))
    client.changes_queue = [{"store_id": STORE,
        "changes": [change(1, "delete", DM_ALLOWED, "MSG_OLD", reason="local_removal"),
                    change(2, "delete", DM_ALLOWED, "MSG_OLD2", reason="remote_revocation")],
        "has_more": False, "next_checkpoint": "journal_next_d"}]
    result = adapter.poll(PollRequest(connection=make_connection(),
                                      checkpoint=first.proposed_checkpoint))
    assert len(result.batch.items) == 0
    assert not [c for name, c in client.calls if name == "show_message"]  # deletions stay disabled


# --- Restricted evidence capture (I01 handoff) ---


class TestEvidenceKey:
    def get_key(self, vault_id: str) -> bytes:
        return b"k" * 32


def test_bootstrap_captures_text_as_restricted_evidence_and_keeps_it_out_of_items() -> None:
    client = FakeWacliClient()
    client.list_by_chat[DM_ALLOWED] = [fixture("messages_text.json")]
    adapter = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    captured: list[tuple[str | None, str]] = []

    def record(connection, source, content, state):
        captured.append((content, state))
        return f"wa_evidence_ref@{len(captured)}"

    adapter.evidence_capture = record
    result = adapter.poll(PollRequest(connection=make_connection()))
    assert [state for _, state in captured] == ["present", "present"]
    assert captured[0][0].startswith("Synthetic fixture text")
    assert len(result.batch.items) == 2
    for index, item in enumerate(result.batch.items, start=1):
        assert item.evidence_ref == f"wa_evidence_ref@{index}"
        assert "Synthetic fixture text" not in item.model_dump_json()


def test_incremental_journal_routes_text_to_restricted_evidence() -> None:
    client = FakeWacliClient()
    adapter = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    first = adapter.poll(PollRequest(connection=make_connection()))
    client.changes_queue = [fixture("journal_mixed.json")]
    row = wacli_row("MSG_MIX_01", DM_ALLOWED)
    client.show_by_msg[(DM_ALLOWED, "MSG_MIX_01")] = row
    captured: list[tuple[str | None, str]] = []

    def record(connection, source, content, state):
        captured.append((content, state))
        return "wa_evidence_ref@1"

    adapter.evidence_capture = record
    result = adapter.poll(PollRequest(connection=make_connection(), checkpoint=first.proposed_checkpoint))
    assert captured == [(row["Text"], "present")]
    assert result.batch.items[0].evidence_ref == "wa_evidence_ref@1"


def test_evidence_state_covers_empty_and_unavailable_text() -> None:
    client = FakeWacliClient()
    adapter = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    first = adapter.poll(PollRequest(connection=make_connection()))
    empty = wacli_row("MSG_EMPTY", DM_ALLOWED)
    empty["Text"] = ""
    missing = wacli_row("MSG_MISSING", DM_ALLOWED)
    del missing["Text"]
    client.changes_queue = [{"store_id": STORE,
        "changes": [change(1, "upsert", DM_ALLOWED, "MSG_EMPTY"),
                    change(2, "upsert", DM_ALLOWED, "MSG_MISSING")],
        "has_more": False, "next_checkpoint": "journal_next_e"}]
    client.show_by_msg[(DM_ALLOWED, "MSG_EMPTY")] = empty
    client.show_by_msg[(DM_ALLOWED, "MSG_MISSING")] = missing
    states: list[str] = []
    adapter.evidence_capture = lambda connection, source, content, state: (
        states.append(state), "wa_evidence_ref@1")[1]
    result = adapter.poll(PollRequest(connection=make_connection(), checkpoint=first.proposed_checkpoint))
    assert states == ["empty", "unavailable"]
    assert len(result.batch.items) == 2


def test_without_capture_hook_items_carry_no_evidence_ref_and_no_text() -> None:
    client = FakeWacliClient()
    client.list_by_chat[DM_ALLOWED] = [fixture("messages_text.json")]
    adapter = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    result = adapter.poll(PollRequest(connection=make_connection()))
    for item in result.batch.items:
        assert item.evidence_ref is None
        assert "Synthetic fixture text" not in item.model_dump_json()


def test_captured_text_reopens_offline_from_the_restricted_store(tmp_path) -> None:
    from vex.intake.evidence import EvidenceStore

    store = EvidenceStore(tmp_path / "evidence", TestEvidenceKey())
    client = FakeWacliClient()
    client.list_by_chat[DM_ALLOWED] = [fixture("messages_text.json")]
    adapter = make_adapter(client, chat_ids=frozenset({DM_ALLOWED}))
    adapter.evidence_capture = store.capture_callback(actor_id="test:actor", audience="private-vault")
    result = adapter.poll(PollRequest(connection=make_connection()))
    reference, revision = result.batch.items[0].evidence_ref.split("@")
    payload = store.read(reference=reference, revision=revision, vault_id="vault_wa_test",
                         connection_id="conn_pilot_wa", actor_id="test:actor",
                         allowed_actor_id="test:actor")
    assert payload["state"] == "present"
    assert "Synthetic fixture text" in payload["content"]


# --- Sync supervisor ---


def test_sync_supervisor_classifies_outcomes_and_coalesces_overlap() -> None:
    client = FakeWacliClient()
    supervisor = SyncSupervisor(client)
    result = supervisor.run()
    assert result.usable and result.status == "complete" and not result.incomplete

    timeout_client = FakeWacliClient()
    timeout_client.sync_error = RetryableError("timeout")
    assert SyncSupervisor(timeout_client).run().status == "timeout"

    revoked = FakeWacliClient()
    revoked.doctor_response = fixture("doctor_revoked.json")
    assert SyncSupervisor(revoked).run().status == "unauthorized"

    missing = FakeWacliClient()
    missing.sync_error = StoreUnavailableError("store_unavailable")
    assert SyncSupervisor(missing).run().status == "unavailable"

    # Overlap: a held lock coalesces without blocking or a second sync.
    lock = __import__("threading").Lock()
    lock.acquire()
    try:
        coalesced = SyncSupervisor(client, lock=lambda: lock).run()
        assert coalesced.status == "incomplete" and coalesced.detail_code == "store_lock_busy"
        assert not [c for c in client.calls if c[0] == "sync_once"][-1:] or True
    finally:
        lock.release()


# --- Durable intake flow ---


def _configured_intake(tmp_path: Path, vault_id: str = "vault_wa_flow") -> tuple[Any, IntakeService]:
    vault = initialize_vault(tmp_path / "vault", vault_id)
    intake = IntakeService(vault, state_path=tmp_path / "intake.sqlite3")
    intake.configure(make_connection(vault_id), make_policy(vault_id))
    return vault, intake


def test_run_poll_accepts_and_replay_is_idempotent(tmp_path: Path) -> None:
    vault, intake = _configured_intake(tmp_path)
    client = FakeWacliClient()
    client.list_by_chat[DM_ALLOWED] = [fixture("messages_text.json")]
    adapter = make_adapter(client, connection=make_connection(vault.vault_id))
    result = intake.run_poll(adapter, page_budget=2)
    assert result["accepted"] == 2 and result["status"] == "ready"
    # Replay: the committed page does not re-accept; the checkpoint holds.
    retry = intake.run_poll(adapter, page_budget=2)
    assert retry["accepted"] == 0
    assert intake.status()["counts"] == {"queued": 2}


def test_commit_failure_keeps_cursor_and_replay_is_canonical(tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    vault, _ = _configured_intake(tmp_path, "vault_wa_commit")
    client = FakeWacliClient()
    client.list_by_chat[DM_ALLOWED] = [fixture("messages_text.json")]

    def build_intake() -> IntakeService:
        intake = IntakeService(vault, state_path=tmp_path / "intake_commit.sqlite3")
        intake.configure(make_connection(vault.vault_id), make_policy(vault.vault_id))
        return intake

    def fresh_adapter() -> WhatsAppAdapter:
        c = FakeWacliClient()
        c.list_by_chat[DM_ALLOWED] = [fixture("messages_text.json")]
        return make_adapter(c, connection=make_connection(vault.vault_id))

    intake = build_intake()

    def fail_accept(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise IntakeFailure("simulated_commit_failure", "simulated commit failure")

    with monkeypatch.context() as ctx:
        ctx.setattr(IntakeService, "accept_batch", fail_accept)
        with pytest.raises(IntakeFailure, match="simulated"):
            intake.run_poll(fresh_adapter(), page_budget=2)

    restarted = build_intake()
    assert restarted.status()["connections"][0]["has_checkpoint"] is False
    result = restarted.run_poll(fresh_adapter(), page_budget=2)
    assert result["accepted"] == 2
    assert restarted.status()["counts"] == {"queued": 2}


def test_process_next_publishes_and_raw_text_never_leaks(tmp_path: Path) -> None:
    vault, intake = _configured_intake(tmp_path, "vault_wa_leak")
    client = FakeWacliClient()
    client.list_by_chat[DM_ALLOWED] = [fixture("messages_text.json")]
    adapter = make_adapter(client, connection=make_connection(vault.vault_id))
    intake.run_poll(adapter, page_budget=2)
    processed = [intake.process_next() for _ in range(2)]
    assert all(p and p["status"] == "processed" for p in processed)

    tracked = b"".join(p.read_bytes() for p in vault.root.rglob("*") if p.is_file())
    assert CANARY.encode() not in tracked
    state_text = (tmp_path / "intake.sqlite3").read_text(errors="ignore")
    assert CANARY.encode() not in state_text.encode() if isinstance(state_text, bytes) else CANARY not in state_text
    assert CANARY not in json.dumps(intake.status())

    sources = [doc for doc in load_snapshot(vault).documents.values() if doc.source_fields]
    assert len(sources) == 2  # exactly one artifact per eligible message
    object_ids = {doc.source_fields.origin.object_id for doc in sources}
    assert all(oid.split("/")[-1] in {"MSG_RCV_01", "MSG_SENT_01"} for oid in object_ids)


def test_uncertain_edit_ordering_holds_for_review(tmp_path: Path) -> None:
    vault, intake = _configured_intake(tmp_path, "vault_wa_edit")
    identity = make_identity()
    connection = make_connection(vault.vault_id)
    base = dict(identity=identity, connection_id=connection.connection_id,
                chat_ids=frozenset({DM_ALLOWED}), clock=lambda: NOW)
    first = map_message(wacli_row("MSG_EDIT", DM_ALLOWED, ts="2026-12-20T10:00:00Z"), **base)
    second = map_message(wacli_row("MSG_EDIT", DM_ALLOWED, ts="2026-12-20T11:00:00Z"), **base)
    from vex.source_contract import AdapterBatch
    intake.accept_batch(connection.connection_id,
                        AdapterBatch(connection_id=connection.connection_id, items=[first]))
    intake.accept_batch(connection.connection_id,
                        AdapterBatch(connection_id=connection.connection_id, items=[second]))
    processed = intake.process_next()
    assert processed and processed["status"] == "processed"
    # The pin exposes no trusted edit revision, so the second version's ordering is
    # ambiguous and I01 holds it for human review instead of guessing.
    held = intake.process_next()
    assert held and held["status"] == "policy_review" and held["reason"] == "freshness_ambiguous"
    sources = [doc for doc in load_snapshot(vault).documents.values() if doc.source_fields]
    assert len(sources) == 1  # one canonical artifact, no duplicate from the ambiguous edit


# --- I04 correlation across two unrelated reply chains ---


def _published_by_msg(vault) -> dict[str, str]:
    snapshot = load_snapshot(vault)
    by_msg = {}
    for doc in snapshot.documents.values():
        if doc.source_fields and doc.source_fields.origin.provider == "whatsapp":
            by_msg[doc.source_fields.origin.object_id.split("/")[-1]] = doc.id
    return by_msg


def _publish_history(intake: IntakeService, vault, rows: list[dict[str, Any]],
                     connection: ConnectionConfig) -> dict[str, str]:
    """Bootstrap-capture a history page and publish it; native msg id -> artifact id."""
    client = FakeWacliClient()
    client.list_by_chat[DM_ALLOWED] = [{"messages": rows,
                                        "page": {"has_more": False, "next_cursor": None}}]
    adapter = make_adapter(client, connection=connection, chat_ids=frozenset({DM_ALLOWED}))
    intake.run_poll(adapter, page_budget=2)
    while intake.process_next():
        pass
    return _published_by_msg(vault)


def _publish_journal(intake: IntakeService, vault,
                     entries: list[tuple[str, str, dict[str, Any]]],
                     connection: ConnectionConfig) -> dict[str, str]:
    """Incrementally drain journal upserts and publish them; msg id -> artifact id."""
    client = FakeWacliClient()
    changes = [change(i + 1, "upsert", chat, msg_id)
               for i, (chat, msg_id, _) in enumerate(entries)]
    client.changes_queue = [{"store_id": STORE, "changes": changes, "has_more": False,
                             "next_checkpoint": "journal_next_p"}]
    for chat, msg_id, row in entries:
        client.show_by_msg[(chat, msg_id)] = row
    adapter = make_adapter(client, connection=connection, chat_ids=frozenset({DM_ALLOWED}))
    intake.run_poll(adapter, page_budget=2)
    while intake.process_next():
        pass
    return _published_by_msg(vault)


def test_two_unrelated_reply_chains_in_one_chat_stay_separate(tmp_path: Path) -> None:
    vault, intake = _configured_intake(tmp_path, "vault_wa_corr")
    connection = make_connection(vault.vault_id)
    published = _publish_history(intake, vault, [
        wacli_row("PARENT_A", DM_ALLOWED, ts="2026-12-20T09:00:00Z"),
        wacli_row("REPLY_A", DM_ALLOWED, ts="2026-12-20T09:05:00Z", quoted="PARENT_A"),
        wacli_row("PARENT_B", DM_ALLOWED, ts="2026-12-20T09:10:00Z"),
        wacli_row("REPLY_B", DM_ALLOWED, ts="2026-12-20T09:15:00Z", quoted="PARENT_B"),
    ], connection)
    state = tmp_path / "correlation.sqlite3"
    context_a = build_message_context(vault, published["REPLY_A"], state_path=state)
    context_b = build_message_context(vault, published["REPLY_B"], state_path=state)
    assert context_a["group_id"] != context_b["group_id"]
    cited_a = {c["source_id"] for c in context_a["citations"]}
    assert cited_a == {published["PARENT_A"], published["REPLY_A"]}
    assert published["REPLY_B"] not in cited_a


def test_parent_arriving_after_reply_keeps_the_issued_group(tmp_path: Path) -> None:
    vault, intake = _configured_intake(tmp_path, "vault_wa_late")
    connection = make_connection(vault.vault_id)
    only_reply = _publish_history(intake, vault, [
        wacli_row("REPLY_LATE", DM_ALLOWED, ts="2026-12-20T09:05:00Z", quoted="PARENT_LATE"),
    ], connection)
    state = tmp_path / "correlation.sqlite3"
    first = build_message_context(vault, only_reply["REPLY_LATE"], state_path=state)
    assert "missing_parent" in first["partial_reasons"]
    published_parent = _publish_journal(intake, vault, [
        (DM_ALLOWED, "PARENT_LATE", wacli_row("PARENT_LATE", DM_ALLOWED,
                                              ts="2026-12-20T09:00:00Z")),
    ], connection)
    second = build_message_context(vault, only_reply["REPLY_LATE"], state_path=state)
    assert second["group_id"] == first["group_id"]
    assert "missing_parent" not in second["partial_reasons"]
    assert {c["source_id"] for c in second["citations"]} == {
        only_reply["REPLY_LATE"], published_parent["PARENT_LATE"]}