"""T02 web dashboard acceptance: credential-free server, client structure, clone pull.

Exercises the browser client surface over the T01 hosted API: browse, record edit,
proposal decision, stale/pending states, access denial, two-vault isolation, a
revoked actor, static client serving, and pulling an accepted commit into a
separate clone that validates and opens.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import urllib.request
from pathlib import Path

import pytest

from vex.hosted.auth import MembershipStore
from vex.hosted.contract import Principal
from vex.hosted.service import HostedVaultService
from vex.sync.engine import validate_candidate
from vex.vault import load_snapshot, open_vault
from vex.web.server import STATIC_DIR, WebApp, serve

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
VAULT_ID = "fixture-vault"


class FakeVerifier:
    def __init__(self, subjects: dict[str, str]) -> None:
        self._subjects = subjects

    def verify(self, token: str):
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
def app(tmp_path: Path):
    root = git_vault(tmp_path)
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("github:1", VAULT_ID, "admin")
    membership.grant("github:2", VAULT_ID, "viewer")
    verifier = FakeVerifier({"token-admin": "github:1", "token-viewer": "github:2",
                             "token-outsider": "github:3"})
    service = HostedVaultService(vault_root=root, membership=membership, verifier=verifier,
                                 state_path=tmp_path / "operations.sqlite3")
    return WebApp({VAULT_ID: service}), service


def create_payload(operation_id: str) -> dict:
    return {"command_version": 1, "vault_id": VAULT_ID, "operation_id": operation_id,
            "operation": "create_record",
            "payload": {"record": {"schema_version": 1, "id": f"note-{operation_id}",
                                   "type": "note", "title": "Web probe",
                                   "owner_id": "user_fixture",
                                   "evidence_ids": ["src-gmail-proposal"]},
                        "body": "Web probe body."}}


def test_member_discovery(app):
    web, _ = app
    status, payload = web.handle("GET", "/api/members", {}, None, "token-admin")
    assert status == 200
    assert payload.principal.subject == "github:1"


def test_browse_records_and_search(app):
    web, _ = app
    status, listing = web.handle("GET", "/api/records", {"vault_id": [VAULT_ID]}, None, "token-viewer")
    assert status == 200 and listing.records
    status, search = web.handle("GET", "/api/search",
                                {"vault_id": [VAULT_ID], "q": ["diligence"]}, None, "token-viewer")
    assert status == 200


def test_scoped_drive_search_transport(app, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    web, _ = app
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "search-state"))
    status, payload = web.handle(
        "GET",
        "/api/search",
        {
            "vault_id": [VAULT_ID],
            "q": ["Product specification.pdf"],
            "source_kind": ["file"],
            "provider": ["google_drive"],
            "connection_id": ["conn_sales_drive"],
            "object_id": ["drive_file_045"],
        },
        None,
        "token-viewer",
    )
    assert status == 200
    assert [hit.record_id for hit in payload.hits] == ["src-drive-product-sheet"]
    assert payload.hits[0].source.object_id == "drive_file_045"


def test_record_edit_accepted_advances_ref(app, tmp_path):
    web, service = app
    before = subprocess.run(["git", "-C", str(service.vault_root), "rev-parse", "refs/heads/accepted"],
                            capture_output=True, text=True).stdout.strip()
    status, response = web.handle("POST", "/api/commands", {},
                                  create_payload("op-web-001"), "token-admin")
    assert status == 200
    assert response.outcome == "accepted"
    after = subprocess.run(["git", "-C", str(service.vault_root), "rev-parse", "refs/heads/accepted"],
                           capture_output=True, text=True).stdout.strip()
    assert after != before


def test_proposal_stage_then_apply(app):
    web, service = app
    # Stage a proposal creating a note.
    record = {"schema_version": 1, "id": "note-web-proposal", "type": "note",
              "title": "Proposed note", "owner_id": "user_fixture",
              "evidence_ids": ["src-gmail-proposal"]}
    stage = {"command_version": 1, "vault_id": VAULT_ID, "operation_id": "op-web-stage",
             "operation": "propose_changes",
             "payload": {"rationale": "Web probe rationale.",
                         "evidence_ids": ["src-gmail-proposal"],
                         "suggested_commands": [
                             {"operation": "create_record",
                              "payload": {"record": record, "body": "Proposed body."}}]}}
    status, staged = web.handle("POST", "/api/commands", {}, stage, "token-admin")
    assert status == 200 and staged.outcome == "accepted"
    # The fixture vault already carries a pending proposal; act on the one just staged.
    proposal_id = staged.affected_records[0].record_id
    detail = web.handle("GET", f"/api/proposals/{proposal_id}", {"vault_id": [VAULT_ID]},
                        None, "token-admin")[1]
    assert detail.status == "pending"
    decision = {"contract_version": 1, "vault_id": VAULT_ID, "operation_id": "op-web-decision",
                "proposal_id": proposal_id, "expected_revision": detail.revision,
                "decision": "apply"}
    status, decided = web.handle("POST", "/api/decisions", {}, decision, "token-admin")
    assert status == 200 and decided.outcome == "accepted"


def test_stale_revision_rejected(app):
    web, _ = app
    command = {"command_version": 1, "vault_id": VAULT_ID, "operation_id": "op-web-stale",
               "operation": "update_record",
               "payload": {"record_id": "contact-jane-doe", "expected_revision": "sha256:stale",
                           "field_changes": {"title": "Renamed"}}}
    status, response = web.handle("POST", "/api/commands", {}, command, "token-admin")
    assert status == 200
    assert response.outcome == "rejected"
    assert response.error.code == "stale_revision"


def test_access_denied_non_enumerating(app):
    web, _ = app
    status, _ = web.handle("GET", "/api/records", {"vault_id": ["other-vault"]}, None, "token-admin")
    assert status == 403
    status, _ = web.handle("GET", "/api/records", {"vault_id": [VAULT_ID]}, None, "token-outsider")
    assert status == 403


def test_revoked_actor_denied(tmp_path):
    root = git_vault(tmp_path)
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("github:7", VAULT_ID, "contributor")
    verifier = FakeVerifier({"token-7": "github:7"})
    service = HostedVaultService(vault_root=root, membership=membership, verifier=verifier,
                                 state_path=tmp_path / "operations.sqlite3")
    web = WebApp({VAULT_ID: service})
    assert web.handle("GET", "/api/records", {"vault_id": [VAULT_ID]}, None, "token-7")[0] == 200
    membership.revoke("github:7", VAULT_ID)
    status, _ = web.handle("GET", "/api/records", {"vault_id": [VAULT_ID]}, None, "token-7")
    assert status == 403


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
    web = WebApp({VAULT_ID: service_a, "vault-b": service_b})
    web.handle("POST", "/api/commands", {}, create_payload("op-web-iso"), "token-admin")
    tip_a = subprocess.run(["git", "-C", str(root_a), "rev-parse", "refs/heads/accepted"],
                           capture_output=True, text=True).stdout.strip()
    tip_b = subprocess.run(["git", "-C", str(root_b), "rev-parse", "refs/heads/accepted"],
                           capture_output=True, text=True).stdout.strip()
    assert tip_a != tip_b  # only vault A advanced


def test_accepted_commit_pulls_into_separate_clone(app, tmp_path):
    web, service = app
    web.handle("POST", "/api/commands", {}, create_payload("op-web-clone"), "token-admin")
    accepted = subprocess.run(["git", "-C", str(service.vault_root), "rev-parse", "refs/heads/accepted"],
                              capture_output=True, text=True).stdout.strip()
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--branch", "accepted", str(service.vault_root), str(clone)],
                   check=True, capture_output=True)
    clone_tip = subprocess.run(["git", "-C", str(clone), "rev-parse", "HEAD"],
                               capture_output=True, text=True).stdout.strip()
    assert clone_tip == accepted
    vault = open_vault(clone)
    snapshot = load_snapshot(vault)
    assert "note-op-web-clone" in snapshot.documents  # the accepted edit is present and opens
    validation = validate_candidate(VAULT_ID, accepted, accepted, actor="github:1", root=clone)
    assert validation.valid


def test_static_client_served(app):
    web, _ = app
    server = serve(web, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as response:
            html = response.read().decode()
        assert "Vex workspace" in html
        assert 'id="vault-select"' in html
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/static/app.js") as response:
            js = response.read().decode()
        assert "operationIdFor" in js
        # An API call over real HTTP works end to end.
        request = urllib.request.Request(f"http://127.0.0.1:{port}/api/members",
                                         headers={"Authorization": "Bearer token-admin"})
        with urllib.request.urlopen(request) as response:
            assert response.status == 200
    finally:
        server.shutdown()


def test_client_html_accessibility_structure():
    html = (STATIC_DIR / "index.html").read_text()
    # Keyboard navigation, visible focus targets, and live regions for status.
    assert 'class="skip-link"' in html
    assert 'tabindex="-1"' in html
    assert 'aria-live="polite"' in html
    assert 'role="alert"' in html
    assert 'aria-label="Views"' in html
    # Every view section is addressable and hidden by default except the workspace.
    # CS05 adds the shared Cases queue view as the sixth section.
    assert html.count("<section") == 6
    assert 'id="view-cases"' in html
    assert 'data-view="view-cases"' in html

def test_unexpected_internal_failure_returns_safe_500(app):
    """G03 regression: an unexpected internal error must not drop the connection.

    The poll path crashed on a code Literal mismatch and closed the socket without
    a response; the transport now returns a minimal 500 and logs the traceback.
    """
    web, service = app
    original = service.list_records

    def boom(*args, **kwargs):
        raise RuntimeError("synthetic internal failure")

    service.list_records = boom
    try:
        status, payload = web.handle("GET", "/api/records", {"vault_id": [VAULT_ID]},
                                    None, "token-admin")
    finally:
        service.list_records = original
    assert status == 500
    assert payload["code"] == "internal_error"
    dumped = json.dumps(payload)
    assert "RuntimeError" not in dumped and "boom" not in dumped


def test_member_discovery_deduplicates_shared_membership(app, tmp_path):
    """G03 regression: services sharing one membership store must not list a
    vault once per service in member discovery."""
    web, service = app
    root_b = tmp_path / "vault-b"
    shutil.copytree(FIXTURES / "local_vault", root_b)
    (root_b / "vex-vault.json").write_text(json.dumps({"format_version": 1, "vault_id": "second-vault"}))
    for args in (["init", "-q", "-b", "accepted", str(root_b)],
                 ["-C", str(root_b), "config", "user.email", "hosted@example.test"],
                 ["-C", str(root_b), "config", "user.name", "Hosted Service"],
                 ["-C", str(root_b), "add", "-A"],
                 ["-C", str(root_b), "commit", "-qm", "bootstrap second vault"]):
        subprocess.run(["git", *args], check=True, capture_output=True)
    service.membership.grant("github:1", "second-vault", "viewer")
    service_b = HostedVaultService(vault_root=root_b, membership=service.membership,
                                   verifier=service.verifier,
                                   state_path=tmp_path / "operations-b.sqlite3")
    web.services["second-vault"] = service_b
    status, response = web.handle("GET", "/api/members", {}, None, "token-admin")
    assert status == 200
    vault_ids = [grant.vault_id for grant in response.vaults]
    assert len(vault_ids) == len(set(vault_ids))
    assert VAULT_ID in vault_ids and "second-vault" in vault_ids
