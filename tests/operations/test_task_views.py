"""Deterministic Task views with a fixed clock spanning time zones and date boundaries."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from vex.operations.contract import TaskListView
from vex.operations.service import WorkflowService
from vex.vault import VaultFailure

from .conftest import BASE_RECORDS, TODAY


def _task(task_id: str, title: str, owner_id: str = "contact-ana", **fields) -> dict:
    return {"id": task_id, "type": "task", "title": title, "owner_id": owner_id, **fields}


TASK_RECORDS = [
    _task("task-overdue-late", "Overdue by nine days", status="todo", due_on=date(2026, 12, 19)),
    _task("task-overdue-early", "Overdue by one day", status="todo", due_on=date(2026, 12, 20)),
    _task("task-today", "Due today", status="todo", due_on=TODAY),
    _task("task-upcoming", "Due next week", status="todo", due_on=date(2027, 1, 4)),
    _task("task-legacy-nodate", "Legacy task without a date", status="todo"),
    _task("task-wait-due", "Waiting for review today", status="waiting", review_on=TODAY),
    _task("task-wait-future", "Waiting for a future review", status="waiting", review_on=date(2027, 1, 15)),
    _task("task-done", "Already completed", status="completed", due_on=TODAY),
    _task("task-other-owner", "Owned by someone else", owner_id="contact-ben", status="todo", due_on=TODAY),
    _task("task-linked", "Linked to the lead", status="todo", due_on=date(2027, 1, 4),
          primary_parent_id="lead-x"),
]


def test_grouping_counts_and_total_come_from_one_snapshot(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + TASK_RECORDS)
    service = make_service(vault)
    view = service.task_list(today=TODAY)
    assert view.as_of == TODAY
    assert view.counts == {
        "overdue": 2,
        "due_today": 2,  # task-today plus task-other-owner (unfiltered view)
        "upcoming": 2,
        "missing_date": 1,
        "review_due": 1,
        "review_future": 1,
    }
    assert view.total == 9
    assert all(entry.record_id != "task-done" for entries in view.groups.values() for entry in entries)


def test_overdue_entries_order_by_date_then_stable_id(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + TASK_RECORDS)
    service = make_service(vault)
    view = service.task_list(today=TODAY)
    overdue = view.groups["overdue"]
    assert [entry.record_id for entry in overdue] == ["task-overdue-late", "task-overdue-early"]


def test_same_date_entries_order_by_stable_id(make_vault, make_service):
    records = [
        _task("task-b", "B", status="todo", due_on=TODAY),
        _task("task-a", "A", status="todo", due_on=TODAY),
    ]
    vault = make_vault(BASE_RECORDS + records)
    view = make_service(vault).task_list(today=TODAY)
    assert [entry.record_id for entry in view.groups["due_today"]] == ["task-a", "task-b"]


def test_owner_status_relationship_and_date_range_filters(make_vault, make_service):
    vault = make_vault(BASE_RECORDS + TASK_RECORDS)
    service = make_service(vault)
    owner_view = service.task_list(today=TODAY, owner_id="contact-ben")
    assert owner_view.total == 1
    assert {entry.record_id for entries in owner_view.groups.values() for entry in entries} == {"task-other-owner"}

    status_view = service.task_list(today=TODAY, status="waiting")
    assert status_view.total == 2
    assert {entry.record_id for entries in status_view.groups.values() for entry in entries} == {
        "task-wait-due",
        "task-wait-future",
    }

    related_view = service.task_list(today=TODAY, related_to="lead-x")
    assert {entry.record_id for entries in related_view.groups.values() for entry in entries} == {"task-linked"}

    range_view = service.task_list(today=TODAY, date_from=date(2027, 1, 1), date_to=date(2027, 1, 15))
    assert {entry.record_id for entries in range_view.groups.values() for entry in entries} == {
        "task-upcoming",
        "task-linked",
        "task-wait-future",
    }


def test_waiting_view_compares_review_dates(make_vault, make_service):
    records = [
        _task("task-wait-yesterday", "Review yesterday", status="waiting", review_on=date(2026, 12, 27)),
        _task("task-wait-today", "Review today", status="waiting", review_on=TODAY),
    ]
    vault = make_vault(BASE_RECORDS + records)
    view = make_service(vault).task_list(today=TODAY)
    assert [entry.record_id for entry in view.groups["review_due"]] == [
        "task-wait-yesterday",
        "task-wait-today",
    ]


def test_injected_clock_converts_to_the_configured_operator_time_zone(make_vault):
    vault = make_vault(BASE_RECORDS)
    # 20:00 UTC on Dec 27 is already 04:00 on Dec 28 in Manila.
    service = WorkflowService(vault, now=datetime(2026, 12, 27, 20, 0, tzinfo=timezone.utc),
                              time_zone="Asia/Manila")
    assert service.today() == date(2026, 12, 28)
    # The same instant is still 15:00 on Dec 27 in New York.
    service_ny = WorkflowService(vault, now=datetime(2026, 12, 28, 4, 0, tzinfo=timezone.utc),
                                 time_zone="America/New_York")
    assert service_ny.today() == date(2026, 12, 27)


def test_default_clock_is_used_when_no_as_of_is_given(make_vault, make_service):
    vault = make_vault(BASE_RECORDS)
    view = make_service(vault).task_list()
    assert view.as_of == TODAY


def test_invalid_vault_is_reported_before_grouping(make_vault, make_service):
    vault = make_vault(BASE_RECORDS)
    # A legacy waiting Task without review_on cannot pass apply_batch validation,
    # so stage it directly as raw bytes to simulate a hand-edited legacy vault.
    broken = vault.root / "Tasks" / "task-broken.md"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text(
        "---\nschema_version: 1\nid: task-broken\ntype: task\ntitle: Broken waiting task\n"
        "owner_id: contact-ana\nstatus: waiting\n---\n"
    )
    with pytest.raises(VaultFailure) as excinfo:
        make_service(vault).task_list(today=TODAY)
    assert excinfo.value.code == "invalid_record"


def test_task_list_view_enforces_its_invariants():
    with pytest.raises(ValidationError):
        TaskListView.model_validate(
            {
                "contract_version": 1,
                "vault_id": "vault-x",
                "as_of": "2026-12-28",
                "time_zone": "Asia/Manila",
                "groups": {"overdue": [], "due_today": [], "upcoming": [], "missing_date": [],
                           "review_due": [], "review_future": []},
                "counts": {"overdue": 1, "due_today": 0, "upcoming": 0, "missing_date": 0,
                           "review_due": 0, "review_future": 0},
                "total": 1,
            }
        )