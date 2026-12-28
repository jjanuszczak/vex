"""Owner handover: preview, atomic apply, and preserved open commitments."""

from __future__ import annotations

from datetime import date

import pytest

from vex.operations.contract import TransferApplyRequest
from vex.vault import VaultFailure, load_snapshot

from .conftest import ACTOR

TRANSFER_PEOPLE = [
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
    {
        "id": "note-evidence",
        "type": "note",
        "title": "Vendor update",
        "owner_id": "contact-ben",
    },
]

OWNED_RECORDS = [
    {
        "id": "lead-owned",
        "type": "lead",
        "title": "Owned lead",
        "owner_id": "contact-ana",
        "status": "prospect",
        "contact_id": "contact-ana",
    },
    {
        "id": "task-waiting-owned",
        "type": "task",
        "title": "Waiting on the vendor",
        "owner_id": "contact-ana",
        "status": "waiting",
        "review_on": date(2027, 1, 10),
        "evidence_ids": ["note-evidence"],
    },
    {
        "id": "task-todo-owned",
        "type": "task",
        "title": "Call the buyer",
        "owner_id": "contact-ana",
        "status": "todo",
        "due_on": date(2027, 1, 5),
    },
    {
        "id": "note-owned",
        "type": "note",
        "title": "Handover note",
        "owner_id": "contact-ana",
    },
    {
        "id": "task-other-owner",
        "type": "task",
        "title": "Owned by someone else",
        "owner_id": "contact-ben",
        "status": "todo",
        "due_on": date(2027, 1, 5),
    },
]


def test_preview_lists_the_records_and_open_tasks_included_in_a_transfer(make_vault, make_service):
    vault = make_vault(TRANSFER_PEOPLE + OWNED_RECORDS)
    preview = make_service(vault).preview_transfer("contact-ana", "contact-ben")
    assert preview["owner_from"] == "contact-ana"
    assert preview["owner_to"] == "contact-ben"
    assert {row["record_id"] for row in preview["records"]} == {"lead-owned", "note-owned", "contact-ana"}
    assert {row["record_id"] for row in preview["open_tasks"]} == {
        "task-waiting-owned",
        "task-todo-owned",
    }
    assert preview["expected_snapshot"] == load_snapshot(vault).fingerprint


def test_transfer_applies_selected_changes_atomically_and_preserves_commitments(make_vault, make_service):
    vault = make_vault(TRANSFER_PEOPLE + OWNED_RECORDS)
    service = make_service(vault)
    preview = service.preview_transfer("contact-ana", "contact-ben")
    request = TransferApplyRequest.model_validate(
        {
            "contract_version": 1,
            "operation_id": "op_transfer",
            "owner_from": "contact-ana",
            "owner_to": "contact-ben",
            "record_ids": ["lead-owned", "task-waiting-owned"],
            "expected_snapshot": preview["expected_snapshot"],
        }
    )
    result = service.apply_transfer(request, actor_id=ACTOR)
    assert result["outcome"] == "succeeded"
    snapshot = load_snapshot(vault)
    assert snapshot.documents["lead-owned"].record.owner_id == "contact-ben"
    handed_over = snapshot.documents["task-waiting-owned"].record
    assert handed_over.owner_id == "contact-ben"
    # Open commitments survive the handover: the waiting Task keeps its review date and evidence.
    assert handed_over.status == "waiting"
    assert handed_over.review_on == date(2027, 1, 10)
    assert handed_over.evidence_ids == ["note-evidence"]
    # Unselected records keep their owner.
    assert snapshot.documents["task-todo-owned"].record.owner_id == "contact-ana"
    assert snapshot.documents["task-other-owner"].record.owner_id == "contact-ben"


def test_transfer_rejects_records_outside_the_reviewed_preview(make_vault, make_service):
    vault = make_vault(TRANSFER_PEOPLE + OWNED_RECORDS)
    service = make_service(vault)
    preview = service.preview_transfer("contact-ana", "contact-ben")
    request = TransferApplyRequest.model_validate(
        {
            "contract_version": 1,
            "operation_id": "op_transfer_foreign",
            "owner_from": "contact-ana",
            "owner_to": "contact-ben",
            "record_ids": ["task-other-owner"],
            "expected_snapshot": preview["expected_snapshot"],
        }
    )
    with pytest.raises(VaultFailure) as excinfo:
        service.apply_transfer(request, actor_id=ACTOR)
    assert excinfo.value.code == "forbidden"
    assert load_snapshot(vault).documents["task-other-owner"].record.owner_id == "contact-ben"


def test_transfer_rejects_a_stale_snapshot(make_vault, make_service):
    vault = make_vault(TRANSFER_PEOPLE + OWNED_RECORDS)
    service = make_service(vault)
    request = TransferApplyRequest.model_validate(
        {
            "contract_version": 1,
            "operation_id": "op_transfer_stale",
            "owner_from": "contact-ana",
            "owner_to": "contact-ben",
            "record_ids": ["lead-owned"],
            "expected_snapshot": "sha256:0" * 64,
        }
    )
    with pytest.raises(VaultFailure) as excinfo:
        service.apply_transfer(request, actor_id=ACTOR)
    assert excinfo.value.code == "stale_snapshot"


def test_transfer_to_an_unknown_owner_is_denied(make_vault, make_service):
    vault = make_vault(TRANSFER_PEOPLE + OWNED_RECORDS)
    with pytest.raises(VaultFailure) as excinfo:
        make_service(vault).preview_transfer("contact-ana", "ghost-owner")
    assert excinfo.value.code == "forbidden"