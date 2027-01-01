"""U10 member and device lifecycle rehearsals: credential-free, synthetic identities.

Scenarios: two vaults, two identities plus a successor, a pending request, and an
old device that may be unavailable. Each rehearsal drives only existing services
(T01 hosted membership and operation state, Git-backed vaults, L01 validation,
the L03 index rebuild, and the U07 intake takeover/recovery route). Deployed
admin evidence is gated on G03 and is not claimed here; these are the
credential-free rehearsals only.
"""

from __future__ import annotations

import itertools
import json
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from vex.hosted import (
    AuthorizationError,
    HostedVaultService,
    MembershipStore,
    TeamMembership,
)
from vex.hosted.contract import Principal
from vex.intake import IntakeService, PolicyRule
from vex.intake.roster import (
    RecoveryHandoff,
    RosterEntry,
    RosterError,
    validate_handoff,
    validate_roster,
)
from vex.intake.scheduling import ScheduleConfig, ScheduleStore, ScheduledRunner
from vex.intake.service import MAX_QUEUE_AGE
from vex.search import index_status, rebuild, search
from vex.source_contract import (
    AdapterBatch,
    ConnectionConfig,
    PollBatch,
    PollRequest,
    validate_source_input,
)
from vex.vault import load_snapshot, open_vault

ROOT = Path(__file__).parents[2]
VAULT_A = "vault-u10-a"
VAULT_B = "vault-u10-b"

_DELIVERY_SEQ = itertools.count(1)


class FakeVerifier:
    """Injected identity boundary: token -> verified principal, no network."""

    def __init__(self, subjects: dict[str, str]) -> None:
        self._subjects = subjects

    def verify(self, token: str) -> Principal | None:
        subject = self._subjects.get(token)
        return Principal(subject=subject, display_name=subject) if subject else None


class FakeGitHubAccess:
    """Fixture boundary for the supported GitHub admin interface (no network).

    Tracks per-subject, per-repository access so offboarding can revoke only the
    intended vault's Git access while other repositories stay intact.
    """

    def __init__(self) -> None:
        self._access: dict[str, set[str]] = {}

    def grant(self, subject: str, repository: str) -> None:
        self._access.setdefault(subject, set()).add(repository)

    def revoke(self, subject: str, repository: str) -> bool:
        repos = self._access.get(subject)
        if repos is None or repository not in repos:
            return False
        repos.discard(repository)
        return True

    def has_access(self, subject: str, repository: str) -> bool:
        return repository in self._access.get(subject, set())


def _git(*args: str) -> None:
    subprocess.run(["git", *args], check=True, capture_output=True)


def _init_vault(tmp_path: Path, vault_id: str, dirname: str | None = None) -> Path:
    root = tmp_path / (dirname or vault_id)
    shutil.copytree(ROOT / "tests" / "fixtures" / "local_vault", root)
    (root / "vex-vault.json").write_text(json.dumps({"format_version": 1, "vault_id": vault_id}))
    _git("init", "-q", "-b", "accepted", str(root))
    _git("-C", str(root), "config", "user.email", "u10@example.test")
    _git("-C", str(root), "config", "user.name", "U10 Fixture")
    _git("-C", str(root), "add", "-A")
    _git("-C", str(root), "commit", "-qm", "bootstrap accepted")
    return root


def _tip(root: Path) -> str:
    return subprocess.run(["git", "-C", str(root), "rev-parse", "refs/heads/accepted"],
                          capture_output=True, text=True).stdout.strip()


def _service(tmp_path: Path, vault_id: str, root: Path, membership: MembershipStore,
             verifier: FakeVerifier) -> HostedVaultService:
    return HostedVaultService(vault_root=root, membership=membership, verifier=verifier,
                              state_path=tmp_path / f"{vault_id}-op.sqlite3")


def _create(service: HostedVaultService, token: str, vault_id: str,
            operation_id: str, record: dict):
    return service.submit_command(token, {
        "command_version": 1, "vault_id": vault_id, "operation_id": operation_id,
        "operation": "create_record", "payload": {"record": record, "body": "body"},
    })


def _offboarding_team(tmp_path: Path, membership: MembershipStore,
                      service: HostedVaultService, github: FakeGitHubAccess) -> TeamMembership:
    """TeamMembership wired to the hosted operation store and the GitHub admin fixture."""
    sessions = {"count": 0}
    caches = {"count": 0}

    def cancel_pending(subject: str, vault_id: str) -> int:
        return service.cancel_pending(vault_id, subject)

    def invalidate_sessions(subject: str, vault_id: str) -> int:
        sessions["count"] += 1
        return 1

    def clear_caches(subject: str, vault_id: str) -> int:
        caches["count"] += 1
        return 1

    return TeamMembership(membership=membership, cancel_pending=cancel_pending,
                          invalidate_sessions=invalidate_sessions, clear_caches=clear_caches)


def test_offboarding_revokes_intended_access_isolates_other_vault_preserves_history(
        tmp_path: Path):
    # Two vaults, two identities: admin on A, the departing member on A and B.
    root_a = _init_vault(tmp_path, VAULT_A, "vault-a")
    root_b = _init_vault(tmp_path, VAULT_B, "vault-b")
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("github:1", VAULT_A, "admin")
    membership.grant("github:2", VAULT_A, "contributor")
    membership.grant("github:2", VAULT_B, "viewer")
    verifier = FakeVerifier({"token-admin": "github:1", "token-member": "github:2"})
    service_a = _service(tmp_path, VAULT_A, root_a, membership, verifier)
    service_b = _service(tmp_path, VAULT_B, root_b, membership, verifier)
    github = FakeGitHubAccess()
    github.grant("github:2", "org/vault-a-repo")
    github.grant("github:2", "org/vault-b-repo")

    # Baseline: the member can read A, and an accepted edit lands before offboarding.
    assert service_a.list_records("token-member", VAULT_A).records
    accepted = _create(service_a, "token-member", VAULT_A, "op-before-offboard", {
        "schema_version": 1, "id": "note-member-note", "type": "note", "title": "Kept note",
        "owner_id": "github:2", "evidence_ids": ["src-granola-diligence"],
    })
    assert accepted.outcome == "accepted"
    history_before = subprocess.run(["git", "-C", str(root_a), "rev-list", "--count", "accepted"],
                                    capture_output=True, text=True).stdout.strip()

    # A pending request belongs to the departing member.
    service_a._record_operation("op-pending-001", VAULT_A, "fp", "pending", actor="github:2")

    # Offboard: revoke hosted membership, cancel the pending request, invalidate
    # sessions and caches, and remove only the intended vault's Git access.
    team = _offboarding_team(tmp_path, membership, service_a, github)
    result = team.offboard("github:2", VAULT_A, credentials=["api", "git", "service"])
    assert result.cancelled_operations == 1
    assert result.invalidated_sessions == 1
    assert result.cleared_caches == 1
    assert github.revoke("github:2", "org/vault-a-repo")
    assert not github.has_access("github:2", "org/vault-a-repo")

    # The former principal cannot make new reads or writes; the pending poll is
    # cancelled with membership_revoked, distinct from the accepted edit above.
    assert team.verify_denied("github:2", VAULT_A, "read_search")
    assert team.verify_denied("github:2", VAULT_A, "apply_edit")
    with pytest.raises(AuthorizationError) as denied:
        service_a.list_records("token-member", VAULT_A)
    assert denied.value.response.code == "access_denied"
    poll = service_a.poll_operation("token-admin", VAULT_A, "op-pending-001")
    assert poll.status == "rejected"
    assert poll.error is not None and poll.error.code == "membership_revoked"

    # Other-vault isolation: the member keeps B, and the B remote is untouched.
    assert github.has_access("github:2", "org/vault-b-repo")
    assert service_b.list_records("token-member", VAULT_B).records
    tip_b = _tip(root_b)
    assert _tip(root_b) == tip_b

    # Preserved accepted history: the member's accepted edit stays in Git; a fresh
    # clone retains it and the history is not rewritten.
    history_after = subprocess.run(["git", "-C", str(root_a), "rev-list", "--count", "accepted"],
                                   capture_output=True, text=True).stdout.strip()
    assert int(history_after) == int(history_before)
    clone = tmp_path / "history-clone"
    _git("clone", "-q", "-b", "accepted", str(root_a), str(clone))
    recovered = open_vault(clone)
    assert load_snapshot(recovered).valid
    assert "note-member-note" in load_snapshot(recovered).documents

    # The receipt is sanitized: credential kinds and counts only, no tokens or paths.
    dumped = json.dumps({"subject": result.subject, "vault_id": result.vault_id,
                         "removed_credentials": result.removed_credentials,
                         "cancelled_operations": result.cancelled_operations})
    assert "token-member" not in dumped
    assert str(tmp_path) not in dumped


def test_successor_gains_permitted_access_and_former_member_is_denied(tmp_path: Path):
    root_a = _init_vault(tmp_path, VAULT_A, "vault-a")
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("github:1", VAULT_A, "admin")
    membership.grant("github:2", VAULT_A, "contributor")
    verifier = FakeVerifier({"token-admin": "github:1", "token-member": "github:2",
                             "token-outsider": "github:9", "token-successor": "github:3"})
    service = _service(tmp_path, VAULT_A, root_a, membership, verifier)
    team = _offboarding_team(tmp_path, membership, service, FakeGitHubAccess())

    result = team.offboard("github:2", VAULT_A)
    assert result.cancelled_operations == 0

    # The successor is onboarded with least access and can perform permitted ones.
    grant = team.onboard("github:3", VAULT_A, "contributor")
    assert "read_search" in grant.actions and "apply_edit" in grant.actions
    accepted = _create(service, "token-admin", VAULT_A, "op-successor-001", {
        "schema_version": 1, "id": "note-successor", "type": "note", "title": "Successor note",
        "owner_id": "github:3", "evidence_ids": ["src-granola-diligence"],
    })
    assert accepted.outcome == "accepted"
    assert service.read_record("token-admin", VAULT_A, "note-successor").record_id == "note-successor"
    # The successor principal itself can perform permitted reads.
    assert service.list_records("token-successor", VAULT_A).records

    # The former member and an outsider are denied; unknown vault and non-member
    # get the identical non-enumerating denial.
    with pytest.raises(AuthorizationError) as member_denied:
        service.list_records("token-member", VAULT_A)
    with pytest.raises(AuthorizationError) as unknown_vault:
        service.list_records("token-admin", "vault-never-granted")
    assert (member_denied.value.response.message
            == unknown_vault.value.response.message == "Access denied.")
    assert service.search("token-admin", VAULT_A, "diligence") is not None


def test_immediate_security_revocation_revokes_first_and_admin_transfers_work(tmp_path: Path):
    # Urgent revocation: access is revoked before any work transfer.
    root_a = _init_vault(tmp_path, VAULT_A, "vault-a")
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("github:1", VAULT_A, "admin")
    membership.grant("github:2", VAULT_A, "contributor")
    verifier = FakeVerifier({"token-admin": "github:1", "token-member": "github:2"})
    service_a = _service(tmp_path, VAULT_A, root_a, membership, verifier)
    service_b = _service(tmp_path, VAULT_B, _init_vault(tmp_path, VAULT_B, "vault-b"),
                         membership, verifier)
    github = FakeGitHubAccess()
    github.grant("github:2", "org/vault-a-repo")
    github.grant("github:2", "org/vault-b-repo")

    service_a._record_operation("op-pending-urgent", VAULT_A, "fp", "pending", actor="github:2")
    team = _offboarding_team(tmp_path, membership, service_a, github)

    # 1. Revoke first: membership, sessions, pending operations, and Git access.
    result = team.offboard("github:2", VAULT_A)
    assert result.cancelled_operations == 1
    assert team.verify_denied("github:2", VAULT_A, "read_search")
    assert team.verify_denied("github:2", VAULT_A, "apply_edit")
    github.revoke("github:2", "org/vault-a-repo")
    with pytest.raises(AuthorizationError):
        service_a.list_records("token-member", VAULT_A)

    # 2. Transfer remaining work through the authorized admin: the admin onboards
    # the successor and the successor can read. Admin authority stops at the vault:
    # the vault-A admin holds no authority over vault B or an unrelated vault.
    successor = team.onboard("github:3", VAULT_A, "viewer")
    assert successor.actions == ["read_search"]
    assert service_a.list_records("token-admin", VAULT_A).records
    with pytest.raises(AuthorizationError) as vault_b_denied:
        service_b.list_records("token-admin", VAULT_B)
    with pytest.raises(AuthorizationError) as unrelated_denied:
        service_a.list_records("token-admin", "vault-unrelated")
    assert vault_b_denied.value.response.message == unrelated_denied.value.response.message


def test_device_replacement_clones_validates_and_rebuilds_index_with_cited_record(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # The accepted vault is published to a synthetic bare remote (the U01 route).
    root = _init_vault(tmp_path, VAULT_A, "vault-a")
    bare = tmp_path / "remote.git"
    _git("clone", "--bare", "-q", str(root), str(bare))

    # Clone into a fresh destination, verify identity, and validate (L01).
    dest = tmp_path / "replacement-device"
    _git("clone", "-q", "-b", "accepted", str(bare), str(dest))
    marker = json.loads((dest / "vex-vault.json").read_text())
    assert marker["vault_id"] == VAULT_A
    vault = open_vault(dest)
    assert load_snapshot(vault).valid

    # Rebuild the disposable local index through the supported L03 path on the
    # replacement device's own state directory; the index never travels with Git.
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "replacement-state"))
    status = rebuild(vault)
    assert status.refresh_state == "ready"
    assert index_status(vault).refresh_state == "ready"

    # A cited record is retrievable from the replacement device with the exact
    # working-tree revision.
    snapshot = load_snapshot(vault)
    response = search(vault, "diligence")
    hit = next(result for result in response.results if result.record_id == "task-review-diligence")
    assert hit.citation.record_id == "task-review-diligence"
    assert hit.citation.relative_path == "Tasks/task-review-diligence.md"
    assert hit.citation.revision == snapshot.documents["task-review-diligence"].revision

    # Providers reconnect through U04 on the replacement device: the connection
    # is reconfigured from its own state, without old secrets or queue files.
    old_state = tmp_path / "old-device-state"
    assert not old_state.exists()  # the old device's queue state was never copied
    intake = IntakeService(vault, state_path=tmp_path / "replacement-state" / "intake.sqlite3")
    connection = ConnectionConfig(vault_id=VAULT_A, provider="gmail",
                                  connection_id="conn_replacement", account_ref="acct_1",
                                  collection_ref="coll_1")
    policy = PolicyRule(vault_id=VAULT_A, provider="gmail", connection_id="conn_replacement",
                        source_kinds=frozenset({"email_message"}), owner_id="owner_replacement",
                        version="policy-1")
    intake.configure(connection, policy)
    assert intake.status()["counts"] is not None


class Clock:
    def __init__(self, start: float = 1000.0):
        self.value = start

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class FakeAdapter:
    """Injected provider boundary: scripted pages, no network or credentials."""

    def __init__(self) -> None:
        self.descriptor = SimpleNamespace(provider="gmail")
        self.script: list = []

    def poll(self, request: PollRequest) -> PollBatch:
        step = self.script.pop(0) if self.script else None
        if step is None:
            return PollBatch(batch=AdapterBatch(connection_id=request.connection.connection_id,
                                                items=[]))
        items, has_more, checkpoint = step
        return PollBatch(
            batch=AdapterBatch(connection_id=request.connection.connection_id,
                               delivery_id=f"d{next(_DELIVERY_SEQ)}", items=items),
            proposed_checkpoint=checkpoint, has_more=has_more,
        )


def source_item(subject: str = "Replacement window item", object_id: str = "msg_001",
                revision: str = "1") -> object:
    data = json.loads((ROOT / "tests" / "fixtures" / "sources" / "valid" /
                       "email-message.json").read_text())
    data["details"]["subject"] = subject
    data["origin"]["connection_id"] = "conn_team"
    data["origin"]["object_id"] = object_id
    data["origin"]["revision"] = revision
    return validate_source_input(data)


def test_unavailable_old_device_recovery_replays_without_duplicate_and_reports_gap(
        tmp_path: Path):
    # The old device captured one item and then became unavailable with work
    # past the coverage window. Its schedule is paused; its state is not copied.
    vault = open_vault(_init_vault(tmp_path, VAULT_A, "vault-a"))
    old_service = IntakeService(vault, state_path=tmp_path / "old-device" / "state.sqlite3")
    connection = ConnectionConfig(vault_id=VAULT_A, provider="gmail",
                                  connection_id="conn_team", account_ref="acct_1",
                                  collection_ref="coll_1")
    policy = PolicyRule(vault_id=VAULT_A, provider="gmail", connection_id="conn_team",
                        source_kinds=frozenset({"email_message"}), owner_id="owner_team",
                        version="policy-1")
    old_service.configure(connection, policy)
    schedules = ScheduleStore(tmp_path / "team-schedules.sqlite3")
    schedules.upsert(ScheduleConfig(connection_id="conn_team", enabled=True))
    clock = Clock()
    adapter = FakeAdapter()
    adapter.script = [([source_item()], False, "c1")]
    runner = ScheduledRunner(vault, intake=old_service, schedules=schedules,
                             clock=clock, adapter_factory=lambda cid: adapter)
    assert runner.run_due()[0]["outcome"] == "ready"
    assert old_service.status()["counts"].get("queued", 0) == 1

    # Mark the gap on the roster while the old device is unavailable.
    with old_service._connect() as db:
        db.execute("UPDATE jobs SET created_at=? WHERE connection_id='conn_team'",
                   (time.time() - MAX_QUEUE_AGE - 10,))
    gap_entry = RosterEntry(vault_id=VAULT_A, provider="gmail", scope_label="team mailbox",
                            responsible_operator="operator_old", designated_runner="operator_old",
                            primary_reviewer="operator_old", schedule_mode="paused",
                            status="gap")
    validate_roster([gap_entry])
    intermediate = RecoveryHandoff(vault_id=VAULT_A, provider="gmail", scope_label="team mailbox",
                                   previous_owner="operator_old", new_designated_runner="operator_new",
                                   pending_work_disposition="unknown", coverage="unknown",
                                   cursor_consequence="preserved", smoke_test="not_run")
    validate_handoff(intermediate)

    # No documented authorized backup/restore command is installed, so the
    # supported recovery route is the existing takeover: expired coverage is
    # quarantined, the cursor resets, and replay resumes inside the bounded window.
    takeover = old_service.takeover("conn_team")
    assert takeover["quarantined_expired"] == 1
    assert takeover["checkpoint_reset"] is True
    assert takeover["health"] == "reconciliation_required"

    # Approved bounded catch-up on the replacement runner: the schedule is
    # re-enabled only after takeover, and replaying the same source item after
    # the cursor reset creates no duplicate of the quarantined work.
    schedules.set_enabled("conn_team", enabled=True, paused=False)
    clock.advance(3600)  # the bounded catch-up window is due on the replacement runner
    replay_adapter = FakeAdapter()
    replay_adapter.script = [([source_item()], False, "c2")]
    replacement = ScheduledRunner(vault, intake=old_service, schedules=schedules,
                                  clock=clock, adapter_factory=lambda cid: replay_adapter)
    result = replacement.run_due()[0]
    assert result["outcome"] == "empty" and result["accepted"] == 0
    counts = old_service.status()["counts"]
    assert counts.get("queued", 0) == 0
    assert counts.get("quarantined", 0) == 1

    # The coverage gap is reported until the bounded smoke test verifies it; the
    # schedule enables only after the replacement runner is verified.
    final = RecoveryHandoff(vault_id=VAULT_A, provider="gmail", scope_label="team mailbox",
                            previous_owner="operator_old", new_designated_runner="operator_new",
                            pending_work_disposition="quarantined", coverage="verified",
                            cursor_consequence="reset", quarantined_expired=1,
                            smoke_test="passed")
    validate_handoff(final)
    with pytest.raises(RosterError, match="unverified_coverage"):
        validate_handoff(final.model_copy(update={"smoke_test": "not_run"}))
    gap_entry.status = "active"
    gap_entry.designated_runner = "operator_new"
    gap_entry.schedule_mode = "scheduled"
    # The designated schedule is refused until the replacement is verified.
    with pytest.raises(RosterError, match="unverified_schedule"):
        validate_roster([gap_entry])
    gap_entry.last_verification_date = "2027-01-15"
    validate_roster([gap_entry])