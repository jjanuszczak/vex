"""Pipeline exceptions derived from current typed fields, grouped by owner."""

from __future__ import annotations

from datetime import date

from .conftest import TODAY

OWNER_ANA = "contact-ana"
OWNER_BEN = "contact-ben"

PEOPLE = [
    {"id": "contact-ana", "type": "contact", "title": "Ana Reyes", "owner_id": "contact-ana",
     "email_addresses": ["ana@example.test"]},
    {"id": "contact-ben", "type": "contact", "title": "Ben Ito", "owner_id": "contact-ben",
     "email_addresses": ["ben@example.test"]},
    {"id": "note-evidence", "type": "note", "title": "Call summary", "owner_id": "contact-ana"},
]


def _opportunity(opportunity_id: str, owner_id: str, stage: str = "discovery", **fields) -> dict:
    return {
        "id": opportunity_id,
        "type": "opportunity",
        "title": f"Pursuit {opportunity_id}",
        "owner_id": owner_id,
        "stage": stage,
        "organization_id": "org-acme",
        **fields,
    }


def test_overdue_commitments_missing_owner_and_missing_next_action_are_grouped(make_vault, make_service):
    records = PEOPLE + [
        {"id": "org-acme", "type": "organization", "title": "Acme Industries", "owner_id": OWNER_ANA},
        {"id": "task-overdue", "type": "task", "title": "Send the term sheet",
         "owner_id": OWNER_ANA, "status": "todo", "due_on": date(2026, 12, 20),
         "evidence_ids": ["note-evidence"]},
        _opportunity("opp-ghost-owner", "user-ghost"),
        {"id": "task-for-ghost", "type": "task", "title": "Next step for the ghost-owner pursuit",
         "owner_id": OWNER_ANA, "status": "todo", "due_on": date(2027, 1, 5),
         "primary_parent_id": "opp-ghost-owner"},
        _opportunity("opp-no-action", OWNER_BEN),
    ]
    vault = make_vault(records)
    view = make_service(vault).pipeline_exceptions(today=TODAY)
    assert view.total == 3
    assert [entry.kind for entry in view.by_owner[OWNER_ANA]] == ["overdue_commitment"]
    assert [entry.kind for entry in view.by_owner["user-ghost"]] == ["missing_owner"]
    assert view.by_owner["user-ghost"][0].record_id == "opp-ghost-owner"
    assert "user-ghost" in view.by_owner["user-ghost"][0].detail
    assert view.by_owner[OWNER_BEN][0].kind == "missing_next_action"
    overdue = next(entry for entry in view.by_owner[OWNER_ANA] if entry.kind == "overdue_commitment")
    assert overdue.record_id == "task-overdue"
    assert "2026-12-20" in overdue.detail


def test_stale_interaction_uses_the_declared_cutoff(make_vault, make_service):
    records = PEOPLE + [
        {"id": "org-acme", "type": "organization", "title": "Acme Industries", "owner_id": OWNER_ANA},
        _opportunity("opp-stale", OWNER_ANA),
        {"id": "task-open", "type": "task", "title": "Next step", "owner_id": OWNER_ANA,
         "status": "todo", "due_on": date(2027, 1, 5), "primary_parent_id": "opp-stale"},
        {"id": "act-old", "type": "activity", "title": "Old call", "owner_id": OWNER_ANA,
         "activity_kind": "call", "status": "completed", "occurred_on": date(2026, 11, 20),
         "primary_parent_id": "opp-stale"},
    ]
    vault = make_vault(records)
    service = make_service(vault)
    view = service.pipeline_exceptions(today=TODAY, stale_after_days=30)
    stale = [entry for entries in view.by_owner.values() for entry in entries
             if entry.kind == "stale_interaction"]
    assert len(stale) == 1
    assert stale[0].record_id == "opp-stale"

    fresh = service.pipeline_exceptions(today=TODAY, stale_after_days=60)
    assert not [entry for entries in fresh.by_owner.values() for entry in entries
                if entry.kind == "stale_interaction"]


def test_missing_interaction_coverage_is_reported_as_unknown(make_vault, make_service):
    records = PEOPLE + [
        {"id": "org-acme", "type": "organization", "title": "Acme Industries", "owner_id": OWNER_ANA},
        _opportunity("opp-uncovered", OWNER_ANA),
        {"id": "task-open", "type": "task", "title": "Next step", "owner_id": OWNER_ANA,
         "status": "todo", "due_on": date(2027, 1, 5), "primary_parent_id": "opp-uncovered"},
    ]
    vault = make_vault(records)
    view = make_service(vault).pipeline_exceptions(today=TODAY)
    assert view.total == 0
    assert [item.record_id for item in view.unknown_coverage] == ["opp-uncovered"]


def test_closed_and_paused_pursuits_are_not_pipeline_exceptions(make_vault, make_service):
    records = PEOPLE + [
        {"id": "org-acme", "type": "organization", "title": "Acme Industries", "owner_id": OWNER_ANA},
        _opportunity("opp-won", OWNER_ANA, stage="closed-won"),
        _opportunity("opp-paused", OWNER_ANA, stage="paused"),
    ]
    vault = make_vault(records)
    view = make_service(vault).pipeline_exceptions(today=TODAY)
    assert view.total == 0
    assert view.unknown_coverage == []


def test_owner_filter_narrows_the_weekly_review(make_vault, make_service):
    records = PEOPLE + [
        {"id": "org-acme", "type": "organization", "title": "Acme Industries", "owner_id": OWNER_ANA},
        {"id": "task-overdue", "type": "task", "title": "Send the term sheet",
         "owner_id": OWNER_ANA, "status": "todo", "due_on": date(2026, 12, 20)},
        {"id": "task-overdue-ben", "type": "task", "title": "Call the buyer",
         "owner_id": OWNER_BEN, "status": "todo", "due_on": date(2026, 12, 21)},
    ]
    vault = make_vault(records)
    view = make_service(vault).pipeline_exceptions(today=TODAY, owner_id=OWNER_BEN)
    assert list(view.by_owner) == [OWNER_BEN]
    assert view.by_owner[OWNER_BEN][0].record_id == "task-overdue-ben"