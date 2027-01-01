"""CS05 additive web tests: case queue routes over the browser transport."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))

from case_queue_fixtures import (
    CANARY_BETA_CASE,
    build_git_vault,
    vault_a_records,
    vault_b_records,
    _apply_case_review_times,
)

from vex.hosted.auth import MembershipStore
from vex.hosted.contract import Principal
from vex.hosted.service import HostedVaultService
from vex.web.server import WebApp

VAULT_A = "cs-web-a"
VAULT_B = "cs-web-b"


class _Verifier:
    def verify(self, token: str):
        subjects = {"t-one": ("agent-one", "Sam Rivera"),
                    "t-two": ("agent-two", "Sam Rivera")}
        entry = subjects.get(token)
        return Principal(subject=entry[0], display_name=entry[1]) if entry else None


class _Ops:
    def __init__(self) -> None:
        self.results: dict[str, dict] = {}

    def submit(self, submission: dict, *, actor_id: str) -> dict:
        return self.results.get(submission["operation"], {
            "outcome": "accepted",
            "affected_records": [{"record_id": submission["payload"]["case_id"],
                                  "revision": "sha256:fixture"}]})


@pytest.fixture
def app(tmp_path: Path):
    records_a = vault_a_records()
    _apply_case_review_times(records_a)
    root_a = build_git_vault(tmp_path / "vault-a", VAULT_A, records_a)
    root_b = build_git_vault(tmp_path / "vault-b", VAULT_B, vault_b_records())
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("agent-one", VAULT_A, "admin")
    membership.grant("agent-two", VAULT_A, "contributor")
    membership.grant("agent-one", VAULT_B, "viewer")
    verifier = _Verifier()
    service_a = HostedVaultService(vault_root=root_a, membership=membership,
                                   verifier=verifier, state_path=tmp_path / "ops-a.sqlite3",
                                   case_operations=_Ops())
    service_b = HostedVaultService(vault_root=root_b, membership=membership,
                                   verifier=verifier, state_path=tmp_path / "ops-b.sqlite3")
    return WebApp({VAULT_A: service_a, VAULT_B: service_b}), service_a


def test_case_list_route(app):
    web, _ = app
    status, listing = web.handle("GET", "/api/cases", {"vault_id": [VAULT_A],
                                                       "view": ["active"]}, None, "t-one")
    assert status == 200
    assert {item.case_id for item in listing.cases} >= {"case-critical-p1"}
    assert listing.counts.active == 3
    status, _ = web.handle("GET", "/api/cases", {"vault_id": [VAULT_A],
                                                "view": ["bogus"]}, None, "t-one")
    assert status == 400
    status, _ = web.handle("GET", "/api/cases", {"vault_id": ["nope"]}, None, "t-one")
    assert status == 403


def test_case_detail_route_non_enumerating(app):
    web, _ = app
    status, detail = web.handle("GET", "/api/cases/case-critical-p1",
                                {"vault_id": [VAULT_A]}, None, "t-two")
    assert status == 200 and detail.case_id == "case-critical-p1"
    status, missing = web.handle("GET", "/api/cases/case-beta-secret",
                                 {"vault_id": [VAULT_A]}, None, "t-one")
    assert status == 404
    assert CANARY_BETA_CASE not in str(missing)


def test_case_command_route_pending_and_stale(app):
    web, service = app
    service.case_operations.results["case_wait"] = {
        "outcome": "pending"}
    payload = {"command_version": 1, "vault_id": VAULT_A, "operation_id": "op-w-pending",
               "operation": "case_wait",
               "payload": {"case_id": "case-critical-p1",
                           "expected_revision": "sha256:fixture"}}
    status, response = web.handle("POST", "/api/case-commands", {}, payload, "t-one")
    assert status == 200 and response.outcome == "pending"
    poll = web.handle("GET", "/api/operations/op-w-pending", {"vault_id": [VAULT_A]},
                      None, "t-one")
    assert poll[0] == 200 and poll[1].status == "pending"
    service.case_operations.results["case_wait"] = {
        "outcome": "rejected", "error_code": "stale_revision",
        "error_message": "case changed"}
    payload["operation_id"] = "op-w-stale"
    status, response = web.handle("POST", "/api/case-commands", {}, payload, "t-one")
    assert status == 200 and response.outcome == "rejected"
    assert response.error.code == "stale_revision"


def test_case_routes_deny_non_members_and_other_vaults(app):
    web, _ = app
    # agent-two has queue membership in A only; B access is denied, never inferred.
    status, _ = web.handle("GET", "/api/cases", {"vault_id": [VAULT_B]}, None, "t-two")
    assert status == 403
    status, denied = web.handle("GET", "/api/cases", {"vault_id": [VAULT_B]}, None, "t-one")
    assert status == 200  # agent-one is a viewer on B
