"""Task lifecycle: complete, wait, reschedule, reassign, and create-or-reuse."""

from __future__ import annotations

from datetime import date

import pytest

from vex.operations.contract import TaskReuseRequest
from vex.vault import VaultFailure, load_snapshot

from .conftest import ACTOR, BASE_RECORDS

TODO_TASK = {
    "id": "task-followup",
    "type": "task",
    "title": "Follow up on the term sheet",
    "owner_id": "contact-ana",
    "status": "todo",
    "due_on": date(2026, 12, 30),
    "evidence_ids": ["note-evidence"],
}


def _revision(vault, record_id: str) -> str:
    return load_snapshot(vault).documents[record_id].revision


def test_complete_is_terminal_and_replay_is_canonical(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TODO_TASK])
    service = make_service(vault)
    revision = _revision(vault, "task-followup")
    result = service.complete_task("task-followup", revision, operation_id="op_complete", actor_id=ACTOR)
    assert result["outcome"] == "succeeded"
    assert load_snapshot(vault).documents["task-followup"].record.status == "completed"

    replay = service.complete_task("task-followup", revision, operation_id="op_complete", actor_id=ACTOR)
    assert replay["outcome"] == "already_applied"

    # The same completion intent stays canonical even under a new operation ID.
    replay_other = service.complete_task("task-followup", revision, operation_id="op_other", actor_id=ACTOR)
    assert replay_other["outcome"] == "already_applied"

    # Completion is terminal: a different intent conflicts instead of reviving the Task.
    with pytest.raises(VaultFailure) as excinfo:
        service.wait_task("task-followup", revision, date(2027, 1, 10),
                          operation_id="op_wait_after_complete", actor_id=ACTOR)
    assert excinfo.value.code == "operation_conflict"


def test_wait_requires_a_review_date_and_preserves_evidence(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TODO_TASK])
    service = make_service(vault)
    revision = _revision(vault, "task-followup")
    result = service.wait_task("task-followup", revision, date(2027, 1, 10),
                               operation_id="op_wait", actor_id=ACTOR)
    assert result["outcome"] == "succeeded"
    doc = load_snapshot(vault).documents["task-followup"]
    assert doc.record.status == "waiting"
    assert doc.record.review_on == date(2027, 1, 10)
    assert doc.record.evidence_ids == ["note-evidence"]


def test_reschedule_changes_due_or_review_dates(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TODO_TASK])
    service = make_service(vault)
    revision = _revision(vault, "task-followup")
    service.reschedule_task("task-followup", revision, due_on=date(2027, 1, 20),
                            operation_id="op_reschedule", actor_id=ACTOR)
    assert load_snapshot(vault).documents["task-followup"].record.due_on == date(2027, 1, 20)

    with pytest.raises(VaultFailure) as excinfo:
        service.reschedule_task("task-followup", _revision(vault, "task-followup"),
                                operation_id="op_empty", actor_id=ACTOR)
    assert excinfo.value.code == "invalid_record"


def test_stale_revision_leaves_the_task_unchanged(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TODO_TASK])
    service = make_service(vault)
    with pytest.raises(VaultFailure) as excinfo:
        service.complete_task("task-followup", "sha256:stale", operation_id="op_stale", actor_id=ACTOR)
    assert excinfo.value.code == "stale_revision"
    assert load_snapshot(vault).documents["task-followup"].record.status == "todo"


def test_reassign_to_a_known_person_succeeds_without_granting_permission(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TODO_TASK])
    service = make_service(vault)
    revision = _revision(vault, "task-followup")
    result = service.reassign_task("task-followup", revision, "contact-ben",
                                   operation_id="op_reassign", actor_id=ACTOR)
    assert result["outcome"] == "succeeded"
    doc = load_snapshot(vault).documents["task-followup"]
    assert doc.record.owner_id == "contact-ben"
    assert doc.record.evidence_ids == ["note-evidence"]


def test_denied_reassignment_is_audited_and_state_survives_reload(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TODO_TASK])
    service = make_service(vault)
    revision = _revision(vault, "task-followup")
    with pytest.raises(VaultFailure) as excinfo:
        service.reassign_task("task-followup", revision, "ghost-owner",
                              operation_id="op_denied", actor_id=ACTOR)
    assert excinfo.value.code == "forbidden"
    reloaded = load_snapshot(vault)
    assert reloaded.documents["task-followup"].record.owner_id == "contact-ana"
    assert reloaded.documents["task-followup"].revision == revision


def test_reuse_returns_the_single_existing_commitment(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TODO_TASK])
    service = make_service(vault)
    request = TaskReuseRequest.model_validate(
        {
            "contract_version": 1,
            "operation_id": "op_reuse",
            "action": "Follow up on the term sheet",
            "owner_id": "contact-ana",
        }
    )
    result = service.reuse_or_create_task(request, actor_id=ACTOR)
    assert result == {"outcome": "reused", "task_id": "task-followup",
                      "revision": _revision(vault, "task-followup")}


def test_reuse_routes_ambiguous_matches_to_review(make_vault, make_service):
    duplicates = [
        {**TODO_TASK, "id": "task-dup-a", "title": "Follow up on the term sheet"},
        {**TODO_TASK, "id": "task-dup-b", "title": "follow up on the TERM SHEET"},
    ]
    vault = make_vault(BASE_RECORDS + duplicates)
    request = TaskReuseRequest.model_validate(
        {
            "contract_version": 1,
            "operation_id": "op_ambiguous",
            "action": "Follow up on the term sheet",
            "owner_id": "contact-ana",
        }
    )
    result = make_service(vault).reuse_or_create_task(request, actor_id=ACTOR)
    assert result["outcome"] == "review_required"
    assert result["reason"] == "ambiguous_reuse"
    assert result["candidates"] == ["task-dup-a", "task-dup-b"]


def test_reuse_creates_a_dated_task_and_derives_owner_from_the_related_record(make_vault, make_service):
    vault = make_vault(BASE_RECORDS)
    request = TaskReuseRequest.model_validate(
        {
            "contract_version": 1,
            "operation_id": "op_create",
            "action": "Send the revised term sheet",
            "related_id": "lead-x",
            "due_on": date(2027, 1, 5),
        }
    )
    result = make_service(vault).reuse_or_create_task(request, actor_id=ACTOR)
    assert result["outcome"] == "created"
    doc = load_snapshot(vault).documents[result["task_id"]]
    assert doc.record.owner_id == "contact-ana"  # lead-x owner
    assert doc.record.due_on == date(2027, 1, 5)
    assert doc.record.primary_parent_id == "lead-x"


def test_reuse_without_owner_or_related_record_asks_for_assignment(make_vault, make_service):
    vault = make_vault(BASE_RECORDS)
    request = TaskReuseRequest.model_validate(
        {"contract_version": 1, "operation_id": "op_unknown_owner", "action": "Call the buyer"}
    )
    result = make_service(vault).reuse_or_create_task(request, actor_id=ACTOR)
    assert result == {"outcome": "review_required", "reason": "ambiguous_assignment", "candidates": []}