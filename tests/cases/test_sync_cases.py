"""CS01 Git entry-point tests: candidate acceptance, gates, competing transitions.

Two offline clones and a temporary bare remote with the test gate; no credentials.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from vex.sync import (
    inspect_conflict,
    install_bare_repo_gate,
    sync,
    validate_candidate,
)
from vex.vault import apply_batch, initialize_vault, open_vault, render_new_document

ACTOR = "agent-test"
VAULT_ID = "vault-cases-test"
FIXTURES = Path(__file__).parents[1] / "fixtures" / "cases"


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


def case_frontmatter(case_id: str, account_id: str = "acct-cases", **overrides) -> dict:
    data = {
        "schema_version": 1,
        "id": case_id,
        "type": "case",
        "title": "Synthetic case",
        "owner_id": "user_fixture",
        "account_id": account_id,
        "impact_extent": "unknown",
        "workaround_available": "unknown",
        "urgency": "unknown",
        "classification": "unclassified",
        "severity": "unknown",
        "priority": "unassessed",
        "queue_key": "cs-triage",
        "assignee_state": "unassigned",
        "received_at": "2026-12-10T09:15:00+08:00",
        "received_at_provenance": "verified_message_header",
        "status": "new",
    }
    data.update(overrides)
    return data


def event_frontmatter(event_id: str, case_id: str, kind: str, sequence: int, **overrides) -> dict:
    data = {
        "schema_version": 1,
        "id": event_id,
        "type": "case_event",
        "title": "Synthetic event",
        "owner_id": "user_fixture",
        "case_id": case_id,
        "event_kind": kind,
        "sequence": sequence,
        "actor_id": "agent-marco",
        "occurred_at": "2026-12-10T09:20:00+08:00",
        "recorded_at": "2026-12-10T09:21:00+08:00",
    }
    data.update(overrides)
    return data


def write_record(root: Path, relative: str, frontmatter: dict, body: str = "Synthetic.\n") -> Path:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(render_new_document(frontmatter, body))
    return target


def record_path(root: Path, record_id: str) -> Path:
    from vex.vault import load_snapshot

    return root / load_snapshot(open_vault(root)).record_paths[record_id]


def setup_case_remote(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    seed = initialize_vault(tmp_path / "seed", VAULT_ID)
    git(seed.root, "config", "user.name", "Fixture Agent")
    git(seed.root, "config", "user.email", "agent@example.test")
    apply_batch(
        seed,
        [
            {
                "operation": "create",
                "frontmatter": {
                    "schema_version": 1,
                    "id": "org-cases",
                    "type": "organization",
                    "title": "Cases organization",
                    "owner_id": "user_fixture",
                },
                "body": "Seed organization.\n",
            },
            {
                "operation": "create",
                "frontmatter": {
                    "schema_version": 1,
                    "id": "acct-cases",
                    "type": "account",
                    "title": "Cases account",
                    "owner_id": "user_fixture",
                    "organization_id": "org-cases",
                },
                "body": "Seed account.\n",
            },
            {
                "operation": "create",
                "frontmatter": case_frontmatter("case-seed"),
                "body": "Seed case.\n",
            },
            {
                "operation": "create",
                "frontmatter": event_frontmatter("evt-seed-opened", "case-seed", "opened", 1),
                "body": "Opening event.\n",
            },
            {
                "operation": "create",
                "frontmatter": event_frontmatter("evt-seed-acknowledged", "case-seed", "acknowledged", 2),
                "body": "Acknowledgment event.\n",
            },
        ],
        actor_id=ACTOR,
        operation_id="seed-case-vault",
    )
    git(seed.root, "branch", "-M", "main")
    commit_all(seed.root, "Initialize case fixture vault")
    bare = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", "--initial-branch=main", str(bare)],
        check=True,
        capture_output=True,
    )
    install_bare_repo_gate(bare, vault_id=VAULT_ID, branch="main", authorized_actor=ACTOR)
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


def accepted_head(bare: Path) -> str:
    return git(bare, "rev-parse", "refs/heads/main").stdout.decode().strip()


def push_candidate(one: Path, bare: Path) -> subprocess.CompletedProcess:
    return git(one, "push", "origin", "main", check=False)


def test_valid_candidate_with_case_and_events_publishes(tmp_path: Path) -> None:
    bare, one, _, _ = setup_case_remote(tmp_path)
    accepted_before = accepted_head(bare)
    write_record(one, "Cases/case-extra.md", case_frontmatter("case-extra"))
    write_record(one, "Case-Events/evt-extra-opened.md",
                 event_frontmatter("evt-extra-opened", "case-extra", "opened", 1))
    candidate = commit_all(one, "Add case with opening event")
    validation = validate_candidate(VAULT_ID, accepted_before, candidate, actor=ACTOR, root=one)
    assert validation.valid, validation.diagnostics
    result = push_candidate(one, bare)
    assert result.returncode == 0, result.stderr.decode()
    assert accepted_head(bare) == candidate


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        ("modify", "cannot be modified"),
        ("remove", "cannot be removed"),
    ],
)
def test_modified_or_removed_events_are_rejected_at_the_gate(
    tmp_path: Path, mutation: str, expected: str
) -> None:
    bare, one, _, _ = setup_case_remote(tmp_path)
    accepted_before = accepted_head(bare)
    event = record_path(one, "evt-seed-acknowledged")
    if mutation == "modify":
        event.write_bytes(event.read_bytes().replace(b"Synthetic event", b"Edited event"))
    else:
        event.unlink()
    candidate = commit_all(one, f"Case event {mutation}")
    validation = validate_candidate(VAULT_ID, accepted_before, candidate, actor=ACTOR, root=one)
    assert not validation.valid
    assert any(expected in issue.message for issue in validation.diagnostics)
    result = push_candidate(one, bare)
    assert result.returncode != 0
    assert accepted_head(bare) == accepted_before


def test_case_deletion_is_rejected_at_the_gate(tmp_path: Path) -> None:
    bare, one, _, _ = setup_case_remote(tmp_path)
    accepted_before = accepted_head(bare)
    record_path(one, "case-seed").unlink()
    record_path(one, "evt-seed-opened").unlink()
    record_path(one, "evt-seed-acknowledged").unlink()
    candidate = commit_all(one, "Delete case and its events")
    validation = validate_candidate(VAULT_ID, accepted_before, candidate, actor=ACTOR, root=one)
    assert not validation.valid
    assert any("managed case deletion is disabled" in issue.message
               for issue in validation.diagnostics)
    assert any("case events cannot be removed" in issue.message
               for issue in validation.diagnostics)
    assert push_candidate(one, bare).returncode != 0
    assert accepted_head(bare) == accepted_before


def test_governed_status_change_without_event_is_rejected(tmp_path: Path) -> None:
    bare, one, _, _ = setup_case_remote(tmp_path)
    accepted_before = accepted_head(bare)
    case = record_path(one, "case-seed")
    case.write_bytes(
        case.read_bytes().replace(b"status: new", b"status: in_progress")
        .replace(b"assignee_state: unassigned", b"assignee_state: assigned")
        .replace(b"owner_id: user_fixture", b"owner_id: user_fixture\nassignee_id: agent-marco")
    )
    candidate = commit_all(one, "Status change without event")
    validation = validate_candidate(VAULT_ID, accepted_before, candidate, actor=ACTOR, root=one)
    assert not validation.valid
    assert any("requires a new event of kind" in issue.message
               for issue in validation.diagnostics)
    assert push_candidate(one, bare).returncode != 0
    assert accepted_head(bare) == accepted_before


def test_competing_transitions_to_different_statuses_stay_recoverable(tmp_path: Path) -> None:
    bare, one, two, _ = setup_case_remote(tmp_path)
    # Clone one moves the case into progress with an assignment event at sequence 3.
    case_one = record_path(one, "case-seed")
    case_one.write_bytes(
        case_one.read_bytes()
        .replace(b"status: new", b"status: in_progress")
        .replace(b"assignee_state: unassigned", b"assignee_state: assigned")
        .replace(b"owner_id: user_fixture", b"owner_id: user_fixture\nassignee_id: agent-marco")
    )
    write_record(one, "Case-Events/evt-one-assigned.md",
                 event_frontmatter("evt-one-assigned", "case-seed", "assigned", 3,
                                   assignee_id="agent-marco"))
    commit_all(one, "Local transition to in progress")
    # Clone two resolves the same case with a resolution event at sequence 3.
    case_two = record_path(two, "case-seed")
    case_two.write_bytes(
        case_two.read_bytes()
        .replace(b"status: new", b"status: resolved")
        .replace(b"owner_id: user_fixture",
                 b"owner_id: user_fixture"
                 b"\nresolution_reason_code: fix-deployed"
                 b"\noutcome_summary: Fixed remotely."
                 b"\nsupervisor_exception: Notification inapplicable.")
    )
    write_record(two, "Case-Events/evt-two-resolution.md",
                 event_frontmatter("evt-two-resolution", "case-seed", "resolution", 3,
                                   resolution_reason_code="fix-deployed",
                                   outcome_summary="Fixed remotely.",
                                   supervisor_exception="Notification inapplicable."))
    commit_all(two, "Remote transition to resolved")
    git(two, "push", "origin", "main")

    blocked = sync(open_vault(one), "origin", "main")
    assert blocked.status == "conflict"
    assert blocked.conflict_id
    conflict = inspect_conflict(open_vault(one), blocked.conflict_id)
    case_entries = [item for item in conflict.entries if item.record_id == "case-seed"]
    assert case_entries and any("status" in item.fields for item in case_entries)
    assert any(item.local.data and b"in_progress" in item.local.data for item in case_entries)
    assert any(item.incoming.data and b"resolved" in item.incoming.data for item in case_entries)
    assert accepted_head(bare) != git(one, "rev-parse", "HEAD").stdout.decode().strip()


def test_competing_sequence_positions_reject_the_merged_candidate(tmp_path: Path) -> None:
    bare, one, two, _ = setup_case_remote(tmp_path)
    # Clone one amends priority; clone two amends severity. Independent fields merge
    # cleanly, but both clones append an amendment event at sequence 3.
    case_one = record_path(one, "case-seed")
    case_one.write_bytes(case_one.read_bytes().replace(b"priority: unassessed", b"priority: P2"))
    write_record(one, "Case-Events/evt-one-priority.md",
                 event_frontmatter("evt-one-priority", "case-seed", "classification_amended", 3,
                                   priority="P2"))
    commit_all(one, "Local priority amendment")
    case_two = record_path(two, "case-seed")
    case_two.write_bytes(case_two.read_bytes().replace(b"severity: unknown", b"severity: high"))
    write_record(two, "Case-Events/evt-two-severity.md",
                 event_frontmatter("evt-two-severity", "case-seed", "classification_amended", 3,
                                   severity="high"))
    commit_all(two, "Remote severity amendment")
    git(two, "push", "origin", "main")

    blocked = sync(open_vault(one), "origin", "main")
    assert blocked.status == "invalid_candidate", blocked
    assert any("competing transitions: duplicate sequence 3" in issue.message
               for issue in blocked.diagnostics)
    # Neither side loses its work: the local commit stays for retry.
    assert git(one, "rev-parse", "HEAD").stdout.decode().strip() == git(one, "rev-parse", "main").stdout.decode().strip()


def test_legacy_vault_upgrade_through_sync_preserves_bytes(tmp_path: Path) -> None:
    # Seed with the legacy fixture (no cases); the accepted tree carries no case types.
    seed = initialize_vault(tmp_path / "seed", VAULT_ID)
    git(seed.root, "config", "user.name", "Fixture Agent")
    git(seed.root, "config", "user.email", "agent@example.test")
    legacy_root = FIXTURES / "legacy-vault"
    legacy_bytes = {}
    for path in sorted(legacy_root.rglob("*.md")):
        relative = path.relative_to(legacy_root).as_posix()
        legacy_bytes[relative] = path.read_bytes()
        target = seed.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
    git(seed.root, "branch", "-M", "main")
    commit_all(seed.root, "Initialize legacy vault")
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(bare)],
                   check=True, capture_output=True)
    install_bare_repo_gate(bare, vault_id=VAULT_ID, branch="main", authorized_actor=ACTOR)
    git(seed.root, "remote", "add", "origin", str(bare))
    git(seed.root, "config", "remote.origin.receivepack", receivepack_command(tmp_path, ACTOR))
    git(seed.root, "push", "origin", "main")
    accepted_before = accepted_head(bare)

    one = tmp_path / "one"
    subprocess.run(["git", "clone", str(bare), str(one)], check=True, capture_output=True)
    git(one, "config", "user.name", "Fixture Agent")
    git(one, "config", "user.email", "agent@example.test")
    git(one, "config", "vex.actor", ACTOR)
    git(one, "config", "remote.origin.receivepack", receivepack_command(tmp_path, ACTOR))
    # Introduce case types on top of the legacy tree, referencing its account.
    write_record(one, "Cases/case-legacy.md", case_frontmatter("case-legacy", account_id="acct-legacy"))
    write_record(one, "Case-Events/evt-legacy-opened.md",
                 event_frontmatter("evt-legacy-opened", "case-legacy", "opened", 1))
    candidate = commit_all(one, "Introduce cases after the schema upgrade")
    validation = validate_candidate(VAULT_ID, accepted_before, candidate, actor=ACTOR, root=one)
    assert validation.valid, validation.diagnostics
    assert push_candidate(one, bare).returncode == 0
    assert accepted_head(bare) == candidate
    # Additive schema only: legacy record bytes are untouched in the accepted tree.
    for relative, data in legacy_bytes.items():
        listing = git(bare, "cat-file", "blob", f"{candidate}:{relative}").stdout
        assert listing == data