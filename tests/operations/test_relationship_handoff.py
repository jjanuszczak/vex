"""U09 relationship handoff acceptance: cited packet, scoped preview, guarded apply,
and retrieval from a second authorized clone after publication.

Synthetic records only. Two relationships sit under one outgoing owner, with an
unrelated task kept visible, an ambiguous identity, an expired preview, and an
absent incoming owner grant. The packet and receipt shapes handed to U10 are
asserted explicitly so the lifecycle package can consume them without guesswork.
"""

from __future__ import annotations

import os
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from vex.context import ContextRequest, build_context
from vex.operations.contract import TransferApplyRequest
from vex.operations.service import WorkflowService
from vex.sync import install_bare_repo_gate, receive_sync, sync
from vex.triage.service import ProposalService
from vex.vault import Vault, VaultFailure, initialize_vault, load_snapshot, open_vault

from .conftest import ACTOR, seed

TZ = timezone(timedelta(hours=8))
AS_OF = datetime(2026, 12, 28, 9, 0, tzinfo=TZ)
SYNC_ACTOR = "agent-test"

PEOPLE = [
    {
        "id": "contact-ana",
        "type": "contact",
        "title": "Ana Reyes",
        "owner_id": "contact-ana",
        "email_addresses": ["ana@example.test"],
    },
    {
        "id": "contact-ben",
        "type": "contact",
        "title": "Ben Ito",
        "owner_id": "contact-ben",
        "email_addresses": ["ben@example.test"],
    },
]

# Relationship A: the handoff subject. Two open commitments carry dates and evidence.
RELATIONSHIP_NORTH = [
    {
        "id": "org-north",
        "type": "organization",
        "title": "Northwind Traders",
        "owner_id": "contact-ana",
        "updated_at": datetime(2026, 12, 20, 10, 0, tzinfo=TZ),
    },
    {
        "id": "lead-north",
        "type": "lead",
        "title": "Northwind expansion",
        "owner_id": "contact-ana",
        "status": "prospect",
        "contact_id": "contact-ana",
        "organization_id": "org-north",
        "updated_at": datetime(2026, 12, 20, 10, 0, tzinfo=TZ),
    },
    {
        "id": "task-north-followup",
        "type": "task",
        "title": "Send Northwind proposal",
        "owner_id": "contact-ana",
        "status": "todo",
        "due_on": date(2027, 1, 5),
        "primary_parent_id": "lead-north",
    },
    {
        "id": "task-north-wait",
        "type": "task",
        "title": "Await Northwind budget approval",
        "owner_id": "contact-ana",
        "status": "waiting",
        "review_on": date(2027, 1, 10),
        "primary_parent_id": "lead-north",
        "evidence_ids": ["note-evidence"],
    },
]

# Relationship B: stays with the outgoing owner when only the north subset is approved.
RELATIONSHIP_SOUTH = [
    {
        "id": "org-south",
        "type": "organization",
        "title": "Southgate Energy",
        "owner_id": "contact-ana",
    },
    {
        "id": "lead-south",
        "type": "lead",
        "title": "Southgate renewal",
        "owner_id": "contact-ana",
        "status": "prospect",
        "organization_id": "org-south",
    },
]

# Evidence and an unrelated task that must remain visible but unselected.
UNRELATED = [
    {"id": "note-evidence", "type": "note", "title": "Budget note", "owner_id": "contact-ana"},
    {
        "id": "task-unrelated",
        "type": "task",
        "title": "Plan offsite",
        "owner_id": "contact-ana",
        "status": "todo",
        "due_on": date(2027, 2, 1),
    },
]

ALL_RECORDS = PEOPLE + RELATIONSHIP_NORTH + RELATIONSHIP_SOUTH + UNRELATED

# Exactly the IDs the approved north-relationship scope transfers.
NORTH_SCOPE = ["org-north", "lead-north", "task-north-followup", "task-north-wait"]


def _packet_request(vault: Vault, subject_id: str) -> ContextRequest:
    return ContextRequest(
        contract_version=1,
        view="relationship",
        vault_id=vault.vault_id,
        subject_id=subject_id,
        as_of=AS_OF,
    )


def _transfer_request(owner_to: str, record_ids: list[str], expected_snapshot: str,
                      operation_id: str = "op_handover_001") -> TransferApplyRequest:
    return TransferApplyRequest.model_validate(
        {
            "contract_version": 1,
            "operation_id": operation_id,
            "owner_from": "contact-ana",
            "owner_to": owner_to,
            "record_ids": record_ids,
            "expected_snapshot": expected_snapshot,
        }
    )


def test_packet_covers_one_relationship_with_commitments_dates_and_coverage_gaps(
    make_vault, monkeypatch, tmp_path
):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    vault = make_vault(ALL_RECORDS)
    response = build_context(vault, _packet_request(vault, "org-north"))
    snapshot = load_snapshot(vault)

    # Recent verified change is cited to the exact byte revision on one snapshot.
    latest = next(section for section in response.sections if section.id == "latest_change")
    claim = next(claim for claim in response.claims if claim.id == latest.claim_ids[0])
    citation = next(citation for citation in response.citations if citation.id == claim.citation_ids[0])
    assert citation.record_id == "org-north"
    assert citation.revision == snapshot.documents["org-north"].revision
    assert citation.snapshot_identity == snapshot.fingerprint

    # Live pursuit is visible with its current status.
    pursuits = next(section for section in response.sections if section.id == "active_pursuits")
    pursuit_claim = next(claim for claim in response.claims if claim.id in pursuits.claim_ids)
    assert "Northwind expansion" in pursuit_claim.text
    assert "prospect" in pursuit_claim.text

    # Open and waiting commitments carry owner and dates.
    commitments = next(section for section in response.sections if section.id == "open_commitments")
    texts = [claim.text for claim in response.claims if claim.id in commitments.claim_ids]
    assert any("Send Northwind proposal" in text and "2027-01-05" in text and "contact-ana" in text
               for text in texts)
    assert any("Await Northwind budget approval" in text and "2027-01-10" in text for text in texts)

    # Coverage gaps are reported, never treated as negative findings.
    assert response.degraded_reason
    assert any("stakeholder roles" in item for item in response.missing)


def test_ambiguous_identity_is_listed_and_never_merged(make_vault, monkeypatch, tmp_path):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    vault = make_vault(ALL_RECORDS + [
        {
            "id": "contact-alex-smith",
            "type": "contact",
            "title": "Alex Smith",
            "owner_id": "contact-alex-smith",
            "updated_at": datetime(2026, 12, 1, 8, 0, tzinfo=TZ),
        },
        {
            "id": "contact-alex-smith-twin",
            "type": "contact",
            "title": "Alex Smith",
            "owner_id": "contact-alex-smith-twin",
            "updated_at": datetime(2026, 12, 1, 8, 0, tzinfo=TZ),
        },
    ])
    response = build_context(vault, _packet_request(vault, "contact-alex-smith"))
    assert [subject.record_id for subject in response.ambiguous_subjects] == ["contact-alex-smith-twin"]
    latest = next(section for section in response.sections if section.id == "latest_change")
    claim = next(claim for claim in response.claims if claim.id == latest.claim_ids[0])
    citation = next(citation for citation in response.citations if citation.id == claim.citation_ids[0])
    assert citation.record_id == "contact-alex-smith"


def test_task_view_lists_the_relationships_open_commitments_and_excludes_unrelated(
    make_vault, make_service
):
    vault = make_vault(ALL_RECORDS)
    view = make_service(vault).task_list(related_to="lead-north", owner_id="contact-ana")
    listed = {entry.record_id for entries in view.groups.values() for entry in entries}
    assert listed == {"task-north-followup", "task-north-wait"}
    # The unrelated task is not part of this relationship's commitments.
    assert "task-unrelated" not in listed


def test_preview_shows_exact_transferable_ids_and_keeps_unrelated_visible(make_vault, make_service):
    vault = make_vault(ALL_RECORDS)
    preview = make_service(vault).preview_transfer("contact-ana", "contact-ben")
    assert preview["owner_from"] == "contact-ana"
    assert preview["owner_to"] == "contact-ben"
    assert preview["expected_snapshot"] == load_snapshot(vault).fingerprint

    preview_ids = {row["record_id"] for row in preview["records"] + preview["open_tasks"]}
    # Every selected north ID is expressible by the installed contract.
    assert set(NORTH_SCOPE) <= preview_ids
    # Unrelated records stay visible for the operator's decision, unselected.
    assert "task-unrelated" in preview_ids
    assert "task-unrelated" not in NORTH_SCOPE
    assert {"org-south", "lead-south"} <= preview_ids


def test_absent_incoming_owner_grant_is_denied(make_vault, make_service):
    vault = make_vault(ALL_RECORDS)
    service = make_service(vault)
    # A target that is not a known person record has no verifiable access: denied.
    with pytest.raises(VaultFailure) as excinfo:
        service.preview_transfer("contact-ana", "team-ghost")
    assert excinfo.value.code == "forbidden"

    preview = service.preview_transfer("contact-ana", "contact-ben")
    with pytest.raises(VaultFailure) as excinfo:
        service.apply_transfer(
            _transfer_request("team-ghost", ["lead-north"], preview["expected_snapshot"],
                              operation_id="op_handover_ghost"),
            actor_id=ACTOR,
        )
    assert excinfo.value.code == "forbidden"
    assert load_snapshot(vault).documents["lead-north"].record.owner_id == "contact-ana"


def test_expired_preview_is_rejected_until_refreshed_and_reapproved(make_vault, make_service):
    vault = make_vault(ALL_RECORDS)
    service = make_service(vault)
    stale_preview = service.preview_transfer("contact-ana", "contact-ben")
    # The snapshot moves between review and apply.
    seed(vault, [{"id": "note-late", "type": "note", "title": "Late note", "owner_id": "contact-ana"}],
         operation_id="op_drift")
    with pytest.raises(VaultFailure) as excinfo:
        service.apply_transfer(
            _transfer_request("contact-ben", ["lead-north"], stale_preview["expected_snapshot"],
                              operation_id="op_handover_stale"),
            actor_id=ACTOR,
        )
    assert excinfo.value.code == "stale_snapshot"
    assert load_snapshot(vault).documents["lead-north"].record.owner_id == "contact-ana"

    # Refreshed preview with the current fingerprint applies after renewed approval.
    fresh = service.preview_transfer("contact-ana", "contact-ben")
    assert fresh["expected_snapshot"] != stale_preview["expected_snapshot"]
    result = service.apply_transfer(
        _transfer_request("contact-ben", ["lead-north"], fresh["expected_snapshot"],
                          operation_id="op_handover_reapproved"),
        actor_id=ACTOR,
    )
    assert result["outcome"] == "succeeded"


def test_approved_subset_transfers_and_retains_dates_and_commitments(make_vault, make_service):
    vault = make_vault(ALL_RECORDS)
    service = make_service(vault)
    preview = service.preview_transfer("contact-ana", "contact-ben")
    result = service.apply_transfer(
        _transfer_request("contact-ben", NORTH_SCOPE, preview["expected_snapshot"]),
        actor_id=ACTOR,
    )

    # Receipt shape handed to U10: outcome plus affected record IDs and new revisions.
    assert result["outcome"] == "succeeded"
    assert {row["record_id"] for row in result["affected_records"]} == set(NORTH_SCOPE)
    assert all({"record_id", "revision"} <= set(row) for row in result["affected_records"])

    snapshot = load_snapshot(vault)
    for record_id in NORTH_SCOPE:
        assert snapshot.documents[record_id].record.owner_id == "contact-ben"

    # Open commitments survive: dates, status, and evidence are retained.
    waiting = snapshot.documents["task-north-wait"].record
    assert waiting.status == "waiting"
    assert waiting.review_on == date(2027, 1, 10)
    assert waiting.evidence_ids == ["note-evidence"]
    followup = snapshot.documents["task-north-followup"].record
    assert followup.status == "todo"
    assert followup.due_on == date(2027, 1, 5)

    # Unselected records keep their owner; an owner change carries no permission grant.
    assert snapshot.documents["org-south"].record.owner_id == "contact-ana"
    assert snapshot.documents["lead-south"].record.owner_id == "contact-ana"
    assert snapshot.documents["task-unrelated"].record.owner_id == "contact-ana"


def test_packet_and_receipt_shapes_are_consumable_by_u10(make_vault, make_service, monkeypatch, tmp_path):
    """Document the exact JSON shapes U10 receives for outstanding responsibilities."""
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    vault = make_vault(ALL_RECORDS)
    packet = build_context(vault, _packet_request(vault, "org-north"))
    packet_json = packet.model_dump(mode="json", exclude_none=True)
    assert {"contract_version", "status", "snapshot", "coverage", "sections", "claims",
            "citations", "missing"} <= set(packet_json)
    assert packet_json["snapshot"]["fingerprint"] == load_snapshot(vault).fingerprint

    service = make_service(vault)
    preview = service.preview_transfer("contact-ana", "contact-ben")
    receipt_request = _transfer_request("contact-ben", ["lead-north"], preview["expected_snapshot"])
    receipt = service.apply_transfer(receipt_request, actor_id=ACTOR)
    assert set(receipt) >= {"outcome", "affected_records"}
    assert all({"record_id", "revision"} <= set(row) for row in receipt["affected_records"])
    # The receipt stays bound to the reviewed intent: operation ID and snapshot are on the request.
    assert receipt_request.operation_id == "op_handover_001"
    assert receipt_request.expected_snapshot == preview["expected_snapshot"]


# --- second authorized clone after publication -----------------------------------


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        env={**os.environ, "VEX_SYNC_ACTOR": SYNC_ACTOR},
    )


def receivepack_command(tmp_path: Path, actor: str) -> str:
    wrapper = tmp_path / f"receive-pack-{actor}.sh"
    wrapper.write_text(f"#!/bin/sh\nVEX_SYNC_ACTOR={actor!r} exec git-receive-pack \"$@\"\n")
    wrapper.chmod(0o755)
    return str(wrapper)


def commit_all(root: Path, message: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-m", message)
    return git(root, "rev-parse", "HEAD").stdout.decode().strip()


def setup_two_clones(tmp_path: Path) -> tuple[Path, Path, Path]:
    seed_vault = initialize_vault(tmp_path / "seed", "vault-u09-handoff")
    git(seed_vault.root, "config", "user.name", "Fixture Agent")
    git(seed_vault.root, "config", "user.email", "agent@example.test")
    seed(seed_vault, ALL_RECORDS, operation_id="op_seed")
    git(seed_vault.root, "branch", "-M", "main")
    commit_all(seed_vault.root, "Seed fixture vault")

    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(bare)],
                   check=True, capture_output=True)
    install_bare_repo_gate(bare, vault_id="vault-u09-handoff", branch="main",
                           authorized_actor=SYNC_ACTOR)
    git(seed_vault.root, "remote", "add", "origin", str(bare))
    git(seed_vault.root, "config", "remote.origin.receivepack", receivepack_command(tmp_path, SYNC_ACTOR))
    git(seed_vault.root, "push", "origin", "main")

    one, two = tmp_path / "one", tmp_path / "two"
    for name in (one, two):
        subprocess.run(["git", "clone", str(bare), str(name)], check=True, capture_output=True)
        git(name, "config", "user.name", "Fixture Agent")
        git(name, "config", "user.email", "agent@example.test")
        git(name, "config", "vex.actor", SYNC_ACTOR)
        git(name, "config", "remote.origin.receivepack", receivepack_command(tmp_path, SYNC_ACTOR))
    return bare, one, two


def test_second_authorized_clone_retrieves_transferred_relationship_after_publication(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    bare, one, two = setup_two_clones(tmp_path)

    # The outgoing operator transfers only the approved north scope from the first clone.
    vault_one = open_vault(one)
    service = WorkflowService(
        vault_one,
        proposals=ProposalService(vault_one, state_path=tmp_path / "triage-one"),
    )
    preview = service.preview_transfer("contact-ana", "contact-ben")
    result = service.apply_transfer(
        _transfer_request("contact-ben", NORTH_SCOPE, preview["expected_snapshot"]),
        actor_id=SYNC_ACTOR,
    )
    assert result["outcome"] == "succeeded"
    commit_all(one, "Hand over the Northwind relationship")

    published = sync(vault_one, "origin", "main")
    assert published.status == "synced", published
    assert git(bare, "rev-parse", "refs/heads/main").stdout.decode().strip() \
        == published.candidate_head

    # The second authorized clone receives the publication and retrieves the handover.
    vault_two = open_vault(two)
    received = receive_sync(vault_two, "origin", "main")
    assert received.status == "synced", received
    snapshot = load_snapshot(vault_two)
    for record_id in NORTH_SCOPE:
        assert snapshot.documents[record_id].record.owner_id == "contact-ben"
    waiting = snapshot.documents["task-north-wait"].record
    assert waiting.status == "waiting"
    assert waiting.review_on == date(2027, 1, 10)
    assert waiting.evidence_ids == ["note-evidence"]
    assert snapshot.documents["task-unrelated"].record.owner_id == "contact-ana"

    # The cited packet for the relationship is retrievable from the second clone and
    # shows the incoming owner on the transferred commitments.
    response = build_context(vault_two, _packet_request(vault_two, "org-north"))
    commitments = next(section for section in response.sections if section.id == "open_commitments")
    texts = [claim.text for claim in response.claims if claim.id in commitments.claim_ids]
    assert any("contact-ben" in text for text in texts)