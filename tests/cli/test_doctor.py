"""U03 ``vex doctor``: report contract v1, isolation, and no-side-effect acceptance."""

from __future__ import annotations

import hashlib
import json
import socket
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from vex.cli.doctor import CHECK_ORDER, DoctorProbes, REPORT_VERSION, run_doctor
from vex.cli.main import main
from vex.intake.service import IntakeService, PolicyRule
from vex.source_contract import ConnectionConfig
from vex.vault import initialize_vault, open_vault

VAULT_ID = "doctor_contract"
ALLOWED_STATUSES = {"ok", "needs_attention", "unavailable", "skipped"}


def make_vault(base: Path) -> Path:
    root = initialize_vault(base / "vault", VAULT_ID).root
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    staged = subprocess.run(["git", "-C", str(root), "status", "--porcelain"],
                            capture_output=True, text=True).stdout
    if staged.strip():  # a repeated init over an existing vault leaves nothing to commit
        subprocess.run(
            ["git", "-C", str(root), "-c", "user.name=doctor",
             "-c", "user.email=doctor@local.test", "commit", "-m", "vault init", "--quiet"],
            check=True,
        )
    return root


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Isolate all local state roots so doctor probes can prove they write nothing."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "share"))
    monkeypatch.setenv("VEX_EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def vault_root(env):
    return make_vault(env)


def vault_root_for(env):
    """A fresh synthetic vault for unit-level tests that pass explicit paths."""
    return make_vault(env)


def configure_connection(vault_root, provider="gmail", connection_id="gmail_default",
                         account_ref=None):
    vault = open_vault(vault_root)
    service = IntakeService(vault)
    connection = ConnectionConfig(
        vault_id=VAULT_ID, provider=provider, connection_id=connection_id,
        account_ref=account_ref,
    )
    policy = PolicyRule(
        vault_id=VAULT_ID, provider=provider, connection_id=connection_id,
        source_kinds=frozenset({"email_message"}), owner_id="u_test", version="1",
    )
    service.configure(connection, policy)
    return vault


def snapshot_tree(root):
    entries = {}
    for path in sorted(Path(root).rglob("*")):
        rel = str(path.relative_to(root))
        entries[rel + ("/" if path.is_dir() else "")] = (
            None if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
        )
    return entries


def git_status(root):
    result = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "--branch"],
        capture_output=True, text=True,
    )
    return result.stdout


def cli_doctor(capsys, *args):
    code = main(["--json", *args, "doctor"])
    captured = capsys.readouterr()
    return code, json.loads(captured.out)


def check_by_id(result, check_id):
    return next(check for check in result["checks"] if check["id"] == check_id)


def test_no_vault_runs_independent_checks_and_skips_dependents(env, capsys):
    before = snapshot_tree(env)
    code, payload = cli_doctor(capsys)
    assert code == 0
    assert payload["cli_version"] == 1 and payload["command"] == "doctor"
    result = payload["result"]
    assert result["report_version"] == REPORT_VERSION == 1
    assert result["vault_id"] is None
    assert [check["id"] for check in result["checks"]] == list(CHECK_ORDER)
    vault_check = check_by_id(result, "vault")
    assert vault_check["status"] == "needs_attention"
    assert vault_check["reason"] == "vault_missing"
    assert "--vault" in vault_check["next_action"]
    assert check_by_id(result, "vex_runtime")["status"] == "ok"
    for check_id in CHECK_ORDER[2:]:
        skipped = check_by_id(result, check_id)
        assert skipped["status"] == "skipped"
        assert skipped["reason"] == "vault_unavailable"
    assert snapshot_tree(env) == before


def test_wrong_vault_selection_skips_dependents(env, capsys):
    plain = env / "plain"
    plain.mkdir()
    code, payload = cli_doctor(capsys, "--vault", str(plain))
    assert code == 0
    vault_check = check_by_id(payload["result"], "vault")
    assert vault_check["status"] == "needs_attention"
    assert vault_check["reason"] == "vault_invalid"
    assert all(check_by_id(payload["result"], cid)["status"] == "skipped"
               for cid in CHECK_ORDER[2:])

    broken = env / "broken"
    broken.mkdir()
    (broken / "vex-vault.json").write_text("{not json")
    code, payload = cli_doctor(capsys, "--vault", str(broken))
    assert code == 0
    assert check_by_id(payload["result"], "vault")["reason"] == "vault_invalid"


def test_discovery_from_within_vault_loads_sanitized_identity(vault_root, env, monkeypatch, capsys):
    monkeypatch.chdir(vault_root)
    code, payload = cli_doctor(capsys)
    assert code == 0
    assert payload["result"]["vault_id"] == VAULT_ID
    assert check_by_id(payload["result"], "vault")["reason"] == "vault_loaded"


def test_connector_free_vault_has_no_missing_provider_failure(vault_root, env, capsys):
    before_tree = snapshot_tree(env)
    before_git = git_status(vault_root)
    code, payload = cli_doctor(capsys, "--vault", str(vault_root))
    assert code == 0
    result = payload["result"]
    tools = check_by_id(result, "provider_tools")
    assert tools["status"] == "ok" and tools["reason"] == "no_configured_providers"
    connections = check_by_id(result, "connection_health")
    assert connections["status"] == "ok" and connections["reason"] == "no_configured_connections"
    git = check_by_id(result, "git_state")
    assert git["status"] == "ok" and git["reason"] == "git_local_only"
    index = check_by_id(result, "index_status")
    assert index["status"] == "needs_attention" and index["reason"] == "index_missing"
    assert "vex index rebuild" in index["next_action"]
    # No state initialization and no index rebuild: the isolated roots stay absent.
    assert snapshot_tree(env) == before_tree
    assert git_status(vault_root) == before_git
    assert not (env / "state").exists()
    assert not (env / "share").exists()


def test_missing_and_wrong_tool_versions_use_pin_definitions(env, capsys):
    from vex.connectors.gmail.gwscli import DEFAULT_CLI_VERSION

    root = vault_root_for(env)
    configure_connection(root)
    clean = {
        "git_state": lambda root: {"repository": True, "branch": "main",
                                   "remote_configured": False, "dirty": False},
        "connection_health": lambda vault: [],
        "index_status": lambda vault: SimpleNamespace(
            refresh_state="missing", generation=None, record_count=0),
        "session_status": lambda provider: None,
    }
    missing = run_doctor(str(root),
                         DoctorProbes(tool_version=lambda tool: None, **clean))
    tools = check_by_id(missing, "provider_tools")
    assert tools["status"] == "needs_attention" and tools["reason"] == "tools_missing"
    assert tools["details"]["gwscli"] == {"expected": DEFAULT_CLI_VERSION, "installed": None}
    assert "pinned" in tools["next_action"]

    wrong = run_doctor(str(root),
                       DoctorProbes(tool_version=lambda tool: "1.0.0.0", **clean))
    tools = check_by_id(wrong, "provider_tools")
    assert tools["reason"] == "tools_version_mismatch"
    assert tools["details"]["gwscli"]["installed"] == "1.0.0.0"

    correct = run_doctor(str(root),
                         DoctorProbes(tool_version=lambda tool: DEFAULT_CLI_VERSION, **clean))
    assert check_by_id(correct, "provider_tools")["reason"] == "tools_ok"


def _no_session(provider):
    raise ValueError("no gwscli")


def test_wrong_bound_account_status_when_already_known(env, capsys):
    root = vault_root_for(env)
    configure_connection(root, account_ref="bound@person.test")
    entry = {"connection_id": "gmail_default", "provider": "gmail", "health": "healthy",
             "schedule_enabled": False}
    clean = {
        "git_state": lambda root: {"repository": True, "branch": "main",
                                   "remote_configured": False, "dirty": False},
        "connection_health": lambda vault: [dict(entry)],
        "index_status": lambda vault: SimpleNamespace(
            refresh_state="missing", generation=None, record_count=0),
    }
    mismatch = run_doctor(str(root), DoctorProbes(
        session_status=lambda provider: ("other@person.test", set()), **clean))
    connections = check_by_id(mismatch, "connection_health")
    assert connections["status"] == "needs_attention"
    assert connections["reason"] == "account_binding_changed"
    assert connections["details"]["connections"][0]["account_status"] == "mismatch"
    serialized = json.dumps(mismatch)
    assert "other@person.test" not in serialized and "bound@person.test" not in serialized

    matched = run_doctor(str(root), DoctorProbes(
        session_status=lambda provider: ("bound@person.test", set()), **clean))
    connections = check_by_id(matched, "connection_health")
    assert connections["reason"] == "connections_healthy"
    assert connections["details"]["connections"][0]["account_status"] == "matched"

    unavailable = run_doctor(str(root), DoctorProbes(
        session_status=_no_session, **clean))
    connections = check_by_id(unavailable, "connection_health")
    assert connections["details"]["connections"][0]["account_status"] == "unverified"


def test_absent_index_is_reported_without_rebuild(vault_root, env, capsys):
    code, payload = cli_doctor(capsys, "--vault", str(vault_root))
    assert code == 0
    index = check_by_id(payload["result"], "index_status")
    assert index["reason"] == "index_missing"
    assert "rebuild" in index["next_action"]
    assert not (env / "share").exists()  # doctor never initializes the projection


def test_stale_schedule_reports_attention(vault_root, env, capsys):
    from vex.intake.scheduling import ScheduleConfig, ScheduleStore, schedule_path

    vault = configure_connection(vault_root)
    schedules = ScheduleStore(schedule_path(vault))
    schedules.upsert(ScheduleConfig(connection_id="gmail_default", enabled=True,
                                    interval_seconds=3600))
    now = time.time()
    schedules.record_run("gmail_default", "ok", started_at=now - 7600,
                         finished_at=now - 7200)
    code, payload = cli_doctor(capsys, "--vault", str(vault_root))
    assert code == 0
    connections = check_by_id(payload["result"], "connection_health")
    assert connections["status"] == "needs_attention"
    detail = connections["details"]["connections"][0]
    assert detail["health"] == "delayed"
    assert detail["schedule_enabled"] is True


def _slow_git(root):
    raise TimeoutError("slow git")


def test_probe_timeout_is_isolated_and_reported(env, capsys):
    vault_root = vault_root_for(env)
    result = run_doctor(str(vault_root), DoctorProbes(
        git_state=_slow_git,
        tool_version=lambda tool: None,
        connection_health=lambda vault: [],
        index_status=lambda vault: SimpleNamespace(
            refresh_state="missing", generation=None, record_count=0),
    ))
    git = check_by_id(result, "git_state")
    assert git["status"] == "unavailable" and git["reason"] == "probe_timeout"
    # The remaining checks still run independently.
    assert check_by_id(result, "provider_tools")["reason"] == "no_configured_providers"
    assert check_by_id(result, "index_status")["reason"] == "index_missing"


def test_json_contract_order_and_safe_details(vault_root, env, capsys):
    configure_connection(vault_root)  # no gwscli installed -> issues coexist with exit 0
    code, payload = cli_doctor(capsys, "--vault", str(vault_root))
    assert code == 0
    assert set(payload) == {"cli_version", "command", "result"}
    result = payload["result"]
    assert result["report_version"] == 1
    assert [check["id"] for check in result["checks"]] == list(CHECK_ORDER)
    for check in result["checks"]:
        assert check["status"] in ALLOWED_STATUSES
        assert isinstance(check["reason"], str) and check["reason"]
        if "details" in check:
            assert isinstance(check["details"], dict)
    serialized = json.dumps(payload)
    assert "://" not in serialized  # no remote URLs, token-bearing remotes stay out
    assert "@" not in serialized  # no raw account identifiers
    assert "state.sqlite3" not in serialized  # no local evidence/state paths
    assert str(env) not in serialized
    # Independent failures are reported separately, and exit stays 0.
    assert check_by_id(result, "provider_tools")["reason"] == "tools_missing"
    assert check_by_id(result, "index_status")["reason"] == "index_missing"


def test_no_network_calls_and_no_writes(vault_root, env, capsys):
    commands: list[list[str]] = []
    real_run = subprocess.run

    def recording_run(cmd, *args, **kwargs):
        commands.append([str(part) for part in cmd])
        return real_run(cmd, *args, **kwargs)

    def no_network(*args, **kwargs):
        raise AssertionError("doctor must not use the network")

    before_tree = snapshot_tree(env)
    before_git = git_status(vault_root)
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(subprocess, "run", recording_run)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    try:
        code, payload = cli_doctor(capsys, "--vault", str(vault_root))
    finally:
        monkeypatch.undo()
    assert code == 0
    assert commands, "expected read-only git probes"
    assert all(command[0] == "git" for command in commands)
    assert snapshot_tree(env) == before_tree
    assert git_status(vault_root) == before_git