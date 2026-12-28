"""Lead conversion: relationship-only and commercial paths, identity blocks, and replay."""

from __future__ import annotations

from datetime import date

import pytest

from pydantic import ValidationError

from vex.operations.contract import LeadConversionRequest
from vex.vault import VaultFailure, load_snapshot

from .conftest import ACTOR, BASE_RECORDS

TASK_ON_LEAD = {
    "id": "task-lead-followup",
    "type": "task",
    "title": "Follow up with Acme",
    "owner_id": "contact-ana",
    "status": "todo",
    "due_on": date(2027, 1, 5),
    "primary_parent_id": "lead-x",
}


def _convert(**overrides) -> LeadConversionRequest:
    data = {
        "contract_version": 1,
        "operation_id": "op_convert",
        "lead_id": "lead-x",
        "mode": "relationship",
    }
    data.update(overrides)
    return LeadConversionRequest.model_validate(data)


def test_relationship_only_conversion_preserves_contacts_without_a_pursuit(make_vault, make_service):
    vault = make_vault(BASE_RECORDS)
    result = make_service(vault).convert_lead(_convert(), actor_id=ACTOR)
    assert result["outcome"] == "converted"
    assert result["mode"] == "relationship"
    snapshot = load_snapshot(vault)
    lead = snapshot.documents["lead-x"].record
    assert lead.status == "converted"
    assert lead.contact_id == "contact-ana"
    assert lead.organization_id == "org-acme"
    assert not any(doc.record.type == "opportunity" for doc in snapshot.documents.values())


def test_commercial_conversion_reuses_a_matching_account_and_links_open_tasks(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + [TASK_ON_LEAD])
    result = make_service(vault).convert_lead(
        _convert(mode="commercial", contact_id="contact-ana", organization_id="org-acme",
                 account_title="Acme Industries", evidence_ids=["note-evidence"]),
        actor_id=ACTOR,
    )
    assert result["outcome"] == "converted"
    assert result["account_id"] == "acct-acme"  # reused, not duplicated
    snapshot = load_snapshot(vault)
    opportunity = snapshot.documents[result["opportunity_id"]].record
    assert opportunity.stage == "discovery"
    assert opportunity.account_id == "acct-acme"
    assert opportunity.organization_id == "org-acme"
    assert opportunity.contact_id == "contact-ana"
    assert lead_status(snapshot) == "converted"
    task = snapshot.documents["task-lead-followup"].record
    assert result["opportunity_id"] in task.related_ids


def test_commercial_conversion_creates_an_account_for_a_new_organization(make_vault, make_service):
    vault = make_vault(BASE_RECORDS)
    result = make_service(vault).convert_lead(
        _convert(mode="commercial", organization_id="org-acme", account_title="Acme Industries"),
        actor_id=ACTOR,
    )
    snapshot = load_snapshot(vault)
    account = snapshot.documents[result["account_id"]].record
    assert account.type == "account"
    assert account.organization_id == "org-acme"


def test_commercial_conversion_requires_a_buyer_and_an_account_title():
    with pytest.raises(ValidationError):
        _convert(mode="commercial")
    with pytest.raises(ValidationError):
        _convert(mode="commercial", organization_id="org-acme")


def test_conflicting_identity_is_blocked(make_vault, make_service):
    vault = make_vault(BASE_RECORDS)
    with pytest.raises(VaultFailure) as excinfo:
        make_service(vault).convert_lead(
            _convert(mode="commercial", contact_id="contact-ben", organization_id="org-acme",
                     account_title="Acme Industries"),
            actor_id=ACTOR,
        )
    assert excinfo.value.code == "forbidden"
    assert load_snapshot(vault).documents["lead-x"].record.status == "prospect"


def test_replay_reuses_the_linked_records_of_a_converted_lead(make_vault, make_service):
    vault = make_vault(BASE_RECORDS)
    service = make_service(vault)
    service.convert_lead(_convert(contact_id="contact-ana"), actor_id=ACTOR)
    documents_before = len(load_snapshot(vault).documents)
    second = service.convert_lead(_convert(operation_id="op_convert_again", contact_id="contact-ana"),
                                  actor_id=ACTOR)
    assert second["outcome"] == "reused"
    assert second["linked_records"] == ["contact-ana", "org-acme"]
    assert len(load_snapshot(vault).documents) == documents_before


def test_conversion_requires_existing_evidence(make_vault, make_service):
    vault = make_vault(BASE_RECORDS)
    with pytest.raises(VaultFailure) as excinfo:
        make_service(vault).convert_lead(
            _convert(mode="commercial", organization_id="org-acme", account_title="Acme",
                     evidence_ids=["ghost-evidence"]),
            actor_id=ACTOR,
        )
    assert excinfo.value.code == "record_not_found"


def lead_status(snapshot) -> str:
    return snapshot.documents["lead-x"].record.status