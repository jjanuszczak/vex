from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from vex.sync import (
    SyncFailure,
    install_bare_repo_gate,
    inspect_conflict,
    resolve_conflict,
    sync,
    validate_candidate,
)
import vex.sync.engine as sync_engine
from vex.sync.merge import merge_body
from vex.vault import apply_batch, initialize_vault, load_snapshot, open_vault


ACTOR = "agent-test"


def git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=check,
        capture_output=True,
        env={**os.environ, "VEX_SYNC_ACTOR": ACTOR},
    )


def receivepack_command(tmp_path: Path, actor: str) -> str:
    wrapper = tmp_path / f"receive-pack-{actor}.sh"
    wrapper.write_text(f'#!/bin/sh\nVEX_SYNC_ACTOR={actor!r} exec git-receive-pack "$@"\n')
    wrapper.chmod(0o755)
    return str(wrapper)


def commit_all(root: Path, message: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-m", message)
    return git(root, "rev-parse", "HEAD").stdout.decode().strip()


def setup_remote(tmp_path: Path, *, gate: bool = True) -> tuple[Path, Path, Path, Path]:
    seed = initialize_vault(tmp_path / "seed", "vault-sync-test")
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
    git(seed.root, "config", "remote.origin.receivepack", receivepack_command(tmp_path, ACTOR))
    git(seed.root, "push", "origin", "main")
    one, two = tmp_path / "one", tmp_path / "two"
    subprocess.run(["git", "clone", str(bare), str(one)], check=True, capture_output=True)
    subprocess.run(["git", "clone", str(bare), str(two)], check=True, capture_output=True)
    for root in (one, two):
        git(root, "config", "user.name", "Fixture Agent")
        git(root, "config", "user.email", "agent@example.test")
        git(root, "config", "vex.actor", ACTOR)
        git(root, "config", "remote.origin.receivepack", receivepack_command(tmp_path, ACTOR))
    return bare, one, two, seed.root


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


def source_artifact(record_id: str) -> str:
    return (
        "---\nschema_version: 1\n"
        f"id: {record_id}\n"
        "type: source_artifact\ntitle: Synthetic file source\nowner_id: user_test\n"
        "source_kind: file\norigin:\n  provider: test_provider\n  connection_id: conn_test\n"
        "  object_kind: file\n  object_id: shared_object\n"
        "captured_at: '2026-12-10T10:00:00+08:00'\nvisibility: vault\n"
        "details:\n  name: deck.pdf\n  media_type: application/pdf\n---\n"
        "Synthetic source artifact.\n"
    )


def organization_path(root: Path) -> Path:
    vault = open_vault(root)
    relative = load_snapshot(vault).record_paths["org_seed"]
    return root / relative


def test_divergent_clones_merge_independent_records_and_push(tmp_path: Path):
    _, one, two, _ = setup_remote(tmp_path)
    (one / "Notes").mkdir()
    (one / "Notes/note_one.md").write_bytes(note("note_one", "One", "Local note.\n"))
    commit_all(one, "Add local note")
    (two / "Notes").mkdir()
    (two / "Notes/note_two.md").write_bytes(note("note_two", "Two", "Remote note.\n"))
    commit_all(two, "Add remote note")
    git(two, "push", "origin", "main")

    result = sync(open_vault(one), "origin", "main")
    assert result.status == "synced", result
    assert result.candidate_head == git(one, "rev-parse", "HEAD").stdout.decode().strip()
    assert (one / "Notes/note_one.md").exists()
    assert (one / "Notes/note_two.md").exists()
    assert (
        git(one, "rev-parse", "HEAD^1").stdout.decode().strip()
        != git(one, "rev-parse", "HEAD^2").stdout.decode().strip()
    )
    assert (
        git(two, "ls-remote", "origin", "refs/heads/main").stdout.decode().split()[0]
        == result.candidate_head
    )


def test_divergent_fields_on_one_record_merge(tmp_path: Path):
    _, one, two, _ = setup_remote(tmp_path)
    organization = organization_path(one)
    local_bytes = organization.read_bytes().replace(
        b"title: Seed Organization", b"title: Local Title"
    )
    organization.write_bytes(local_bytes)
    commit_all(one, "Change organization title")
    other = organization_path(two)
    other.write_bytes(
        other.read_bytes().replace(
            b"title: Seed Organization", b"title: Seed Organization\ndomain: remote.example"
        )
    )
    commit_all(two, "Add organization domain")
    git(two, "push", "origin", "main")

    result = sync(open_vault(one), "origin", "main")
    assert result.status == "synced", result
    content = organization_path(one).read_text()
    assert "title: Local Title" in content
    assert "domain: remote.example" in content


def test_same_field_conflict_is_inspectable_and_resolvable(tmp_path: Path):
    _, one, two, _ = setup_remote(tmp_path)
    org_one = organization_path(one)
    org_one.write_bytes(org_one.read_bytes().replace(b"Seed Organization", b"Local Title"))
    commit_all(one, "Local title edit")
    org_two = organization_path(two)
    org_two.write_bytes(org_two.read_bytes().replace(b"Seed Organization", b"Remote Title"))
    commit_all(two, "Remote title edit")
    git(two, "push", "origin", "main")

    blocked = sync(open_vault(one), "origin", "main")
    assert blocked.status == "conflict"
    assert blocked.conflict_id
    conflict = inspect_conflict(open_vault(one), blocked.conflict_id)
    assert any("title" in item.fields for item in conflict.entries)
    assert any(item.local.data and b"Local Title" in item.local.data for item in conflict.entries)

    resolution = tmp_path / "resolution"
    relative = organization_path(one).relative_to(one)
    target = resolution / relative
    target.parent.mkdir(parents=True)
    target.write_bytes(
        organization_path(one).read_bytes().replace(b"Local Title", b"Resolved Title")
    )
    resolved = resolve_conflict(open_vault(one), blocked.conflict_id, resolution)
    assert resolved.status == "synced", resolved
    assert b"Resolved Title" in organization_path(one).read_bytes()


def test_dirty_worktree_is_left_untouched(tmp_path: Path):
    _, one, _, _ = setup_remote(tmp_path)
    path = organization_path(one)
    path.write_bytes(path.read_bytes().replace(b"Seed Organization", b"Uncommitted Edit"))
    before = path.read_bytes()
    draft = one / "Notes/draft.md"
    draft.parent.mkdir(parents=True)
    draft.write_text("untracked draft\n")

    result = sync(open_vault(one), "origin", "main")
    assert result.status == "dirty_worktree"
    assert path.read_bytes() == before
    assert draft.read_text() == "untracked draft\n"
    assert {item.path for item in result.diagnostics} >= {
        organization_path(one).relative_to(one).as_posix(),
        "Notes/draft.md",
    }


def test_invalid_direct_push_is_rejected_by_bare_gate(tmp_path: Path):
    bare, one, _, _ = setup_remote(tmp_path)
    accepted_before = git(one, "ls-remote", "origin", "refs/heads/main").stdout.decode().split()[0]
    bad = one / "Accounts/bad-account.md"
    bad.parent.mkdir(parents=True)
    bad.write_text(
        "---\nschema_version: 1\nid: acct_bad\ntype: account\ntitle: Bad\nowner_id: user_test\norganization_id: missing_org\n---\n"
    )
    bad_commit = commit_all(one, "Add invalid account")
    rejected = git(one, "push", "origin", f"{bad_commit}:refs/heads/main", check=False)
    assert rejected.returncode != 0
    assert git(bare, "rev-parse", "refs/heads/main").stdout.decode().strip() == accepted_before


def test_duplicate_source_identity_is_rejected_by_bare_gate(tmp_path: Path):
    bare, one, _, _ = setup_remote(tmp_path)
    (one / "Source-Artifacts").mkdir()
    (one / "Source-Artifacts/first.md").write_text(source_artifact("src_first"))
    (one / "Source-Artifacts/second.md").write_text(source_artifact("src_second"))
    candidate = commit_all(one, "Add duplicate source identities")
    rejected = git(one, "push", "origin", f"{candidate}:refs/heads/main", check=False)
    assert rejected.returncode != 0
    assert git(bare, "rev-parse", "refs/heads/main").stdout.decode().strip() != candidate


def test_valid_candidate_branch_passes_bare_gate(tmp_path: Path):
    bare, one, _, _ = setup_remote(tmp_path)
    (one / "Notes/candidate.md").parent.mkdir()
    (one / "Notes/candidate.md").write_bytes(note("note_candidate", "Candidate", "Review.\n"))
    candidate = commit_all(one, "Prepare candidate branch")
    git(one, "push", "origin", f"{candidate}:refs/heads/review/candidate")
    accepted = git(bare, "rev-parse", "refs/heads/main").stdout.decode().strip()
    published = git(bare, "rev-parse", "refs/heads/review/candidate").stdout.decode().strip()
    assert published == candidate
    assert git(bare, "merge-base", "--is-ancestor", accepted, published).returncode == 0


def test_unauthorized_actor_is_rejected_by_bare_gate(tmp_path: Path):
    bare, one, _, _ = setup_remote(tmp_path)
    (one / "Notes/unauthorized.md").parent.mkdir(parents=True)
    (one / "Notes/unauthorized.md").write_bytes(note("note_unauthorized", "No", "Denied.\n"))
    candidate = commit_all(one, "Unauthorized candidate")
    git(one, "config", "remote.origin.receivepack", receivepack_command(tmp_path, "intruder"))
    denied = subprocess.run(
        ["git", "-C", str(one), "push", "origin", f"{candidate}:refs/heads/main"],
        capture_output=True,
        env={**os.environ, "VEX_SYNC_ACTOR": "intruder"},
    )
    assert denied.returncode != 0
    assert git(bare, "rev-parse", "refs/heads/main").stdout.decode().strip() != candidate


def test_three_way_body_merge_keeps_disjoint_edits_and_flags_overlap():
    base = "First line.\nSecond line.\nThird line.\n"
    assert merge_body(
        base,
        "Local first.\nSecond line.\nThird line.\n",
        "First line.\nSecond line.\nRemote third.\n",
    ) == ("Local first.\nSecond line.\nRemote third.\n")
    assert (
        merge_body(
            base,
            "Local first.\nSecond line.\nThird line.\n",
            "Remote first.\nSecond line.\nThird line.\n",
        )
        is None
    )


def test_delete_versus_edit_is_recoverable(tmp_path: Path):
    _, one, two, _ = setup_remote(tmp_path)
    organization_path(one).unlink()
    commit_all(one, "Delete organization")
    remote_path = organization_path(two)
    remote_path.write_bytes(remote_path.read_bytes().replace(b"Seed Organization", b"Remote Edit"))
    commit_all(two, "Edit organization")
    git(two, "push", "origin", "main")

    result = sync(open_vault(one), "origin", "main")
    assert result.status == "conflict"
    conflict = inspect_conflict(open_vault(one), result.conflict_id)
    assert any("delete versus edit" in item.reason for item in conflict.entries)
    assert any(
        item.local.data is None and item.incoming.data is not None for item in conflict.entries
    )


def test_divergent_moves_are_reported_by_record_id(tmp_path: Path):
    _, one, two, _ = setup_remote(tmp_path)
    source_one = organization_path(one)
    target_one = one / "Organizations/local-name.md"
    source_one.rename(target_one)
    commit_all(one, "Move organization locally")
    source_two = organization_path(two)
    target_two = two / "Organizations/remote-name.md"
    source_two.rename(target_two)
    commit_all(two, "Move organization remotely")
    git(two, "push", "origin", "main")

    result = sync(open_vault(one), "origin", "main")
    assert result.status == "conflict"
    conflict = inspect_conflict(open_vault(one), result.conflict_id)
    assert any(
        item.record_id == "org_seed" and "different paths" in item.reason
        for item in conflict.entries
    )


def test_remote_advance_during_publish_preserves_candidate_then_reruns(tmp_path: Path, monkeypatch):
    _, one, two, _ = setup_remote(tmp_path)
    (one / "Notes/local.md").parent.mkdir()
    (one / "Notes/local.md").write_bytes(note("note_local", "Local", "Local.\n"))
    commit_all(one, "Local change")
    (two / "Notes/remote.md").parent.mkdir()
    (two / "Notes/remote.md").write_bytes(note("note_remote", "Remote", "Remote.\n"))
    commit_all(two, "Remote change")
    git(two, "push", "origin", "main")

    original_push = sync_engine._push
    injected = False

    def advance_before_publish(
        vault, remote, branch, candidate, expected_remote, local_head, conflict_id=None
    ):
        nonlocal injected
        if not injected:
            injected = True
            (two / "Notes/third.md").write_bytes(note("note_third", "Third", "Third.\n"))
            commit_all(two, "Third concurrent change")
            git(two, "push", "origin", "main")
        return original_push(
            vault, remote, branch, candidate, expected_remote, local_head, conflict_id
        )

    monkeypatch.setattr(sync_engine, "_push", advance_before_publish)
    first = sync(open_vault(one), "origin", "main")
    assert first.status == "remote_advanced"
    retained = git(one, "rev-parse", "HEAD").stdout.decode().strip()
    assert retained == first.candidate_head
    monkeypatch.setattr(sync_engine, "_push", original_push)
    second = sync(open_vault(one), "origin", "main")
    assert second.status == "synced"
    assert all((one / "Notes" / name).exists() for name in ("local.md", "remote.md", "third.md"))


def test_candidate_validation_rejects_invalid_yaml(tmp_path: Path):
    _, one, _, _ = setup_remote(tmp_path, gate=False)
    accepted = git(one, "rev-parse", "HEAD").stdout.decode().strip()
    (one / "Notes/invalid.md").parent.mkdir()
    (one / "Notes/invalid.md").write_text("---\nid: duplicate\nid: duplicate\n---\n")
    candidate = commit_all(one, "Invalid candidate")
    validation = validate_candidate(open_vault(one), accepted, candidate, actor=ACTOR)
    assert not validation.valid
    assert any("duplicate" in issue.message for issue in validation.diagnostics)


def test_ignored_local_file_blocks_tracked_candidate_without_overwrite(tmp_path: Path):
    _, one, two, _ = setup_remote(tmp_path)
    ignored_remote = two / ".vex-local/shared.json"
    ignored_remote.parent.mkdir()
    ignored_remote.write_text("tracked candidate data")
    git(two, "add", "-f", ".vex-local/shared.json")
    git(two, "commit", "-m", "Track candidate path under ignored state")
    git(two, "push", "origin", "main")
    ignored_local = one / ".vex-local/shared.json"
    ignored_local.parent.mkdir()
    ignored_local.write_text("private local state")

    result = sync(open_vault(one), "origin", "main")
    assert result.status == "dirty_worktree"
    assert ignored_local.read_text() == "private local state"
    assert any("ignored local path" in item.message for item in result.diagnostics)


def test_rejected_publication_keeps_local_commit_for_retry(tmp_path: Path):
    _, one, _, _ = setup_remote(tmp_path)
    (one / "Notes/local.md").parent.mkdir()
    (one / "Notes/local.md").write_bytes(note("note_local", "Local", "Local.\n"))
    local_commit = commit_all(one, "Local candidate")
    git(one, "config", "remote.origin.receivepack", receivepack_command(tmp_path, "intruder"))

    rejected = sync(open_vault(one), "origin", "main")
    assert rejected.status == "invalid_candidate"
    assert git(one, "rev-parse", "HEAD").stdout.decode().strip() == local_commit
    git(one, "config", "remote.origin.receivepack", receivepack_command(tmp_path, ACTOR))
    retried = sync(open_vault(one), "origin", "main")
    assert retried.status == "synced"
    assert retried.candidate_head == local_commit


def test_unavailable_remote_returns_result_without_touching_checkout(tmp_path: Path):
    _, one, _, _ = setup_remote(tmp_path)
    before = git(one, "rev-parse", "HEAD").stdout.decode().strip()
    git(one, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    result = sync(open_vault(one), "origin", "main")
    assert result.status == "remote_unavailable"
    assert git(one, "rev-parse", "HEAD").stdout.decode().strip() == before


def test_local_only_sync_and_unknown_remote(tmp_path: Path):
    vault = initialize_vault(tmp_path / "local", "vault-local")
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
    assert sync(vault, None, "main").status == "local_only"
    with pytest.raises(SyncFailure, match="not configured"):
        sync(vault, "missing", "main")


def test_identical_additions_on_both_sides_merge(tmp_path: Path):
    _, one, two, _ = setup_remote(tmp_path)
    (one / "Notes").mkdir()
    (one / "Notes/same.md").write_bytes(note("note_same", "Same", "Identical bytes.\n"))
    commit_all(one, "Add identical note locally")
    (two / "Notes").mkdir()
    (two / "Notes/same.md").write_bytes(note("note_same", "Same", "Identical bytes.\n"))
    commit_all(two, "Add identical note remotely")
    git(two, "push", "origin", "main")

    result = sync(open_vault(one), "origin", "main")
    assert result.status == "synced", result
    assert (one / "Notes/same.md").read_bytes() == note("note_same", "Same", "Identical bytes.\n")


def test_divergent_additions_of_one_id_are_a_conflict(tmp_path: Path):
    _, one, two, _ = setup_remote(tmp_path)
    (one / "Notes").mkdir()
    (one / "Notes/same.md").write_bytes(note("note_same", "Same", "Local version.\n"))
    commit_all(one, "Add note locally")
    (two / "Notes").mkdir()
    (two / "Notes/same.md").write_bytes(note("note_same", "Same", "Remote version.\n"))
    commit_all(two, "Add note remotely")
    git(two, "push", "origin", "main")

    result = sync(open_vault(one), "origin", "main")
    assert result.status == "conflict"
    conflict = inspect_conflict(open_vault(one), result.conflict_id)
    assert any("both sides added the same ID differently" in item.reason for item in conflict.entries)
    assert any(item.local.data and b"Local version" in item.local.data for item in conflict.entries)
    assert any(item.incoming.data and b"Remote version" in item.incoming.data for item in conflict.entries)


def test_stale_resolution_reports_and_retains_bundle(tmp_path: Path):
    _, one, two, _ = setup_remote(tmp_path)
    org_one = organization_path(one)
    org_one.write_bytes(org_one.read_bytes().replace(b"Seed Organization", b"Local Title"))
    commit_all(one, "Local title edit")
    org_two = organization_path(two)
    org_two.write_bytes(org_two.read_bytes().replace(b"Seed Organization", b"Remote Title"))
    commit_all(two, "Remote title edit")
    git(two, "push", "origin", "main")

    blocked = sync(open_vault(one), "origin", "main")
    assert blocked.status == "conflict"
    resolution = tmp_path / "resolution"
    relative = organization_path(one).relative_to(one)
    target = resolution / relative
    target.parent.mkdir(parents=True)
    target.write_bytes(
        organization_path(one).read_bytes().replace(b"Local Title", b"Resolved Title")
    )

    # The remote advances before the operator resolves.
    (two / "Notes/advance.md").parent.mkdir(parents=True, exist_ok=True)
    (two / "Notes/advance.md").write_bytes(note("note_advance", "Advance", "Advance.\n"))
    commit_all(two, "Advance remote")
    git(two, "push", "origin", "main")
    stale_remote = resolve_conflict(open_vault(one), blocked.conflict_id, resolution)
    assert stale_remote.status == "remote_advanced"
    assert any("remote head changed" in item.message for item in stale_remote.diagnostics)
    assert inspect_conflict(open_vault(one), blocked.conflict_id).entries

    # The local head also moves before a retry.
    (one / "Notes/local-advance.md").parent.mkdir(parents=True, exist_ok=True)
    (one / "Notes/local-advance.md").write_bytes(note("note_local_advance", "Local", "Local.\n"))
    commit_all(one, "Advance local")
    stale_local = resolve_conflict(open_vault(one), blocked.conflict_id, resolution)
    assert stale_local.status == "remote_advanced"
    assert any("local head changed" in item.message for item in stale_local.diagnostics)
    # The bundle survives both stale attempts.
    assert inspect_conflict(open_vault(one), blocked.conflict_id).entries


def test_resolution_supports_explicit_deletion(tmp_path: Path):
    _, one, two, _ = setup_remote(tmp_path)
    relative = organization_path(one).relative_to(one)
    (one / relative).unlink()
    commit_all(one, "Delete organization")
    remote_path = organization_path(two)
    remote_path.write_bytes(remote_path.read_bytes().replace(b"Seed Organization", b"Remote Edit"))
    commit_all(two, "Edit organization")
    git(two, "push", "origin", "main")

    blocked = sync(open_vault(one), "origin", "main")
    assert blocked.status == "conflict"
    resolution = tmp_path / "resolution"
    marker = resolution / f"{relative}.delete"
    marker.parent.mkdir(parents=True)
    marker.write_bytes(b"")

    resolved = resolve_conflict(open_vault(one), blocked.conflict_id, resolution)
    assert resolved.status == "synced", resolved
    assert not (one / relative).exists()
