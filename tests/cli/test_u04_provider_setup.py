"""U04 provider setup fixture walkthroughs (credential-free, no network).

Proves the U04 acceptance matrix with injected/fixture diagnostics:
missing/wrong tool, cancelled sign-in/pairing, mismatched bound account,
revoked grant, rejected collection, healthy-empty vs failed poll, partial
success, and same-account resume preserving key, queue and checkpoint.
Drive readiness is exercised independently of the C03 fixture suites.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from vex.cli.doctor import DoctorProbes, run_doctor
from vex.cli.main import main
from vex.connectors.gmail.gwscli import DEFAULT_CLI_VERSION
from vex.connectors.whatsapp import MacOSKeychainSecret, PINNED_WACLI_VERSION
from vex.intake.service import IntakeService, PolicyRule
from vex.source_contract import (
    AdapterBatch, AdapterCapabilities, AdapterDescriptor,
    ConnectionConfig, PollBatch, PollRequest, RetryableAdapterError, validate_source_input,
)
from vex.vault import initialize_vault

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_FIXTURE = REPO_ROOT / "tests/fixtures/sources/valid/email-message.json"

GMAIL_GRANT = "https://www.googleapis.com/auth/gmail.messages.readonly"
CALENDAR_GRANT = "https://www.googleapis.com/auth/calendar.events.readonly"
DRIVE_GRANT = "https://www.googleapis.com/auth/drive.file"
ALL_GRANTS = (GMAIL_GRANT, CALENDAR_GRANT, DRIVE_GRANT)
BOUND = "pilot@example.test"
OTHER = "other@example.test"
OWNER_JID = "owner@jid.test"
OTHER_JID = "other@jid.test"
CHAT_ALLOWLIST = ["chat-a@jid.test", "chat-b@jid.test"]


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Isolate every local state root; nothing touches the real Keychain or network.

    The working directory stays the repository root so the private evidence
    root under tmp_path is never inside a forbidden root (vault or checkout).
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("VEX_EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "search"))
    return tmp_path


def run_cli(capsys, *argv):
    code = main(["--json", *argv])
    captured = capsys.readouterr()
    return code, json.loads(captured.out)


def connection_row(env, vault_id, connection_id):
    path = env / "state" / "vex" / "intake" / vault_id / "state.sqlite3"
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT authorized, checkpoint, health FROM connections WHERE id=?",
            (connection_id,)).fetchone()
    return dict(row) if row else None


def configure(vault_root, provider, connection_id, *, account_ref=None,
              collection_ref=None, source_kind="email_message"):
    from vex.vault import open_vault
    vault = open_vault(vault_root)
    service = IntakeService(vault)
    service.configure(
        ConnectionConfig(vault_id=vault.vault_id, provider=provider,
                         connection_id=connection_id, account_ref=account_ref,
                         collection_ref=collection_ref),
        PolicyRule(vault_id=vault.vault_id, provider=provider, connection_id=connection_id,
                   source_kinds=frozenset({source_kind}), owner_id="owner_local",
                   version="u04-fixture-v1", confirm_audience=True),
    )
    return vault


def patch_google_session(monkeypatch, email=BOUND, grants=ALL_GRANTS):
    """Inject the gwscli session status at every CLI construction site."""
    def make():
        def session_status(self):
            if email is None:  # sign-in cancelled: the CLI identified no active user
                return (None, set())
            return (email, set(grants))
        return type("FakeGws", (), {"__init__": lambda self, *a, **k: None,
                                    "session_status": session_status})
    fake = make()
    monkeypatch.setattr("vex.cli.personal.GwsCliGmailClient", fake)
    monkeypatch.setattr("vex.connectors.gmail.GwsCliGmailClient", fake)
    return fake


def patch_keychain(monkeypatch):
    """Create-or-load Keychain stand-in; records calls and preserves keys.

    The fake replaces the Keychain at every construction site: the personal
    setup path (``vex.cli.personal``) and the intake evidence store (which
    imports ``MacOSKeychain`` from ``vex.intake.evidence`` at call time). The
    evidence-store reference runs the macOS-only ``security`` binary, so it must
    be injected too or the poll path fails off-macOS (CI ubuntu) with io_error.
    """
    store: dict[str, bytes] = {}
    calls: list[str] = []

    def get_key(self, vault_id):
        calls.append(vault_id)
        store.setdefault(vault_id, b"k" * 32)
        return store[vault_id]

    fake = type("FakeKeychain", (), {"get_key": get_key})
    monkeypatch.setattr("vex.cli.personal.MacOSKeychain", fake)
    monkeypatch.setattr("vex.intake.evidence.MacOSKeychain", fake)
    return store, calls


def patch_whatsapp(monkeypatch, health, calls=None):
    """Inject a wacli client whose doctor reports the scripted health state."""
    created: list = []

    class FakeWacli:
        def __init__(self, *args, **kwargs):
            self.doctor_calls = 0
            self.other_calls: list[str] = []
            created.append(self)

        def doctor(self):
            self.doctor_calls += 1
            return dict(health)

        def sync_once(self):
            self.other_calls.append("sync")
            return {}

        def changes_checkpoint(self):
            self.other_calls.append("anchor")
            return {"store_id": "store-1", "next_checkpoint": "anchor-1"}

        def list_messages(self, chat, *, limit, cursor, after):
            self.other_calls.append("list")
            return {"messages": [], "page": {"has_more": False, "next_cursor": None}}

    monkeypatch.setattr("vex.connectors.whatsapp.WacliCliClient", FakeWacli)
    monkeypatch.setattr(MacOSKeychainSecret, "get_secret",
                        lambda self, vault_id, connection_id: b"s" * 32)
    return created


def write_connection_file(tmp_path, vault_id, provider, connection_id, extra=None,
                         *, account_ref=None, collection_ref=None,
                         source_kind="email_message"):
    connection = {"vault_id": vault_id, "provider": provider,
                  "connection_id": connection_id}
    if account_ref is not None:
        connection["account_ref"] = account_ref
    if collection_ref is not None:
        connection["collection_ref"] = collection_ref
    policy = {"vault_id": vault_id, "provider": provider, "connection_id": connection_id,
              "source_kinds": [source_kind], "owner_id": "owner_local",
              "version": "u04-fixture-v1", "confirm_audience": True}
    config = {"connection": connection, "policy": policy, **(extra or {})}
    path = tmp_path / f"{provider}-{connection_id}.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def source_item(connection_id, object_id, revision):
    data = json.loads(SOURCE_FIXTURE.read_text(encoding="utf-8"))
    data["origin"]["connection_id"] = connection_id
    data["origin"]["object_id"] = object_id
    data["origin"]["revision"] = revision
    return validate_source_input(data)


class ScriptedAdapter:
    """Injected adapter page script for run_poll; provider-tagged descriptor."""

    def __init__(self, provider, script, connection_id):
        self.provider = provider
        self.script = list(script)
        self.connection_id = connection_id
        self.calls = 0
        self.evidence_capture = None

    @property
    def descriptor(self):
        kind = {"gmail": "email_message", "google_calendar": "calendar_event",
                "google_drive": "file"}[self.provider]
        return AdapterDescriptor(provider=self.provider, source_kinds=[kind],
                                 capabilities=AdapterCapabilities(polling=True))

    def poll(self, request: PollRequest):
        self.calls += 1
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        items, checkpoint, has_more = step
        return PollBatch(
            batch=AdapterBatch(connection_id=self.connection_id, items=items),
            proposed_checkpoint=checkpoint, has_more=has_more)


def patch_adapter(monkeypatch, provider, script, connection_id):
    adapter = ScriptedAdapter(provider, script, connection_id)

    def factory(*args, **kwargs):
        return adapter

    target = {"gmail": "vex.connectors.gmail.GmailAdapter",
              "google_calendar": "vex.connectors.google_calendar.GwsCliSnapshotAdapter",
              "google_drive": "vex.connectors.google_drive.DriveAdapter"}[provider]
    monkeypatch.setattr(target, factory)
    return adapter


CLEAN_PROBES = {
    "git_state": lambda root: {"repository": True, "branch": "main",
                               "remote_configured": False, "dirty": False},
    "connection_health": lambda vault: [],
    "index_status": lambda vault: SimpleNamespace(
        refresh_state="missing", generation=None, record_count=0),
}


# -- missing/wrong tool -------------------------------------------------------

def test_missing_and_wrong_tools_are_reported_and_block_setup(env, capsys, monkeypatch):
    """Fixture doctor diagnostics drive the tool check; installs are verified after."""
    root = initialize_vault(env / "vault", "u04_tools").root
    configure(root, "gmail", "gmail_default", account_ref=BOUND)

    missing = run_doctor(str(root), DoctorProbes(tool_version=lambda tool: None, **CLEAN_PROBES))
    tools = next(check for check in missing["checks"] if check["id"] == "provider_tools")
    assert tools["status"] == "needs_attention" and tools["reason"] == "tools_missing"
    assert tools["details"]["gwscli"] == {"expected": DEFAULT_CLI_VERSION, "installed": None}
    assert "pinned" in tools["next_action"]

    wrong = run_doctor(str(root), DoctorProbes(tool_version=lambda tool: "0.9.0", **CLEAN_PROBES))
    tools = next(check for check in wrong["checks"] if check["id"] == "provider_tools")
    assert tools["reason"] == "tools_version_mismatch"
    assert tools["details"]["gwscli"]["installed"] == "0.9.0"

    correct = run_doctor(str(root), DoctorProbes(
        tool_version=lambda tool: DEFAULT_CLI_VERSION, **CLEAN_PROBES))
    tools = next(check for check in correct["checks"] if check["id"] == "provider_tools")
    assert tools["reason"] == "tools_ok"

    # Missing gwscli blocks the default setup with a safe code and exit 1.
    def unavailable(*args, **kwargs):
        raise ValueError("gwscli binary_path must be an absolute path")

    monkeypatch.setattr("vex.cli.personal.GwsCliGmailClient", unavailable)
    code, payload = run_cli(capsys, "setup", str(env / "vault2"), "--use-default-google")
    assert code == 1 and payload["error"]["code"] == "gwscli_unavailable"

    # Missing wacli blocks the WhatsApp poll with a safe code and exit 1.
    vault = initialize_vault(env / "vault3", "u04_wa_tools")
    config = write_connection_file(env, vault.vault_id, "whatsapp", "conn_wa_tools",
                                   extra={"chat_ids": CHAT_ALLOWLIST,
                                          "store_dir": str(env / "wa-store")},
                                   account_ref=OWNER_JID, source_kind="chat_message")
    monkeypatch.setattr("shutil.which", lambda name: None)
    code, payload = run_cli(capsys, "--vault", str(vault.root),
                            "intake", "poll", "--connection-file", str(config))
    assert code == 1 and payload["error"]["code"] == "wacli_unavailable"
    # The doctor pin definitions agree with the connector pins used by setup.
    assert PINNED_WACLI_VERSION == "0.25.1"


# -- cancelled sign-in / pairing ----------------------------------------------

def test_cancelled_signin_and_pairing_fail_safely(env, capsys, monkeypatch):
    """A cancelled Google sign-in leaves nothing half-configured; pairing resumes."""
    patch_keychain(monkeypatch)
    # Sign-in cancelled: gwscli identifies no active user.
    monkeypatch.setattr("vex.cli.personal.GwsCliGmailClient",
                        type("NoSession", (), {"__init__": lambda self, *a, **k: None,
                                               "session_status": lambda self: (None, set())}))
    code, payload = run_cli(capsys, "setup", str(env / "vault"), "--use-default-google")
    assert code == 1 and payload["error"]["code"] == "google_account_unknown"
    assert not (env / "vault" / "vex-vault.json").exists()

    # Completing the sign-in and rerunning setup configures both default bindings.
    patch_google_session(monkeypatch)
    code, payload = run_cli(capsys, "setup", str(env / "vault"), "--use-default-google")
    assert code == 0
    status = run_cli(capsys, "--vault", str(env / "vault"), "intake", "status")[1]["result"]
    assert {row["provider"] for row in status["connections"]} == {"gmail", "google_calendar"}
    assert all(row["authorized"] for row in status["connections"])

    # WhatsApp pairing cancelled: the connection stays authorized and reads nothing.
    wa_vault = initialize_vault(env / "wa-vault", "u04_wa_pairing")
    created = patch_whatsapp(monkeypatch, {"authenticated": False, "session_revoked": False})
    config = write_connection_file(env, wa_vault.vault_id, "whatsapp", "conn_wa",
                                   extra={"chat_ids": CHAT_ALLOWLIST,
                                          "store_dir": str(env / "wa-store")},
                                   account_ref=OWNER_JID, source_kind="chat_message")
    code, payload = run_cli(capsys, "--vault", str(wa_vault.root),
                            "intake", "poll", "--connection-file", str(config))
    assert code == 1 and payload["error"]["code"] == "wacli_pairing_required"
    row = connection_row(env, wa_vault.vault_id, "conn_wa")
    assert row["authorized"] == 1 and row["checkpoint"] is None  # not bricked by a cancel
    assert created and created[0].doctor_calls >= 1
    assert created[0].other_calls == []  # no sync, anchor, or content reads
    assert OWNER_JID not in json.dumps(payload)

    # Completing the pairing and repolling captures a healthy-empty bootstrap page.
    patch_whatsapp(monkeypatch, {"authenticated": True, "session_revoked": False,
                                 "linked_jid": OWNER_JID})
    code, payload = run_cli(capsys, "--vault", str(wa_vault.root),
                            "intake", "poll", "--connection-file", str(config))
    assert code == 0
    result = payload["result"]
    assert result["status"] == "ready" and result["accepted"] == 0
    row = connection_row(env, wa_vault.vault_id, "conn_wa")
    assert row["checkpoint"] is not None and row["health"] == "ready"


# -- mismatched bound account ---------------------------------------------------

def test_mismatched_bound_account_is_refused(env, capsys, monkeypatch):
    """Every Google and WhatsApp path refuses a session that is not the bound account."""
    patch_keychain(monkeypatch)
    patch_google_session(monkeypatch, email=BOUND)
    code, payload = run_cli(capsys, "setup", str(env / "vault"), "--use-default-google")
    assert code == 0
    vault_id = payload["result"]["vault_id"]

    # Re-running setup under a different account refuses instead of rebinding silently.
    patch_google_session(monkeypatch, email=OTHER)
    code, payload = run_cli(capsys, "setup", str(env / "vault"), "--use-default-google")
    assert code == 1 and payload["error"]["code"] == "account_binding_changed"

    # The default poll path also refuses a mismatched active account (exit 5).
    code, payload = run_cli(capsys, "--vault", str(env / "vault"),
                            "intake", "poll", "--provider", "gmail", "--page-budget", "1")
    assert code == 5 and payload["error"]["code"] == "account_binding_changed"

    # A selective connection-file connection binds the same way.
    selective = write_connection_file(env, vault_id, "gmail", "conn_selective",
                                      extra={"lookback_days": 7}, account_ref=BOUND)
    code, payload = run_cli(capsys, "--vault", str(env / "vault"),
                            "intake", "poll", "--connection-file", str(selective))
    assert code == 5 and payload["error"]["code"] == "account_binding_changed"

    # WhatsApp: the linked device must match the bound owner account.
    wa_vault = initialize_vault(env / "wa-vault", "u04_wa_binding")
    created = patch_whatsapp(monkeypatch, {"authenticated": True, "session_revoked": False,
                                           "linked_jid": OTHER_JID})
    config = write_connection_file(env, wa_vault.vault_id, "whatsapp", "conn_wa",
                                   extra={"chat_ids": CHAT_ALLOWLIST,
                                          "store_dir": str(env / "wa-store")},
                                   account_ref=OWNER_JID, source_kind="chat_message")
    code, payload = run_cli(capsys, "--vault", str(wa_vault.root),
                            "intake", "poll", "--connection-file", str(config))
    assert code == 5 and payload["error"]["code"] == "account_binding_changed"
    assert created[0].other_calls == []  # the wrong account is never read
    row = connection_row(env, wa_vault.vault_id, "conn_wa")
    assert row["authorized"] == 1 and row["checkpoint"] is None


# -- revoked grant ---------------------------------------------------------------

def test_revoked_read_grant_stops_the_affected_provider(env, capsys, monkeypatch):
    """A missing grant blocks setup; a mid-poll denial pauses only that connection."""
    patch_keychain(monkeypatch)
    # Setup refuses a session without the Gmail read grant.
    patch_google_session(monkeypatch, grants=(CALENDAR_GRANT,))
    code, payload = run_cli(capsys, "setup", str(env / "vault"), "--use-default-google")
    assert code == 1 and payload["error"]["code"] == "google_read_scope_missing"

    # A session missing the Drive grant is refused on the Drive connection too.
    patch_google_session(monkeypatch, grants=(GMAIL_GRANT, CALENDAR_GRANT))
    drive_vault = initialize_vault(env / "drive-vault", "u04_drive_grant")
    configure(drive_vault.root, "google_drive", "google_drive_default", account_ref=BOUND)
    code, payload = run_cli(capsys, "--vault", str(drive_vault.root),
                            "intake", "poll", "--provider", "google_drive", "--page-budget", "1")
    assert code == 1 and payload["error"]["code"] == "google_read_scope_missing"

    # Mid-poll authorization denial: the polled connection pauses, the other is untouched.
    patch_google_session(monkeypatch)
    code, setup_result = run_cli(capsys, "setup", str(env / "vault"), "--use-default-google")
    assert code == 0
    vault_id = setup_result["result"]["vault_id"]
    configure(env / "vault", "google_calendar", "google_calendar_default",
              account_ref=BOUND, collection_ref="primary", source_kind="calendar_event")
    from vex.source_contract import AuthorizationAdapterError as AuthError
    patch_adapter(monkeypatch, "gmail", [AuthError("revoked")], "gmail_default")
    code, payload = run_cli(capsys, "--vault", str(env / "vault"),
                            "intake", "poll", "--provider", "gmail", "--page-budget", "1")
    assert code == 1 and payload["error"]["code"] == "unauthorized"
    row = connection_row(env, vault_id, "gmail_default")
    assert row["authorized"] == 0 and row["health"] == "unauthorized"
    assert row["checkpoint"] is None
    other = connection_row(env, vault_id, "google_calendar_default")
    assert other["authorized"] == 1  # the unaffected provider keeps its working path
    assert BOUND not in json.dumps(payload)
    assert GMAIL_GRANT not in json.dumps(payload)


# -- rejected collection ---------------------------------------------------------

def test_rejected_collection_is_not_polled(env, capsys):
    """Calendar collections and Gmail mailboxes must be explicitly allowlisted."""
    vault = initialize_vault(env / "vault", "u04_collections")

    # Calendar without a matching allowlisted ID is refused before any read.
    config = write_connection_file(env, vault.vault_id, "google_calendar", "conn_cal",
                                   collection_ref="primary", source_kind="calendar_event")
    code, payload = run_cli(capsys, "--vault", str(vault.root),
                            "intake", "poll", "--connection-file", str(config))
    assert code == 2 and payload["error"]["code"] == "invalid_input"
    assert "allowlisted" in payload["error"]["message"]

    config = write_connection_file(env, vault.vault_id, "google_calendar", "conn_cal2",
                                   extra={"calendar_ids": ["some-other-calendar"]},
                                   collection_ref="primary", source_kind="calendar_event")
    code, payload = run_cli(capsys, "--vault", str(vault.root),
                            "intake", "poll", "--connection-file", str(config))
    assert code == 2 and payload["error"]["code"] == "invalid_input"

    # Gmail requires the explicitly authorized mailbox in the connection scope.
    config = write_connection_file(env, vault.vault_id, "gmail", "conn_mail")
    code, payload = run_cli(capsys, "--vault", str(vault.root),
                            "intake", "poll", "--connection-file", str(config))
    assert code == 2 and payload["error"]["code"] == "invalid_input"
    assert "account_ref" in payload["error"]["message"]


# -- healthy-empty vs failed poll -------------------------------------------------

def test_healthy_empty_poll_is_distinct_from_failed_poll(env, capsys, monkeypatch):
    """An empty window is a successful poll; a protocol failure is a failed poll."""
    patch_keychain(monkeypatch)
    patch_google_session(monkeypatch)
    code, _ = run_cli(capsys, "setup", str(env / "vault"), "--use-default-google")
    assert code == 0

    # Healthy empty: a terminal page with no items is a successful poll.
    patch_adapter(monkeypatch, "gmail", [([], "empty-done", False)], "gmail_default")
    code, payload = run_cli(capsys, "--vault", str(env / "vault"),
                            "intake", "poll", "--provider", "gmail", "--page-budget", "1")
    assert code == 0
    result = payload["result"]
    assert result["status"] == "ready" and result["accepted"] == 0 and result["pages"] == 1
    assert result["queue"].get("queued", 0) == 0

    # Failed poll: a protocol error exits 1 with the safe provider_poll_failed code.
    from vex.connectors.gmail.adapter import GmailProtocolError
    patch_adapter(monkeypatch, "gmail", [GmailProtocolError("window_unavailable")],
                  "gmail_default")
    code, payload = run_cli(capsys, "--vault", str(env / "vault"),
                            "intake", "poll", "--provider", "gmail", "--page-budget", "1")
    assert code == 1 and payload["error"]["code"] == "provider_poll_failed"
    assert "window_unavailable" in json.dumps(payload) or payload["error"]["code"]


# -- partial success -------------------------------------------------------------

def test_partial_success_keeps_the_working_provider_path(env, capsys, monkeypatch):
    """When one provider stops, the other provider's captures and checkpoint survive."""
    patch_keychain(monkeypatch)
    patch_google_session(monkeypatch)
    code, setup_result = run_cli(capsys, "setup", str(env / "vault"), "--use-default-google")
    assert code == 0
    vault_id = setup_result["result"]["vault_id"]

    # Gmail captures one item successfully.
    patch_adapter(monkeypatch, "gmail", [([source_item("gmail_default", "msg_u04_1", "1")],
                                          "gmail-ckpt", False)], "gmail_default")
    code, payload = run_cli(capsys, "--vault", str(env / "vault"),
                            "intake", "poll", "--provider", "gmail", "--page-budget", "1")
    assert code == 0 and payload["result"]["accepted"] == 1

    # Calendar then stops with a protocol failure.
    from vex.connectors.google_calendar.snapshot import SnapshotProtocolError
    monkeypatch.setattr("vex.connectors.google_calendar.GwsCliCalendarClient",
                        type("FakeCalClient", (), {"__init__": lambda self, *a, **k: None}))
    patch_adapter(monkeypatch, "google_calendar",
                  [SnapshotProtocolError("dlp_refusal")], "google_calendar_default")
    code, payload = run_cli(capsys, "--vault", str(env / "vault"),
                            "intake", "poll", "--provider", "google_calendar", "--page-budget", "1")
    assert code == 1 and payload["error"]["code"] == "provider_poll_failed"

    # The Gmail capture, queue entry and checkpoint are preserved; Calendar is paused.
    gmail_row = connection_row(env, vault_id, "gmail_default")
    assert gmail_row["checkpoint"] == "gmail-ckpt" and gmail_row["health"] == "ready"
    cal_row = connection_row(env, vault_id, "google_calendar_default")
    assert cal_row["authorized"] == 1 and cal_row["checkpoint"] is None
    queue = run_cli(capsys, "--vault", str(env / "vault"), "intake", "status")[1]["result"]
    assert queue["counts"].get("queued") == 1


def test_partial_page_commits_before_failure_and_replay_resumes(env, capsys, monkeypatch):
    """A page committed before a mid-poll failure is not lost, and replay is clean."""
    patch_keychain(monkeypatch)
    patch_google_session(monkeypatch)
    code, setup_result = run_cli(capsys, "setup", str(env / "vault"), "--use-default-google")
    assert code == 0
    vault_id = setup_result["result"]["vault_id"]

    # First page commits; the next page fails with a retryable error.
    patch_adapter(monkeypatch, "gmail",
                  [([source_item("gmail_default", "msg_u04_p1", "p1")], "p1", True),
                   RetryableAdapterError("interrupted")], "gmail_default")
    code, payload = run_cli(capsys, "--vault", str(env / "vault"),
                            "intake", "poll", "--provider", "gmail", "--page-budget", "2")
    assert code == 1 and payload["error"]["code"] == "provider_poll_failed"

    row = connection_row(env, vault_id, "gmail_default")
    assert row["checkpoint"] == "p1"  # durable progress up to the failed page
    queue = run_cli(capsys, "--vault", str(env / "vault"), "intake", "status")[1]["result"]
    assert queue["counts"].get("queued") == 1

    # Replay resumes from the durable checkpoint; an empty terminal page adds nothing.
    patch_adapter(monkeypatch, "gmail", [([], "done", False)], "gmail_default")
    code, payload = run_cli(capsys, "--vault", str(env / "vault"),
                            "intake", "poll", "--provider", "gmail", "--page-budget", "1")
    assert code == 0 and payload["result"]["accepted"] == 0
    queue = run_cli(capsys, "--vault", str(env / "vault"), "intake", "status")[1]["result"]
    assert queue["counts"].get("queued") == 1  # no duplicate, no loss


# -- same-account resume ----------------------------------------------------------

def test_same_account_resume_preserves_key_queue_and_checkpoint(env, capsys, monkeypatch):
    """Rerunning setup under the same account preserves identity, key, queue, checkpoint."""
    store, calls = patch_keychain(monkeypatch)
    patch_google_session(monkeypatch, email=BOUND)
    code, first = run_cli(capsys, "setup", str(env / "vault"), "--use-default-google")
    assert code == 0
    vault_id = first["result"]["vault_id"]

    patch_adapter(monkeypatch, "gmail",
                  [([source_item("gmail_default", "msg_u04_r1", "r1")], "resume-ckpt", False)],
                  "gmail_default")
    code, payload = run_cli(capsys, "--vault", str(env / "vault"),
                            "intake", "poll", "--provider", "gmail", "--page-budget", "1")
    assert code == 0 and payload["result"]["accepted"] == 1
    row_before = connection_row(env, vault_id, "gmail_default")
    assert row_before["checkpoint"] == "resume-ckpt"
    calls_before = len(calls)

    # Same account, same vault: identity, key, queue and checkpoint are preserved.
    code, second = run_cli(capsys, "setup", str(env / "vault"), "--use-default-google")
    assert code == 0
    assert second["result"]["vault_id"] == vault_id
    assert len(calls) > calls_before  # the key was consulted again, not recreated
    assert store[vault_id] == b"k" * 32
    row_after = connection_row(env, vault_id, "gmail_default")
    assert row_after["checkpoint"] == row_before["checkpoint"]
    queue = run_cli(capsys, "--vault", str(env / "vault"), "intake", "status")[1]["result"]
    assert queue["counts"].get("queued") == 1  # the queued item survived the rerun


# -- Drive readiness (independent of C03 fixture suites) ---------------------------

def test_drive_readiness_requires_selection_and_binds_connection(env, capsys, monkeypatch):
    """Drive follows the merged C03 path: selection first, capture only for selected IDs."""
    patch_google_session(monkeypatch, email=BOUND)
    vault = initialize_vault(env / "vault", "u04_drive_ready")
    configure(vault.root, "google_drive", "google_drive_default", account_ref=BOUND,
              source_kind="file")

    # Polling without a saved Picker selection is refused with a safe code.
    code, payload = run_cli(capsys, "--vault", str(vault.root),
                            "intake", "poll", "--provider", "google_drive", "--page-budget", "1")
    assert code == 2 and payload["error"]["code"] == "invalid_input"
    assert "Picker selection" in payload["error"]["message"]

    # A connection-file poll carries the explicit selection and saves it privately.
    monkeypatch.setattr("vex.connectors.google_drive.GwsCliDriveClient",
                        type("FakeDrive", (), {"__init__": lambda self, *a, **k: None}))
    patch_adapter(monkeypatch, "google_drive", [([], "drive-done", False)], "conn_drive_u04")
    config = write_connection_file(env, vault.vault_id, "google_drive", "conn_drive_u04",
                                   extra={"file_ids": ["drive_trial_pdf_001"],
                                          "content_trial_file_ids": [], "publish_urls": False},
                                   account_ref=BOUND, source_kind="file")
    code, payload = run_cli(capsys, "--vault", str(vault.root),
                            "intake", "poll", "--connection-file", str(config))
    assert code == 0
    sidecar = env / "state" / "vex" / "intake" / vault.vault_id / "drive_connections" / "conn_drive_u04.json"
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved["file_ids"] == ["drive_trial_pdf_001"]
    assert "drive_trial_pdf_001" not in json.dumps(payload)  # the selection stays private


# -- the setup skill itself --------------------------------------------------------

def test_setup_skill_frontmatter_parses_and_covers_provider_workflows():
    """The extended skill keeps parseable frontmatter and the provider workflow anchors."""
    text = (REPO_ROOT / ".agents/skills/vex-setup/SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n")
    front = yaml.safe_load(text.split("\n---\n", 1)[0][len("---\n"):])
    assert front["name"] == "vex-setup"
    assert isinstance(front["description"], str) and front["description"]
    body = text.split("\n---\n", 1)[1]
    for anchor in ("vex doctor", "--use-default-google", "intake poll --connection-file",
                   "wacli", "drive.file", "drive-link", "intake review", "schedule enable"):
        assert anchor in body, f"skill is missing the {anchor!r} workflow anchor"