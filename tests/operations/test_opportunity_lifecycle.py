"""Opportunity lifecycle: staged transitions, pause, closeout, and reopening."""

from __future__ import annotations

from datetime import date

import pytest

from vex.operations.contract import OpportunityCloseRequest
from vex.vault import VaultFailure, load_snapshot

from .conftest import ACTOR, BASE_RECORDS

OPPORTUNITY = {
    "id": "opp-acme",
    "type": "opportunity",
    "title": "Acme renewal",
    "owner_id": "contact-ana",
    "stage": "discovery",
    "organization_id": "org-acme",
    "account_id": "acct-acme",
    "contact_id": "contact-ana",
    "evidence_ids": ["note-evidence"],
}


def test_stage_transition_stages_for_human_review_and_applies_atomically(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [OPPORTUNITY])
    service = make_service(vault)
    staged = service.stage_opportunity("opp-acme", "proposal", "Buyer asked for a formal proposal.",
                                       ["note-evidence"], operation_id="op_stage", actor_id=ACTOR)
    assert staged["status"] == "pending"
    assert load_snapshot(vault).documents["opp-acme"].record.stage == "discovery"

    applied = service.proposals.apply(staged["proposal_id"], staged["revision"],
                                      operation_id="op_stage_apply", actor_id=ACTOR)
    assert applied["status"] == "applied"
    assert load_snapshot(vault).documents["opp-acme"].record.stage == "proposal"

    replay = service.proposals.apply(staged["proposal_id"], staged["revision"],
                                     operation_id="op_stage_apply", actor_id=ACTOR)
    assert replay["status"] == "applied"


def test_stage_requires_evidence_and_a_different_target(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [OPPORTUNITY])
    service = make_service(vault)
    with pytest.raises(VaultFailure) as excinfo:
        service.stage_opportunity("opp-acme", "proposal", "reason", [], operation_id="op_no_evidence",
                                  actor_id=ACTOR)
    assert excinfo.value.code == "invalid_record"
    with pytest.raises(VaultFailure) as excinfo:
        service.stage_opportunity("opp-acme", "discovery", "same stage", ["note-evidence"],
                                  operation_id="op_same", actor_id=ACTOR)
    assert excinfo.value.code == "operation_conflict"


def test_stale_target_leaves_the_opportunity_and_its_tasks_consistent(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [OPPORTUNITY])
    service = make_service(vault)
    staged = service.pause_opportunity("opp-acme", date(2027, 1, 15), "Buyer budget freeze.",
                                       ["note-evidence"], operation_id="op_pause", actor_id=ACTOR)
    # Simulate an external edit landing between staging and review.
    from vex.vault import apply_batch

    apply_batch(
        vault,
        [{
            "operation": "update",
            "record_id": "opp-acme",
            "expected_revision": load_snapshot(vault).documents["opp-acme"].revision,
            "field_changes": {"title": "Acme renewal (edited)"},
        }],
        actor_id=ACTOR,
        operation_id="op_external_edit",
    )
    with pytest.raises(VaultFailure) as excinfo:
        service.proposals.apply(staged["proposal_id"], staged["revision"],
                                operation_id="op_pause_apply", actor_id=ACTOR)
    assert excinfo.value.code == "stale_revision"
    snapshot = load_snapshot(vault)
    assert snapshot.documents["opp-acme"].record.stage == "discovery"
    assert not any(doc.record.type == "task" and doc.record.primary_parent_id == "opp-acme"
                   for doc in snapshot.documents.values())


def test_pause_needs_a_named_owner_and_a_waiting_task_with_a_review_date(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [OPPORTUNITY])
    service = make_service(vault)
    staged = service.pause_opportunity("opp-acme", date(2027, 1, 15), "Buyer budget freeze.",
                                       ["note-evidence"], operation_id="op_pause", actor_id=ACTOR)
    service.proposals.apply(staged["proposal_id"], staged["revision"],
                            operation_id="op_pause_apply", actor_id=ACTOR)
    snapshot = load_snapshot(vault)
    assert snapshot.documents["opp-acme"].record.stage == "paused"
    waiting = [doc for doc in snapshot.documents.values()
               if doc.record.type == "task" and doc.record.primary_parent_id == "opp-acme"]
    assert len(waiting) == 1
    assert waiting[0].record.status == "waiting"
    assert waiting[0].record.review_on == date(2027, 1, 15)
    assert waiting[0].record.owner_id == "contact-ana"


def test_won_closeout_records_obligations_and_is_input_to_delivery_setup(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [OPPORTUNITY])
    service = make_service(vault)
    request = OpportunityCloseRequest.model_validate(
        {
            "contract_version": 1,
            "operation_id": "op_close_won",
            "opportunity_id": "opp-acme",
            "outcome": "won",
            "reason": "Signed the services agreement.",
            "evidence_ids": ["note-evidence"],
            "obligations": [{"title": "Kick off delivery", "owner_id": "contact-ana",
                             "due_on": "2027-01-15"}],
        }
    )
    staged = service.close_opportunity(request, actor_id=ACTOR)
    service.proposals.apply(staged["proposal_id"], staged["revision"],
                            operation_id="op_close_apply", actor_id=ACTOR)
    snapshot = load_snapshot(vault)
    assert snapshot.documents["opp-acme"].record.stage == "closed-won"
    kickoff = [doc for doc in snapshot.documents.values()
               if doc.record.type == "task" and doc.record.title == "Kick off delivery"]
    assert len(kickoff) == 1
    assert kickoff[0].record.due_on == date(2027, 1, 15)


def test_lost_closeout_captures_reason_and_revisit_date(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [OPPORTUNITY])
    service = make_service(vault)
    request = OpportunityCloseRequest.model_validate(
        {
            "contract_version": 1,
            "operation_id": "op_close_lost",
            "opportunity_id": "opp-acme",
            "outcome": "lost",
            "reason": "Buyer chose an incumbent vendor.",
            "evidence_ids": ["note-evidence"],
            "revisit_on": "2027-06-01",
        }
    )
    staged = service.close_opportunity(request, actor_id=ACTOR)
    proposal_doc = load_snapshot(vault).documents[staged["proposal_id"]]
    assert "revisit 2027-06-01" in proposal_doc.record.rationale
    assert proposal_doc.record.status == "pending"
    service.proposals.apply(staged["proposal_id"], staged["revision"],
                            operation_id="op_lost_apply", actor_id=ACTOR)
    assert load_snapshot(vault).documents["opp-acme"].record.stage == "closed-lost"


def test_reopening_a_closed_record_requires_a_reason_and_fresh_review(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [OPPORTUNITY])
    service = make_service(vault)
    # Not closed: reopening conflicts.
    with pytest.raises(VaultFailure) as excinfo:
        service.reopen_opportunity("opp-acme", "reason", ["note-evidence"],
                                   operation_id="op_reopen_open", actor_id=ACTOR)
    assert excinfo.value.code == "operation_conflict"

    staged = service.stage_opportunity("opp-acme", "closed-lost", "Lost to incumbent.",
                                       ["note-evidence"], operation_id="op_close_it", actor_id=ACTOR)
    service.proposals.apply(staged["proposal_id"], staged["revision"],
                            operation_id="op_close_it_apply", actor_id=ACTOR)
    reopened = service.reopen_opportunity("opp-acme", "Incumbent contract ended early.",
                                          ["note-evidence"], operation_id="op_reopen", actor_id=ACTOR)
    assert reopened["status"] == "pending"
    service.proposals.apply(reopened["proposal_id"], reopened["revision"],
                            operation_id="op_reopen_apply", actor_id=ACTOR)
    assert load_snapshot(vault).documents["opp-acme"].record.stage == "discovery"