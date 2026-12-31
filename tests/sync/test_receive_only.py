"""Receive-only sync acceptance: fetch and fast-forward only, never publish.

Two synthetic clones share a temporary bare remote with no network. Every test
counts receive-pack invocations through a wrapped remote and asserts that a
receive-only sync performs zero pushes.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

from vex.sync import install_bare_repo_gate, receive_sync
from vex.vault import apply_batch, initialize_vault, load_snapshot, open_vault

ACTOR = "agent-test"


def git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=check,
        capture_output=True,
        env={**os.environ, "VEX_SYNC_ACTOR": ACTOR},
    )


def receivepack_command(tmp_path: Path, actor: str, counter: Path | None = None) -> str:
    log = f"printf received\\n >> {shlex.quote(str(counter))}" if counter else "true"
    name = f"receive-pack-{actor}-{counter.name}" if counter else f"receive-pack-{actor}"
    wrapper = tmp_path / f"{name}.sh"
    wrapper.write_text(f"#!/bin/sh\n{log}\nVEX_SYNC_ACTOR={actor!r} exec git-receive-pack \"$@\"\n")
    wrapper.chmod(0o755)
    return str(wrapper)


def push_count(counter: Path) -> int:
    return counter.read_text().count("received") if counter.exists() else 0


def reset_pushes(counter: Path) -> None:
    """Ignore fixture publishes so only the action under test is counted."""
    counter.write_text("")


def commit_all(root: Path, message: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-m", message)
    return git(root, "rev-parse", "HEAD").stdout.decode().strip()


def setup_remote(
    tmp_path: Path, *, gate: bool = True, counter: Path | None = None
) -> tuple[Path, Path, Path]:
    seed = initialize_vault(tmp_path / "seed", "vault-receive-test")
    git(seed.root, "config", "user.name", "Fixture Agent")
    git(seed.root, "config", "user.email", "agent@example.test")
    apply_batch(
        seed,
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
    git(seed.root, "branch", "-M", "main")
    commit_all(seed.root, "Initialize fixture vault")
    bare = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", "--initial-branch=main", str(bare)],
        check=True,
        capture_output=True,
    )
    if gate:
        install_bare_repo_gate(bare, vault_id=seed.vault_id, branch="main", authorized_actor=ACTOR)
    git(seed.root, "remote", "add", "origin", str(bare))
    git(seed.root, "config", "remote.origin.receivepack", receivepack_command(tmp_path, ACTOR, counter))
    git(seed.root, "push", "origin", "main")
    one, two = tmp_path / "one", tmp_path / "two"
    for name in (one, two):
        subprocess.run(["git", "clone", str(bare), str(name)], check=True, capture_output=True)
        git(name, "config", "user.name", "Fixture Agent")
        git(name, "config", "user.email", "agent@example.test")
        git(name, "config", "vex.actor", ACTOR)
        git(name, "config", "remote.origin.receivepack", receivepack_command(tmp_path, ACTOR, counter))
    return bare, one, two


def note(record_id: str, title: str, body: str) -> bytes:
    return (
        "---\n"
        "schema_version: 1\n"
        f"id: {record_id}\n"
        "type: note\n"
        f"title: {title}\n"
        "owner_id: user_test\n"
        "note_kind: context\n"
        "---\n"
        f"{body}"
    ).encode()


def organization_path(root: Path) -> Path:
    vault = open_vault(root)
    relative = load_snapshot(vault).record_paths["org_seed"]
    return root / relative


def test_receive_only_fast_forwards_stale_upstream_without_pushing(tmp_path: Path):
    counter = tmp_path / "pushes.log"
    _, one, two = setup_remote(tmp_path, counter=counter)
    (two / "Notes").mkdir()
    (two / "Notes/note_remote.md").write_bytes(note("note_remote", "Remote", "Shared.\n"))
    remote_tip = commit_all(two, "Add remote note")
    git(two, "push", "origin", "main")

    reset_pushes(counter)
    result = receive_sync(open_vault(one), "origin", "main")
    assert result.status == "synced", result
    assert git(one, "rev-parse", "HEAD").stdout.decode().strip() == remote_tip
    assert (one / "Notes/note_remote.md").exists()
    assert git(two, "ls-remote", "origin", "refs/heads/main").stdout.decode().split()[0] == remote_tip
    assert push_count(counter) == 0


def test_receive_only_returns_up_to_date_for_equal_tips(tmp_path: Path):
    counter = tmp_path / "pushes.log"
    _, one, _ = setup_remote(tmp_path, counter=counter)
    reset_pushes(counter)
    result = receive_sync(open_vault(one), "origin", "main")
    assert result.status == "up_to_date", result
    assert result.local_head == result.remote_head
    assert push_count(counter) == 0


def test_receive_only_refuses_deleted_remote_branch_without_pushing(tmp_path: Path):
    counter = tmp_path / "pushes.log"
    bare, one, _ = setup_remote(tmp_path, counter=counter)
    git(bare, "update-ref", "-d", "refs/heads/main")
    head_before = git(one, "rev-parse", "HEAD").stdout.decode().strip()

    reset_pushes(counter)
    result = receive_sync(open_vault(one), "origin", "main")
    assert result.status == "receive_refused", result
    assert any("does not exist" in item.message for item in result.diagnostics)
    assert git(one, "rev-parse", "HEAD").stdout.decode().strip() == head_before
    assert push_count(counter) == 0


def test_receive_only_refuses_outgoing_commits_without_pushing(tmp_path: Path):
    counter = tmp_path / "pushes.log"
    bare, one, _ = setup_remote(tmp_path, counter=counter)
    accepted_before = git(bare, "rev-parse", "refs/heads/main").stdout.decode().strip()
    (one / "Notes").mkdir()
    (one / "Notes/note_local.md").write_bytes(note("note_local", "Local", "Unapproved.\n"))
    local_head = commit_all(one, "Unapproved local commit")

    reset_pushes(counter)
    result = receive_sync(open_vault(one), "origin", "main")
    assert result.status == "receive_refused", result
    assert any("unpublished" in item.message for item in result.diagnostics)
    assert git(bare, "rev-parse", "refs/heads/main").stdout.decode().strip() == accepted_before
    assert git(one, "rev-parse", "HEAD").stdout.decode().strip() == local_head
    assert push_count(counter) == 0


def test_receive_only_refuses_divergence_without_pushing(tmp_path: Path):
    counter = tmp_path / "pushes.log"
    bare, one, two = setup_remote(tmp_path, counter=counter)
    (one / "Notes").mkdir()
    (one / "Notes/note_local.md").write_bytes(note("note_local", "Local", "Local.\n"))
    local_head = commit_all(one, "Local divergence")
    (two / "Notes").mkdir()
    (two / "Notes/note_remote.md").write_bytes(note("note_remote", "Remote", "Remote.\n"))
    remote_tip = commit_all(two, "Remote divergence")
    git(two, "push", "origin", "main")

    reset_pushes(counter)
    result = receive_sync(open_vault(one), "origin", "main")
    assert result.status == "receive_refused", result
    assert any("diverged" in item.message for item in result.diagnostics)
    assert git(one, "rev-parse", "HEAD").stdout.decode().strip() == local_head
    assert git(bare, "rev-parse", "refs/heads/main").stdout.decode().strip() == remote_tip
    assert not (one / "Notes/note_remote.md").exists()
    assert push_count(counter) == 0


def test_receive_only_rejects_invalid_incoming_candidate_without_pushing(tmp_path: Path):
    counter = tmp_path / "pushes.log"
    _, one, two = setup_remote(tmp_path, gate=False, counter=counter)
    (two / "Notes").mkdir()
    (two / "Notes/invalid.md").write_text("---\nid: duplicate\nid: duplicate\n---\n")
    commit_all(two, "Invalid remote candidate")
    git(two, "push", "origin", "main")
    head_before = git(one, "rev-parse", "HEAD").stdout.decode().strip()

    reset_pushes(counter)
    result = receive_sync(open_vault(one), "origin", "main")
    assert result.status == "invalid_candidate", result
    assert git(one, "rev-parse", "HEAD").stdout.decode().strip() == head_before
    assert push_count(counter) == 0


def test_receive_only_local_only_without_remote(tmp_path: Path):
    vault = initialize_vault(tmp_path / "local", "vault-receive-local")
    git(vault.root, "config", "user.name", "Fixture Agent")
    git(vault.root, "config", "user.email", "agent@example.test")
    git(vault.root, "branch", "-M", "main")
    apply_batch(
        vault,
        [
            {
                "operation": "create",
                "frontmatter": {
                    "schema_version": 1,
                    "id": "org_local",
                    "type": "organization",
                    "title": "Local",
                    "owner_id": "user_test",
                },
                "body": "",
            }
        ],
        actor_id=ACTOR,
        operation_id="local-create",
    )
    git(vault.root, "add", "-A")
    git(vault.root, "commit", "-m", "Initial local vault")
    assert receive_sync(vault, None, "main").status == "local_only"