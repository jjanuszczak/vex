"""CS01 shape-level contract tests for Case and Case Event records.

These prove the published model rules without touching the filesystem. Graph and
Git acceptance behavior lives in tests/vault and tests/cases vault/sync suites.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Union

import pytest
from pydantic import Field, TypeAdapter, ValidationError

import vex.vault.engine as vault_engine
from vex.record_contract import models
from vex.record_contract.models import validate_record
from vex.vault import VaultFailure, canonical_record_path, parse_document

FIXTURES = Path(__file__).parents[1] / "fixtures" / "cases"

LEGACY_RECORD_TYPES = (
    models.OrganizationRecord,
    models.AccountRecord,
    models.ContactRecord,
    models.LeadRecord,
    models.OpportunityRecord,
    models.ProductRecord,
    models.ActivityRecord,
    models.TaskRecord,
    models.NoteRecord,
    models.InboxItemRecord,
    models.SourceArtifactRecord,
    models.ProposalRecord,
    models.EngagementRecord,
    models.WorkstreamRecord,
    models.RetainerRecord,
    models.InvoiceRecord,
    models.PaymentRecord,
)
LEGACY_ADAPTER: TypeAdapter = TypeAdapter(
    Annotated[Union[LEGACY_RECORD_TYPES], Field(discriminator="type")]
)


def base_case(**overrides) -> dict:
    data = {
        "schema_version": 1,
        "id": "case-shape",
        "type": "case",
        "title": "Shape test case",
        "owner_id": "user_fixture",
        "account_id": "acct-shape",
        "impact_extent": "unknown",
        "workaround_available": "unknown",
        "urgency": "unknown",
        "classification": "unclassified",
        "severity": "unknown",
        "priority": "unassessed",
        "queue_key": "cs-triage",
        "assignee_state": "unassigned",
        "received_at": "2026-12-10T09:15:00+08:00",
        "received_at_provenance": "verified_message_header",
        "status": "new",
    }
    data.update(overrides)
    return data


def base_event(**overrides) -> dict:
    data = {
        "schema_version": 1,
        "id": "evt-shape",
        "type": "case_event",
        "title": "Shape test event",
        "owner_id": "user_fixture",
        "case_id": "case-shape",
        "event_kind": "opened",
        "sequence": 1,
        "actor_id": "agent-marco",
        "occurred_at": "2026-12-10T09:20:00+08:00",
        "recorded_at": "2026-12-10T09:21:00+08:00",
    }
    data.update(overrides)
    return data


def valid_fixture_records() -> list:
    root = FIXTURES / "valid"
    records = []
    for path in sorted(root.rglob("*.md")):
        doc = parse_document(path.relative_to(root).as_posix(), path.read_bytes())
        records.append(doc.record)
    return records


def test_valid_fixture_covers_every_status_and_event_kind() -> None:
    records = valid_fixture_records()
    cases = [r for r in records if r.type == "case"]
    events = [r for r in records if r.type == "case_event"]
    assert len(cases) == 11
    assert len(events) == 30
    assert {c.status for c in cases} == {
        "new", "in_progress", "waiting_customer", "waiting_internal", "resolved", "closed",
    }
    assert {e.event_kind for e in events} == {
        "opened", "assigned", "classification_amended", "waiting", "resuming",
        "acknowledged", "substantive_contact", "restoration", "resolution",
        "closure", "reopening", "correction",
    }


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"status": "waiting_customer"}, "waiting_customer cases require a named assignee"),
        (
            {"status": "waiting_customer", "waiting_reason": "waiting", "assignee_state": "assigned",
             "assignee_id": "agent-x", "next_review_at": "2026-12-14T09:00:00+08:00"},
            "waiting cases require",  # satisfied; control case validates below instead
        ),
        ({"status": "resolved"}, "resolution reason and outcome"),
        (
            {"status": "resolved", "resolution_reason_code": "fix", "outcome_summary": "done",
             "assignee_state": "assigned", "assignee_id": "agent-x"},
            "resolution requires a customer notification event or a supervisor exception",
        ),
        ({"status": "in_progress"}, "in_progress cases require a named assignee"),
        ({"assignee_state": "assigned"}, "assigned cases require assignee_id"),
        ({"assignee_state": "unassigned", "assignee_id": "agent-x"}, "assigned cases require assignee_id"),
        ({"received_at": "2026-12-10T09:15:00"}, "RFC 3339 UTC offset"),
        ({"next_review_at": "2026-12-14T09:00:00"}, "RFC 3339 UTC offset"),
        ({"received_at": None}, "received_at"),
        ({"severity": "urgent"}, "literal_error"),
        ({"priority": "P5"}, "literal_error"),
        ({"classification": "bug"}, "literal_error"),
        ({"queue_key": ""}, "string_too_short"),
    ],
)
def test_case_shape_rejections(overrides: dict, expected: str) -> None:
    if overrides.get("status") == "waiting_customer" and "next_review_at" in overrides:
        # The control case: waiting with reason and review date validates.
        record = validate_record(base_case(**overrides))
        assert record.status == "waiting_customer"
        return
    with pytest.raises(ValidationError) as error:
        validate_record(base_case(**overrides))
    assert expected in str(error.value) or any(expected in item["msg"] for item in error.value.errors())


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"event_kind": "assigned"}, "assignment events require assignee_id"),
        ({"event_kind": "assigned", "assignee_id": "agent-x"}, None),
        ({"event_kind": "waiting"}, "waiting events require waiting_reason and next_review_at"),
        ({"event_kind": "resolution"}, "resolution events require a reason code and outcome summary"),
        ({"event_kind": "reopening"}, "reopening events require a reason"),
        ({"event_kind": "correction"}, "correction events require corrects_event_id"),
        ({"event_kind": "classification_amended"}, "classification amendment events require"),
        ({"sequence": 0}, "greater than or equal to 1"),
        ({"actor_id": None}, "actor_id"),
        ({"occurred_at": "2026-12-10T09:20:00"}, "RFC 3339 UTC offset"),
        ({"recorded_at": "2026-12-10T09:21:00"}, "RFC 3339 UTC offset"),
        ({"event_kind": "ticket"}, "literal_error"),
        ({"case_id": None}, "case_id"),
    ],
)
def test_event_shape_rejections(overrides: dict, expected: str | None) -> None:
    if expected is None:
        validate_record(base_event(**overrides))
        return
    with pytest.raises(ValidationError) as error:
        validate_record(base_event(**overrides))
    assert expected in str(error.value) or any(expected in item["msg"] for item in error.value.errors())


def test_case_requires_account_and_classification_rules_hold() -> None:
    with pytest.raises(ValidationError):
        validate_record({k: v for k, v in base_case().items() if k != "account_id"})


def test_mixed_version_validator_without_case_support_refuses_new_types(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A validator build that predates CS01 refuses to create or parse case types."""
    case_data = base_case()
    with pytest.raises(ValidationError):
        LEGACY_ADAPTER.validate_python(case_data)
    with pytest.raises(ValidationError):
        LEGACY_ADAPTER.validate_python(base_event())

    legacy_dirs = {key: value for key, value in vault_engine.FORMAT_DIRS.items()
                   if key not in {"case", "case_event"}}
    monkeypatch.setattr(vault_engine, "FORMAT_DIRS", legacy_dirs)
    with pytest.raises(VaultFailure) as failure:
        canonical_record_path("case", "case-x", "Case X")
    assert failure.value.code == "invalid_record"

    from vex.vault import apply_batch, initialize_vault

    vault = initialize_vault(tmp_path / "legacy-vault", "vault-legacy")
    with pytest.raises(VaultFailure) as failure:
        apply_batch(
            vault,
            [{"operation": "create", "frontmatter": case_data, "body": "Legacy build.\n"}],
            actor_id="user_fixture",
            operation_id="op-legacy-case",
        )
    assert failure.value.code == "invalid_record"

    # Parsing an existing case document also fails on the old build.
    monkeypatch.setattr(vault_engine, "validate_record", LEGACY_ADAPTER.validate_python)
    case_bytes = (FIXTURES / "valid" / "Cases" / "case-harborlight-login.md").read_bytes()
    with pytest.raises(VaultFailure) as failure:
        parse_document("Cases/case-harborlight-login.md", case_bytes)
    assert failure.value.code == "invalid_record"