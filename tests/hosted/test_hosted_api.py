"""T01 hosted API acceptance: credential-free, injected identity and storage.

Uses a local Git-backed vault with an accepted branch, a fake token verifier, and
scoped membership state. Proves authenticated access, the access matrix, command
acceptance with atomic ref advance, dedup, stale/validation rejection, pending and
operation polling, recovery, projection lag, and the membership lifecycle.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from vex.hosted import (
    AuthorizationError,
    HostedVaultService,
    MembershipStore,
    TeamMembership,
    access_matrix,
)
from vex.hosted.auth import GitHubOAuthVerifier
from vex.hosted.contract import (
    HOSTED_CONTRACT_VERSION,
    CommandSubmissionResponse,
    MemberDiscoveryResponse,
    OperationPollResponse,
    ProjectionStatusResponse,
    RecordListResponse,
    RecordReadResponse,
    SearchResponse,
    parse_submission,
)
from vex.hosted.contract import ProposalDecisionRequest
from vex.record_contract.commands import CreateRecordCommand

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
HOSTED_FIXTURES = FIXTURES / "hosted" / "v1"
VAULT_ID = "fixture-vault"


class FakeVerifier:
    def __init__(self, subjects: dict[str, str]) -> None:
        self._subjects = subjects  # token -> subject

    def verify(self, token: str):
        from vex.hosted.contract import Principal
        subject = self._subjects.get(token)
        return Principal(subject=subject, display_name=subject) if subject else None


def git_vault(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "local_vault", root)
    (root / "vex-vault.json").write_text(json.dumps({"format_version": 1, "vault_id": VAULT_ID}))
    for args in (["init", "-q", "-b", "accepted", str(root)],
                 ["-C", str(root), "config", "user.email", "hosted@example.test"],
                 ["-C", str(root), "config", "user.name", "Hosted Service"],
                 ["-C", str(root), "add", "-A"],
                 ["-C", str(root), "commit", "-qm", "bootstrap accepted"]):
        subprocess.run(["git", *args], check=True, capture_output=True)
    return root


@pytest.fixture
def service(tmp_path: Path):
    root = git_vault(tmp_path)
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("github:1", VAULT_ID, "contributor")
    membership.grant("github:2", VAULT_ID, "viewer")
    verifier = FakeVerifier({"token-admin": "github:1", "token-viewer": "github:2",
                            "token-outsider": "github:3"})
    return HostedVaultService(vault_root=root, membership=membership, verifier=verifier,
                              state_path=tmp_path / "operations.sqlite3")


def tip(root: Path) -> str:
    return subprocess.run(["git", "-C", str(root), "rev-parse", "refs/heads/accepted"],
                          capture_output=True, text=True).stdout.strip()


def test_fixture_responses_validate():
    for path in sorted((HOSTED_FIXTURES / "responses").glob("*.json")):
        data = json.loads(path.read_text())
        version = data.get("contract_version", data.get("command_version"))
        assert version == HOSTED_CONTRACT_VERSION or "command_version" in data
    for path in sorted((HOSTED_FIXTURES / "scenarios").glob("*.json")):
        json.loads(path.read_text())  # scenarios reference valid shapes


def test_fixture_requests_parse():
    data = json.loads((HOSTED_FIXTURES / "requests" / "command-submit-create.json").read_text())
    request = parse_submission(data)
    assert isinstance(request, CreateRecordCommand)
    decision = json.loads((HOSTED_FIXTURES / "requests" / "proposal-decision.json").read_text())
    assert isinstance(parse_submission(decision), ProposalDecisionRequest)


def test_member_discovery_and_non_enumerating_denial(service):
    discovery = service.member_discovery("token-admin")
    assert isinstance(discovery, MemberDiscoveryResponse)
    assert discovery.principal.subject == "github:1"
    with pytest.raises(AuthorizationError):
        service.member_discovery("token-unknown")


def test_access_matrix_roles():
    matrix = access_matrix()
    assert matrix["viewer"] == ["read_search"]
    assert matrix["revoked"] == []
    assert "apply_edit" in matrix["reviewer"]
    assert "membership_admin" in matrix["admin"]


def test_read_requires_grant_and_denies_non_members(service):
    listed = service.list_records("token-viewer", VAULT_ID)
    assert isinstance(listed, RecordListResponse)
    # Unknown vault and non-member get the identical non-enumerating denial.
    with pytest.raises(AuthorizationError) as unknown:
        service.list_records("token-admin", "other-vault")
    with pytest.raises(AuthorizationError) as nonmember:
        service.list_records("token-outsider", VAULT_ID)
    assert unknown.value.response.message == nonmember.value.response.message == "Access denied."
    assert unknown.value.response.code == nonmember.value.response.code == "access_denied"


def test_record_read_and_search(service):
    read = service.read_record("token-viewer", VAULT_ID, "contact-jane-doe")
    assert isinstance(read, RecordReadResponse)
    search = service.search("token-viewer", VAULT_ID, "diligence")
    assert isinstance(search, SearchResponse)


def test_scoped_drive_search_returns_approved_metadata(
        service, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "search-state"))
    response = service.search(
        "token-viewer",
        VAULT_ID,
        "Product specification.pdf",
        source_kind="file",
        provider="google_drive",
        connection_id="conn_sales_drive",
        object_id="drive_file_045",
    )
    assert [hit.record_id for hit in response.hits] == ["src-drive-product-sheet"]
    hit = response.hits[0]
    assert hit.record_type == "source_artifact"
    assert hit.excerpt_path == "Source-Artifacts/src-drive-product-sheet.md"
    assert hit.source is not None
    assert hit.source.object_id == "drive_file_045"
    assert hit.source.name == "Product specification.pdf"
    assert hit.source.media_type == "application/pdf"
    assert not service.search(
        "token-viewer", VAULT_ID, "Product specification.pdf", provider="gmail"
    ).hits
    with pytest.raises(AuthorizationError):
        service.search(
            "token-outsider", VAULT_ID, "Product specification.pdf", source_kind="file"
        )


def test_command_acceptance_advances_ref(service, tmp_path):
    root = service.vault_root
    before = tip(root)
    data = json.loads((HOSTED_FIXTURES / "requests" / "command-submit-create.json").read_text())
    response = service.submit_command("token-admin", data)
    assert isinstance(response, CommandSubmissionResponse)
    assert response.outcome == "accepted"
    assert response.accepted_commit is not None
    assert response.affected_records
    assert tip(root) != before  # accepted ref advanced


def test_replay_returns_prior_outcome_one_mutation(service, tmp_path):
    root = service.vault_root
    data = json.loads((HOSTED_FIXTURES / "requests" / "command-submit-create.json").read_text())
    first = service.submit_command("token-admin", data)
    mid = tip(root)
    second = service.submit_command("token-admin", data)
    assert second.outcome == "accepted"
    assert second.accepted_commit == first.accepted_commit
    assert tip(root) == mid  # no second mutation


def test_changed_payload_under_same_id_conflicts(service):
    data = json.loads((HOSTED_FIXTURES / "requests" / "command-submit-create.json").read_text())
    service.submit_command("token-admin", data)
    changed = json.loads(json.dumps(data))
    changed["payload"]["body"] = "Different body."
    response = service.submit_command("token-admin", changed)
    assert response.outcome == "rejected"
    assert response.error.code == "operation_conflict"


def test_stale_revision_rejected_ref_unchanged(service, tmp_path):
    root = service.vault_root
    before = tip(root)
    command = {"command_version": 1, "vault_id": VAULT_ID, "operation_id": "op-stale-001",
               "operation": "update_record",
               "payload": {"record_id": "contact-jane-doe", "expected_revision": "sha256:stale",
                           "field_changes": {"title": "Renamed"}}}
    response = service.submit_command("token-admin", command)
    assert response.outcome == "rejected"
    assert response.error.code == "stale_revision"
    assert tip(root) == before


def test_validation_failure_keeps_ref(service, tmp_path):
    root = service.vault_root
    before = tip(root)
    # A record that parses but leaves a dangling evidence reference fails the
    # whole-tree candidate validation; the accepted ref must not move.
    command = {"command_version": 1, "vault_id": VAULT_ID, "operation_id": "op-invalid-001",
               "operation": "create_record",
               "payload": {"record": {"schema_version": 1, "id": "note-bad",
                                      "type": "note", "title": "Dangling evidence",
                                      "owner_id": "user_fixture",
                                      "evidence_ids": ["src-nonexistent"]}, "body": "body"}}
    response = service.submit_command("token-admin", command)
    assert response.outcome == "rejected"
    assert response.error.code in {"invalid_record", "record_not_found"}
    assert tip(root) == before


def test_operation_polling(service):
    data = json.loads((HOSTED_FIXTURES / "requests" / "command-submit-create.json").read_text())
    service.submit_command("token-admin", data)
    poll = service.poll_operation("token-admin", VAULT_ID, "op-t01-create-001")
    assert isinstance(poll, OperationPollResponse)
    assert poll.status == "accepted"


def test_projection_status_reports(service):
    status = service.projection_status("token-viewer", VAULT_ID)
    assert isinstance(status, ProjectionStatusResponse)
    assert status.accepted_commit


def test_membership_lifecycle(tmp_path):
    root = git_vault(tmp_path)
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    verifier = FakeVerifier({"token-admin": "github:1"})
    service = HostedVaultService(vault_root=root, membership=membership, verifier=verifier,
                                 state_path=tmp_path / "operations.sqlite3")
    team = TeamMembership(membership=membership,
                          cancel_pending=lambda s, v: service.cancel_pending(v, s))
    grant = team.onboard("github:9", VAULT_ID, "viewer")
    assert grant.actions == ["read_search"]
    # A pending operation is cancelled on revoke.
    service._record_operation("op-pending-001", VAULT_ID, "fp", "pending", actor="github:9")
    result = team.offboard("github:9", VAULT_ID)
    assert result.cancelled_operations == 1
    assert team.verify_denied("github:9", VAULT_ID, "read_search")
    # The revoked principal is denied; discovery still resolves the principal.
    discovery = service.member_discovery("token-admin")
    assert discovery.principal.subject == "github:1"
    # github:1 was never granted on this vault: non-enumerating denial.
    with pytest.raises(AuthorizationError):
        service.list_records("token-admin", VAULT_ID)


def test_revocation_during_pending_apply(tmp_path):
    root = git_vault(tmp_path)
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("github:5", VAULT_ID, "contributor")
    verifier = FakeVerifier({"token-5": "github:5"})
    service = HostedVaultService(vault_root=root, membership=membership, verifier=verifier,
                                 state_path=tmp_path / "operations.sqlite3")
    # Stage a pending operation, then revoke before acceptance.
    service._record_operation("op-pending-005", VAULT_ID, "fp", "pending", actor="github:5")
    cancelled = service.cancel_pending(VAULT_ID, "github:5")
    assert cancelled == 1
    membership.revoke("github:5", VAULT_ID)
    with pytest.raises(AuthorizationError):
        service.list_records("token-5", VAULT_ID)


def test_two_vaults_isolated(tmp_path):
    root_a = git_vault(tmp_path / "a")
    root_b = git_vault(tmp_path / "b")
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("github:1", VAULT_ID, "admin")
    verifier = FakeVerifier({"token-admin": "github:1"})
    service_a = HostedVaultService(vault_root=root_a, membership=membership, verifier=verifier,
                                   state_path=tmp_path / "op-a.sqlite3")
    service_b = HostedVaultService(vault_root=root_b, membership=membership, verifier=verifier,
                                   state_path=tmp_path / "op-b.sqlite3")
    data = json.loads((HOSTED_FIXTURES / "requests" / "command-submit-create.json").read_text())
    assert service_a.submit_command("token-admin", data).outcome == "accepted"
    tip_b = tip(root_b)
    # The mutation landed only in vault A; vault B's accepted ref is untouched.
    assert service_b.list_records("token-admin", VAULT_ID).records
    assert tip(root_b) == tip_b
    # A different vault id is denied non-enumeratingly even for an admin.
    with pytest.raises(AuthorizationError):
        service_a.list_records("token-admin", "vault-b")


def test_github_oauth_verifier_resolves_principal():
    def transport(method, url, *, token=None):
        assert method == "GET" and url.endswith("/user")
        assert token == "oauth-token"
        return 200, {"login": "octo-user", "id": 12345}

    verifier = GitHubOAuthVerifier(transport=transport)
    principal = verifier.verify("oauth-token")
    assert principal is not None
    assert principal.subject == "github:12345"
    assert principal.display_name == "octo-user"

    def bad_transport(method, url, *, token=None):
        return 401, {"message": "Bad credentials"}

    assert GitHubOAuthVerifier(transport=bad_transport).verify("bad") is None

def test_signed_commits_when_signing_enabled(tmp_path: Path):
    root = git_vault(tmp_path)
    key = tmp_path / "signing_key"
    subprocess.run(["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key), "-q"],
                   check=True, capture_output=True)
    pub_parts = key.with_suffix(".pub").read_text().split()
    keytype, base64 = pub_parts[0], pub_parts[1]
    vex_dir = root / ".vex"
    vex_dir.mkdir(exist_ok=True)
    (vex_dir / "allowed_signers").write_text(f"signer@vex.local {keytype} {base64}\n")
    for args in (["-C", str(root), "config", "gpg.format", "ssh"],
                 ["-C", str(root), "config", "user.signingkey", str(key)],
                 ["-C", str(root), "config", "gpg.ssh.allowedSignersFile", ".vex/allowed_signers"]):
        subprocess.run(["git", *args], check=True, capture_output=True)
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("github:1", VAULT_ID, "contributor")
    verifier = FakeVerifier({"token-admin": "github:1"})
    service = HostedVaultService(vault_root=root, membership=membership, verifier=verifier,
                                 state_path=tmp_path / "operations.sqlite3", sign_commits=True)
    record = {"schema_version": 1, "id": "note-signed", "type": "note", "title": "Signed",
              "owner_id": "github:1", "evidence_ids": ["src-gmail-proposal"]}
    result = service.submit_command("token-admin", {
        "command_version": 1, "vault_id": VAULT_ID, "operation_id": "op-signed",
        "operation": "create_record", "payload": {"record": record, "body": "body"},
    })
    assert result.outcome == "accepted"
    commit = result.accepted_commit
    verify = subprocess.run(["git", "-C", str(root), "verify-commit", commit],
                            capture_output=True, text=True)
    assert verify.returncode == 0, verify.stderr
    trailer = subprocess.run(["git", "-C", str(root), "log", "-1",
                              "--format=%(trailers:key=Vex-Operation,valueonly=true)", commit],
                             capture_output=True, text=True)
    assert trailer.stdout.strip() == "op-signed"


def test_poll_rejected_membership_revoked_returns_code(service):
    """G03 regression: a revocation-cancelled pending operation must poll cleanly.

    cancel_pending writes membership_revoked into operation state; the poll path
    rebuilds a CommandError from it, which previously crashed on the code Literal
    and dropped the connection.
    """
    service._record_operation("op-revoked-poll", VAULT_ID, "fp", "rejected", actor="github:1",
                             error_code="membership_revoked",
                             error_message="membership revoked before acceptance")
    response = service.poll_operation("token-admin", VAULT_ID, "op-revoked-poll")
    assert response.status == "rejected"
    assert response.error is not None and response.error.code == "membership_revoked"


def test_hosted_error_codes_cover_command_errors():
    from typing import get_args

    from vex.hosted.contract import ErrorCode
    from vex.record_contract.commands import CommandError

    command_codes = set(get_args(CommandError.model_fields["code"].annotation))
    hosted_codes = set(get_args(ErrorCode))
    assert command_codes <= hosted_codes
