"""U03 ``vex doctor``: bounded, read-only installation diagnostics.

The diagnostic emits report contract v1 (see planning/work-packages/u03-vex-doctor.md).
It reuses L01 vault open, local read-only Git facts, the connector pin definitions,
O02 health and schedule reads, and the L03 index status read. It performs no poll,
fetch, login, installation, checkout write, or index rebuild, and it checks store and
index existence before opening any reader that would initialize state. Store and
index existence is checked BEFORE opening readers so absent stores stay absent.

Every check runs independently: one unavailable component never suppresses the rest.
The report carries no credentials, token-bearing remotes, raw account identifiers,
provider text, checkpoint values, evidence paths, or underlying command output.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

REPORT_VERSION = 1

STATUS_OK = "ok"
STATUS_NEEDS_ATTENTION = "needs_attention"
STATUS_UNAVAILABLE = "unavailable"
STATUS_SKIPPED = "skipped"

CHECK_ORDER = (
    "vex_runtime",
    "vault",
    "git_state",
    "provider_tools",
    "connection_health",
    "index_status",
)

GOOGLE_PROVIDERS = ("gmail", "google_calendar", "google_drive")
PROBE_TIMEOUT_SECONDS = 10.0
_SAFE_VAULT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


@dataclass(frozen=True)
class Check:
    """One diagnostic result: stable id, status, stable reason, optional safe details."""

    id: str
    status: str
    reason: str
    details: dict[str, Any] | None = None
    next_action: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "status": self.status, "reason": self.reason}
        if self.details is not None:
            data["details"] = self.details
        if self.next_action is not None:
            data["next_action"] = self.next_action
        return data


@dataclass(frozen=True)
class DoctorProbes:
    """Injectable read-only probes. Tests substitute fakes; production uses the defaults."""

    git_state: Callable[[Path], dict[str, Any]] | None = None
    tool_version: Callable[[str], str | None] | None = None
    session_status: Callable[[str], tuple[str | None, set[str]] | None] | None = None
    connection_health: Callable[[Any], list[dict[str, Any]]] | None = None
    index_status: Callable[[Any], Any] | None = None


def _sanitize_vault_id(vault_id: str) -> str:
    if _SAFE_VAULT_ID.fullmatch(vault_id):
        return vault_id
    return "vault_" + hashlib.sha256(vault_id.encode("utf-8")).hexdigest()[:12]


def _intake_state_path(vault: Any) -> Path:
    """Mirror the intake state location without the mkdir side effect of _state_path."""
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return base / "vex" / "intake" / vault.vault_id / "state.sqlite3"


def _run_git(root: Path, *args: str) -> tuple[bool, str]:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, timeout=PROBE_TIMEOUT_SECONDS,
    )
    return result.returncode == 0, result.stdout.strip()


def default_git_state(root: Path) -> dict[str, Any]:
    """Local, read-only Git facts; no fetch, no network, no checkout writes."""
    ok, inside = _run_git(root, "rev-parse", "--is-inside-work-tree")
    if not (ok and inside == "true"):
        return {"repository": False}
    ok, branch = _run_git(root, "branch", "--show-current")
    state: dict[str, Any] = {"repository": True, "branch": branch or None}
    if not ok or not branch:
        return state  # detached HEAD or unreadable branch
    _, remote = _run_git(root, "config", "--get", f"branch.{branch}.remote")
    _, merge_ref = _run_git(root, "config", "--get", f"branch.{branch}.merge")
    _, remotes = _run_git(root, "remote")
    state["remote_configured"] = bool(remotes)
    if remote and merge_ref:
        state["upstream"] = f"{remote}/{merge_ref.removeprefix('refs/heads/')}"
    _, status = _run_git(root, "status", "--porcelain")
    state["dirty"] = bool(status)
    if state.get("upstream"):
        ok, counts = _run_git(root, "rev-list", "--left-right", "--count",
                              f"{state['upstream']}...HEAD")
        if ok and counts:
            behind, ahead = (int(part) for part in counts.split())
            state["ahead"], state["behind"] = ahead, behind
    return state


def default_tool_version(tool: str) -> str | None:
    """Installed version of a provider CLI, or None when the tool is absent."""
    binary = shutil.which(tool)
    if not binary:
        return None
    result = subprocess.run([binary, "--version"], capture_output=True, text=True,
                            timeout=PROBE_TIMEOUT_SECONDS)
    if result.returncode != 0:
        return None
    text = result.stdout.strip()
    match = re.search(r"\d+(?:\.\d+)+", text)
    return match.group(0) if match else text


def default_session_status(provider: str) -> tuple[str | None, set[str]] | None:
    """Active Google session account and grants; None when gwscli is unavailable."""
    if provider not in GOOGLE_PROVIDERS:
        return None
    from vex.connectors.gmail.gwscli import GwsCliGmailClient

    try:
        client = GwsCliGmailClient()
    except ValueError:
        return None  # gwscli not installed; offline pass reports unverified state
    return client.session_status()


def _read_connection_scopes(vault: Any) -> list[dict[str, Any]] | None:
    """Configured connection scopes read-only; None when the intake store is absent."""
    path = _intake_state_path(vault)
    if not path.is_file():
        return None
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT id, provider, scope_json FROM connections ORDER BY id").fetchall()
        return [dict(row) for row in rows]
    finally:
        db.close()


class _AbsentSchedules:
    """Read-only stand-in so an absent schedule store is never initialized."""

    def get(self, connection_id: str) -> None:
        return None

    def state(self, connection_id: str) -> dict[str, Any]:
        return {"last_run": None, "consecutive_failures": 0, "backoff_until": None,
                "last_outcome": None}


def default_connection_health(vault: Any) -> list[dict[str, Any]]:
    """Reuse the O02 health read; check store existence before opening readers."""
    if not _intake_state_path(vault).is_file():
        return []
    from vex.intake.scheduling import ScheduleStore, connection_health
    from vex.intake.service import IntakeService

    service = IntakeService(vault)
    schedules_path = _intake_state_path(vault).parent / "schedules.sqlite3"
    schedules = ScheduleStore(schedules_path) if schedules_path.exists() else _AbsentSchedules()
    return connection_health(vault, intake=service, schedules=schedules)


def default_index_status(vault: Any) -> Any:
    """Reuse the L03 status read; it checks projection existence before opening anything."""
    from vex.search import index_status

    return index_status(vault)


def _check_runtime() -> Check:
    python_version = platform.python_version()
    if sys.version_info < (3, 12):
        return Check(
            "vex_runtime", STATUS_UNAVAILABLE, "runtime_python_unsupported",
            details={"python": python_version},
            next_action="run Vex with Python 3.12",
        )
    vex_version = None
    try:
        from importlib.metadata import version

        vex_version = version("vex")
    except Exception:  # noqa: BLE001 - diagnostics stay safe without package metadata
        pass
    return Check("vex_runtime", STATUS_OK, "runtime_ok",
                 details={"python": python_version, "vex_version": vex_version})


def _resolve_vault(explicit: str | None) -> tuple[Any, Check]:
    """Resolve the vault selection without raising; report invalid selections as issues."""
    from vex.vault import VaultFailure, open_vault
    from vex.vault.engine import MARKER

    invalid = Check(
        "vault", STATUS_NEEDS_ATTENTION, "vault_invalid",
        next_action="choose a valid vault root with --vault PATH",
    )
    if explicit:
        try:
            vault = open_vault(explicit)
        except (VaultFailure, OSError):
            return None, invalid
        return vault, Check("vault", STATUS_OK, "vault_loaded",
                            details={"vault_id": _sanitize_vault_id(vault.vault_id)})
    cwd = Path.cwd().resolve()
    for root in (cwd, *cwd.parents):
        if (root / MARKER).is_file():
            try:
                vault = open_vault(root)
            except (VaultFailure, OSError):
                return None, invalid
            return vault, Check("vault", STATUS_OK, "vault_loaded",
                                details={"vault_id": _sanitize_vault_id(vault.vault_id)})
    return None, Check(
        "vault", STATUS_NEEDS_ATTENTION, "vault_missing",
        next_action="select a vault with --vault PATH or initialize one with vex init",
    )


def _check_git(vault: Any, git_state: Callable[[Path], dict[str, Any]]) -> Check:
    state = git_state(vault.root)
    if not state.get("repository"):
        return Check("git_state", STATUS_NEEDS_ATTENTION, "git_not_a_repository",
                     next_action="initialize Git in the vault root")
    if not state.get("branch"):
        return Check("git_state", STATUS_NEEDS_ATTENTION, "git_detached_head",
                     details={"branch": None}, next_action="check out a branch")
    details: dict[str, Any] = {
        "branch": state["branch"],
        "remote_configured": bool(state.get("remote_configured")),
        "dirty": bool(state.get("dirty")),
    }
    if state.get("upstream"):
        details["upstream"] = state["upstream"]
        details["ahead"] = int(state.get("ahead", 0))
        details["behind"] = int(state.get("behind", 0))
    if details["dirty"]:
        return Check("git_state", STATUS_NEEDS_ATTENTION, "git_dirty_worktree",
                     details, next_action="commit or resolve local changes; sync never stashes")
    if details["remote_configured"] and not state.get("upstream"):
        return Check("git_state", STATUS_NEEDS_ATTENTION, "git_upstream_missing",
                     details, next_action="configure an upstream for the current branch")
    if details.get("ahead") or details.get("behind"):
        return Check("git_state", STATUS_NEEDS_ATTENTION, "git_upstream_diverged",
                     details, next_action="sync with the configured upstream")
    if state.get("upstream"):
        return Check("git_state", STATUS_OK, "git_ok", details)
    return Check("git_state", STATUS_OK, "git_local_only", details)


def _required_tools(connections: list[dict[str, Any]]) -> dict[str, str]:
    from vex.connectors.gmail.gwscli import DEFAULT_CLI_VERSION
    from vex.connectors.whatsapp.wacli import PINNED_WACLI_VERSION

    tools: dict[str, str] = {}
    for row in connections:
        if row["provider"] in GOOGLE_PROVIDERS:
            tools["gwscli"] = DEFAULT_CLI_VERSION
        elif row["provider"] == "whatsapp":
            tools["wacli"] = PINNED_WACLI_VERSION
    return tools


def _check_provider_tools(vault: Any, tool_version: Callable[[str], str | None]) -> Check:
    connections = _read_connection_scopes(vault)
    if not connections:
        # A connector-free vault has no missing-provider failure.
        return Check("provider_tools", STATUS_OK, "no_configured_providers")
    tools = _required_tools(connections)
    details: dict[str, Any] = {}
    missing: list[str] = []
    mismatched: list[str] = []
    for tool, pinned in tools.items():
        installed = tool_version(tool)
        details[tool] = {"expected": pinned, "installed": installed}
        if installed is None:
            missing.append(tool)
        elif installed != pinned:
            mismatched.append(tool)
    if missing:
        return Check("provider_tools", STATUS_NEEDS_ATTENTION, "tools_missing", details,
                     next_action="install the pinned provider CLIs listed in details")
    if mismatched:
        return Check("provider_tools", STATUS_NEEDS_ATTENTION, "tools_version_mismatch", details,
                     next_action="align the provider CLIs with the pinned versions")
    return Check("provider_tools", STATUS_OK, "tools_ok", details)


def _check_connection_health(
        vault: Any,
        health_probe: Callable[[Any], list[dict[str, Any]]],
        session_probe: Callable[[str], tuple[str | None, set[str]] | None],
) -> Check:
    entries = health_probe(vault)
    if not entries:
        return Check("connection_health", STATUS_OK, "no_configured_connections")
    account_refs: dict[str, str] = {}
    for row in _read_connection_scopes(vault) or []:
        try:
            scope = json.loads(row["scope_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        if scope.get("account_ref"):
            account_refs[row["id"]] = scope["account_ref"]
    connections_details: list[dict[str, Any]] = []
    binding_changed = False
    for entry in entries:
        account_status = "unverified"
        if entry["provider"] in GOOGLE_PROVIDERS and entry["connection_id"] in account_refs:
            session = None
            try:
                session = session_probe(entry["provider"])
            except Exception:  # noqa: BLE001 - offline pass reports unverified state
                session = None
            if session is not None and session[0] is not None:
                if session[0] == account_refs[entry["connection_id"]]:
                    account_status = "matched"
                else:
                    account_status = "mismatch"
                    binding_changed = True
        connections_details.append({
            "connection_id": entry["connection_id"],
            "provider": entry["provider"],
            "health": entry["health"],
            "schedule_enabled": bool(entry.get("schedule_enabled")),
            "account_status": account_status,
        })
    if binding_changed:
        return Check("connection_health", STATUS_NEEDS_ATTENTION, "account_binding_changed",
                     {"connections": connections_details},
                     next_action="rebind the connection to the active account or switch accounts")
    unhealthy = [item["health"] for item in connections_details
                 if item["health"] not in ("healthy", "empty")]
    if unhealthy:
        reason = ("reauthorization_required" if "reauthorization_required" in unhealthy
                  else "connections_attention")
        return Check("connection_health", STATUS_NEEDS_ATTENTION, reason,
                     {"connections": connections_details},
                     next_action="run vex intake health and recover the flagged connections")
    return Check("connection_health", STATUS_OK, "connections_healthy",
                 {"connections": connections_details})


def _check_index_status(vault: Any, index_probe: Callable[[Any], Any]) -> Check:
    status = index_probe(vault)
    if status.refresh_state == "ready" and status.generation:
        return Check("index_status", STATUS_OK, "index_ready",
                     {"generation": status.generation, "record_count": status.record_count})
    if status.refresh_state == "missing":
        return Check("index_status", STATUS_NEEDS_ATTENTION, "index_missing",
                     next_action="run vex index rebuild")
    if status.refresh_state == "refresh_failed":
        return Check("index_status", STATUS_NEEDS_ATTENTION, "index_refresh_failed",
                     next_action="run vex index rebuild")
    return Check("index_status", STATUS_NEEDS_ATTENTION, "index_not_ready",
                 next_action="run vex index rebuild")


def _guarded(check_id: str, run: Callable[[], Check]) -> Check:
    """Independent check errors: one unavailable component must not suppress the rest."""
    try:
        return run()
    except (TimeoutError, subprocess.TimeoutExpired):
        return Check(check_id, STATUS_UNAVAILABLE, "probe_timeout",
                     next_action="retry when the component responds")
    except Exception:  # noqa: BLE001 - diagnostics stay safe on any probe failure
        return Check(check_id, STATUS_UNAVAILABLE, "probe_failed")


def run_doctor(vault_path: str | None = None, probes: DoctorProbes | None = None) -> dict[str, Any]:
    """Run the completed diagnostic and return the report contract v1 result object."""
    probes = probes or DoctorProbes()
    git_state = probes.git_state or default_git_state
    tool_version = probes.tool_version or default_tool_version
    session_status = probes.session_status or default_session_status
    health_probe = probes.connection_health or default_connection_health
    index_probe = probes.index_status or default_index_status

    checks: list[Check] = [_guarded("vex_runtime", _check_runtime)]
    vault, vault_check = _resolve_vault(vault_path)
    checks.append(vault_check)
    sanitized_vault_id = None
    if vault_check.status == STATUS_OK and vault is not None:
        sanitized_vault_id = _sanitize_vault_id(vault.vault_id)
        dependent = (
            ("git_state", lambda: _check_git(vault, git_state)),
            ("provider_tools", lambda: _check_provider_tools(vault, tool_version)),
            ("connection_health",
             lambda: _check_connection_health(vault, health_probe, session_status)),
            ("index_status", lambda: _check_index_status(vault, index_probe)),
        )
        checks.extend(_guarded(check_id, run) for check_id, run in dependent)
    else:
        checks.extend(
            Check(check_id, STATUS_SKIPPED, "vault_unavailable")
            for check_id in CHECK_ORDER[2:]
        )
    return {
        "report_version": REPORT_VERSION,
        "vault_id": sanitized_vault_id,
        "checks": [check.to_dict() for check in checks],
    }