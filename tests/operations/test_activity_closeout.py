"""Manual Activity capture and meeting closeout with lineage, bundling, and replay."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from vex.operations.contract import ActivityLogRequest
from vex.vault import VaultFailure, load_snapshot

from .conftest import ACTOR, BASE_RECORDS

TASK = {
    "id": "task-send-terms",
    "type": "task",
    "title": "Send the revised term sheet",
    "owner_id": "contact-ana",
    "status": "todo",
    "due_on": date(2026, 12, 30),
}


def _request(**overrides) -> ActivityLogRequest:
    data = {
        "contract_version": 1,
        "operation_id": "op_activity",
        "activity_kind": "meeting",
        "status": "completed",
        "summary": "Authorized summary of the closeout call.",
        "occurred_on": "2026-12-27",
        "participant_ids": ["contact-ana"],
        "related_ids": ["lead-x"],
        "evidence_ids": ["note-evidence"],
    }
    data.update(overrides)
    return ActivityLogRequest.model_validate(data)


def test_closeout_logs_activity_and_bundles_task_effects_atomically(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TASK])
    request = _request(
        complete_task_ids=["task-send-terms"],
        next_actions=[{"title": "Draft the delivery plan", "owner_id": "contact-ana",
                       "due_on": "2027-01-08"}],
    )
    result = make_service(vault).log_activity(request, actor_id=ACTOR)
    assert result["outcome"] == "logged"
    snapshot = load_snapshot(vault)
    activity = snapshot.documents[result["activity_id"]]
    assert activity.record.status == "completed"
    assert activity.record.occurred_on == date(2026, 12, 27)
    assert activity.record.evidence_ids == ["note-evidence"]
    assert activity.record.primary_parent_id == "lead-x"
    assert snapshot.documents["task-send-terms"].record.status == "completed"
    followups = [doc for doc in snapshot.documents.values()
                 if doc.record.type == "task" and doc.record.title == "Draft the delivery plan"]
    assert len(followups) == 1
    assert followups[0].record.due_on == date(2027, 1, 8)
    assert followups[0].record.primary_parent_id == "lead-x"


def test_duplicate_delivery_of_the_same_intent_yields_one_canonical_result(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TASK])
    service = make_service(vault)
    request = _request()
    first = service.log_activity(request, actor_id=ACTOR)
    second = service.log_activity(request, actor_id=ACTOR)
    assert second["outcome"] == "duplicate"
    assert second["activity_id"] == first["activity_id"]
    activities = [doc for doc in load_snapshot(vault).documents.values() if doc.record.type == "activity"]
    assert len(activities) == 1


def test_positive_lineage_reuses_the_existing_activity(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TASK])
    service = make_service(vault)
    first = service.log_activity(_request(operation_id="op_first"), actor_id=ACTOR)
    # A second delivery carrying the same source evidence lineage resolves to the same Activity.
    second = service.log_activity(
        _request(operation_id="op_second", source_ref="note-evidence"), actor_id=ACTOR
    )
    assert second == {"outcome": "duplicate", "activity_id": first["activity_id"],
                      "revision": load_snapshot(vault).documents[first["activity_id"]].revision}


def test_a_distinct_occurrence_produces_a_distinct_result(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TASK])
    service = make_service(vault)
    first = service.log_activity(_request(operation_id="op_first", source_ref="source-meeting-a"),
                                actor_id=ACTOR)
    second = service.log_activity(
        _request(operation_id="op_second", source_ref="source-meeting-b", occurred_on="2026-12-28"),
        actor_id=ACTOR,
    )
    assert second["outcome"] == "logged"
    assert second["activity_id"] != first["activity_id"]


def test_uncertain_lineage_matches_route_to_review(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TASK])
    service = make_service(vault)
    # Two distinct Activities both carry the same evidence reference.
    service.log_activity(_request(operation_id="op_a"), actor_id=ACTOR)
    service.log_activity(
        _request(operation_id="op_b", occurred_on="2026-12-26"), actor_id=ACTOR
    )
    result = service.log_activity(_request(operation_id="op_uncertain", source_ref="note-evidence"),
                                  actor_id=ACTOR)
    assert result["status"] == "pending"
    assert result["proposal_id"].startswith("proposal_")


def test_completed_and_cancelled_states_require_evidence():
    with pytest.raises(ValidationError):
        _request(evidence_ids=[])
    with pytest.raises(ValidationError):
        _request(status="cancelled", evidence_ids=[])


def test_scheduled_activity_needs_no_evidence_but_a_known_time(make_vault, make_service):
    vault = make_vault(BASE_RECORDS)
    request = _request(status="scheduled", evidence_ids=[], occurred_on=None,
                       occurred_at="2027-01-05T10:00:00+08:00")
    result = make_service(vault).log_activity(request, actor_id=ACTOR)
    assert result["outcome"] == "logged"
    doc = load_snapshot(vault).documents[result["activity_id"]]
    assert doc.record.status == "scheduled"
    assert doc.record.occurred_at is not None


def test_activity_requires_an_occurrence_time_or_known_date():
    with pytest.raises(ValidationError):
        _request(occurred_on=None, occurred_at=None)


def test_participants_must_be_existing_contacts(make_vault, make_service):
    vault = make_vault(BASE_RECORDS)
    service = make_service(vault)
    with pytest.raises(VaultFailure) as excinfo:
        service.log_activity(_request(participant_ids=["ghost-contact"]), actor_id=ACTOR)
    assert excinfo.value.code == "record_not_found"
    with pytest.raises(VaultFailure) as excinfo:
        service.log_activity(_request(participant_ids=["org-acme"]), actor_id=ACTOR)
    assert excinfo.value.code == "invalid_record"


def test_bundled_task_effects_reject_unknown_targets(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TASK])
    service = make_service(vault)
    with pytest.raises(VaultFailure) as excinfo:
        service.log_activity(_request(complete_task_ids=["ghost-task"]), actor_id=ACTOR)
    assert excinfo.value.code == "record_not_found"