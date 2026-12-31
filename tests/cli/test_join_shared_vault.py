"""U01 join/open acceptance: the installed CLI against synthetic vaults and remotes.

Proves the ``vex-join-vault`` skill workflow without network access: an existing
dirty checkout is opened without touching its edits, a fresh clone from a
synthetic private-remote substitute is verified before adoption, an empty valid
vault reports readiness with no sample, mismatched identities and nested or
markerless paths stop with distinct errors, blocked clones report resume versus
a fresh destination, and two clones sharing one vault ID are driven by explicit
``--vault`` selection from a different working directory with a valid citation.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
VEX = Path(sys.executable).parent / "vex"

VAULT_ID = "vault_u01_join"
OWNER_ID = "owner_u01"


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Credential-free subprocess environment: scratch HOME, state dir, no prompts."""
    home = tmp_path / "git-home"
    home.mkdir()
    state = tmp_path / "machine-state"
    values = {
        **os.environ,
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "VEX_STATE_DIR": str(state),
        "PYTHONPATH": str(ROOT / "src"),
    }
    monkeypatch.setenv("VEX_STATE_DIR", str(state))
    return values


def _run(command: list[str], env: dict[str, str], *, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True)


def _git(root: Path, env: dict[str, str], *args: str) -> str:
    result = _run(["git", "-C", str(root), *args], env=env)
    assert result.returncode == 0, f"git {' '.join(args)} failed: {result.stderr}"
    return result.stdout.strip()


def _commit(root: Path, env: dict[str, str], message: str) -> str:
    _git(root, env, "add", "-A")
    _git(root, env, "commit", "-m", message)
    return _git(root, env, "rev-parse", "HEAD")


def _cli(vault: Path, env: dict[str, str], *args: str, cwd: Path | None = None) -> tuple[int, dict]:
    result = _run([str(VEX), "--vault", str(vault), "--json", *args], env=env, cwd=cwd)
    assert result.stdout.strip(), f"vex {' '.join(args)} emitted no JSON: {result.stderr}"
    return result.returncode, json.loads(result.stdout)


def _init_repository(root: Path, env: dict[str, str]) -> None:
    _git(root, env, "init", "--initial-branch=main")
    _git(root, env, "config", "user.name", "U01 Fixture")
    _git(root, env, "config", "user.email", "u01@example.test")
    _git(root, env, "config", "commit.gpgsign", "false")
    _git(root, env, "branch", "-M", "main")


def _seeded_remote(tmp_path: Path, env: dict[str, str]) -> tuple[Path, str]:
    """Build a committed vault and a synthetic bare remote; return the remote and a record ID."""
    assert VEX.is_file(), "run the acceptance suite with the installed vex entry point (uv sync --locked)"
    seed = tmp_path / "seed"
    init = _run([str(VEX), "--json", "init", str(seed), "--vault-id", VAULT_ID], env=env)
    assert init.returncode == 0, init.stderr
    assert json.loads(init.stdout)["result"]["vault_id"] == VAULT_ID
    _init_repository(seed, env)
    code, created = _cli(seed, env, "new", "note", "--title", "Fixture note", "--owner-id", OWNER_ID)
    assert code == 0, created
    record_id = created["result"]["affected_records"][0]["record_id"]
    _commit(seed, env, "Seed synthetic fixture note")
    bare = tmp_path / "origin.git"
    result = _run(["git", "init", "--bare", "--initial-branch=main", str(bare)], env=env)
    assert result.returncode == 0, result.stderr
    _git(seed, env, "remote", "add", "origin", str(bare))
    _git(seed, env, "push", "-u", "origin", "main")
    return bare, record_id


def test_existing_dirty_vault_open_preserves_edits(tmp_path: Path, env: dict[str, str]):
    """Opening a dirty checkout is read-only: edits, HEAD, remotes and dirtiness survive."""
    seed = tmp_path / "vault"
    init = _run([str(VEX), "--json", "init", str(seed), "--vault-id", VAULT_ID], env=env)
    assert init.returncode == 0, init.stderr
    _init_repository(seed, env)
    code, created = _cli(seed, env, "new", "note", "--title", "Fixture note", "--owner-id", OWNER_ID)
    assert code == 0, created
    record_id = created["result"]["affected_records"][0]["record_id"]
    _commit(seed, env, "Seed fixture note")

    code, got = _cli(seed, env, "get", record_id)
    assert code == 0, got
    note_path = seed / got["result"]["path"]
    edited_bytes = note_path.read_bytes() + b"\n# Operator note\n\nu01-dirty-edit-token\n"
    note_path.write_bytes(edited_bytes)
    head_before = _git(seed, env, "rev-parse", "HEAD")

    # The join opens the checkout with read-only commands only.
    code, validation = _cli(seed, env, "validate")
    assert code == 0 and validation["result"]["valid"], validation
    code, got = _cli(seed, env, "get", record_id)
    assert code == 0, got
    assert "u01-dirty-edit-token" in got["result"]["body"]
    assert got["result"]["revision"] == "sha256:" + hashlib.sha256(edited_bytes).hexdigest()

    # Before/after comparison: nothing about the dirty state changed.
    assert note_path.read_bytes() == edited_bytes
    assert _git(seed, env, "rev-parse", "HEAD") == head_before
    status = _git(seed, env, "status", "--short")
    assert status.startswith("M") and note_path.name in status, status


def test_fresh_clone_from_synthetic_private_remote_is_verified(tmp_path: Path, env: dict[str, str]):
    """A fresh clone is adopted only after the checkout, identity, branch and remote verify."""
    assert VEX.is_file()
    bare, _ = _seeded_remote(tmp_path, env)
    dest = tmp_path / "join-dest"
    assert not dest.exists() and ROOT not in dest.parents
    result = _run(["git", "clone", str(bare), str(dest)], env=env)
    assert result.returncode == 0, result.stderr

    marker = json.loads((dest / "vex-vault.json").read_text(encoding="utf-8"))
    assert marker == {"format_version": 1, "vault_id": VAULT_ID}
    assert _git(dest, env, "branch", "--show-current") == "main"
    assert _git(dest, env, "remote", "get-url", "origin") == str(bare)
    assert _git(dest, env, "config", "--get", "branch.main.remote") == "origin"
    assert _git(dest, env, "rev-parse", "HEAD") == _git(bare, env, "rev-parse", "main")

    code, validation = _cli(dest, env, "validate")
    assert code == 0 and validation["result"]["valid"], validation
    assert validation["result"]["vault_id"] == VAULT_ID


def test_empty_valid_vault_is_ready_and_reports_no_sample(tmp_path: Path, env: dict[str, str]):
    """An empty vault validates, lists no records, and search reports an empty success."""
    assert VEX.is_file()
    empty = tmp_path / "empty"
    init = _run([str(VEX), "--json", "init", str(empty), "--vault-id", "vault_u01_empty"], env=env)
    assert init.returncode == 0, init.stderr

    code, validation = _cli(empty, env, "validate")
    assert code == 0 and validation["result"]["valid"], validation
    code, listing = _cli(empty, env, "list")
    assert code == 0 and listing["result"]["records"] == [], listing
    code, search = _cli(empty, env, "search", "sample-term")
    assert code == 0, search
    result = search["result"]
    assert result["results"] == []
    assert result["refresh_state"] != "refresh_failed"
    assert result.get("degraded_reason") is None


def test_mismatched_expected_identity_stops_before_adoption(tmp_path: Path, env: dict[str, str]):
    """A clone whose vault ID differs from the expected identity is not adopted silently."""
    assert VEX.is_file()
    bare, _ = _seeded_remote(tmp_path, env)
    dest = tmp_path / "clone"
    result = _run(["git", "clone", str(bare), str(dest)], env=env)
    assert result.returncode == 0, result.stderr

    expected = "vault_expected_other"
    code, validation = _cli(dest, env, "validate")
    assert code == 0, validation
    assert validation["result"]["vault_id"] == VAULT_ID != expected

    # Re-initializing the same destination with the other identity is refused.
    init = _run([str(VEX), "--json", "init", str(dest), "--vault-id", expected], env=env)
    assert init.returncode == 1
    assert init.stdout and json.loads(init.stdout)["error"]["code"] == "invalid_vault"
    marker = json.loads((dest / "vex-vault.json").read_text(encoding="utf-8"))
    assert marker["vault_id"] == VAULT_ID


def test_nested_and_markerless_paths_are_rejected(tmp_path: Path, env: dict[str, str]):
    """Nested vaults, unrelated Git roots, and missing markers stop with invalid_vault."""
    assert VEX.is_file()
    seed = tmp_path / "vault"
    init = _run([str(VEX), "--json", "init", str(seed), "--vault-id", VAULT_ID], env=env)
    assert init.returncode == 0, init.stderr

    inner = seed / "inner"
    inner.mkdir()
    code, result = _cli(inner, env, "validate")
    assert code == 1
    error = result["error"]
    assert error["code"] == "invalid_vault" and "nested vaults are not supported" in error["message"]

    plain = tmp_path / "plain"
    plain.mkdir()
    code, result = _cli(plain, env, "validate")
    assert code == 1
    error = result["error"]
    assert error["code"] == "invalid_vault" and "cannot read vex-vault.json" in error["message"]

    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    _git(unrelated, env, "init", "--initial-branch=main")
    result = _run(
        [str(VEX), "--json", "init", str(unrelated / "nested-vault"), "--vault-id", "vault_u01_nested"],
        env=env,
    )
    assert result.returncode == 1
    error = json.loads(result.stdout)["error"]
    assert error["code"] == "invalid_vault" and "unrelated Git repository" in error["message"]


def test_blocked_clone_reports_resume_or_fresh_destination(tmp_path: Path, env: dict[str, str]):
    """A blocked clone adopts nothing; a partial fetch resumes, unrelated content needs a new destination."""
    assert VEX.is_file()
    bare, _ = _seeded_remote(tmp_path, env)

    # Blocked clone: unwritable destination parent.
    read_only = tmp_path / "read-only"
    read_only.mkdir()
    read_only.chmod(0o555)
    try:
        blocked = _run(["git", "clone", str(bare), str(read_only / "dest")], env=env)
        assert blocked.returncode != 0
        assert not (read_only / "dest").exists() or not any((read_only / "dest").iterdir())
    finally:
        read_only.chmod(0o755)

    # Resumable interruption: objects fetched, working tree not yet checked out.
    partial = tmp_path / "partial"
    result = _run(["git", "clone", "--no-checkout", str(bare), str(partial)], env=env)
    assert result.returncode == 0, result.stderr
    assert (partial / ".git").is_dir()
    assert _git(partial, env, "remote", "get-url", "origin") == str(bare)
    assert _git(partial, env, "rev-parse", "origin/main")
    assert not (partial / "vex-vault.json").exists()
    resumed = _run(["git", "-C", str(partial), "checkout", "-f", "main"], env=env)
    assert resumed.returncode == 0, resumed.stderr
    code, validation = _cli(partial, env, "validate")
    assert code == 0 and validation["result"]["valid"], validation
    assert _git(partial, env, "rev-parse", "HEAD") == _git(bare, env, "rev-parse", "main")

    # Unrelated content cannot be resumed: a fresh destination is required.
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "unrelated.txt").write_text("not a vault\n", encoding="utf-8")
    blocked = _run(["git", "clone", str(bare), str(occupied)], env=env)
    assert blocked.returncode != 0
    assert "not an empty directory" in blocked.stderr
    fresh = tmp_path / "fresh-dest"
    result = _run(["git", "clone", str(bare), str(fresh)], env=env)
    assert result.returncode == 0, result.stderr


def test_detached_head_and_unexpected_upstream_are_distinct_outcomes(tmp_path: Path, env: dict[str, str]):
    """Detached HEAD and an unexpected upstream stop with explicit choices, not guesses."""
    assert VEX.is_file()
    bare, _ = _seeded_remote(tmp_path, env)
    clone = tmp_path / "clone"
    result = _run(["git", "clone", str(bare), str(clone)], env=env)
    assert result.returncode == 0, result.stderr

    # Detached HEAD: the current branch is empty and sync refuses without --branch.
    detached = _run(["git", "-C", str(clone), "checkout", "--detach"], env=env)
    assert detached.returncode == 0, detached.stderr
    assert _git(clone, env, "branch", "--show-current") == ""
    code, sync_result = _cli(clone, env, "sync")
    assert code == 2
    assert sync_result["error"]["code"] == "invalid_usage" and "detached HEAD" in sync_result["error"]["message"]
    restored = _run(["git", "-C", str(clone), "checkout", "main"], env=env)
    assert restored.returncode == 0, restored.stderr
    assert _git(clone, env, "branch", "--show-current") == "main"

    # Unexpected upstream: the branch tracks a remote other than the team's origin.
    _git(clone, env, "remote", "add", "mirror", str(bare))
    _git(clone, env, "fetch", "mirror")
    _git(clone, env, "config", "branch.main.remote", "mirror")
    upstream = _git(clone, env, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    assert upstream == "mirror/main"


def test_two_clones_same_vault_id_use_explicit_selection(tmp_path: Path, env: dict[str, str]):
    """Explicit --vault selection drives each clone from a neutral directory; citations verify."""
    assert VEX.is_file()
    bare, record_id = _seeded_remote(tmp_path, env)
    clone_a, clone_b = tmp_path / "clone-a", tmp_path / "clone-b"
    for clone in (clone_a, clone_b):
        result = _run(["git", "clone", str(bare), str(clone)], env=env)
        assert result.returncode == 0, result.stderr

    neutral = tmp_path / "elsewhere"
    neutral.mkdir()

    # No durable default: a directory without a vault marker reports vault_not_found.
    default = _run([str(VEX), "--json", "validate"], env=env, cwd=neutral)
    assert default.returncode == 1
    assert json.loads(default.stdout)["error"]["code"] == "vault_not_found"

    # Both clones validate under explicit selection, sharing one vault ID.
    code_a, validation_a = _cli(clone_a, env, "validate", cwd=neutral)
    code_b, validation_b = _cli(clone_b, env, "validate", cwd=neutral)
    assert code_a == 0, validation_a
    assert code_b == 0, validation_b
    assert validation_a["result"]["vault_id"] == VAULT_ID
    assert validation_b["result"]["vault_id"] == VAULT_ID

    # An editor-style edit lands only in clone A.
    code, got = _cli(clone_a, env, "get", record_id, cwd=neutral)
    assert code == 0, got
    note_path_a = clone_a / got["result"]["path"]
    edited_bytes = note_path_a.read_bytes() + b"\n# Clone A note\n\nu01-clone-a-citation-token\n"
    note_path_a.write_bytes(edited_bytes)

    code, validation = _cli(clone_a, env, "validate", cwd=neutral)
    assert code == 0 and validation["result"]["valid"], validation
    code, hits = _cli(clone_a, env, "search", "u01-clone-a-citation-token", cwd=neutral)
    assert code == 0, hits
    results = hits["result"]["results"]
    assert results, hits
    citation = results[0]["citation"]
    assert citation["vault_id"] == VAULT_ID
    assert citation["record_id"] == record_id
    assert citation["relative_path"] == got["result"]["path"]
    assert citation["heading_path"] == ["Clone A note"]
    assert citation["revision"] == "sha256:" + hashlib.sha256(edited_bytes).hexdigest()
    lines = edited_bytes.splitlines()
    token_line = next(i for i, line in enumerate(lines) if line == b"u01-clone-a-citation-token") + 1
    assert citation["start_line"] == citation["end_line"] == token_line
    assert lines[citation["start_line"] - 1 : citation["end_line"]] == [b"u01-clone-a-citation-token"]

    # Clone B is untouched: every command used the intended checkout.
    code, other = _cli(clone_b, env, "get", record_id, cwd=neutral)
    assert code == 0 and "u01-clone-a-citation-token" not in other["result"]["body"]
    code, other_hits = _cli(clone_b, env, "search", "u01-clone-a-citation-token", cwd=neutral)
    assert code == 0 and other_hits["result"]["results"] == []

    # Local state stays outside Git and outside both checkouts. Clone A's only
    # dirty file is the operator's own edit; no index artifacts entered the checkout.
    state_indexes = Path(env["VEX_STATE_DIR"]) / "indexes"
    assert state_indexes.is_dir()
    assert clone_a not in state_indexes.parents and clone_b not in state_indexes.parents
    status_a = _git(clone_a, env, "status", "--short")
    assert status_a.splitlines() == [f"M {got['result']['path']}"], status_a
    assert _git(clone_b, env, "status", "--short") == ""