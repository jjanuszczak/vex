"""CS02 manual case operations: published fixtures, acceptance proofs, and CLI flow.

The fixture-driven tests execute every published command fixture under
tests/fixtures/support_ops/commands through the service entry point. The explicit tests prove
the acceptance criteria: the offline CLI lifecycle with human body edits, a shared incident
across two Accounts, Activity and Task reuse through O01, zero partial effects on rejection,
exact replay idempotency, and interrupted-batch recovery. Everything is synthetic.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from vex.cli.main import main
from vex.operations.contract import ActivityLogRequest, TaskReuseRequest
from vex.operations.service import WorkflowService
from vex.record_contract.commands import UpdateRecordCommand, UpdateRecordPayload
from vex.support.case_contract import validate_case_operation
from vex.support.case_operations import CaseOperationsService
from vex.triage.service import ProposalService
from vex.vault import (
    VaultFailure,
    apply_batch,
    execute,
    initialize_vault,
    load_snapshot,
    open_vault,
    render_new_document,
    revision_for,
)

FIXTURES = Path(__file__).parents[1] / "fixtures" / "support_ops"
COMMAND_FIXTURES = sorted((FIXTURES / "commands").glob("*.json"))
ACTOR = "local:tester"

# ------------------------------------------------------------------ seed profiles
# Mirror tests/fixtures/support_ops/README.md; every record is synthetic.

ORG = {"id": "org-support", "type": "organization", "title": "Support Organization",
       "owner_id": "user_fixture"}
ACCT_NORTH = {"id": "acct-northwind", "type": "account", "title": "Northwind Traders",
              "owner_id": "user_fixture", "organization_id": "org-support"}
ACCT_NORTH_EU = {"id": "acct-northwind-eu", "type": "account", "title": "Northwind Traders",
                 "owner_id": "user_fixture", "organization_id": "org-support"}
ACCT_SOUTH = {"id": "acct-southgate", "type": "account", "title": "Southgate Logistics",
              "owner_id": "user_fixture", "organization_id": "org-support"}
PRIYA = {"id": "contact-priya", "type": "contact", "title": "Priya Raman", "owner_id": "user_fixture",
         "organization_ids": ["org-support"], "email_addresses": ["priya@northwind.example.test"]}
AGENT_ONE = {"id": "agent-one", "type": "contact", "title": "Agent One", "owner_id": "user_fixture"}
AGENT_TWO = {"id": "agent-two", "type": "contact", "title": "Agent Two", "owner_id": "user_fixture"}
NOTE = {"id": "note-call-summary", "type": "note", "title": "Call summary", "owner_id": "user_fixture"}
BASE = [ORG, ACCT_NORTH, ACCT_NORTH_EU, ACCT_SOUTH, PRIYA, AGENT_ONE, AGENT_TWO, NOTE]

CID = "case-northwind-export"
CASE_NEW = {
    "id": CID, "type": "case", "title": "Export fails with timeout", "owner_id": "user_fixture",
    "account_id": "acct-northwind", "reporter_contact_id": "contact-priya",
    "reporter_role": "operations lead", "reporter_authority": "verified",
    "impact_extent": "team", "workaround_available": "partial", "urgency": "high",
    "classification": "unclassified", "severity": "unknown", "priority": "unassessed",
    "queue_key": "cs-tier1", "assignee_state": "unassigned",
    "received_at": "2026-12-10T09:15:00+08:00", "received_at_provenance": "verified_message_header",
    "status": "new",
}


def evt(event_id: str, kind: str, seq: int, **extra: Any) -> dict[str, Any]:
    data = {
        "id": event_id, "type": "case_event", "title": f"Case {kind} event",
        "owner_id": "user_fixture", "case_id": CID, "event_kind": kind, "sequence": seq,
        "actor_id": "agent-one", "occurred_at": "2026-12-10T09:20:00+08:00",
        "recorded_at": "2026-12-10T09:20:00+08:00",
    }
    data.update(extra)
    return data


OPEN_EVT = evt("evt-case-opened", "opened", 1)
ASSIGNED_EVT = evt("evt-case-assigned", "assigned", 2, assignee_id="agent-one")
ACK_EVT = evt("evt-case-resolved-acknowledged", "acknowledged", 3)

CASE_IN_PROGRESS = dict(CASE_NEW, status="in_progress", assignee_state="assigned",
                        assignee_id="agent-one")
CASE_RESOLVED = dict(CASE_IN_PROGRESS, status="resolved", resolution_reason_code="fix-deployed",
                     outcome_summary="Export timeout fixed; customer confirmed delivery.",
                     customer_notified_event_id="evt-case-resolved-acknowledged")
CASE_WAITING = dict(CASE_IN_PROGRESS, status="waiting_customer",
                    waiting_reason="Awaiting customer logs",
                    next_review_at="2026-12-15T09:00:00+08:00")
CASE_CRITICAL = dict(CASE_NEW, urgency="critical", workaround_available="unavailable",
                     severity="critical")

PROFILES = {
    "base": BASE,
    "case_new": BASE + [CASE_NEW, OPEN_EVT],
    "case_new_unknown": BASE + [dict(CASE_NEW, reporter_authority="unknown"), OPEN_EVT],
    "case_in_progress": BASE + [CASE_IN_PROGRESS, OPEN_EVT, ASSIGNED_EVT],
    "case_in_progress_notified": BASE + [CASE_IN_PROGRESS, OPEN_EVT, ASSIGNED_EVT, ACK_EVT],
    "case_resolved": BASE + [CASE_RESOLVED, OPEN_EVT, ASSIGNED_EVT, ACK_EVT],
    "case_waiting": BASE + [CASE_WAITING, OPEN_EVT, ASSIGNED_EVT,
                            evt("evt-case-waiting", "waiting", 3, waiting_reason="Awaiting customer logs",
                                next_review_at="2026-12-15T09:00:00+08:00")],
    "case_critical": BASE + [CASE_CRITICAL, OPEN_EVT],
}


# ------------------------------------------------------------------ fixture driver

def make_service(tmp_path: Path, vault_id: str, profile: str) -> tuple[Any, CaseOperationsService]:
    vault = initialize_vault(tmp_path / vault_id, vault_id)
    seed(vault, PROFILES[profile])
    proposals = ProposalService(vault, state_path=tmp_path / "triage-state")
    return vault, CaseOperationsService(vault, proposals=proposals)


def seed(vault: Any, records: list[dict]) -> None:
    apply_batch(
        vault,
        [{"operation": "create", "frontmatter": {**r, "schema_version": 1}, "body": ""}
         for r in records],
        actor_id=ACTOR,
        operation_id="op_fixture_seed",
    )


def run_request(service: CaseOperationsService, vault: Any, data: dict) -> dict:
    if data.get("expected_revision") == "sha256:current":
        snapshot = load_snapshot(vault)
        data["expected_revision"] = snapshot.documents[data["case_id"]].revision
    try:
        request = validate_case_operation(data)
    except ValidationError as exc:
        return {"outcome": "error", "code": "invalid_record", "message": str(exc)}
    try:
        return service.execute(request, actor_id=ACTOR)
    except VaultFailure as exc:
        return {"outcome": "error", "code": exc.code, "message": str(exc)}


def check_expected(result: dict, expected: dict) -> None:
    assert result["outcome"] == expected["outcome"]
    if expected["outcome"] == "error":
        assert result["code"] == expected["code"]
        assert expected["message_contains"] in result["message"]
    elif expected["outcome"] == "review_required":
        assert result["reason"] == expected["reason"]
        if "candidates" in expected:
            assert result["candidates"] == expected["candidates"]
    elif expected["outcome"] == "pending":
        assert result["proposal_id"] == expected["proposal_id"]
        assert result["reason"] == expected["reason"]
    else:
        for key in ("case_id", "status", "event_kind", "replayed", "contact_counted"):
            if key in expected:
                assert result.get(key) == expected[key]
        if expected.get("activity_present"):
            assert result.get("activity_id")


@pytest.mark.parametrize("fixture_path", COMMAND_FIXTURES, ids=lambda p: p.stem)
def test_published_command_fixture(fixture_path: Path, tmp_path: Path) -> None:
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    vault, service = make_service(tmp_path, f"vault_{fixture_path.stem}",
                                  fixture.get("seed_profile", "base"))
    if fixture["scenario"] == "recovery_interrupted_batch":
        craft_interrupted_journal(vault)
    for prior in fixture.get("prior_requests", []):
        check_expected(run_request(service, vault, prior), fixture["expected_prior"])
    result = run_request(service, vault, fixture["request"])
    check_expected(result, fixture["expected"])
    if fixture["scenario"] == "recovery_interrupted_batch":
        snapshot = load_snapshot(vault)
        assert snapshot.valid
        assert "case-interrupted" in snapshot.documents
        assert "case-recovered" in snapshot.documents
        assert not list((vault.root / ".git" / "vex-journal").glob("*.json"))


def craft_interrupted_journal(vault: Any) -> None:
    """Leave a journal as if a batch crashed after journaling but before installing files."""
    case_fm = {**CASE_NEW, "id": "case-interrupted", "schema_version": 1,
               "created_at": "2026-12-10T09:00:00+08:00", "updated_at": "2026-12-10T09:00:00+08:00"}
    event_fm = {**evt("evt-interrupted-opened", "opened", 1), "case_id": "case-interrupted",
                "schema_version": 1, "created_at": "2026-12-10T09:00:00+08:00",
                "updated_at": "2026-12-10T09:00:00+08:00"}
    ops = {}
    for path, fm in (("Cases/case-interrupted.md", case_fm),
                     ("Case-Events/evt-interrupted-opened.md", event_fm)):
        data = render_new_document(fm, "Interrupted transaction.\n")
        ops[path] = {"before": None, "after": data.hex(), "before_hash": None,
                     "after_hash": revision_for(data)}
    journal_dir = vault.root / ".git" / "vex-journal"
    journal_dir.mkdir(parents=True, exist_ok=True)
    (journal_dir / "interrupted.json").write_text(json.dumps({"ops": ops}), encoding="utf-8")


# ------------------------------------------------------------------ acceptance proofs

def revision_map(snapshot: Any) -> dict[str, str]:
    return {rid: doc.revision for rid, doc in snapshot.documents.items()}


def test_zero_partial_effects_on_every_rejection(tmp_path: Path) -> None:
    vault, service = make_service(tmp_path, "vault_zero_partial", "case_in_progress")
    before = revision_map(load_snapshot(vault))
    rejections = [
        {"contract_version": 1, "operation": "assign", "operation_id": "op_reject_assign",
         "case_id": CID, "expected_revision": "sha256:not-current", "assignee_id": "agent-one",
         "occurred_at": "2026-12-11T10:00:00+08:00"},
        {"contract_version": 1, "operation": "assign", "operation_id": "op_reject_assignee",
         "case_id": CID, "expected_revision": "sha256:current", "assignee_id": "ghost",
         "occurred_at": "2026-12-11T10:00:00+08:00"},
        {"contract_version": 1, "operation": "resolve", "operation_id": "op_reject_resolve",
         "case_id": CID, "expected_revision": "sha256:current", "resolution_reason_code": "fix-deployed",
         "outcome_summary": "No notification.", "occurred_at": "2026-12-11T10:00:00+08:00"},
        {"contract_version": 1, "operation": "wait", "operation_id": "op_reject_wait",
         "case_id": CID, "expected_revision": "sha256:current", "waiting_state": "waiting_customer",
         "waiting_reason": "No review date.", "occurred_at": "2026-12-11T10:00:00+08:00"},
        {"contract_version": 1, "operation": "close", "operation_id": "op_reject_close",
         "case_id": CID, "expected_revision": "sha256:current", "occurred_at": "2026-12-11T10:00:00+08:00"},
    ]
    codes = []
    for data in rejections:
        result = run_request(service, vault, data)
        assert result["outcome"] == "error"
        codes.append(result["code"])
    assert codes == ["stale_revision", "forbidden", "forbidden", "invalid_record",
                     "operation_conflict"]
    assert revision_map(load_snapshot(vault)) == before


def test_exact_replay_is_idempotent_and_reuse_conflicts(tmp_path: Path) -> None:
    vault, service = make_service(tmp_path, "vault_replay", "case_new")
    assign = {
        "contract_version": 1, "operation": "assign", "operation_id": "op_replay",
        "case_id": CID, "expected_revision": "sha256:current", "assignee_id": "agent-one",
        "occurred_at": "2026-12-11T10:00:00+08:00",
    }
    first = run_request(service, vault, assign)
    assert first["outcome"] == "accepted" and first["status"] == "in_progress"
    replay = run_request(service, vault, assign)
    assert replay["outcome"] == "accepted" and replay["replayed"] is True
    assert replay["affected_records"] == first["affected_records"]
    events = [d for d in load_snapshot(vault).documents.values() if d.record.type == "case_event"]
    assert len(events) == 2  # opened + one assigned; the replay added nothing
    other = dict(assign, assignee_id="agent-two")
    conflict = run_request(service, vault, other)
    assert conflict["outcome"] == "error" and conflict["code"] == "operation_conflict"


def test_interrupted_batch_recovers_on_the_next_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vex.vault import engine

    vault, service = make_service(tmp_path, "vault_interrupted", "base")
    calls = {"n": 0}
    original = engine._install_ops

    def flaky_install(vault_arg: Any, ops: dict) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("interrupted mid-transaction")
        original(vault_arg, ops)

    monkeypatch.setattr(engine, "_install_ops", flaky_install)
    open_data = {
        "contract_version": 1, "operation": "open", "operation_id": "op_interrupted",
        "case_id": "case-crashed", "title": "Crashed batch", "account_id": "acct-northwind",
        "queue_key": "cs-tier1", "impact_extent": "team", "workaround_available": "partial",
        "urgency": "high", "received_at": "2026-12-10T09:15:00+08:00",
        "received_at_provenance": "verified_message_header", "evidence_ids": ["note-call-summary"],
    }
    with pytest.raises(RuntimeError):
        run_request(service, vault, open_data)
    journal_dir = vault.root / ".git" / "vex-journal"
    assert list(journal_dir.glob("*.json"))  # the journal survived the interruption

    second = dict(open_data, operation_id="op_after_recovery", case_id="case-after")
    result = run_request(service, vault, second)
    assert result["outcome"] == "accepted"
    snapshot = load_snapshot(vault)
    assert snapshot.valid
    assert "case-crashed" in snapshot.documents  # the interrupted transaction completed
    crashed_events = [d for d in snapshot.documents.values()
                      if d.record.type == "case_event" and d.record.case_id == "case-crashed"]
    assert len(crashed_events) == 1
    assert not list(journal_dir.glob("*.json"))


def test_shared_incident_records_one_reference_per_case_with_separate_owners_outcomes(
    tmp_path: Path
) -> None:
    vault, service = make_service(tmp_path, "vault_incident", "base")
    opened = {}
    for case_id, account in (("case-north", "acct-northwind"), ("case-south", "acct-southgate")):
        result = run_request(service, vault, {
            "contract_version": 1, "operation": "open", "operation_id": f"op_open_{case_id}",
            "case_id": case_id, "title": f"{account} outage", "account_id": account,
            "queue_key": "cs-tier1", "impact_extent": "organization",
            "workaround_available": "unavailable", "urgency": "critical",
            "incident_handoff_ref": "INC-CHANNEL-7", "incident_responder_id": "agent-one",
            "received_at": "2026-12-10T09:15:00+08:00",
            "received_at_provenance": "verified_message_header",
            "evidence_ids": ["note-call-summary"],
        })
        assert result["outcome"] == "accepted"
        opened[case_id] = result["case_id"]
    for case_id, assignee in (("case-north", "agent-one"), ("case-south", "agent-two")):
        rev = load_snapshot(vault).documents[case_id].revision
        result = run_request(service, vault, {
            "contract_version": 1, "operation": "assign", "operation_id": f"op_assign_{case_id}",
            "case_id": case_id, "expected_revision": rev, "assignee_id": assignee,
            "occurred_at": "2026-12-11T10:00:00+08:00",
        })
        assert result["outcome"] == "accepted"
        rev = load_snapshot(vault).documents[case_id].revision
        result = run_request(service, vault, {
            "contract_version": 1, "operation": "link_external",
            "operation_id": f"op_link_{case_id}", "case_id": case_id,
            "expected_revision": rev, "namespace": "provider-helpdesk", "kind": "incident",
            "external_id": "INC-900", "disposition": "restored",
            "customer_update_evidence": ["note-call-summary"],
        })
        assert result["outcome"] == "accepted"
    for case_id, reason, summary in (
        ("case-north", "fix-deployed", "North relay restored."),
        ("case-south", "vendor-confirmed", "South vendor confirmed restoration."),
    ):
        rev = load_snapshot(vault).documents[case_id].revision
        result = run_request(service, vault, {
            "contract_version": 1, "operation": "resolve", "operation_id": f"op_resolve_{case_id}",
            "case_id": case_id, "expected_revision": rev, "resolution_reason_code": reason,
            "outcome_summary": summary, "supervisor_id": "agent-one",
            "supervisor_exception": "Notification inapplicable during outage.",
            "occurred_at": "2026-12-12T09:00:00+08:00",
        })
        assert result["outcome"] == "accepted"
    # Close one Account's case; the other Account's closure is independent.
    rev = load_snapshot(vault).documents["case-north"].revision
    result = run_request(service, vault, {
        "contract_version": 1, "operation": "close", "operation_id": "op_close_north",
        "case_id": "case-north", "expected_revision": rev,
        "confirmation_evidence": ["note-call-summary"], "occurred_at": "2026-12-13T09:00:00+08:00",
    })
    assert result["outcome"] == "accepted"
    snapshot = load_snapshot(vault)
    for case_id in ("case-north", "case-south"):
        links = snapshot.documents[case_id].record.external_links
        assert len(links) == 1 and links[0].external_id == "INC-900"
    assert snapshot.documents["case-north"].record.assignee_id == "agent-one"
    assert snapshot.documents["case-south"].record.assignee_id == "agent-two"
    assert snapshot.documents["case-north"].record.status == "closed"
    assert snapshot.documents["case-south"].record.status == "resolved"
    summaries = {snapshot.documents[c].record.outcome_summary for c in ("case-north", "case-south")}
    assert len(summaries) == 2


def test_activity_and_task_reuse_through_o01(tmp_path: Path) -> None:
    vault, service = make_service(tmp_path, "vault_reuse", "case_in_progress")
    workflows = WorkflowService(vault, proposals=ProposalService(vault,
                                                                 state_path=tmp_path / "triage"))
    activity_request = ActivityLogRequest(
        contract_version=1, operation_id="op_o01_activity", activity_kind="case_inbound_interaction",
        status="completed", summary="Customer reported the timeout again.",
        occurred_at="2026-12-11T09:00:00+08:00", participant_ids=["contact-priya"],
        related_ids=[CID], evidence_ids=["note-call-summary"],
    )
    first = workflows.log_activity(activity_request, actor_id=ACTOR)
    assert first["outcome"] == "logged"
    second = workflows.log_activity(activity_request, actor_id=ACTOR)
    assert second["outcome"] == "duplicate" and second["activity_id"] == first["activity_id"]

    task_request = TaskReuseRequest(contract_version=1, operation_id="op_o01_task",
                                    action="Follow up with the customer", related_id=CID,
                                    due_on=date(2026, 12, 20))
    created = workflows.reuse_or_create_task(task_request, actor_id=ACTOR)
    assert created["outcome"] == "created"
    reused = workflows.reuse_or_create_task(task_request, actor_id=ACTOR)
    assert reused["outcome"] == "reused" and reused["task_id"] == created["task_id"]

    # The CS02 contact flow reuses a Case-linked Task for a repeated commitment.
    rev = load_snapshot(vault).documents[CID].revision
    commitment = {"contract_version": 1, "operation": "log_contact",
                  "operation_id": "op_contact_commit", "case_id": CID,
                  "expected_revision": rev, "occurred_at": "2026-12-12T09:00:00+08:00",
                  "direction": "inbound", "audience": "internal",
                  "summary_internal": "Customer asked for the fix.",
                  "evidence_ids": ["note-call-summary"],
                  "next_actions": [{"title": "Follow up with the customer",
                                    "due_on": "2026-12-20"}]}
    result = run_request(service, vault, commitment)
    assert result["outcome"] == "accepted"
    tasks = [d for d in load_snapshot(vault).documents.values()
             if d.record.type == "task" and d.record.title == "Follow up with the customer"]
    assert len(tasks) == 1  # reused, not duplicated


def test_status_change_alone_does_not_complete_tasks(tmp_path: Path) -> None:
    vault, service = make_service(tmp_path, "vault_tasks_open", "case_in_progress")
    task = {"id": "task-follow-up", "type": "task", "title": "Follow up", "owner_id": "agent-one",
            "status": "todo", "due_on": "2026-12-20", "primary_parent_id": CID}
    apply_batch(vault, [{"operation": "create", "frontmatter": {**task, "schema_version": 1},
                         "body": ""}], actor_id=ACTOR, operation_id="op_seed_task")
    rev = load_snapshot(vault).documents[CID].revision
    result = run_request(service, vault, {
        "contract_version": 1, "operation": "resolve", "operation_id": "op_resolve_tasks",
        "case_id": CID, "expected_revision": rev, "resolution_reason_code": "fix-deployed",
        "outcome_summary": "Fixed.", "supervisor_id": "agent-one",
        "supervisor_exception": "Notification inapplicable.",
        "occurred_at": "2026-12-12T09:00:00+08:00",
    })
    assert result["outcome"] == "accepted"
    assert load_snapshot(vault).documents["task-follow-up"].record.status == "todo"
    rev = load_snapshot(vault).documents[CID].revision
    result = run_request(service, vault, {
        "contract_version": 1, "operation": "log_contact", "operation_id": "op_contact_complete",
        "case_id": CID, "expected_revision": rev, "occurred_at": "2026-12-13T09:00:00+08:00",
        "direction": "inbound", "audience": "internal",
        "summary_internal": "Closing out the commitment.",
        "evidence_ids": ["note-call-summary"], "complete_task_ids": ["task-follow-up"],
    })
    assert result["outcome"] == "accepted"
    assert load_snapshot(vault).documents["task-follow-up"].record.status == "completed"


def test_staged_approval_denied_or_stale_leaves_prior_state(tmp_path: Path) -> None:
    vault, service = make_service(tmp_path, "vault_staged", "case_new_unknown")
    proposals = ProposalService(vault, state_path=tmp_path / "triage-state")
    rev = load_snapshot(vault).documents[CID].revision
    pending = run_request(service, vault, {
        "contract_version": 1, "operation": "amend", "operation_id": "op_amend_apply",
        "case_id": CID, "expected_revision": rev, "account_id": "acct-southgate",
        "reason": "Wrong Account after the org merge.", "evidence_ids": ["note-call-summary"],
    })
    assert pending["outcome"] == "pending"
    # An approved amendment applies.
    applied = proposals.apply(pending["proposal_id"], load_snapshot(vault).documents[
        pending["proposal_id"]].revision, operation_id="op_amend_apply_decision",
        actor_id=ACTOR, reviewer=True)
    assert applied["status"] == "applied"
    assert load_snapshot(vault).documents[CID].record.account_id == "acct-southgate"

    # A denied amendment leaves the prior state intact.
    rev = load_snapshot(vault).documents[CID].revision
    denied = run_request(service, vault, {
        "contract_version": 1, "operation": "amend", "operation_id": "op_amend_dismiss",
        "case_id": CID, "expected_revision": rev, "reporter_authority": "verified",
        "reason": "Reporter verified by phone.", "evidence_ids": ["note-call-summary"],
    })
    assert denied["outcome"] == "pending"
    proposals.dismiss(denied["proposal_id"], load_snapshot(vault).documents[
        denied["proposal_id"]].revision, operation_id="op_amend_dismiss_decision",
        actor_id=ACTOR, reason="Not verified.")
    assert load_snapshot(vault).documents[CID].record.reporter_authority == "unknown"

    # A stale approval leaves the prior state intact.
    rev = load_snapshot(vault).documents[CID].revision
    stale = run_request(service, vault, {
        "contract_version": 1, "operation": "amend", "operation_id": "op_amend_stale",
        "case_id": CID, "expected_revision": rev, "account_id": "acct-northwind-eu",
        "reason": "Split after the merge.", "evidence_ids": ["note-call-summary"],
    })
    assert stale["outcome"] == "pending"
    execute(vault, UpdateRecordCommand(
        command_version=1, vault_id=vault.vault_id, operation_id="op_human_touch",
        operation="update_record",
        payload=UpdateRecordPayload(record_id=CID,
                                    expected_revision=rev, body_replacement="Human note.\n")),
        actor_id=ACTOR)
    failure = None
    try:
        proposals.apply(stale["proposal_id"], load_snapshot(vault).documents[
            stale["proposal_id"]].revision, operation_id="op_amend_stale_decision",
            actor_id=ACTOR, reviewer=True)
    except VaultFailure as exc:
        failure = exc
    assert failure is not None and failure.code == "stale_revision"
    assert load_snapshot(vault).documents[CID].record.account_id == "acct-southgate"


def test_critical_outage_handoff_is_recorded_not_sent(tmp_path: Path) -> None:
    vault, service = make_service(tmp_path, "vault_outage", "base")
    result = run_request(service, vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_outage",
        "case_id": "case-outage", "title": "Organization-wide outage", "account_id": "acct-northwind",
        "queue_key": "cs-tier1", "impact_extent": "organization",
        "workaround_available": "unavailable", "urgency": "critical",
        "incident_handoff_ref": "INC-CHANNEL-42", "incident_responder_id": "agent-one",
        "received_at": "2026-12-10T09:15:00+08:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    })
    assert result["outcome"] == "accepted"
    assert result["incident_handoff"] == {"reference": "INC-CHANNEL-42", "responder_id": "agent-one"}
    body = load_snapshot(vault).documents["case-outage"].body
    assert "INC-CHANNEL-42" in body and "agent-one" in body
    # The outage rule is a contract rule: a missing named responder fails validation.
    with pytest.raises(ValidationError):
        validate_case_operation({
            "contract_version": 1, "operation": "open", "operation_id": "op_outage_no_responder",
            "title": "Outage", "account_id": "acct-northwind", "queue_key": "cs-tier1",
            "impact_extent": "organization", "workaround_available": "unavailable",
            "urgency": "critical", "incident_handoff_ref": "INC-CHANNEL-43",
            "received_at": "2026-12-10T09:15:00+08:00",
            "received_at_provenance": "verified_message_header",
        })
    # A responder that is not a known contact is denied.
    denial = run_request(service, vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_outage_bad_responder",
        "title": "Outage", "account_id": "acct-northwind", "queue_key": "cs-tier1",
        "impact_extent": "organization", "workaround_available": "unavailable",
        "urgency": "critical", "incident_handoff_ref": "INC-CHANNEL-44",
        "incident_responder_id": "acct-northwind",
        "received_at": "2026-12-10T09:15:00+08:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    })
    assert denial["outcome"] == "error" and denial["code"] == "invalid_record"


def test_reporter_relationship_and_unknown_authority(tmp_path: Path) -> None:
    vault, service = make_service(tmp_path, "vault_reporter", "base")
    outsider = {"id": "contact-outsider", "type": "contact", "title": "Outsider",
                "owner_id": "user_fixture", "email_addresses": ["outsider@example.test"]}
    apply_batch(vault, [{"operation": "create", "frontmatter": {**outsider, "schema_version": 1},
                         "body": ""}], actor_id=ACTOR, operation_id="op_seed_outsider")
    denial = run_request(service, vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_reporter_denied",
        "title": "Unrelated report", "account_id": "acct-northwind", "queue_key": "cs-tier1",
        "reporter_contact_id": "contact-outsider", "reporter_authority": "unknown",
        "impact_extent": "team", "workaround_available": "partial", "urgency": "high",
        "received_at": "2026-12-10T09:15:00+08:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    })
    assert denial["outcome"] == "error" and denial["code"] == "invalid_record"
    assert "relationship" in denial["message"]
    accepted = run_request(service, vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_reporter_reviewed",
        "title": "Reviewed reporter", "account_id": "acct-northwind", "queue_key": "cs-tier1",
        "reporter_contact_id": "contact-outsider", "reporter_authority": "reviewed",
        "impact_extent": "team", "workaround_available": "partial", "urgency": "high",
        "received_at": "2026-12-10T09:15:00+08:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    })
    assert accepted["outcome"] == "accepted"


def test_wait_resume_preserves_waiting_fields(tmp_path: Path) -> None:
    vault, service = make_service(tmp_path, "vault_wait_resume", "case_in_progress")
    rev = load_snapshot(vault).documents[CID].revision
    result = run_request(service, vault, {
        "contract_version": 1, "operation": "wait", "operation_id": "op_wait_keep",
        "case_id": CID, "expected_revision": rev, "waiting_state": "waiting_customer",
        "waiting_reason": "Awaiting customer logs",
        "next_review_at": "2026-12-20T09:00:00+08:00",
        "occurred_at": "2026-12-12T09:00:00+08:00",
    })
    assert result["outcome"] == "accepted" and result["status"] == "waiting_customer"
    rev = load_snapshot(vault).documents[CID].revision
    result = run_request(service, vault, {
        "contract_version": 1, "operation": "resume", "operation_id": "op_resume_keep",
        "case_id": CID, "expected_revision": rev, "reason": "Logs received.",
        "occurred_at": "2026-12-14T09:00:00+08:00",
    })
    assert result["outcome"] == "accepted" and result["status"] == "in_progress"
    record = load_snapshot(vault).documents[CID].record
    # Waiting fields are governed by waiting events only; resuming preserves them.
    assert record.waiting_reason == "Awaiting customer logs"
    assert record.next_review_at is not None


def test_ambiguous_task_reuse_goes_to_review(tmp_path: Path) -> None:
    vault, service = make_service(tmp_path, "vault_ambiguous_task", "case_in_progress")
    for task_id in ("task-ambiguous-a", "task-ambiguous-b"):
        apply_batch(vault, [{"operation": "create", "frontmatter": {
            "schema_version": 1, "id": task_id, "type": "task", "title": "Follow up",
            "owner_id": "agent-one", "status": "todo", "due_on": "2026-12-20",
            "primary_parent_id": CID}, "body": ""}],
            actor_id=ACTOR, operation_id=f"op_seed_{task_id}")
    rev = load_snapshot(vault).documents[CID].revision
    result = run_request(service, vault, {
        "contract_version": 1, "operation": "log_contact", "operation_id": "op_contact_ambiguous",
        "case_id": CID, "expected_revision": rev, "occurred_at": "2026-12-12T09:00:00+08:00",
        "direction": "inbound", "audience": "internal",
        "summary_internal": "Customer asked for the fix.",
        "evidence_ids": ["note-call-summary"],
        "next_actions": [{"title": "Follow up", "due_on": "2026-12-20"}],
    })
    assert result["outcome"] == "review_required"
    assert result["reason"] == "ambiguous_task_reuse"
    assert result["candidates"] == ["task-ambiguous-a", "task-ambiguous-b"]


def test_get_and_list_reads(tmp_path: Path) -> None:
    vault, service = make_service(tmp_path, "vault_reads", "case_in_progress")
    view = service.get_case(CID)
    assert view["case"]["id"] == CID
    assert [e["event_kind"] for e in view["events"]] == ["opened", "assigned"]
    listed = service.list_cases(status="in_progress", queue_key="cs-tier1")
    assert listed["total"] == 1 and listed["cases"][0]["case_id"] == CID
    assert service.list_cases(assignee_id="agent-two")["total"] == 0
    assert service.list_cases(account_id="acct-southgate")["total"] == 0


def test_cli_lifecycle_preserves_human_body_edits(tmp_path: Path, capsys) -> None:
    root = initialize_vault(tmp_path / "vault", "vault_cli_lifecycle").root
    vault = open_vault(root)
    seed(vault, BASE)

    def cli(*args: str) -> tuple[int, dict]:
        code = main(["--vault", str(root), "--json", *args])
        captured = capsys.readouterr()
        return code, json.loads(captured.out)

    def request_file(name: str, data: dict) -> str:
        path = tmp_path / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def revision(case_id: str) -> str:
        return load_snapshot(vault).documents[case_id].revision

    open_data = {
        "contract_version": 1, "operation": "open", "operation_id": "op_cli_open",
        "case_id": CID, "title": "Export fails with timeout", "account_id": "acct-northwind",
        "queue_key": "cs-tier1", "reporter_contact_id": "contact-priya",
        "reporter_role": "operations lead", "reporter_authority": "verified",
        "impact_extent": "team", "workaround_available": "partial", "urgency": "high",
        "received_at": "2026-12-10T09:15:00+08:00",
        "received_at_provenance": "verified_message_header", "intake_channel": "email",
        "evidence_ids": ["note-call-summary"], "body": "Opened from the reviewed call summary.",
    }
    code, payload = cli("case", "open", "--file", request_file("open.json", open_data))
    assert code == 0 and payload["result"]["outcome"] == "accepted"

    # A human edits the body between commands; managed operations must not clobber it.
    execute(vault, UpdateRecordCommand(
        command_version=1, vault_id=vault.vault_id, operation_id="op_human_edit_1",
        operation="update_record",
        payload=UpdateRecordPayload(record_id=CID, expected_revision=revision(CID),
                                    body_replacement="HUMAN-EDIT-1: customer added context.\n")),
        actor_id=ACTOR)

    code, payload = cli("case", "assign", "--file", request_file("assign.json", {
        "contract_version": 1, "operation": "assign", "operation_id": "op_cli_assign",
        "case_id": CID, "expected_revision": revision(CID), "assignee_id": "agent-one",
        "occurred_at": "2026-12-11T10:00:00+08:00",
    }))
    assert code == 0 and payload["result"]["status"] == "in_progress"
    assert "HUMAN-EDIT-1" in load_snapshot(vault).documents[CID].body

    # A second human edit appends; later commands must preserve it too.
    execute(vault, UpdateRecordCommand(
        command_version=1, vault_id=vault.vault_id, operation_id="op_human_edit_2",
        operation="update_record",
        payload=UpdateRecordPayload(record_id=CID, expected_revision=revision(CID),
                                    body_replacement="HUMAN-EDIT-1: customer added context.\n"
                                                     "HUMAN-EDIT-2: operator note.\n")),
        actor_id=ACTOR)

    code, payload = cli("case", "contact", "--file", request_file("contact.json", {
        "contract_version": 1, "operation": "log_contact", "operation_id": "op_cli_contact",
        "case_id": CID, "expected_revision": revision(CID),
        "occurred_at": "2026-12-12T09:00:00+08:00", "direction": "outbound",
        "event_kind": "acknowledged", "audience": "customer",
        "summary_customer": "We received your report and are investigating.",
        "recipient_role": "operations lead", "recipient_verified": True,
        "evidence_ids": ["note-call-summary"],
    }))
    assert code == 0 and payload["result"]["event_kind"] == "acknowledged"
    acknowledged_event = payload["result"]["event_id"]

    code, payload = cli("case", "resolve", "--file", request_file("resolve.json", {
        "contract_version": 1, "operation": "resolve", "operation_id": "op_cli_resolve",
        "case_id": CID, "expected_revision": revision(CID),
        "occurred_at": "2026-12-13T09:00:00+08:00", "resolution_reason_code": "fix-deployed",
        "outcome_summary": "Export timeout fixed; customer confirmed delivery.",
        "customer_notified_event_id": acknowledged_event,
    }))
    assert code == 0 and payload["result"]["status"] == "resolved"

    code, payload = cli("case", "close", "--file", request_file("close.json", {
        "contract_version": 1, "operation": "close", "operation_id": "op_cli_close",
        "case_id": CID, "expected_revision": revision(CID),
        "occurred_at": "2026-12-14T09:00:00+08:00",
        "confirmation_evidence": ["note-call-summary"],
    }))
    assert code == 0 and payload["result"]["status"] == "closed"

    code, payload = cli("case", "reopen", "--file", request_file("reopen.json", {
        "contract_version": 1, "operation": "reopen", "operation_id": "op_cli_reopen",
        "case_id": CID, "expected_revision": revision(CID),
        "occurred_at": "2026-12-15T09:00:00+08:00", "basis": "verified_reply",
        "reason": "Customer reported the export failure again.",
        "evidence_ids": ["note-call-summary"],
    }))
    assert code == 0 and payload["result"]["status"] == "in_progress"

    snapshot = load_snapshot(vault)
    body = snapshot.documents[CID].body
    assert "HUMAN-EDIT-1" in body and "HUMAN-EDIT-2" in body
    record = snapshot.documents[CID].record
    assert record.received_at.isoformat() == "2026-12-10T09:15:00+08:00"
    events = sorted(
        (d for d in snapshot.documents.values() if d.record.type == "case_event"),
        key=lambda d: d.record.sequence,
    )
    assert [e.record.event_kind for e in events] == [
        "opened", "assigned", "acknowledged", "resolution", "closure", "reopening",
    ]
    code, payload = cli("case", "list")
    assert code == 0 and payload["result"]["view"]["total"] == 1