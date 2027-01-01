"""CS04 reviewed support intake acceptance suite.

Credential-free and synthetic: fake Gmail transports, encrypted evidence with a
test key, and a fake CS02 case-operations service. Fixture results are recorded
here separately from authorized mailbox results, which remain pending operator
action in CS06.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from vex.connectors.gmail import AuthorizationError
from vex.connectors.gmail.extractor import LocalGmailActionExtractor
from vex.connectors.gmail.mapper import map_message
from vex.intake import IntakeFailure
from vex.intake.evidence import EvidenceCapture, EvidenceError, EvidenceStore
from vex.source_contract import AdapterBatch
from vex.support.intake import (
    GMAIL_PREFERRED_SCOPE,
    SUPPORT_READ_ACTIONS,
    SupportBinding,
    SupportBindingError,
    SupportFailure,
    SupportIntakeService,
    activate_support_connection,
    build_support_adapter,
    verify_preflight,
)
from vex.support.intake.case_ops import CaseCommandRequest, CaseCommandResult
from vex.vault import VaultFailure, apply_batch, initialize_vault, load_snapshot

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests/fixtures/support_intake/messages"
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
CONNECTION = "conn_support_pilot"
ACTOR = "local:cs04-operator"
OWNER = "owner_local"


class FixedKey:
    def __init__(self, key: bytes = b"k" * 32):
        self.key = key

    def get_key(self, vault_id: str) -> bytes:
        return self.key


# --- Fake CS02 case-operations service -----------------------------------------


class FakeCaseOperations:
    """Thin CS02-shaped fake: writes real Case/CaseEvent/Activity records.

    Idempotency mirrors CS02's contract: an exact replay over a committed
    operation ID returns the prior receipt instead of a second effect.
    """

    def __init__(self, vault, owner: str = OWNER):
        self.vault = vault
        self.owner = owner

    def _receipt(self, request: CaseCommandRequest) -> CaseCommandResult | None:
        path = self.vault.root / ".vex-audit" / (
            hashlib.sha256(request.operation_id.encode()).hexdigest() + ".json"
        )
        if not path.exists():
            return None
        prior = json.loads(path.read_text())
        case_id = request.payload.get("case_id") or (
            "case_" + hashlib.sha256(request.operation_id.encode()).hexdigest()[:16]
        )
        revisions = [item.get("revision") for item in prior.get("affected_records", [])]
        return CaseCommandResult(outcome="accepted", case_id=case_id,
                                 revision=revisions[-1] if revisions else None, receipt=prior)

    def _apply(self, request: CaseCommandRequest, changes: list[dict]) -> CaseCommandResult:
        snap = load_snapshot(self.vault)
        try:
            result = apply_batch(self.vault, changes, actor_id=request.actor_id,
                                 operation_id=request.operation_id,
                                 expected_snapshot=snap.fingerprint)
        except VaultFailure as exc:
            if exc.code in {"stale_revision", "stale_snapshot"}:
                return CaseCommandResult(outcome="stale")
            if exc.code == "operation_conflict":
                return CaseCommandResult(outcome="conflict")
            raise
        revisions = [item.revision for item in result.affected_records]
        return CaseCommandResult(outcome="accepted",
                                 revision=revisions[-1] if revisions else None)

    @staticmethod
    def _sequence(snap, case_id: str) -> int:
        return 1 + max(
            (ev.frontmatter.get("sequence", 0) for ev in snap.documents.values()
             if ev.record.type == "case_event" and ev.frontmatter.get("case_id") == case_id),
            default=0,
        )

    def new(self, request: CaseCommandRequest) -> CaseCommandResult:
        prior = self._receipt(request)
        if prior:
            return prior
        payload = request.payload
        key = hashlib.sha256(request.operation_id.encode()).hexdigest()[:16]
        case_id, event_id = "case_" + key, "event_" + key
        escalation = payload.get("escalation")
        body = ""
        if escalation:
            body = escalation["note"]
        if payload.get("additional_request_hint"):
            body = (body + "\n" if body else "") + (
                "Additional request flagged for a reviewed secondary reference."
            )
        case_fm = {
            "schema_version": 1, "id": case_id, "type": "case",
            "title": payload.get("title", "Support case"), "owner_id": self.owner,
            "account_id": payload["account_id"],
            "reporter_contact_id": payload.get("reporter_contact_id"),
            "reporter_authority": payload.get("reporter_authority", "unknown"),
            "impact_extent": payload.get("impact_extent", "unknown"),
            "workaround_available": payload.get("workaround_available", "unknown"),
            "urgency": payload.get("urgency", "unknown"),
            "classification": payload.get("classification", "unclassified"),
            "severity": payload.get("severity", "unknown"),
            "priority": payload.get("priority", "unassessed"),
            "queue_key": payload["queue_key"],
            "assignee_state": "unassigned",
            "received_at": payload["received_at"],
            "received_at_provenance": payload["received_at_provenance"],
            "captured_at": payload.get("captured_at"),
            "intake_channel": payload.get("intake_channel"),
            "primary_source_id": payload.get("primary_source_id"),
            "external_links": [escalation["link"]] if escalation else [],
            "status": "new",
        }
        event_fm = {
            "schema_version": 1, "id": event_id, "type": "case_event",
            "title": "Case opened", "owner_id": self.owner,
            "case_id": case_id, "event_kind": "opened", "sequence": 1,
            "actor_id": request.actor_id,
            "occurred_at": payload["received_at"], "recorded_at": payload["received_at"],
        }
        changes = [
            {"operation": "create", "frontmatter": case_fm, "body": body},
            {"operation": "create", "frontmatter": event_fm, "body": ""},
        ]
        result = self._apply(request, changes)
        if result.outcome == "accepted":
            return result.model_copy(update={"case_id": case_id})
        return result

    def log_contact(self, request: CaseCommandRequest) -> CaseCommandResult:
        prior = self._receipt(request)
        if prior:
            return prior
        payload = request.payload
        case_id = payload["case_id"]
        snap = load_snapshot(self.vault)
        case = snap.documents.get(case_id)
        if case is None or case.record.type != "case":
            return CaseCommandResult(outcome="stale")
        key = hashlib.sha256(request.operation_id.encode()).hexdigest()[:16]
        event_fm = {
            "schema_version": 1, "id": "event_" + key, "type": "case_event",
            "title": "Support interaction", "owner_id": self.owner,
            "case_id": case_id, "event_kind": payload["event_kind"],
            "sequence": self._sequence(snap, case_id),
            "actor_id": request.actor_id,
            "occurred_at": payload["occurred_at"], "recorded_at": payload["occurred_at"],
        }
        activity_fm = {
            "schema_version": 1, "id": "activity_" + key, "type": "activity",
            "title": payload.get("summary", "Support interaction"), "owner_id": self.owner,
            "activity_kind": "support_interaction", "status": "completed",
            "occurred_at": payload["occurred_at"], "primary_parent_id": case_id,
            "evidence_ids": payload.get("evidence_ids", []),
        }
        evidence_ids = sorted(set(case.record.evidence_ids) | set(payload.get("evidence_ids", [])))
        changes = [
            {"operation": "update", "record_id": case_id,
             "expected_revision": request.expected_revision,
             "field_changes": {"evidence_ids": evidence_ids}},
            {"operation": "create", "frontmatter": event_fm, "body": ""},
            {"operation": "create", "frontmatter": activity_fm, "body": ""},
        ]
        result = self._apply(request, changes)
        if result.outcome == "accepted":
            return result.model_copy(update={"case_id": case_id})
        return result

    def link_external_work(self, request: CaseCommandRequest) -> CaseCommandResult:
        prior = self._receipt(request)
        if prior:
            return prior
        payload = request.payload
        case_id = payload["case_id"]
        snap = load_snapshot(self.vault)
        case = snap.documents.get(case_id)
        if case is None or case.record.type != "case":
            return CaseCommandResult(outcome="stale")
        links = [link.model_dump() for link in case.record.external_links] + [payload["link"]]
        body = (case.body + "\n" if case.body else "") + payload.get("note", "")
        changes = [{"operation": "update", "record_id": case_id,
                    "expected_revision": request.expected_revision or case.revision,
                    "field_changes": {"external_links": links},
                    "body_replacement": body}]
        result = self._apply(request, changes)
        if result.outcome == "accepted":
            return result.model_copy(update={"case_id": case_id})
        return result

    def reopen(self, request: CaseCommandRequest) -> CaseCommandResult:
        prior = self._receipt(request)
        if prior:
            return prior
        payload = request.payload
        case_id = payload["case_id"]
        snap = load_snapshot(self.vault)
        case = snap.documents.get(case_id)
        if case is None or case.record.type != "case":
            return CaseCommandResult(outcome="stale")
        if case.record.status not in {"resolved", "closed"}:
            return CaseCommandResult(outcome="conflict")
        event_fm = {
            "schema_version": 1, "id": "event_" + hashlib.sha256(request.operation_id.encode()).hexdigest()[:16],
            "type": "case_event", "title": "Case reopened", "owner_id": self.owner,
            "case_id": case_id, "event_kind": "reopening",
            "sequence": self._sequence(snap, case_id),
            "actor_id": request.actor_id, "reopening_reason": payload["reason"],
            "occurred_at": payload["occurred_at"], "recorded_at": payload["occurred_at"],
        }
        changes = [
            {"operation": "create", "frontmatter": event_fm, "body": ""},
            {"operation": "update", "record_id": case_id,
             "expected_revision": request.expected_revision,
             "field_changes": {"status": "new"}},
        ]
        result = self._apply(request, changes)
        if result.outcome == "accepted":
            return result.model_copy(update={"case_id": case_id})
        return result

    def resolve(self, request: CaseCommandRequest) -> CaseCommandResult:
        prior = self._receipt(request)
        if prior:
            return prior
        payload = request.payload
        case_id = payload["case_id"]
        snap = load_snapshot(self.vault)
        case = snap.documents.get(case_id)
        if case is None or case.record.type != "case":
            return CaseCommandResult(outcome="stale")
        contact_events = [
            ev for ev in snap.documents.values()
            if ev.record.type == "case_event" and ev.frontmatter.get("case_id") == case_id
            and ev.frontmatter.get("event_kind") in {"acknowledged", "substantive_contact"}
        ]
        notified = max(contact_events, key=lambda ev: ev.frontmatter.get("sequence", 0)).id \
            if contact_events else None
        event_fm = {
            "schema_version": 1, "id": "event_" + hashlib.sha256(request.operation_id.encode()).hexdigest()[:16],
            "type": "case_event", "title": "Case resolved", "owner_id": self.owner,
            "case_id": case_id, "event_kind": "resolution",
            "sequence": self._sequence(snap, case_id),
            "actor_id": request.actor_id,
            "resolution_reason_code": payload["reason_code"],
            "outcome_summary": payload["outcome_summary"],
            "occurred_at": payload["occurred_at"], "recorded_at": payload["occurred_at"],
        }
        changes = [
            {"operation": "create", "frontmatter": event_fm, "body": ""},
            {"operation": "update", "record_id": case_id,
             "expected_revision": request.expected_revision,
             "field_changes": {
                 "status": "resolved",
                 "resolution_reason_code": payload["reason_code"],
                 "outcome_summary": payload["outcome_summary"],
                 "customer_notified_event_id": notified,
                 "supervisor_exception": None if notified else "request_for_information_answered",
             }},
        ]
        result = self._apply(request, changes)
        if result.outcome == "accepted":
            return result.model_copy(update={"case_id": case_id})
        return result

    # Remaining CS02 commands are not consumed by CS04; keep the surface complete.
    def get(self, request): return CaseCommandResult(outcome="accepted")
    def list_cases(self, request): return CaseCommandResult(outcome="accepted")
    def assign(self, request): return CaseCommandResult(outcome="accepted")
    def classify(self, request): return CaseCommandResult(outcome="accepted")
    def wait(self, request): return CaseCommandResult(outcome="accepted")
    def resume(self, request): return CaseCommandResult(outcome="accepted")
    def record_restoration(self, request): return CaseCommandResult(outcome="accepted")
    def close(self, request): return CaseCommandResult(outcome="accepted")


# --- Setup helpers --------------------------------------------------------------


class FakeGmail:
    def __init__(self, messages: dict[str, dict], fail: Exception | None = None):
        self.messages = messages
        self.fail = fail
        self.calls: list[tuple] = []

    def list_messages(self, *, query: str, page_token: str | None, page_size: int) -> dict:
        self.calls.append(("list", page_token))
        if self.fail:
            raise self.fail
        return {"messages": [{"id": message_id} for message_id in self.messages]}

    def get_message(self, message_id: str) -> dict:
        self.calls.append(("get", message_id))
        return self.messages[message_id]


def make_binding(vault_id: str, **overrides) -> SupportBinding:
    fields = dict(
        vault_id=vault_id, connection_id=CONNECTION, account_ref="support@example.test",
        record_owner_id=OWNER, queue_key="cs-support", policy_version="cs04-v1",
        pinned_cli_version="1.0.6.1026726559", verified_actions=SUPPORT_READ_ACTIONS,
        granted_scopes=frozenset({GMAIL_PREFERRED_SCOPE}),
        lookback_days=7, capture_actor_id=ACTOR, evidence_audience="support-vault",
        allowed_fields=frozenset({"sent_at", "direction", "subject", "sender",
                                  "recipients", "thread_ref", "message_url"}),
        clone_audience_confirmed=True, specialist_channel="privacy-desk",
    )
    fields.update(overrides)
    return SupportBinding(**fields)


def seed_crm(vault) -> None:
    apply_batch(vault, [
        {"operation": "create", "frontmatter": {"schema_version": 1, "id": "org-northwind",
         "type": "organization", "title": "Northwind Traders", "owner_id": OWNER,
         "domain": "northwind.example.test"}, "body": ""},
        {"operation": "create", "frontmatter": {"schema_version": 1, "id": "acct-northwind",
         "type": "account", "title": "Northwind account", "owner_id": OWNER,
         "organization_id": "org-northwind"}, "body": ""},
        {"operation": "create", "frontmatter": {"schema_version": 1, "id": "contact-dana",
         "type": "contact", "title": "Dana Example", "owner_id": OWNER,
         "email_addresses": ["dana@example.test"], "organization_ids": ["org-northwind"]}, "body": ""},
        {"operation": "create", "frontmatter": {"schema_version": 1, "id": "org-southbay",
         "type": "organization", "title": "Southbay Partners", "owner_id": OWNER}, "body": ""},
        {"operation": "create", "frontmatter": {"schema_version": 1, "id": "acct-southbay",
         "type": "account", "title": "Southbay account", "owner_id": OWNER,
         "organization_id": "org-southbay"}, "body": ""},
        {"operation": "create", "frontmatter": {"schema_version": 1, "id": "contact-sam",
         "type": "contact", "title": "Sam South", "owner_id": OWNER,
         "email_addresses": ["sam@other.example.test"], "organization_ids": ["org-southbay"]}, "body": ""},
    ], actor_id=ACTOR, operation_id="op_cs04_seed_crm",
        expected_snapshot=load_snapshot(vault).fingerprint)


def setup(tmp_path: Path, *, vault_id: str = "vault_cs04_test",
          clock: datetime = NOW, key: bytes = b"k" * 32, **binding_overrides):
    vault = initialize_vault(tmp_path / "vault", vault_id)
    seed_crm(vault)
    store = EvidenceStore(tmp_path / "evidence", FixedKey(key), clock=lambda: clock,
                          forbidden_roots=(vault.root,))
    binding = make_binding(vault.vault_id, **binding_overrides)
    fake_cases = FakeCaseOperations(vault)
    service = SupportIntakeService(
        vault, binding=binding, case_operations=fake_cases,
        intake_state_path=tmp_path / "state" / "intake.sqlite3",
        triage_state_path=tmp_path / "state" / "triage.sqlite3",
        evidence_store=store, clock=lambda: clock,
    )
    service.activate()
    return service, vault, store, binding, fake_cases


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def poll_deliver(service, names: list[str], *, clock: datetime = NOW,
                 fail: Exception | None = None):
    messages = {name: fixture(name) for name in names}
    client = FakeGmail(messages, fail=fail)
    adapter = build_support_adapter(service.binding, client, clock=lambda: clock)
    result = service.run_poll(adapter)
    return client, result


def deliver_candidate(service, name: str, *, body: str | None = None,
                      object_id: str | None = None, revision: str | None = None,
                      thread: str | None = None, sender: str | None = None):
    """Accept one fixture directly as a captured review candidate."""
    data = fixture(name)
    evidence_text = data.pop("plaintextBody")
    if body is not None:
        evidence_text = body
    if object_id:
        data["id"] = object_id
    if revision:
        data["historyId"] = revision
    if thread:
        data["threadId"] = thread
    if sender:
        data["payload"]["headers"] = [
            header for header in data["payload"]["headers"] if header["name"].lower() != "from"
        ] + [{"name": "From", "value": sender}]
    actions = LocalGmailActionExtractor()(evidence_text)
    source = map_message(data, connection_id=CONNECTION, clock=lambda: NOW,
                         action_strings=actions)
    evidence = service._store().put(EvidenceCapture(
        service.vault.vault_id, CONNECTION, source.origin.object_id,
        source.origin.revision, evidence_text, "present"))
    source = source.model_copy(update={
        "evidence_ref": f"{evidence['reference']}@{evidence['revision']}"})
    service.intake.accept_batch(CONNECTION, AdapterBatch(connection_id=CONNECTION, items=[source]),
                                expected_checkpoint=None, next_checkpoint=None)
    rows = service.intake.review_queue()
    return rows[-1]["candidate_id"], source


def cases_in(vault) -> list:
    return [doc for doc in load_snapshot(vault).documents.values()
            if doc.record.type == "case"]


def events_in(vault, case_id: str | None = None) -> list:
    events = [doc for doc in load_snapshot(vault).documents.values()
              if doc.record.type == "case_event"]
    if case_id:
        events = [doc for doc in events if doc.frontmatter.get("case_id") == case_id]
    return events


def activities_in(vault) -> list:
    return [doc for doc in load_snapshot(vault).documents.values()
            if doc.record.type == "activity"]


def open_case_via(service, vault, fixture_name: str, *, operation_id: str):
    candidate_id, source = deliver_candidate(service, fixture_name)
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    result = service.decide(staged["proposal_id"], "apply",
                            expected_revision=proposal["review_revision"],
                            operation_id=operation_id, actor_id=ACTOR)
    return result, staged, candidate_id, source


def seed_source_artifact(vault, artifact_id: str, *, thread_ref: str, object_id: str,
                         sent_at: str, subject: str, sender: str) -> None:
    frontmatter = {
        "schema_version": 1, "id": artifact_id, "type": "source_artifact",
        "title": "Email source", "owner_id": OWNER,
        "source_system": "gmail", "source_type": "email_message",
        "external_id": object_id, "revision": "seed-1",
        "source_kind": "email_message",
        "origin": {"provider": "gmail", "connection_id": CONNECTION,
                   "object_kind": "message", "object_id": object_id},
        "captured_at": sent_at, "visibility": "vault",
        "details": {"sent_at": sent_at, "direction": "received", "subject": subject,
                    "sender": sender, "recipients": ["support@example.test"],
                    "thread_ref": thread_ref},
    }
    apply_batch(vault, [{"operation": "create", "frontmatter": frontmatter, "body": ""}],
                actor_id=ACTOR, operation_id="op_cs04_seed_" + artifact_id,
                expected_snapshot=load_snapshot(vault).fingerprint)


def seed_waiting_case(vault, *, case_id: str, artifact_id: str) -> None:
    sent = "2026-12-10T09:00:00+00:00"
    review_at = "2026-12-20T09:00:00+00:00"
    case_fm = {
        "schema_version": 1, "id": case_id, "type": "case",
        "title": "Awaiting customer export log", "owner_id": OWNER,
        "account_id": "acct-northwind", "reporter_contact_id": "contact-dana",
        "reporter_authority": "verified", "impact_extent": "team",
        "workaround_available": "unknown", "urgency": "moderate",
        "classification": "service_request", "severity": "moderate", "priority": "P3",
        "queue_key": "cs-support", "assignee_state": "assigned", "assignee_id": "operator-1",
        "received_at": sent, "received_at_provenance": "verified_provider",
        "primary_source_id": artifact_id, "status": "waiting_customer",
        "waiting_reason": "Requested the weekly export log from the customer",
        "next_review_at": review_at,
    }
    events = [
        {"schema_version": 1, "id": case_id + "-evt-1", "type": "case_event",
         "title": "Case opened", "owner_id": OWNER, "case_id": case_id,
         "event_kind": "opened", "sequence": 1, "actor_id": ACTOR,
         "occurred_at": sent, "recorded_at": sent},
        {"schema_version": 1, "id": case_id + "-evt-2", "type": "case_event",
         "title": "Case assigned", "owner_id": OWNER, "case_id": case_id,
         "event_kind": "assigned", "sequence": 2, "actor_id": ACTOR,
         "assignee_id": "operator-1", "occurred_at": sent, "recorded_at": sent},
        {"schema_version": 1, "id": case_id + "-evt-3", "type": "case_event",
         "title": "Case waiting", "owner_id": OWNER, "case_id": case_id,
         "event_kind": "waiting", "sequence": 3, "actor_id": ACTOR,
         "waiting_reason": "Requested the weekly export log from the customer",
         "next_review_at": review_at, "occurred_at": sent, "recorded_at": sent},
    ]
    changes = [{"operation": "create", "frontmatter": case_fm, "body": ""}]
    changes += [{"operation": "create", "frontmatter": event, "body": ""} for event in events]
    apply_batch(vault, changes, actor_id=ACTOR, operation_id="op_cs04_seed_rfi",
                expected_snapshot=load_snapshot(vault).fingerprint)


def seed_resolved_case(vault, *, case_id: str, artifact_id: str,
                       account_id: str = "acct-northwind") -> None:
    sent = "2026-12-09T09:00:00+00:00"
    case_fm = {
        "schema_version": 1, "id": case_id, "type": "case",
        "title": "Resolved billing portal issue", "owner_id": OWNER,
        "account_id": account_id, "reporter_contact_id": "contact-dana",
        "reporter_authority": "verified", "impact_extent": "team",
        "workaround_available": "available", "urgency": "moderate",
        "classification": "suspected_defect", "severity": "moderate", "priority": "P3",
        "queue_key": "cs-support", "assignee_state": "assigned", "assignee_id": "operator-1",
        "received_at": sent, "received_at_provenance": "verified_provider",
        "primary_source_id": artifact_id, "status": "resolved",
        "resolution_reason_code": "defect_fixed", "outcome_summary": "Portal update resolved the loop.",
        "customer_notified_event_id": case_id + "-evt-2",
    }
    events = [
        {"schema_version": 1, "id": case_id + "-evt-1", "type": "case_event",
         "title": "Case opened", "owner_id": OWNER, "case_id": case_id,
         "event_kind": "opened", "sequence": 1, "actor_id": ACTOR,
         "occurred_at": sent, "recorded_at": sent},
        {"schema_version": 1, "id": case_id + "-evt-2", "type": "case_event",
         "title": "Customer update", "owner_id": OWNER, "case_id": case_id,
         "event_kind": "substantive_contact", "sequence": 2, "actor_id": ACTOR,
         "occurred_at": sent, "recorded_at": sent},
        {"schema_version": 1, "id": case_id + "-evt-3", "type": "case_event",
         "title": "Case resolved", "owner_id": OWNER, "case_id": case_id,
         "event_kind": "resolution", "sequence": 3, "actor_id": ACTOR,
         "resolution_reason_code": "defect_fixed",
         "outcome_summary": "Portal update resolved the loop.",
         "occurred_at": sent, "recorded_at": sent},
    ]
    changes = [{"operation": "create", "frontmatter": case_fm, "body": ""}]
    changes += [{"operation": "create", "frontmatter": event, "body": ""} for event in events]
    apply_batch(vault, changes, actor_id=ACTOR, operation_id="op_cs04_seed_resolved",
                expected_snapshot=load_snapshot(vault).fingerprint)


# --- Binding and preflight ------------------------------------------------------


def test_preflight_blocks_live_access_until_verified(tmp_path):
    vault = initialize_vault(tmp_path / "vault", "vault_cs04_preflight")
    binding = make_binding(vault.vault_id, pinned_cli_version="",
                           verified_actions=frozenset(), granted_scopes=frozenset(),
                           capture_actor_id="", evidence_audience="",
                           clone_audience_confirmed=False)
    preflight = verify_preflight(binding)
    assert not preflight["ok"]
    failed = {item["check"] for item in preflight["checks"] if not item["ok"]}
    assert failed == {"pinned_executable", "command_schemas", "read_grant",
                      "capture_policy", "clone_audience"}
    assert preflight["model_processing"] == "disabled"
    client = FakeGmail({})
    build_support_adapter(binding, client, clock=lambda: NOW)
    with pytest.raises(SupportBindingError) as exc:
        activate_support_connection(vault, binding, state_path=str(tmp_path / "intake.sqlite3"))
    assert exc.value.code == "preflight_failed"
    assert client.calls == []  # no provider read happened before verification


def test_binding_window_bounds_and_vault_scope(tmp_path):
    vault = initialize_vault(tmp_path / "vault", "vault_cs04_scope")
    with pytest.raises(ValueError):
        make_binding(vault.vault_id, lookback_days=0)
    with pytest.raises(ValueError):
        make_binding(vault.vault_id, lookback_days=181)
    with pytest.raises(SupportBindingError) as exc:
        activate_support_connection(vault, make_binding("vault_other"),
                                   state_path=str(tmp_path / "intake.sqlite3"))
    assert exc.value.code == "vault_scope"


def test_connected_model_processing_disabled_by_default(tmp_path):
    service, vault, _, binding, _ = setup(tmp_path)
    assert service.model_processing == "disabled"
    assert service.preflight()["model_processing"] == "disabled"
    candidate_id, _ = deliver_candidate(service, "new-request.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["model_processing"] == "disabled"
    approved_binding = make_binding(vault.vault_id, connected_model_approved=True)
    assert verify_preflight(approved_binding)["model_processing"] == "approved"


# --- Open case, replay, primary claim -------------------------------------------


def test_open_case_single_primary_claim_and_replay(tmp_path):
    service, vault, store, _, _ = setup(tmp_path)
    candidate_id, source = deliver_candidate(service, "new-request.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "open_case"
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    assert proposal is not None
    result = service.decide(staged["proposal_id"], "apply",
                            expected_revision=proposal["review_revision"],
                            operation_id="op_cs04_open_1", actor_id=ACTOR)
    assert result["status"] == "source_published"
    assert result["case_operations"][0]["command"] == "new"

    cases = cases_in(vault)
    assert len(cases) == 1
    case = cases[0].record
    assert case.primary_source_id == staged["planned_artifact_id"]
    assert case.account_id == "acct-northwind"
    assert case.reporter_contact_id == "contact-dana"
    assert case.reporter_authority == "reviewed"
    assert case.received_at_provenance == "verified_provider"
    # Provider-reported receipt time and capture time stay separate.
    assert case.received_at == source.details.sent_at
    assert case.captured_at == source.captured_at
    assert case.status == "new" and case.assignee_state == "unassigned"
    events = events_in(vault)
    assert len(events) == 1 and events[0].record.event_kind == "opened"
    assert activities_in(vault) == []

    # Exact replay over the same operation changes nothing.
    replay = service.decide(staged["proposal_id"], "apply",
                            expected_revision=proposal["review_revision"],
                            operation_id="op_cs04_open_1", actor_id=ACTOR)
    assert replay["status"] == "source_published"
    assert len(cases_in(vault)) == 1
    assert len(events_in(vault)) == 1


def test_two_deliveries_and_revised_copy_keep_one_primary_claim(tmp_path):
    service, vault, store, _, _ = setup(tmp_path)
    candidate_id, source = deliver_candidate(service, "new-request.json")
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    service.decide(staged["proposal_id"], "apply",
                   expected_revision=proposal["review_revision"],
                   operation_id="op_cs04_open_2", actor_id=ACTOR)
    assert len(cases_in(vault)) == 1

    # Second delivery of the identical message is a replay: no second job is created.
    second_id, _ = deliver_candidate(service, "new-request.json",
                                     object_id="cs04_msg_new_001")
    assert second_id == candidate_id
    # A revised copy under the same message identity is held by I01 freshness rules
    # and, once reviewable, attaches without a second primary claim.
    revised_id, _ = deliver_candidate(service, "new-request.json",
                                      object_id="cs04_msg_new_001", revision="99002",
                                      body="Updated note: the login loop persists after the fix attempt.")
    review = service.review(revised_id, actor_id=ACTOR)
    assert review["status"] == "already_claimed"
    staged = service.stage(revised_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    service.decide(staged["proposal_id"], "apply",
                   expected_revision=proposal["review_revision"],
                   operation_id="op_cs04_open_2_revised", actor_id=ACTOR)
    assert len(cases_in(vault)) == 1
    claims = [doc.record.primary_source_id for doc in cases_in(vault)
              if doc.record.primary_source_id]
    assert claims.count(claims[0]) == 1
    assert len(activities_in(vault)) == 1  # the revised copy logged one interaction


def test_reply_attach_logs_one_interaction_without_duplicate_case(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    open_case_via(service, vault, "new-request.json", operation_id="op_cs04_open_3")
    case = cases_in(vault)[0]

    candidate_id, reply_source = deliver_candidate(service, "reply-same-thread.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "attach_reply"
    assert review["case_id"] == case.id
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    service.decide(staged["proposal_id"], "apply",
                   expected_revision=proposal["review_revision"],
                   operation_id="op_cs04_attach_3", actor_id=ACTOR)
    assert len(cases_in(vault)) == 1
    events = events_in(vault, case.id)
    assert [event.record.sequence for event in events] == [1, 2]
    assert events[1].record.event_kind == "substantive_contact"
    interactions = activities_in(vault)
    assert len(interactions) == 1
    assert interactions[0].record.occurred_at == reply_source.details.sent_at


def test_late_older_reply_preserves_receipt_and_capture_times(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    result, staged, _, source = open_case_via(service, vault, "new-request.json",
                                              operation_id="op_cs04_open_4")
    case = cases_in(vault)[0]
    original_received = case.record.received_at

    candidate_id, late_source = deliver_candidate(service, "late-older-reply.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "attach_reply"
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    service.decide(staged["proposal_id"], "apply",
                   expected_revision=proposal["review_revision"],
                   operation_id="op_cs04_late_4", actor_id=ACTOR)
    assert len(cases_in(vault)) == 1
    case = cases_in(vault)[0]
    assert case.record.received_at == original_received  # receipt time unchanged
    interactions = activities_in(vault)
    assert len(interactions) == 1
    # The late reply's provider receipt time is preserved separately from capture time.
    assert interactions[0].record.occurred_at == late_source.details.sent_at
    assert late_source.details.sent_at < original_received


# --- Private review stays private ----------------------------------------------


def test_forwarded_copy_stays_in_private_review(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    candidate_id, _ = deliver_candidate(service, "forwarded-copy.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "private_review"
    assert review["reason"] == "forwarded_copy"
    assert review["case_id"] is None
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    service.decide(staged["proposal_id"], "apply",
                   expected_revision=proposal["review_revision"],
                   operation_id="op_cs04_fwd_5", actor_id=ACTOR)
    assert cases_in(vault) == []
    assert activities_in(vault) == []


def test_spoofed_reference_does_not_false_attach(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    seed_source_artifact(vault, "src_spoof_target", thread_ref="cs04_thread_spoof_target",
                         object_id="msg_spoof_target", sent_at="2026-12-09T09:00:00+00:00",
                         subject="Southbay billing", sender="sam@other.example.test")
    seed_resolved_case(vault, case_id="case_spoof_target", artifact_id="src_spoof_target",
                       account_id="acct-southbay")
    spoofed = load_snapshot(vault).documents["case_spoof_target"]

    candidate_id, _ = deliver_candidate(service, "spoofed-reference.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "private_review"
    assert review["reason"] == "account_conflict"
    assert review["case_id"] is None
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    service.decide(staged["proposal_id"], "apply",
                   expected_revision=proposal["review_revision"],
                   operation_id="op_cs04_spoof_6", actor_id=ACTOR)
    assert len(cases_in(vault)) == 1
    assert load_snapshot(vault).documents["case_spoof_target"].revision == spoofed.revision


def test_unknown_reporter_stays_in_private_review(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    candidate_id, _ = deliver_candidate(service, "new-request.json",
                                        sender="Ghost User <ghost@unknown.example.test>")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "private_review"
    assert review["reason"] == "unknown_reporter"


def test_identical_subject_across_accounts_does_not_cross_attach(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    open_case_via(service, vault, "new-request.json", operation_id="op_cs04_open_7")
    northwind_case = cases_in(vault)[0]
    original_revision = northwind_case.revision

    candidate_id, _ = deliver_candidate(service, "identical-subject.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    # Subject similarity alone never links; the sender's own Account takes the new case.
    assert review["status"] == "open_case"
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    service.decide(staged["proposal_id"], "apply",
                   expected_revision=proposal["review_revision"],
                   operation_id="op_cs04_same_subject_7", actor_id=ACTOR)
    cases = cases_in(vault)
    assert len(cases) == 2
    accounts = sorted(case.record.account_id for case in cases)
    assert accounts == ["acct-northwind", "acct-southbay"]
    assert load_snapshot(vault).documents[northwind_case.id].revision == original_revision


def test_cross_account_reply_in_claimed_thread_stays_private(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    open_case_via(service, vault, "new-request.json", operation_id="op_cs04_open_8")
    case = cases_in(vault)[0]

    candidate_id, _ = deliver_candidate(service, "cross-account-same-thread.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "private_review"
    assert review["reason"] == "account_conflict"
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    service.decide(staged["proposal_id"], "apply",
                   expected_revision=proposal["review_revision"],
                   operation_id="op_cs04_xacct_8", actor_id=ACTOR)
    assert len(cases_in(vault)) == 1
    assert activities_in(vault) == []
    assert load_snapshot(vault).documents[case.id].revision == case.revision


def test_one_message_two_requests_opens_one_case(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    candidate_id, _ = deliver_candidate(service, "two-requests.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "open_case"
    assert review["multiple_requests"] is True
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    service.decide(staged["proposal_id"], "apply",
                   expected_revision=proposal["review_revision"],
                   operation_id="op_cs04_two_9", actor_id=ACTOR)
    cases = cases_in(vault)
    assert len(cases) == 1
    claims = [case.record.primary_source_id for case in cases]
    assert len(set(claims)) == 1
    assert "secondary reference" in cases[0].body


# --- Receipts and specialist routing -------------------------------------------


def test_automatic_receipt_never_becomes_first_response(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    candidate_id, _ = deliver_candidate(service, "auto-receipt.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "no_case_effect"
    assert review["receipt_only"] is True
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    result = service.decide(staged["proposal_id"], "apply",
                            expected_revision=proposal["review_revision"],
                            operation_id="op_cs04_receipt_10", actor_id=ACTOR)
    assert result["status"] == "source_published"
    assert cases_in(vault) == []
    kinds = [event.record.event_kind for event in events_in(vault)]
    assert "acknowledged" not in kinds and "substantive_contact" not in kinds


def test_specialist_escalation_records_reference_without_sending(tmp_path):
    service, vault, _, _, fake_cases = setup(tmp_path)
    candidate_id, _ = deliver_candidate(service, "specialist-privacy.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "open_case"
    assert review["specialist_category"] == "privacy"
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)

    with pytest.raises(SupportFailure) as exc:
        service.decide(staged["proposal_id"], "apply",
                       expected_revision=proposal["review_revision"],
                       operation_id="op_cs04_privacy_11", actor_id=ACTOR)
    assert exc.value.code == "specialist_reference_required"

    result = service.decide(staged["proposal_id"], "apply",
                            expected_revision=proposal["review_revision"],
                            operation_id="op_cs04_privacy_11", actor_id=ACTOR,
                            specialist_reference="ESC-REF-778")
    assert result["status"] == "source_published"
    cases = cases_in(vault)
    assert len(cases) == 1
    links = cases[0].record.external_links
    assert [link.model_dump() for link in links] == [
        {"namespace": "privacy-desk", "kind": "external_helpdesk_case",
         "external_id": "ESC-REF-778"}]
    assert "escalated" in cases[0].body.lower()


# --- Reopen and request-for-information close ----------------------------------


def test_reply_on_resolved_case_proposes_reopen(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    seed_source_artifact(vault, "src_reopen_seed", thread_ref="cs04_thread_reopen",
                         object_id="msg_reopen_seed", sent_at="2026-12-09T09:00:00+00:00",
                         subject="Billing portal issue", sender="dana@example.test")
    seed_resolved_case(vault, case_id="case_reopen_seed", artifact_id="src_reopen_seed")
    resolved = load_snapshot(vault).documents["case_reopen_seed"]

    candidate_id, _ = deliver_candidate(service, "reopen-reply.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "reopen"
    assert review["case_id"] == "case_reopen_seed"
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    service.decide(staged["proposal_id"], "apply",
                   expected_revision=proposal["review_revision"],
                   operation_id="op_cs04_reopen_12", actor_id=ACTOR)
    reopened = load_snapshot(vault).documents["case_reopen_seed"]
    assert reopened.record.status == "new"
    assert reopened.record.received_at == resolved.record.received_at
    events = events_in(vault, "case_reopen_seed")
    assert sorted(event.record.sequence for event in events) == [1, 2, 3, 4]
    latest = max(events, key=lambda event: event.record.sequence)
    assert latest.record.event_kind == "reopening"


def test_rfi_close_requires_reviewer_evidence_confirmation(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    seed_source_artifact(vault, "src_rfi_seed", thread_ref="cs04_thread_rfi",
                         object_id="msg_rfi_seed", sent_at="2026-12-10T09:00:00+00:00",
                         subject="Export log request", sender="dana@example.test")
    seed_waiting_case(vault, case_id="case_rfi_seed", artifact_id="src_rfi_seed")

    candidate_id, _ = deliver_candidate(service, "rfi-reply.json")
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "close_request_for_information"
    assert review["case_id"] == "case_rfi_seed"

    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    result = service.decide(staged["proposal_id"], "apply",
                            expected_revision=proposal["review_revision"],
                            operation_id="op_cs04_rfi_13", actor_id=ACTOR)
    assert result["status"] == "source_published"
    assert result["note"]["request_for_information_pending_confirmation"] is True
    case = load_snapshot(vault).documents["case_rfi_seed"]
    assert case.record.status == "waiting_customer"  # not closed without confirmation

    # Follow-up after source publication: confirm the relevant evidence, then close.
    restaged = service.stage(candidate_id, actor_id=ACTOR)
    assert restaged["proposal_id"] == staged["proposal_id"]
    followup = service.decide(staged["proposal_id"], "apply",
                              expected_revision=proposal["review_revision"],
                              operation_id="op_cs04_rfi_14", actor_id=ACTOR,
                              confirm_request_for_information=True)
    assert followup["status"] == "source_published"
    assert followup["case_operations"][0]["command"] == "resolve"
    case = load_snapshot(vault).documents["case_rfi_seed"]
    assert case.record.status == "resolved"
    assert case.record.resolution_reason_code == "request_for_information_answered"


# --- Stale, source-only, refusal, redaction, cross-vault ------------------------


def test_stale_case_requires_fresh_review_and_preserves_case(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    open_case_via(service, vault, "new-request.json", operation_id="op_cs04_open_15")
    case = cases_in(vault)[0]

    candidate_id, _ = deliver_candidate(service, "reply-same-thread.json")
    staged = service.stage(candidate_id, actor_id=ACTOR)

    # An external edit moves the target case to a new revision after staging.
    apply_batch(vault, [{"operation": "update", "record_id": case.id,
                         "expected_revision": case.revision,
                         "field_changes": {"title": "Renamed by the operator"}}],
                actor_id=ACTOR, operation_id="op_cs04_external_edit_15",
                expected_snapshot=load_snapshot(vault).fingerprint)

    with pytest.raises(SupportFailure) as exc:
        service.decide(staged["proposal_id"], "apply",
                       expected_revision=staged["review_revision"],
                       operation_id="op_cs04_stale_15", actor_id=ACTOR)
    assert exc.value.code == "stale_review"
    accepted = load_snapshot(vault).documents[case.id]
    assert accepted.record.title == "Renamed by the operator"  # accepted case preserved
    assert len(cases_in(vault)) == 1

    # A fresh review picks up the new revision and applies cleanly.
    review = service.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "attach_reply"
    assert review["case_revision"] == accepted.revision
    restaged = service.stage(candidate_id, actor_id=ACTOR)
    fresh = service.triage.private_review(restaged["proposal_id"], actor_id=ACTOR)
    service.decide(restaged["proposal_id"], "apply",
                   expected_revision=fresh["review_revision"],
                   operation_id="op_cs04_fresh_15", actor_id=ACTOR)
    assert len(cases_in(vault)) == 1


def test_source_only_approval_stays_resumable(tmp_path):
    service, vault, store, _, _ = setup(tmp_path)
    candidate_id, _ = deliver_candidate(service, "auto-receipt.json")
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    result = service.decide(staged["proposal_id"], "apply",
                            expected_revision=proposal["review_revision"],
                            operation_id="op_cs04_source_only_16", actor_id=ACTOR)
    assert result["status"] == "source_published"
    queue = service.intake.review_queue()
    assert len(queue) == 1 and queue[0]["status"] == "source_published"
    # The source stays published and the candidate remains reviewable for follow-up.
    assert cases_in(vault) == []
    evidence_files = list((tmp_path / "evidence").glob("*.evx"))
    assert evidence_files  # restricted evidence retained until its original expiry
    followup_review = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    assert followup_review is not None
    assert followup_review["status"] == "source_published"
    assert followup_review["source_published"] is True
    # Restaging the same candidate keeps the same proposal and stays resumable.
    restaged = service.stage(candidate_id, actor_id=ACTOR)
    assert restaged["proposal_id"] == staged["proposal_id"]


def test_provider_refusal_stops_the_flow(tmp_path):
    service, vault, store, _, _ = setup(tmp_path)
    with pytest.raises(IntakeFailure) as exc:
        poll_deliver(service, ["new-request.json"],
                     fail=AuthorizationError("grant revoked"))
    assert exc.value.code == "unauthorized"
    with service.intake._connect() as db:
        row = db.execute("SELECT authorized,checkpoint,health FROM connections WHERE id=?",
                         (CONNECTION,)).fetchone()
    assert row["authorized"] == 0
    assert row["checkpoint"] is None
    assert not list((tmp_path / "evidence").glob("*.evx"))
    # A refused connection cannot poll again without operator reauthorization.
    with pytest.raises(IntakeFailure) as exc:
        poll_deliver(service, ["new-request.json"])
    assert exc.value.code in {"unauthorized", "poll_lease_busy"}


def test_cursor_never_advances_past_uncaptured_evidence(tmp_path, monkeypatch):
    service, vault, store, _, _ = setup(tmp_path)
    original = service.intake.accept_batch

    def fail_once(*args, **kwargs):
        raise IntakeFailure("injected_failure", "page acceptance interrupted")

    monkeypatch.setattr(service.intake, "accept_batch", fail_once)
    with pytest.raises(IntakeFailure):
        poll_deliver(service, ["new-request.json"])
    row = service.intake._connection(CONNECTION)
    assert row["checkpoint"] is None  # no cursor advance
    assert service.intake.review_queue() == []  # no queued job
    # Durable capture already happened: the evidence file exists outside the vault.
    assert len(list((tmp_path / "evidence").glob("*.evx"))) == 1

    monkeypatch.setattr(service.intake, "accept_batch", original)
    poll_deliver(service, ["new-request.json"])
    row = service.intake._connection(CONNECTION)
    assert row["checkpoint"] is not None
    assert len(service.intake.review_queue()) == 1


def test_restart_after_batch_acceptance_before_finalization(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    poll_deliver(service, ["new-request.json"])
    assert service.intake.review_queue()  # accepted durably, not finalized

    # Simulate a runner restart: reopen every service over the same state.
    restarted = SupportIntakeService(
        vault, binding=service.binding, case_operations=FakeCaseOperations(vault),
        intake_state_path=tmp_path / "state" / "intake.sqlite3",
        triage_state_path=tmp_path / "state" / "triage.sqlite3",
        evidence_store=service._store(), clock=lambda: NOW,
    )
    candidate_id = restarted.intake.review_queue()[0]["candidate_id"]
    review = restarted.review(candidate_id, actor_id=ACTOR)
    assert review["status"] == "open_case"
    staged = restarted.stage(candidate_id, actor_id=ACTOR)
    proposal = restarted.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    restarted.decide(staged["proposal_id"], "apply",
                     expected_revision=proposal["review_revision"],
                     operation_id="op_cs04_restart_17", actor_id=ACTOR)
    assert len(cases_in(vault)) == 1
    assert len(events_in(vault)) == 1


def test_redaction_of_filenames_and_summaries(tmp_path):
    service, vault, store, _, _ = setup(tmp_path)
    candidate_id, _ = deliver_candidate(service, "redaction-canary.json")
    staged = service.stage(candidate_id, actor_id=ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=ACTOR)
    service.decide(staged["proposal_id"], "apply",
                   expected_revision=proposal["review_revision"],
                   operation_id="op_cs04_redaction_18", actor_id=ACTOR)
    markdown = "".join(path.read_text(errors="ignore")
                       for path in vault.root.rglob("*.md"))
    assert "CONFIDENTIAL_FILENAME_CANARY.xlsx" not in markdown
    assert "CONFIDENTIAL_SUMMARY_CANARY" not in markdown
    queue_text = json.dumps(service.intake.review_queue(), default=str)
    status_text = json.dumps(service.intake.status(), default=str)
    assert "CONFIDENTIAL" not in queue_text and "CONFIDENTIAL" not in status_text
    # The raw evidence remains available only through the encrypted store.
    assert len(list((tmp_path / "evidence").glob("*.evx"))) >= 1


def test_cross_vault_denial(tmp_path):
    vault_a = initialize_vault(tmp_path / "a", "vault_cs04_a")
    vault_b = initialize_vault(tmp_path / "b", "vault_cs04_b")
    binding = make_binding(vault_a.vault_id)
    with pytest.raises(SupportBindingError) as exc:
        SupportIntakeService(vault_b, binding=binding,
                             case_operations=FakeCaseOperations(vault_b),
                             intake_state_path=tmp_path / "b-intake.sqlite3")
    assert exc.value.code == "vault_scope"

    # Restricted evidence cannot be read with another vault's key.
    store = EvidenceStore(tmp_path / "ev", FixedKey(b"a" * 32))
    stored = store.put(EvidenceCapture(vault_a.vault_id, CONNECTION, "msg_x", "r1",
                                       "CANARY", "present"))
    with pytest.raises(EvidenceError):
        store.read(reference=stored["reference"], revision=stored["revision"],
                   vault_id=vault_b.vault_id, connection_id=CONNECTION,
                   actor_id=ACTOR, allowed_actor_id=ACTOR)


def test_evidence_expiry_requires_fresh_review(tmp_path):
    service, vault, store, _, _ = setup(tmp_path)
    open_case_via(service, vault, "new-request.json", operation_id="op_cs04_open_19")
    candidate_id, _ = deliver_candidate(service, "reply-same-thread.json")
    staged = service.stage(candidate_id, actor_id=ACTOR)

    # Advance past the retention window: the restricted evidence expires.
    store.clock = lambda: NOW + timedelta(days=31)
    with pytest.raises(SupportFailure) as exc:
        service.review(candidate_id, actor_id=ACTOR)
    assert exc.value.code == "evidence_expired"
    with pytest.raises(VaultFailure) as exc:
        service.decide(staged["proposal_id"], "apply",
                       expected_revision=staged["review_revision"],
                       operation_id="op_cs04_expired_19", actor_id=ACTOR)
    assert exc.value.code == "stale_revision"
    assert len(cases_in(vault)) == 1  # accepted case preserved


def test_actor_and_audience_authorization(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    candidate_id, _ = deliver_candidate(service, "new-request.json")
    with pytest.raises(SupportFailure) as exc:
        service.stage(candidate_id, actor_id="local:other-operator")
    assert exc.value.code == "forbidden"
    staged = service.stage(candidate_id, actor_id=ACTOR)
    with pytest.raises(SupportFailure) as exc:
        service.decide(staged["proposal_id"], "apply",
                       expected_revision=staged["review_revision"],
                       operation_id="op_cs04_actor_20", actor_id="local:other-operator")
    assert exc.value.code == "forbidden"
    # A confirmed audience keeps the actor bound to the policy.
    policy = service.intake.configured_connection(CONNECTION)[1]
    assert policy.capture_review_evidence and policy.actor_id == ACTOR
    assert policy.confirm_audience


def test_dismissal_leaves_no_case_effects(tmp_path):
    service, vault, _, _, _ = setup(tmp_path)
    candidate_id, _ = deliver_candidate(service, "new-request.json")
    staged = service.stage(candidate_id, actor_id=ACTOR)
    result = service.decide(staged["proposal_id"], "dismiss",
                            expected_revision=staged["review_revision"],
                            operation_id="op_cs04_dismiss_21", actor_id=ACTOR)
    assert result["status"] == "dismissed"
    assert cases_in(vault) == []
    assert service.intake.review_queue() == []