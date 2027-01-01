"""CS05 additive hosted tests: case grants, gating, and operation status."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))

from case_queue_fixtures import FIXED_NOW, build_git_vault, vault_a_records, _apply_case_review_times

from vex.hosted.auth import AuthorizationError, MembershipStore, access_matrix
from vex.hosted.case_queue import CaseFilters, case_capability
from vex.hosted.contract import Principal
from vex.hosted.service import HostedVaultService

VAULT_ID = "cs-hosted-a"


class _Verifier:
    def verify(self, token: str):
        subjects = {"t-one": ("agent-one", "Sam Rivera"),
                    "t-two": ("agent-two", "Sam Rivera")}
        entry = subjects.get(token)
        return Principal(subject=entry[0], display_name=entry[1]) if entry else None


class _Ops:
    def submit(self, submission: dict, *, actor_id: str) -> dict:
        return {"outcome": "accepted",
                "affected_records": [{"record_id": submission["payload"]["case_id"],
                                      "revision": "sha256:fixture"}]}


@pytest.fixture
def service(tmp_path: Path):
    records = vault_a_records()
    _apply_case_review_times(records)
    root = build_git_vault(tmp_path / "vault", VAULT_ID, records)
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("agent-one", VAULT_ID, "admin")
    membership.grant("agent-two", VAULT_ID, "contributor")
    return HostedVaultService(vault_root=root, membership=membership, verifier=_Verifier(),
                              state_path=tmp_path / "ops.sqlite3", case_operations=_Ops())


def test_case_capability_mapping():
    matrix = access_matrix()
    assert "case_supervise" in matrix["admin"]
    assert "case_supervise" not in matrix["service"]
    assert case_capability("read_search") == "read"
    assert case_capability("apply_edit") == "operator"
    assert case_capability("case_supervise") == "supervisor"


def test_case_list_requires_membership_before_counts(service):
    listing = service.case_list("t-one", VAULT_ID, evaluation_instant=FIXED_NOW)
    assert listing.counts.active == 3
    with pytest.raises(AuthorizationError):
        service.case_list("t-unknown", VAULT_ID, evaluation_instant=FIXED_NOW)
    with pytest.raises(AuthorizationError):
        service.case_list("t-one", "other-vault", evaluation_instant=FIXED_NOW)


def test_case_command_capability_denial_is_recorded(service):
    payload = {
        "command_version": 1, "vault_id": VAULT_ID, "operation_id": "op-h-sup",
        "operation": "case_priority_override",
        "payload": {"case_id": "case-critical-p1",
                    "expected_revision": "sha256:fixture", "priority": "P4"},
    }
    denied = service.submit_case_command("t-two", payload)
    assert denied.outcome == "rejected" and denied.error.code == "forbidden"
    poll = service.poll_operation("t-one", VAULT_ID, "op-h-sup")
    assert poll.status == "rejected"
    allowed = service.submit_case_command("t-one", {**payload, "operation_id": "op-h-sup-ok"})
    assert allowed.outcome == "accepted"


def test_invalid_case_command_envelope_is_safe(service):
    response = service.submit_case_command("t-one", {
        "command_version": 1, "vault_id": VAULT_ID, "operation_id": "op-h-bad",
        "operation": "case_assign", "payload": {"case_id": ""},
    })
    assert response.outcome == "rejected" and response.error.code == "invalid_record"
    # Wrong vault is a non-enumerating denial.
    with pytest.raises(AuthorizationError):
        service.submit_case_command("t-one", {
            "command_version": 1, "vault_id": "elsewhere", "operation_id": "op-h-x",
            "operation": "case_assign",
            "payload": {"case_id": "case-critical-p1",
                        "expected_revision": "sha256:fixture"},
        })


def test_case_filters_reach_the_list(service):
    listing = service.case_list("t-one", VAULT_ID, view="unassigned",
                                filters=CaseFilters(account_id="acct-alpha"),
                                evaluation_instant=FIXED_NOW)
    assert listing.cases == []  # the only Alpha cases are assigned
    listing = service.case_list("t-one", VAULT_ID, view="unassigned",
                                evaluation_instant=FIXED_NOW)
    assert [item.case_id for item in listing.cases] == ["case-unassigned-p2"]
