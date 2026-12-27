"""G03 team pilot gate: remote integration and recovery proofs.

These credential-free integration tests prove the team and web invariants on Git-backed
boundaries: concurrent edits resolve to one accepted revision and one stale decision that
requires renewed review; cross-vault isolation holds with a revoked actor denied and a
canary confined to one vault; and recovery from accepted Git history yields a validating,
openable clone. Hosted data access and accepted writes belong to T01; the browser surface
belongs to T02. G03 exercises them together and adds these remote proofs.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from vex.hosted.auth import AuthorizationError, MembershipStore
from vex.hosted.contract import Principal
from vex.hosted.service import HostedVaultService
from vex.sync.engine import validate_candidate
from vex.vault import load_snapshot, open_vault

ROOT = Path(__file__).parents[2]


def _git(*args: str) -> None:
    subprocess.run(["git", *args], check=True, capture_output=True)


class FakeVerifier:
    def __init__(self, subjects: dict[str, str]):
        self._subjects = subjects

    def verify(self, token: str) -> Principal:
        subject = self._subjects.get(token)
        if subject is None:
            raise ValueError("unknown token")
        return Principal(subject=subject, display_name=subject, roles={})


def _init_vault(tmp_path: Path, vault_id: str, with_records: bool = True) -> Path:
    root = tmp_path / vault_id
    if with_records:
        shutil.copytree(ROOT / "tests/fixtures/local_vault", root)
    else:
        root.mkdir(parents=True)
    (root / "vex-vault.json").write_text(json.dumps({"format_version": 1, "vault_id": vault_id}))
    _git("init", "-q", "-b", "accepted", str(root))
    _git("-C", str(root), "config", "user.email", "h@e.test")
    _git("-C", str(root), "config", "user.name", "H")
    _git("-C", str(root), "add", "-A")
    _git("-C", str(root), "commit", "-qm", "boot")
    return root


def _service(tmp_path: Path, vault_id: str, root: Path, membership: MembershipStore,
             verifier: FakeVerifier, remote: str | None = None) -> HostedVaultService:
    return HostedVaultService(
        vault_root=root, membership=membership, verifier=verifier,
        state_path=tmp_path / f"{vault_id}-op.sqlite3", remote=remote,
    )


def _create(service: HostedVaultService, token: str, vault_id: str,
            operation_id: str, record: dict):
    return service.submit_command(token, {
        "command_version": 1, "vault_id": vault_id, "operation_id": operation_id,
        "operation": "create_record", "payload": {"record": record, "body": "body"},
    })


def _update(service: HostedVaultService, token: str, vault_id: str, operation_id: str,
            record_id: str, expected_revision: str, field_changes: dict):
    return service.submit_command(token, {
        "command_version": 1, "vault_id": vault_id, "operation_id": operation_id,
        "operation": "update_record",
        "payload": {"record_id": record_id, "expected_revision": expected_revision,
                    "field_changes": field_changes},
    })


@pytest.fixture
def membership(tmp_path: Path) -> MembershipStore:
    store = MembershipStore(tmp_path / "membership.sqlite3")
    store.grant("github:1", "vault-a", "admin")
    store.grant("github:2", "vault-a", "contributor")
    store.grant("github:3", "vault-a", "viewer")
    store.grant("github:1", "vault-b", "admin")
    return store


def test_concurrent_edit_stale_requires_review(tmp_path: Path, membership: MembershipStore):
    root = _init_vault(tmp_path, "vault-a")
    service = _service(tmp_path, "vault-a", root, membership, FakeVerifier({"t1": "github:1"}))
    target = "lead-jane-example-capital"
    current = service.read_record("t1", "vault-a", target)
    stale_revision = current.revision
    result_a = _update(service, "t1", "vault-a", "op-a", target, stale_revision,
                       {"title": "Jane Doe at Example Capital (updated)"})
    assert result_a.outcome == "accepted"
    # Actor B still holds the pre-edit revision; their stale edit is rejected.
    result_b = _update(service, "t1", "vault-a", "op-b", target, stale_revision,
                       {"title": "Jane Doe at Example Capital (stale)"})
    assert result_b.outcome == "rejected"
    assert result_b.error is not None and result_b.error.code == "stale_revision"
    # B reloads the current record and re-submits against the new revision.
    current_b = service.read_record("t1", "vault-a", target)
    result_b2 = _update(service, "t1", "vault-a", "op-b2", target, current_b.revision,
                        {"title": "Jane Doe at Example Capital (re-reviewed)"})
    assert result_b2.outcome == "accepted"


def test_cross_vault_isolation_and_revocation(tmp_path: Path, membership: MembershipStore):
    root_a = _init_vault(tmp_path, "vault-a")
    root_b = _init_vault(tmp_path, "vault-b", with_records=False)
    verifier = FakeVerifier({"t1": "github:1", "t3": "github:3"})
    service_a = _service(tmp_path, "vault-a", root_a, membership, verifier)
    service_b = _service(tmp_path, "vault-b", root_b, membership, verifier)
    canary = {"schema_version": 1, "id": "note-canary", "type": "note", "title": "Canary",
              "owner_id": "github:1", "evidence_ids": ["src-gmail-proposal"]}
    assert _create(service_a, "t1", "vault-a", "op-canary", canary).outcome == "accepted"
    # Vault B never sees vault A's canary.
    listing_b = service_b.list_records("t1", "vault-b")
    assert all(r.record_id != "note-canary" for r in listing_b.records)
    # Revoking github:3 from vault A denies them consistently on vault A.
    membership.revoke("github:3", "vault-a")
    with pytest.raises(AuthorizationError):
        service_a.read_record("t3", "vault-a", "contact-jane-doe")


def test_recovery_from_accepted_history(tmp_path: Path, membership: MembershipStore):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    root = _init_vault(tmp_path, "vault-a")
    _git("-C", str(root), "remote", "add", "origin", str(remote))
    service = _service(tmp_path, "vault-a", root, membership,
                       FakeVerifier({"t1": "github:1"}), remote="origin")
    record = {"schema_version": 1, "id": "note-recovery", "type": "note", "title": "Recovery",
              "owner_id": "github:1", "evidence_ids": ["src-gmail-proposal"]}
    assert _create(service, "t1", "vault-a", "op-recovery", record).outcome == "accepted"
    # Publish the accepted branch to the remote, then recover from a fresh clone.
    _git("-C", str(root), "push", "-q", "origin", "accepted:accepted")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--branch", "accepted", str(remote), str(clone)],
                   check=True, capture_output=True)
    head = subprocess.run(["git", "-C", str(clone), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()
    validation = validate_candidate("vault-a", head, head, actor="github:1", root=clone)
    assert validation.valid is True
    recovered = open_vault(clone)
    assert recovered.vault_id == "vault-a"
    snapshot = load_snapshot(recovered)
    assert snapshot.valid is True
    assert "note-recovery" in snapshot.documents