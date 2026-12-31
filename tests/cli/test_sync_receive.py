"""Installed-CLI sync acceptance over two synthetic clones and a bare remote.

Drives the installed ``vex`` entry point in subprocesses against temporary
vaults with no network. Receive-only syncs must perform zero pushes, counted
through a wrapped remote receive-pack.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from vex.sync import install_bare_repo_gate
from vex.vault import apply_batch, initialize_vault, open_vault

ACTOR = "u02-test-operator"
VAULT_ID = "vault_u02_sync"
ROOT = Path(__file__).parents[2]
VEX = Path(sys.executable).parent / "vex"


def _run(command: list[str], *, cwd: Path | None = None, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True)


def _git(root: Path, env: dict[str, str], *args: str, check: bool = True) -> str:
    result = _run(["git", "-C", str(root), *args], env=env)
    if check and result.returncode:
        raise AssertionError(f"git {' '.join(args)} failed: {result.stderr}")
    return result.stdout.strip()


def _commit(root: Path, env: dict[str, str], message: str) -> str:
    _git(root, env, "add", "-A")
    _git(root, env, "commit", "-m", message)
    return _git(root, env, "rev-parse", "HEAD")


def _cli(root: Path, env: dict[str, str], *args: str) -> tuple[int, dict]:
    result = _run([str(VEX), "--vault", str(root), "--json", *args], cwd=root, env=env)
    assert result.stdout.strip(), f"vex {' '.join(args)} emitted no JSON: {result.stderr}"
    return result.returncode, json.loads(result.stdout)


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "git-home"
    home.mkdir()
    state = tmp_path / "machine-state"
    return {
        **os.environ,
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "VEX_STATE_DIR": str(state),
        "VEX_SYNC_ACTOR": ACTOR,
        "PYTHONPATH": str(ROOT / "src"),
    }


def _receivepack(env: dict[str, str], tmp_path: Path, actor: str, counter: Path | None) -> str:
    log = f"printf received\\n >> {shlex.quote(str(counter))}" if counter else "true"
    name = f"receive-pack-{actor}-{counter.name}" if counter else f"receive-pack-{actor}"
    wrapper = tmp_path / f"{name}.sh"
    wrapper.write_text(f"#!/bin/sh\n{log}\nVEX_SYNC_ACTOR={actor!r} exec git-receive-pack \"$@\"\n")
    wrapper.chmod(0o755)
    return str(wrapper)


def _setup(tmp_path: Path, env: dict[str, str], *, counter: Path | None = None) -> tuple[Path, Path, Path]:
    assert VEX.is_file(), "run with the installed vex entry point (uv sync --locked)"
    seed = initialize_vault(tmp_path / "seed", VAULT_ID).root
    _git(seed, env, "config", "user.name", "U02 Fixture")
    _git(seed, env, "config", "user.email", "u02@example.test")
    _git(seed, env, "config", "commit.gpgsign", "false")
    apply_batch(
        open_vault(seed),
        [
            {
                "operation": "create",
                "frontmatter": {
                    "schema_version": 1,
                    "id": "org_seed",
                    "type": "organization",
                    "title": "Seed Organization",
                    "owner_id": "user_test",
                },
                "body": "Seed body.\n",
            }
        ],
        actor_id=ACTOR,
        operation_id="seed-organization",
    )
    _git(seed, env, "branch", "-M", "main")
    _commit(seed, env, "Initialize fixture vault")
    bare = tmp_path / "origin.git"
    init = _run(["git", "init", "--bare", "--initial-branch=main", str(bare)], env=env)
    assert init.returncode == 0, init.stderr
    install_bare_repo_gate(bare, vault_id=VAULT_ID, branch="main", authorized_actor=ACTOR)
    _git(seed, env, "remote", "add", "origin", str(bare))
    _git(seed, env, "config", "remote.origin.receivepack", _receivepack(env, tmp_path, ACTOR, counter))
    _git(seed, env, "push", "-u", "origin", "main")
    clones = []
    for name in ("clone-a", "clone-b"):
        clone = tmp_path / name
        result = _run(["git", "clone", str(bare), str(clone)], env=env)
        assert result.returncode == 0, result.stderr
        _git(clone, env, "config", "user.name", "U02 Fixture")
        _git(clone, env, "config", "user.email", "u02@example.test")
        _git(clone, env, "config", "commit.gpgsign", "false")
        _git(clone, env, "config", "vex.actor", ACTOR)
        _git(clone, env, "config", "remote.origin.receivepack", _receivepack(env, tmp_path, ACTOR, counter))
        clones.append(clone)
    return bare, clones[0], clones[1]


def _reset(counter: Path) -> None:
    counter.write_text("")


def _pushes(counter: Path) -> int:
    return counter.read_text().count("received") if counter.exists() else 0


def _note_path(clone: Path, env: dict[str, str], record_id: str) -> Path:
    code, result = _cli(clone, env, "get", record_id)
    assert code == 0, result
    return clone / result["result"]["path"]


def _note(record_id: str, title: str) -> bytes:
    return (
        "---\nschema_version: 1\n"
        f"id: {record_id}\n"
        "type: note\n"
        f"title: {title}\n"
        "owner_id: user_test\n"
        "note_kind: context\n"
        "---\n"
        "Synthetic body.\n"
    ).encode()


def test_cli_receive_only_gets_shared_changes_without_pushing(tmp_path: Path, env: dict[str, str]):
    counter = tmp_path / "pushes.log"
    bare, clone_a, clone_b = _setup(tmp_path, env, counter=counter)
    shared = clone_b / "Notes" / "shared.md"
    shared.parent.mkdir(parents=True)
    shared.write_bytes(_note("note_shared", "Shared"))
    remote_tip = _commit(clone_b, env, "Publish shared note")
    _git(clone_b, env, "push", "origin", "main")
    _reset(counter)

    code, result = _cli(clone_a, env, "sync", "--receive-only", "--remote", "origin", "--branch", "main")
    assert code == 0, result
    assert result["result"]["status"] == "synced", result
    assert _git(clone_a, env, "rev-parse", "HEAD") == remote_tip
    assert shared.exists()
    assert _git(bare, env, "rev-parse", "refs/heads/main") == remote_tip
    assert _pushes(counter) == 0


def test_cli_receive_only_refuses_deleted_remote_branch(tmp_path: Path, env: dict[str, str]):
    counter = tmp_path / "pushes.log"
    bare, clone_a, _ = _setup(tmp_path, env, counter=counter)
    _git(bare, env, "update-ref", "-d", "refs/heads/main")
    head_before = _git(clone_a, env, "rev-parse", "HEAD")
    _reset(counter)

    code, result = _cli(clone_a, env, "sync", "--receive-only", "--remote", "origin", "--branch", "main")
    assert code == 4, result
    assert result["result"]["status"] == "receive_refused", result
    assert any("does not exist" in item["message"] for item in result["result"]["diagnostics"])
    assert _git(clone_a, env, "rev-parse", "HEAD") == head_before
    assert _pushes(counter) == 0


def test_cli_receive_only_refuses_divergence_and_keeps_local_commit(
    tmp_path: Path, env: dict[str, str]
):
    counter = tmp_path / "pushes.log"
    bare, clone_a, clone_b = _setup(tmp_path, env, counter=counter)
    local_note = clone_a / "Notes" / "local.md"
    local_note.parent.mkdir(parents=True)
    local_note.write_bytes(_note("note_local", "Local"))
    local_head = _commit(clone_a, env, "Local divergence")
    remote_note = clone_b / "Notes" / "remote.md"
    remote_note.parent.mkdir(parents=True)
    remote_note.write_bytes(_note("note_remote", "Remote"))
    remote_tip = _commit(clone_b, env, "Remote divergence")
    _git(clone_b, env, "push", "origin", "main")
    _reset(counter)

    code, result = _cli(clone_a, env, "sync", "--receive-only", "--remote", "origin", "--branch", "main")
    assert code == 4, result
    assert result["result"]["status"] == "receive_refused", result
    assert any("diverged" in item["message"] for item in result["result"]["diagnostics"])
    assert _git(clone_a, env, "rev-parse", "HEAD") == local_head
    assert _git(bare, env, "rev-parse", "refs/heads/main") == remote_tip
    assert not (clone_a / "Notes" / "remote.md").exists()
    assert _pushes(counter) == 0


def test_cli_receive_only_never_publishes_dirty_or_untracked_work(
    tmp_path: Path, env: dict[str, str]
):
    counter = tmp_path / "pushes.log"
    bare, clone_a, _ = _setup(tmp_path, env, counter=counter)
    org = _note_path(clone_a, env, "org_seed")
    org.write_bytes(org.read_bytes().replace(b"Seed Organization", b"Uncommitted Edit"))
    org_before = org.read_bytes()
    draft = clone_a / "Notes" / "private-draft.md"
    draft.parent.mkdir(parents=True)
    draft.write_text("private untracked draft\n")
    accepted_before = _git(bare, env, "rev-parse", "refs/heads/main")
    _reset(counter)

    code, result = _cli(clone_a, env, "sync", "--receive-only", "--remote", "origin", "--branch", "main")
    assert code == 4, result
    assert result["result"]["status"] == "dirty_worktree", result
    assert org.read_bytes() == org_before
    assert draft.read_text() == "private untracked draft\n"
    remote_tree = _git(bare, env, "ls-tree", "-r", "--name-only", "refs/heads/main")
    assert "Notes/private-draft.md" not in remote_tree
    assert _git(bare, env, "rev-parse", "refs/heads/main") == accepted_before
    assert _pushes(counter) == 0


def test_cli_receive_only_refuses_unapproved_commits(tmp_path: Path, env: dict[str, str]):
    counter = tmp_path / "pushes.log"
    bare, clone_a, _ = _setup(tmp_path, env, counter=counter)
    note = clone_a / "Notes" / "unapproved.md"
    note.parent.mkdir(parents=True)
    note.write_bytes(_note("note_unapproved", "Unapproved"))
    local_head = _commit(clone_a, env, "Unapproved local commit")
    accepted_before = _git(bare, env, "rev-parse", "refs/heads/main")
    _reset(counter)

    code, result = _cli(clone_a, env, "sync", "--receive-only", "--remote", "origin", "--branch", "main")
    assert code == 4, result
    assert result["result"]["status"] == "receive_refused", result
    assert any("unpublished" in item["message"] for item in result["result"]["diagnostics"])
    assert _git(clone_a, env, "rev-parse", "HEAD") == local_head
    assert _git(bare, env, "rev-parse", "refs/heads/main") == accepted_before
    assert _pushes(counter) == 0


def test_cli_sync_converges_independent_edits_after_remote_advance(
    tmp_path: Path, env: dict[str, str]
):
    bare, clone_a, clone_b = _setup(tmp_path, env)
    local_note = clone_a / "Notes" / "local.md"
    local_note.parent.mkdir(parents=True)
    local_note.write_bytes(_note("note_local", "Local"))
    local_head = _commit(clone_a, env, "Local independent edit")
    remote_note = clone_b / "Notes" / "remote.md"
    remote_note.parent.mkdir(parents=True)
    remote_note.write_bytes(_note("note_remote", "Remote"))
    _commit(clone_b, env, "Remote independent edit")
    _git(clone_b, env, "push", "origin", "main")

    code, result = _cli(clone_a, env, "sync", "--remote", "origin", "--branch", "main")
    assert code == 0, result
    assert result["result"]["status"] == "synced", result
    assert (clone_a / "Notes" / "local.md").exists()
    assert (clone_a / "Notes" / "remote.md").exists()
    merged_head = _git(clone_a, env, "rev-parse", "HEAD")
    assert local_head in _git(clone_a, env, "rev-list", "--parents", "-n", "1", merged_head).split()
    assert _git(bare, env, "rev-parse", "refs/heads/main") == merged_head
    assert _git(clone_a, env, "ls-remote", "origin", "refs/heads/main").split()[0] == merged_head


def test_cli_sync_rejects_unauthorized_actor_on_protected_branch(
    tmp_path: Path, env: dict[str, str]
):
    bare, clone_a, _ = _setup(tmp_path, env)
    note = clone_a / "Notes" / "unapproved.md"
    note.parent.mkdir(parents=True)
    note.write_bytes(_note("note_unapproved", "Unapproved"))
    local_head = _commit(clone_a, env, "Unapproved local commit")
    accepted_before = _git(bare, env, "rev-parse", "refs/heads/main")
    _git(clone_a, env, "config", "remote.origin.receivepack", _receivepack(env, tmp_path, "intruder", None))

    code, result = _cli(clone_a, env, "sync", "--remote", "origin", "--branch", "main")
    assert code == 2, result
    assert result["result"]["status"] == "invalid_candidate", result
    assert _git(bare, env, "rev-parse", "refs/heads/main") == accepted_before
    assert _git(clone_a, env, "rev-parse", "HEAD") == local_head


def test_cli_conflict_show_and_resolve_preserve_competing_edits(
    tmp_path: Path, env: dict[str, str]
):
    bare, clone_a, clone_b = _setup(tmp_path, env)
    org_a = _note_path(clone_a, env, "org_seed")
    org_a.write_bytes(org_a.read_bytes().replace(b"Seed Organization", b"Local Title"))
    _commit(clone_a, env, "Local title edit")
    org_b = _note_path(clone_b, env, "org_seed")
    org_b.write_bytes(org_b.read_bytes().replace(b"Seed Organization", b"Remote Title"))
    _commit(clone_b, env, "Remote title edit")
    _git(clone_b, env, "push", "origin", "main")

    code, result = _cli(clone_a, env, "sync", "--remote", "origin", "--branch", "main")
    assert code == 4, result
    assert result["result"]["status"] == "conflict", result
    conflict_id = result["result"]["conflict_id"]

    show_code, detail = _cli(clone_a, env, "conflict", "show", conflict_id)
    assert show_code == 0, detail
    entry = next(item for item in detail["result"]["entries"] if item["record_id"] == "org_seed")
    assert "title" in entry["fields"]
    assert "Seed Organization" in entry["base"]["content"]
    assert "Local Title" in entry["local"]["content"]
    assert "Remote Title" in entry["incoming"]["content"]

    # Prepare the resolution in a private directory outside both clones.
    resolution = tmp_path / "private-resolution"
    resolved_path = resolution / entry["path"]
    resolved_path.parent.mkdir(parents=True)
    resolved_path.write_bytes(org_a.read_bytes().replace(b"Local Title", b"Resolved Title"))
    resolve_code, resolved = _cli(
        clone_a, env, "conflict", "resolve", conflict_id, "--from", str(resolution)
    )
    assert resolve_code == 0, resolved
    assert resolved["result"]["status"] == "synced", resolved
    assert b"Resolved Title" in org_a.read_bytes()
    accepted_head = _git(bare, env, "rev-parse", "refs/heads/main")
    assert accepted_head == resolved["result"]["remote_head"]
    assert _git(clone_a, env, "rev-parse", "HEAD") == accepted_head

    # Revalidation passes and the competing versions stay inspectable for review.
    code, valid = _cli(clone_a, env, "validate")
    assert code == 0 and valid["result"]["valid"], valid
    show_again = _cli(clone_a, env, "conflict", "show", conflict_id)
    assert show_again[0] == 0, show_again
    assert any("Local Title" in item["local"]["content"] for item in show_again[1]["result"]["entries"])