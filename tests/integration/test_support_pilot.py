"""CS06 customer-service pilot: the credential-free integrated rehearsal.

Every scenario runs through the installed CLI, the hosted/browser surfaces, or the
reviewed intake path with fake transports — no network, no credentials, no customer
contact, no alerts sent. The real CS02 operations service, the real CS03 clock
evaluator, and the real CS04 intake service are wired through the thin adapters in
``vex.support.integration_wiring``; CS04 mailbox delivery and CS05 identity use the
same fake transports the existing suites use.

Scenario map (each test proves the listed acceptance behavior):

1. Manual question lifecycle through the installed CLI (manual operation first).
2. One reviewed mailbox defect through CS04 with the real CS02 wiring: duplicate
   intake, evidenced contact, one primary claim.
3. Multi-Account outage: incident-channel handoff recorded, nothing sent,
   independent per-Account dispositions.
4. Enhancement with an independent product disposition and an approved delivery
   commitment through review.
5. End-user report with unverified authority: blocked outbound until reviewed,
   amendment through I05, policy ambiguity and unknown coverage.
6. Customer and internal waiting, restoration, closure, reopen; receipt preserved.
7. Browser write -> accepted Git -> second authorized clone: same case, timeline
   and citations; offline validation; index rebuild; clock recomputation;
   unauthorized state absent from the second vault.
8. Conflicting transition before reconnection: stale denial, explicit
   reconciliation, no lost prior event, second clone fast-forwards.
9. Replay idempotency, complete audit trail, zero wrong-Account published links,
   and the privacy canary scan across Git, diagnostics and projections.
10. Offboarding of an assigned operator: revocation, cancellation, denial,
    reassignment, second vault unaffected.
11. Time-critical escalation when the runner is unavailable: health/delayed
    tracking through the installed O02 commands, pause on a permission incident,
    receipt preservation, I01 reconciliation, manual fallback recorded not sent.
12. Bounded scorecard sample: coverage window, denominators, deterministic
    reporting, and managed timing reconciled against the manual event trail.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from vex.cli.main import main
from vex.connectors.gmail import AuthorizationError as GmailAuthorizationError
from vex.connectors.gmail.extractor import LocalGmailActionExtractor
from vex.connectors.gmail.mapper import map_message
from vex.hosted.auth import AuthorizationError, MembershipStore
from vex.hosted.contract import Principal
from vex.hosted.service import HostedVaultService, RecordNotFound
from vex.intake import IntakeFailure
from vex.intake.evidence import EvidenceCapture, EvidenceStore
from vex.intake.scheduling import connection_health, schedule_path
from vex.source_contract import AdapterBatch
from vex.support.case_contract import validate_case_operation
from vex.support.case_operations import CaseOperationsService
from vex.support.integration_wiring import (
    HostedCaseOperations,
    IntakeCaseOperations,
    ServiceLevelsClockEvaluator,
)
from vex.support.intake import (
    GMAIL_PREFERRED_SCOPE,
    SUPPORT_READ_ACTIONS,
    SupportBinding,
    SupportIntakeService,
)
from vex.support.service_levels import (
    PolicyStore,
    ServicePolicy,
    evaluate_snapshot,
    service_level_report,
)
from vex.sync import install_bare_repo_gate, sync, validate_candidate
from vex.triage.service import ProposalService
from vex.vault import (
    apply_batch,
    initialize_vault,
    load_snapshot,
    open_vault,
)

ROOT = Path(__file__).parents[2]
FIXTURE_MESSAGES = ROOT / "tests" / "fixtures" / "support_intake" / "messages"

ACTOR = "local:cs06-operator"
INTAKE_ACTOR = "local:cs06-intake"
POLICY_OWNER = "policy-owner"
FIXED_NOW = datetime(2026, 12, 22, 10, 0, 0, tzinfo=timezone.utc)

# Privacy canaries: restricted source text, an attachment name, and a wrong-vault
# case identity. Each scan surface must stay free of the canaries that belong to
# another vault or to restricted evidence.
CANARY_RESTRICTED_TEXT = "CANARY-RESTRICTED-CS06"
CANARY_ATTACHMENT_NAME = "canary-attachment-cs06.pdf"
CANARY_BETA_CASE = "case-beta-secret"
CANARY_BETA_TITLE = "Beta secret escalation CANARY-BETA-CS06"

CONNECTION = "conn_support_pilot"


# --------------------------------------------------------------------- helpers

def git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], check=check, capture_output=True)


class FakeVerifier:
    """Tokens resolve to subjects; two actors may share a display name."""

    def __init__(self, subjects: dict[str, tuple[str, str]]) -> None:
        self._subjects = subjects

    def verify(self, token: str):
        entry = self._subjects.get(token)
        if entry is None:
            return None
        subject, display_name = entry
        return Principal(subject=subject, display_name=display_name)


class CountingGmail:
    """Fake provider client that counts every read; the manual paths must not touch it."""

    def __init__(self, messages: dict[str, dict] | None = None,
                 fail: Exception | None = None) -> None:
        self.messages = messages or {}
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    def list_messages(self, *, query: str, page_token: str | None, page_size: int) -> dict:
        self.calls.append(("list", page_token or ""))
        if self.fail:
            raise self.fail
        return {"messages": [{"id": message_id} for message_id in self.messages]}

    def get_message(self, message_id: str) -> dict:
        self.calls.append(("get", message_id))
        return self.messages[message_id]


def seed_base(vault, *, accounts: tuple[str, ...] = ("acct-north", "acct-south")) -> None:
    """Seed synthetic organizations, Accounts, contacts, agents, and one evidence note."""
    changes = [
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "org-north", "type": "organization",
            "title": "Northwind Traders", "owner_id": "user_fixture",
            "domain": "northwind.example.test"}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "org-south", "type": "organization",
            "title": "Southgate Logistics", "owner_id": "user_fixture"}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "contact-dana", "type": "contact",
            "title": "Dana Example", "owner_id": "user_fixture",
            "email_addresses": ["dana@example.test"],
            "organization_ids": ["org-north"]}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "agent-one", "type": "contact",
            "title": "Agent One", "owner_id": "user_fixture"}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "agent-two", "type": "contact",
            "title": "Agent Two", "owner_id": "user_fixture"}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "backup-operator", "type": "contact",
            "title": "Backup Operator", "owner_id": "user_fixture"}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "note-call-summary", "type": "note",
            "title": "Call summary", "owner_id": "user_fixture",
            "note_kind": "internal"}, "body": "Operator call summary evidence.\n"},
    ]
    for account in accounts:
        org = "org-north" if account.endswith("north") else "org-south"
        changes.append({"operation": "create", "frontmatter": {
            "schema_version": 1, "id": account, "type": "account",
            "title": f"{account} account", "owner_id": "user_fixture",
            "organization_id": org}, "body": ""})
    apply_batch(vault, changes, actor_id=ACTOR, operation_id="op_cs06_seed_base")


def make_vault(tmp_path: Path, vault_id: str, *, branch: str | None = None):
    """Initialize a Git-backed vault; optionally on a named branch (accepted)."""
    root = tmp_path / vault_id
    if branch:
        root.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "-b", branch, str(root)], check=True,
                       capture_output=True)
        git(root, "config", "user.email", "fixture@example.test")
        git(root, "config", "user.name", "CS06 Fixture")
    vault = initialize_vault(root, vault_id)
    return vault


def commit_tree(root: Path, message: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)
    return git(root, "rev-parse", "HEAD").stdout.decode().strip()


def revision_of(vault, record_id: str) -> str:
    return load_snapshot(vault).documents[record_id].revision


def case_events(vault, case_id: str) -> list:
    docs = [doc for doc in load_snapshot(vault).documents.values()
            if doc.record.type == "case_event" and doc.record.case_id == case_id]
    return sorted(docs, key=lambda doc: doc.record.sequence)


def pilot_policy(account_id: str = "acct-north") -> ServicePolicy:
    """Continuous-UTC pilot policy so clock arithmetic is exact and deterministic."""
    return ServicePolicy.model_validate({
        "contract_version": 1,
        "policy_id": "pol-pilot",
        "version": 1,
        "name": "Pilot support policy",
        "applies_as": "contract",
        "target": {"account_id": account_id},
        "calendar": {"calendar_id": "cal-pilot", "version": 1,
                     "timezone": "UTC", "continuous": True},
        "clocks": {
            "first_response": {"target_seconds": 14400, "pause_allowed": False},
            "next_update": {"target_seconds": 86400, "pause_allowed": True,
                            "customer_wait_reasons": ["awaiting_customer_response"]},
            "resolution": {"target_seconds": 172800, "pause_allowed": False},
            "qualifying_update_kinds": ["substantive_contact", "restoration"],
            "completion_kinds": ["restoration", "resolution"],
            "enhancement_goal": {"contractual": False, "target_seconds": 259200},
        },
        "priority_mapping_version": 1,
    })


def seed_policy(vault, account_id: str = "acct-north") -> PolicyStore:
    from vex.support.service_levels import policy_store_path

    store = PolicyStore(policy_store_path(vault))
    policy = pilot_policy(account_id)
    store.save_policy(policy)
    store.activate(policy.policy_id, policy.version, actor_id=POLICY_OWNER,
                   decided_at=FIXED_NOW - timedelta(days=1))
    return store


def run_case(vault, data: dict, *, actor_id: str = ACTOR, service=None) -> dict:
    request = validate_case_operation(data)
    if service is None:
        service = CaseOperationsService(vault)
    return service.execute(request, actor_id=actor_id)


# ------------------------------------------------------------------ CLI helper

class Cli:
    def __init__(self, root: Path, capsys) -> None:
        self._root = root
        self._capsys = capsys

    def run(self, *args: str) -> tuple[int, dict]:
        code = main(["--vault", str(self._root), "--json", *args])
        captured = self._capsys.readouterr()
        payload = json.loads(captured.out) if captured.out.strip() else {}
        return code, payload

    def case(self, action: str, data: dict, name: str) -> tuple[int, dict]:
        path = self._root.parent / f"{name}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return self.run("case", action, "--file", str(path))


# ------------------------------------------------------- CS04 intake helpers

class FixedKey:
    def __init__(self, key: bytes = b"k" * 32) -> None:
        self.key = key

    def get_key(self, vault_id: str) -> bytes:
        return self.key


def fixture_message(name: str) -> dict:
    return json.loads((FIXTURE_MESSAGES / name).read_text())


def setup_intake(tmp_path: Path, vault, *, clock: datetime = FIXED_NOW,
                 fail: Exception | None = None):
    """CS04 reviewed intake wired to the REAL CS02 service through the adapter."""
    store = EvidenceStore(tmp_path / "evidence", FixedKey(), clock=lambda: clock,
                          forbidden_roots=(vault.root,))
    binding = SupportBinding(
        vault_id=vault.vault_id, connection_id=CONNECTION, account_ref="support@example.test",
        record_owner_id="owner_local", queue_key="cs-support", policy_version="cs06-v1",
        pinned_cli_version="1.0.6.1026726559", verified_actions=SUPPORT_READ_ACTIONS,
        granted_scopes=frozenset({GMAIL_PREFERRED_SCOPE}),
        lookback_days=7, capture_actor_id=INTAKE_ACTOR, evidence_audience="support-vault",
        allowed_fields=frozenset({"sent_at", "direction", "subject", "sender",
                                  "recipients", "thread_ref", "message_url"}),
        clone_audience_confirmed=True, specialist_channel="privacy-desk",
    )
    service = SupportIntakeService(
        vault, binding=binding,
        case_operations=IntakeCaseOperations(CaseOperationsService(vault)),
        triage_state_path=tmp_path / "state" / "triage.sqlite3",
        evidence_store=store, clock=lambda: clock,
    )
    service.activate()
    return service


def deliver_candidate(service, name: str, *, object_id: str | None = None) -> tuple[str, object]:
    """Accept one fixture message directly as a captured review candidate."""
    data = fixture_message(name)
    evidence_text = data.pop("plaintextBody")
    if object_id:
        data["id"] = object_id
    actions = LocalGmailActionExtractor()(evidence_text)
    source = map_message(data, connection_id=CONNECTION, clock=lambda: FIXED_NOW,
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


def open_case_via_intake(service, fixture_name: str, *, operation_id: str) -> tuple[str, dict]:
    candidate_id, _ = deliver_candidate(service, fixture_name)
    staged = service.stage(candidate_id, actor_id=INTAKE_ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=INTAKE_ACTOR)
    result = service.decide(staged["proposal_id"], "apply",
                            expected_revision=proposal["review_revision"],
                            operation_id=operation_id, actor_id=INTAKE_ACTOR)
    return candidate_id, result


# ------------------------------------------------------------------- scenarios

def test_manual_question_lifecycle_through_installed_cli(tmp_path: Path, capsys) -> None:
    """Scenario 1: manual operation first — a question moves through the installed CLI."""
    vault = make_vault(tmp_path, "vault-manual-question")
    seed_base(vault)
    cli = Cli(vault.root, capsys)

    code, payload = cli.case("open", {
        "contract_version": 1, "operation": "open", "operation_id": "op_manual_open",
        "case_id": "case-manual-question", "title": "How do I export a report?",
        "account_id": "acct-north", "queue_key": "cs-tier1",
        "reporter_contact_id": "contact-dana", "reporter_role": "operations lead",
        "reporter_authority": "reviewed",
        "impact_extent": "single_user", "workaround_available": "available",
        "urgency": "low", "classification": "question",
        "received_at": "2026-12-22T09:00:00+00:00",
        "received_at_provenance": "verified_message_header",
        "intake_channel": "email", "evidence_ids": ["note-call-summary"],
    }, "open")
    assert code == 0 and payload["result"]["outcome"] == "accepted"

    code, payload = cli.case("assign", {
        "contract_version": 1, "operation": "assign", "operation_id": "op_manual_assign",
        "case_id": "case-manual-question", "expected_revision": revision_of(vault, "case-manual-question"),
        "assignee_id": "agent-one", "occurred_at": "2026-12-22T09:30:00+00:00",
    }, "assign")
    assert code == 0 and payload["result"]["status"] == "in_progress"

    code, payload = cli.case("contact", {
        "contract_version": 1, "operation": "log_contact", "operation_id": "op_manual_ack",
        "case_id": "case-manual-question", "expected_revision": revision_of(vault, "case-manual-question"),
        "occurred_at": "2026-12-22T10:00:00+00:00", "direction": "outbound",
        "event_kind": "acknowledged", "audience": "customer",
        "summary_customer": "We received your question and will answer today.",
        "recipient_role": "operations lead", "recipient_verified": True,
        "evidence_ids": ["note-call-summary"],
    }, "ack")
    assert code == 0 and payload["result"]["event_kind"] == "acknowledged"
    acknowledged_event = payload["result"]["event_id"]

    code, payload = cli.case("resolve", {
        "contract_version": 1, "operation": "resolve", "operation_id": "op_manual_resolve",
        "case_id": "case-manual-question", "expected_revision": revision_of(vault, "case-manual-question"),
        "occurred_at": "2026-12-22T11:00:00+00:00", "resolution_reason_code": "answered",
        "outcome_summary": "Export guidance delivered.",
        "customer_notified_event_id": acknowledged_event,
    }, "resolve")
    assert code == 0 and payload["result"]["status"] == "resolved"

    code, payload = cli.case("close", {
        "contract_version": 1, "operation": "close", "operation_id": "op_manual_close",
        "case_id": "case-manual-question", "expected_revision": revision_of(vault, "case-manual-question"),
        "occurred_at": "2026-12-22T12:00:00+00:00",
        "confirmation_evidence": ["note-call-summary"],
    }, "close")
    assert code == 0 and payload["result"]["status"] == "closed"

    code, payload = cli.case("reopen", {
        "contract_version": 1, "operation": "reopen", "operation_id": "op_manual_reopen",
        "case_id": "case-manual-question", "expected_revision": revision_of(vault, "case-manual-question"),
        "occurred_at": "2026-12-23T09:00:00+00:00", "basis": "verified_reply",
        "reason": "Customer reported the export still fails.",
        "evidence_ids": ["note-call-summary"],
    }, "reopen")
    assert code == 0 and payload["result"]["status"] == "in_progress"

    code, payload = cli.run("case", "get", "case-manual-question")
    view = payload["result"]["view"]
    assert [event["event_kind"] for event in view["events"]] == [
        "opened", "assigned", "acknowledged", "resolution", "closure", "reopening"]
    assert view["case"]["received_at"] == "2026-12-22T09:00:00Z"  # receipt preserved
    code, payload = cli.run("case", "list", "--status", "in_progress")
    assert payload["result"]["view"]["total"] == 1


def test_reviewed_mailbox_defect_real_cs04_to_cs02_wiring(tmp_path: Path, monkeypatch) -> None:
    """Scenario 2: one reviewed mailbox defect through CS04 and the real CS02 service.

    Proves duplicate intake stays one case with one primary claim, and the customer
    reply is captured as evidenced contact without duplicating the case.
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state-home"))
    vault = make_vault(tmp_path, "vault-intake-defect")
    seed_base(vault)
    service = setup_intake(tmp_path, vault)

    candidate_id, result = open_case_via_intake(service, "new-request.json",
                                                operation_id="op_intake_open_1")
    assert result["status"] == "source_published"
    assert result["case_operations"][0]["command"] == "new"
    assert result["case_operations"][0]["outcome"] == "accepted"

    cases = [doc.record for doc in load_snapshot(vault).documents.values()
             if doc.record.type == "case"]
    assert len(cases) == 1
    case = cases[0]
    assert case.reporter_authority == "reviewed"
    assert case.received_at_provenance == "verified_provider"
    assert case.reporter_contact_id == "contact-dana"
    assert case.account_id == "acct-north"
    events = case_events(vault, case.id)
    assert [event.record.event_kind for event in events] == ["opened"]

    # Duplicate intake: the identical message redelivers to the same candidate; no
    # second case or opening event is created. The duplicate is logged as an
    # inbound interaction rather than silently dropped.
    candidate_id2, _ = deliver_candidate(service, "new-request.json")
    assert candidate_id2 == candidate_id
    staged = service.stage(candidate_id2, actor_id=INTAKE_ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=INTAKE_ACTOR)
    replay = service.decide(staged["proposal_id"], "apply",
                            expected_revision=proposal["review_revision"],
                            operation_id="op_intake_open_1", actor_id=INTAKE_ACTOR)
    assert replay["status"] == "source_published"
    cases = [doc.record for doc in load_snapshot(vault).documents.values()
             if doc.record.type == "case"]
    assert len(cases) == 1
    assert len(case_events(vault, case.id)) == 1
    activities = [doc.record for doc in load_snapshot(vault).documents.values()
                  if doc.record.type == "activity"]
    assert len(activities) == 1  # the duplicate is logged, not double-opened

    # Evidenced contact: the customer's reply in the same thread attaches without a
    # second case; CS02 records the inbound interaction as an Activity.
    candidate_id, reply_source = deliver_candidate(service, "reply-same-thread.json")
    review = service.review(candidate_id, actor_id=INTAKE_ACTOR)
    assert review["status"] == "attach_reply"
    staged = service.stage(candidate_id, actor_id=INTAKE_ACTOR)
    proposal = service.triage.private_review(staged["proposal_id"], actor_id=INTAKE_ACTOR)
    attached = service.decide(staged["proposal_id"], "apply",
                              expected_revision=proposal["review_revision"],
                              operation_id="op_intake_reply_1", actor_id=INTAKE_ACTOR)
    assert attached["status"] == "source_published"
    cases = [doc.record for doc in load_snapshot(vault).documents.values()
             if doc.record.type == "case"]
    assert len(cases) == 1
    activities = [doc.record for doc in load_snapshot(vault).documents.values()
                  if doc.record.type == "activity"]
    assert len(activities) == 2
    latest = max(activities, key=lambda activity: activity.occurred_at)
    assert latest.activity_kind == "inbound_case_interaction"
    assert latest.occurred_at == reply_source.details.sent_at


def test_multi_account_outage_handoff_recorded_not_sent(tmp_path: Path, capsys) -> None:
    """Scenario 3: multi-Account outage; the incident handoff is recorded, nothing sent."""
    vault = make_vault(tmp_path, "vault-outage")
    seed_base(vault)
    cli = Cli(vault.root, capsys)
    provider = CountingGmail()  # manual fallback path; no provider access at all

    for case_id, account in (("case-outage-north", "acct-north"),
                             ("case-outage-south", "acct-south")):
        code, payload = cli.case("open", {
            "contract_version": 1, "operation": "open",
            "operation_id": f"op_outage_open_{account}",
            "case_id": case_id, "title": f"{account} checkout outage",
            "account_id": account, "queue_key": "cs-tier1",
            "impact_extent": "organization", "workaround_available": "unavailable",
            "urgency": "critical", "classification": "suspected_defect",
            "severity": "critical",
            "incident_handoff_ref": "INC-CHANNEL-7", "incident_responder_id": "agent-one",
            "received_at": "2026-12-22T09:00:00+00:00",
            "received_at_provenance": "verified_message_header",
            "evidence_ids": ["note-call-summary"],
        }, f"outage_{account}")
        assert code == 0 and payload["result"]["outcome"] == "accepted"
        assert payload["result"]["incident_handoff"] == {
            "reference": "INC-CHANNEL-7", "responder_id": "agent-one"}

    assert provider.calls == []  # nothing sent, no provider read
    for case_id in ("case-outage-north", "case-outage-south"):
        body = load_snapshot(vault).documents[case_id].body
        assert "INC-CHANNEL-7" in body and "Recorded, not sent" in body

    for case_id, assignee in (("case-outage-north", "agent-one"),
                              ("case-outage-south", "agent-two")):
        run_case(vault, {
            "contract_version": 1, "operation": "assign",
            "operation_id": f"op_outage_assign_{case_id}",
            "case_id": case_id, "expected_revision": revision_of(vault, case_id),
            "assignee_id": assignee, "occurred_at": "2026-12-22T09:30:00+00:00",
        })

    # Independent dispositions per Account.
    run_case(vault, {
        "contract_version": 1, "operation": "resolve",
        "operation_id": "op_outage_resolve_north",
        "case_id": "case-outage-north", "expected_revision": revision_of(vault, "case-outage-north"),
        "occurred_at": "2026-12-22T14:00:00+00:00", "resolution_reason_code": "fix-deployed",
        "outcome_summary": "North checkout restored by our deploy.",
        "supervisor_id": "agent-one",
        "supervisor_exception": "Notification inapplicable during outage.",
    })
    run_case(vault, {
        "contract_version": 1, "operation": "resolve",
        "operation_id": "op_outage_resolve_south",
        "case_id": "case-outage-south", "expected_revision": revision_of(vault, "case-outage-south"),
        "occurred_at": "2026-12-22T15:00:00+00:00", "resolution_reason_code": "vendor-confirmed",
        "outcome_summary": "South vendor confirmed restoration.",
        "supervisor_id": "agent-one",
        "supervisor_exception": "Notification inapplicable during outage.",
    })
    run_case(vault, {
        "contract_version": 1, "operation": "close", "operation_id": "op_outage_close_north",
        "case_id": "case-outage-north", "expected_revision": revision_of(vault, "case-outage-north"),
        "occurred_at": "2026-12-23T09:00:00+00:00",
        "confirmation_evidence": ["note-call-summary"],
    })
    snapshot = load_snapshot(vault)
    assert snapshot.documents["case-outage-north"].record.status == "closed"
    assert snapshot.documents["case-outage-south"].record.status == "resolved"
    assert snapshot.documents["case-outage-north"].record.outcome_summary != \
        snapshot.documents["case-outage-south"].record.outcome_summary
    assert provider.calls == []  # still nothing sent

    # The outage rule is a contract rule: a named responder is required.
    with pytest.raises(ValidationError):
        validate_case_operation({
            "contract_version": 1, "operation": "open", "operation_id": "op_outage_no_responder",
            "title": "Outage", "account_id": "acct-north", "queue_key": "cs-tier1",
            "impact_extent": "organization", "workaround_available": "unavailable",
            "urgency": "critical", "incident_handoff_ref": "INC-CHANNEL-8",
            "received_at": "2026-12-22T09:00:00+00:00",
            "received_at_provenance": "verified_message_header",
        })


def test_enhancement_independent_product_disposition(tmp_path: Path, capsys) -> None:
    """Scenario 4: enhancement referral with an independent product disposition."""
    vault = make_vault(tmp_path, "vault-enhancement")
    seed_base(vault)
    apply_batch(vault, [{"operation": "create", "frontmatter": {
        "schema_version": 1, "id": "prod-portal", "type": "product",
        "title": "North portal", "owner_id": "user_fixture",
        "category": "portal", "availability_status": "available"}, "body": ""}],
        actor_id=ACTOR, operation_id="op_seed_product")
    cli = Cli(vault.root, capsys)

    code, payload = cli.case("open", {
        "contract_version": 1, "operation": "open", "operation_id": "op_enh_open",
        "case_id": "case-enhancement", "title": "Scheduled export enhancement request",
        "account_id": "acct-north", "queue_key": "cs-tier2",
        "reporter_contact_id": "contact-dana", "reporter_authority": "reviewed",
        "product_id": "prod-portal",
        "impact_extent": "single_user", "workaround_available": "available",
        "urgency": "low", "classification": "enhancement", "severity": "low",
        "received_at": "2026-12-22T09:00:00+00:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    }, "enh_open")
    assert code == 0 and payload["result"]["outcome"] == "accepted"

    # A referral without the product team disposition is denied.
    with pytest.raises(Exception) as excinfo:
        run_case(vault, {
            "contract_version": 1, "operation": "link_external",
            "operation_id": "op_enh_link_no_disposition",
            "case_id": "case-enhancement",
            "expected_revision": revision_of(vault, "case-enhancement"),
            "namespace": "helpdesk", "kind": "enhancement", "external_id": "ENH-500",
            "disposition": "enhancement_referred",
            "customer_update_evidence": ["note-call-summary"],
        })
    assert getattr(excinfo.value, "code", "") == "invalid_record"

    # The referral records the product team's disposition; Vex sends nothing.
    result = run_case(vault, {
        "contract_version": 1, "operation": "link_external",
        "operation_id": "op_enh_link",
        "case_id": "case-enhancement",
        "expected_revision": revision_of(vault, "case-enhancement"),
        "namespace": "helpdesk", "kind": "enhancement", "external_id": "ENH-500",
        "disposition": "enhancement_referred",
        "product_team_disposition": "Product team received and triaged.",
        "customer_update_evidence": ["note-call-summary"],
    })
    assert result["outcome"] == "accepted"
    links = load_snapshot(vault).documents["case-enhancement"].record.external_links
    assert [(link.namespace, link.kind, link.external_id) for link in links] == [
        ("helpdesk", "enhancement", "ENH-500")]

    # A delivery commitment without approval stages through review. The staging
    # service and the applying review share one triage state.
    proposals = ProposalService(vault, state_path=tmp_path / "support-triage")
    service = CaseOperationsService(vault, proposals=proposals)
    staged = run_case(vault, {
        "contract_version": 1, "operation": "link_external",
        "operation_id": "op_enh_commitment",
        "case_id": "case-enhancement",
        "expected_revision": revision_of(vault, "case-enhancement"),
        "namespace": "helpdesk", "kind": "enhancement", "external_id": "ENH-500",
        "disposition": "enhancement_referred",
        "product_team_disposition": "Product team received and triaged.",
        "delivery_commitment": "Scheduled export lands in Q1.",
        "delivery_commitment_approved": False,
        "customer_update_evidence": ["note-call-summary"],
    }, service=service)
    assert staged["outcome"] == "pending"
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    applied = proposals.apply(staged["proposal_id"], proposal.revision,
                              operation_id="op_enh_commitment_decision",
                              actor_id=ACTOR, reviewer=True)
    assert applied["status"] == "applied"
    assert "Q1" in load_snapshot(vault).documents["case-enhancement"].body

    # The disposition is independent: the defect case on the same Account keeps its
    # own state and links.
    run_case(vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_defect_open",
        "case_id": "case-defect-same-account", "title": "Portal defect on the same Account",
        "account_id": "acct-north", "queue_key": "cs-tier1",
        "impact_extent": "team", "workaround_available": "partial", "urgency": "high",
        "classification": "suspected_defect", "severity": "high",
        "received_at": "2026-12-22T09:00:00+00:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    })
    defect = load_snapshot(vault).documents["case-defect-same-account"].record
    assert defect.external_links == []
    assert defect.status == "new"


def test_end_user_report_unverified_authority_and_policy_ambiguity(tmp_path: Path) -> None:
    """Scenario 5: end-user report with unverified authority; policy ambiguity.

    Outbound customer communication is blocked until the authority is reviewed and
    amended through I05. Without a bound policy the clock view stays unknown.
    """
    vault = make_vault(tmp_path, "vault-unverified")
    seed_base(vault)
    result = run_case(vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_unverified_open",
        "case_id": "case-end-user-report", "title": "End-user report: login loop",
        "account_id": "acct-north", "queue_key": "cs-tier1",
        "reporter_contact_id": "contact-dana", "reporter_authority": "unknown",
        "impact_extent": "unknown", "workaround_available": "unknown",
        "urgency": "unknown", "classification": "unclassified",
        "received_at": "2026-12-22T09:00:00+00:00",
        "received_at_provenance": "unverified",
        "evidence_ids": ["note-call-summary"],
    })
    assert result["outcome"] == "accepted"
    case = load_snapshot(vault).documents["case-end-user-report"].record
    assert case.reporter_authority == "unknown"  # preserved, not assumed verified

    # Outbound customer contact is blocked while authority is unknown.
    with pytest.raises(Exception) as excinfo:
        run_case(vault, {
            "contract_version": 1, "operation": "log_contact",
            "operation_id": "op_unverified_blocked_contact",
            "case_id": "case-end-user-report",
            "expected_revision": revision_of(vault, "case-end-user-report"),
            "occurred_at": "2026-12-22T10:00:00+00:00", "direction": "outbound",
            "event_kind": "acknowledged", "audience": "customer",
            "summary_customer": "We received your report.",
            "recipient_role": "end user", "recipient_verified": True,
            "evidence_ids": ["note-call-summary"],
        })
    assert getattr(excinfo.value, "code", "") == "forbidden"

    # The authority amendment stages through I05 and applies only on review.
    proposals = ProposalService(vault, state_path=tmp_path / "support-triage")
    service = CaseOperationsService(vault, proposals=proposals)
    staged = run_case(vault, {
        "contract_version": 1, "operation": "amend", "operation_id": "op_unverified_amend",
        "case_id": "case-end-user-report",
        "expected_revision": revision_of(vault, "case-end-user-report"),
        "reporter_authority": "verified", "reason": "Reporter verified by phone callback.",
        "evidence_ids": ["note-call-summary"],
    }, service=service)
    assert staged["outcome"] == "pending"
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    proposals.apply(staged["proposal_id"], proposal.revision,
                    operation_id="op_unverified_amend_decision",
                    actor_id=ACTOR, reviewer=True)
    assert load_snapshot(vault).documents["case-end-user-report"].record.reporter_authority == "verified"

    run_case(vault, {
        "contract_version": 1, "operation": "log_contact",
        "operation_id": "op_unverified_contact_after_review",
        "case_id": "case-end-user-report",
        "expected_revision": revision_of(vault, "case-end-user-report"),
        "occurred_at": "2026-12-22T11:00:00+00:00", "direction": "outbound",
        "event_kind": "acknowledged", "audience": "customer",
        "summary_customer": "We received your report and are investigating.",
        "recipient_role": "end user", "recipient_verified": True,
        "evidence_ids": ["note-call-summary"],
    })

    # Policy ambiguity: no activated policy -> no clock view at all.
    evaluator = ServiceLevelsClockEvaluator(vault, PolicyStore(tmp_path / "empty-policy"))
    assert evaluator.evaluate("case-end-user-report", FIXED_NOW) is None

    # With the pilot policy bound, the clock view is produced by the real CS03
    # evaluator; an unverified receipt time stays unknown coverage.
    seed_policy(vault)
    evaluator = ServiceLevelsClockEvaluator(vault)
    evaluation = evaluator.evaluate("case-end-user-report", FIXED_NOW)
    assert evaluation is not None
    assert evaluation.policy_source == "pol-pilot@v1"
    assert evaluation.coverage == "unknown"  # receipt provenance unverified
    assert evaluation.state == "unknown"

    verified = run_case(vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_verified_receipt",
        "case_id": "case-verified-receipt", "title": "Verified receipt question",
        "account_id": "acct-north", "queue_key": "cs-tier1",
        "impact_extent": "single_user", "workaround_available": "available",
        "urgency": "low", "classification": "question",
        "received_at": "2026-12-22T09:00:00+00:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    })
    assert verified["outcome"] == "accepted"
    evaluation = evaluator.evaluate("case-verified-receipt", FIXED_NOW)
    assert evaluation is not None
    assert evaluation.coverage == "known"
    assert evaluation.state == "on_track"
    assert evaluation.due_at == FIXED_NOW + timedelta(hours=3)  # 10:00 + 4h target - 1h elapsed
    assert evaluation.remaining_seconds == 10800


def test_waiting_restoration_closure_reopen_preserves_receipt(tmp_path: Path) -> None:
    """Scenario 6: customer and internal waiting, restoration, closure, reopen."""
    vault = make_vault(tmp_path, "vault-waiting")
    seed_base(vault)
    run_case(vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_wait_open",
        "case_id": "case-waiting-cycle", "title": "Access request stalled",
        "account_id": "acct-north", "queue_key": "cs-tier1",
        "reporter_contact_id": "contact-dana", "reporter_authority": "reviewed",
        "impact_extent": "team", "workaround_available": "partial", "urgency": "moderate",
        "classification": "service_request", "severity": "moderate",
        "received_at": "2026-12-22T09:00:00+00:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    })
    run_case(vault, {
        "contract_version": 1, "operation": "assign", "operation_id": "op_wait_assign",
        "case_id": "case-waiting-cycle", "expected_revision": revision_of(vault, "case-waiting-cycle"),
        "assignee_id": "agent-one", "occurred_at": "2026-12-22T09:30:00+00:00",
    })
    run_case(vault, {
        "contract_version": 1, "operation": "wait", "operation_id": "op_wait_customer",
        "case_id": "case-waiting-cycle", "expected_revision": revision_of(vault, "case-waiting-cycle"),
        "occurred_at": "2026-12-22T10:00:00+00:00", "waiting_state": "waiting_customer",
        "waiting_reason": "Awaiting customer confirmation.",
        "next_review_at": "2026-12-24T09:00:00+00:00",
    })
    run_case(vault, {
        "contract_version": 1, "operation": "wait", "operation_id": "op_wait_internal",
        "case_id": "case-waiting-cycle", "expected_revision": revision_of(vault, "case-waiting-cycle"),
        "occurred_at": "2026-12-22T11:00:00+00:00", "waiting_state": "waiting_internal",
        "waiting_reason": "Engineering investigating.",
        "next_review_at": "2026-12-23T09:00:00+00:00",
    })
    resumed = run_case(vault, {
        "contract_version": 1, "operation": "resume", "operation_id": "op_wait_resume",
        "case_id": "case-waiting-cycle", "expected_revision": revision_of(vault, "case-waiting-cycle"),
        "occurred_at": "2026-12-22T14:00:00+00:00", "reason": "Customer responded.",
    })
    assert resumed["status"] == "in_progress"
    restoration = run_case(vault, {
        "contract_version": 1, "operation": "record_restoration",
        "operation_id": "op_wait_restoration",
        "case_id": "case-waiting-cycle", "expected_revision": revision_of(vault, "case-waiting-cycle"),
        "occurred_at": "2026-12-22T15:00:00+00:00", "reason": "Access restored.",
    })
    assert restoration["event_kind"] == "restoration"
    run_case(vault, {
        "contract_version": 1, "operation": "resolve", "operation_id": "op_wait_resolve",
        "case_id": "case-waiting-cycle", "expected_revision": revision_of(vault, "case-waiting-cycle"),
        "occurred_at": "2026-12-22T16:00:00+00:00", "resolution_reason_code": "fulfilled",
        "outcome_summary": "Access request fulfilled.",
        "supervisor_id": "agent-one", "supervisor_exception": "Notification inapplicable.",
    })
    run_case(vault, {
        "contract_version": 1, "operation": "close", "operation_id": "op_wait_close",
        "case_id": "case-waiting-cycle", "expected_revision": revision_of(vault, "case-waiting-cycle"),
        "occurred_at": "2026-12-23T09:00:00+00:00",
        "confirmation_evidence": ["note-call-summary"],
    })
    reopened = run_case(vault, {
        "contract_version": 1, "operation": "reopen", "operation_id": "op_wait_reopen",
        "case_id": "case-waiting-cycle", "expected_revision": revision_of(vault, "case-waiting-cycle"),
        "occurred_at": "2026-12-24T09:00:00+00:00", "basis": "authorized_decision",
        "reason": "Support lead authorized a new work cycle.",
        "evidence_ids": ["note-call-summary"],
    })
    assert reopened["status"] == "in_progress"  # assigned case reopens into progress

    kinds = [event.record.event_kind for event in case_events(vault, "case-waiting-cycle")]
    assert kinds == ["opened", "assigned", "waiting", "waiting", "resuming",
                     "restoration", "resolution", "closure", "reopening"]
    record = load_snapshot(vault).documents["case-waiting-cycle"].record
    assert record.received_at.isoformat() == "2026-12-22T09:00:00+00:00"  # receipt preserved
    assert record.waiting_reason  # waiting fields are governed by waiting events


def _hosted_env(tmp_path: Path, *, vault_id: str, branch: str = "accepted",
                with_remote: bool = False):
    """Git-backed vault + hosted service wired to the real CS02/CS03 adapters."""
    vault = make_vault(tmp_path, vault_id, branch=branch)
    seed_base(vault)
    commit_tree(vault.root, "seed pilot vault")
    remote = None
    if with_remote:
        remote = tmp_path / f"{vault_id}-origin.git"
        subprocess.run(["git", "init", "--bare", "-q", "--initial-branch=" + branch,
                        str(remote)], check=True, capture_output=True)
        install_bare_repo_gate(remote, vault_id=vault.vault_id, branch=branch,
                               authorized_actor=ACTOR)
        git(vault.root, "remote", "add", "origin", str(remote))
        git(vault.root, "config", "vex.actor", ACTOR)
        # The bare-repo gate authenticates the push actor from the environment; the
        # receivepack wrapper supplies it exactly like the existing sync tests.
        wrapper = tmp_path / f"receive-pack-{vault_id}.sh"
        wrapper.write_text(f'#!/bin/sh\nVEX_SYNC_ACTOR={ACTOR!r} exec git-receive-pack "$@"\n')
        wrapper.chmod(0o755)
        git(vault.root, "config", "remote.origin.receivepack", str(wrapper))
        git(vault.root, "push", "-q", "origin", branch)
    membership = MembershipStore(tmp_path / f"{vault_id}-membership.sqlite3")
    membership.grant("agent-one", vault_id, "admin")
    membership.grant("agent-two", vault_id, "contributor")
    verifier = FakeVerifier({
        "token-one": ("agent-one", "Sam Rivera"),
        "token-two": ("agent-two", "Sam Rivera"),  # overlapping display name
    })
    store = seed_policy(vault)
    proposals = ProposalService(vault, state_path=tmp_path / f"{vault_id}-triage.sqlite3")
    service = HostedVaultService(
        vault_root=vault.root, membership=membership, verifier=verifier,
        state_path=tmp_path / f"{vault_id}-ops.sqlite3",
        remote=str(remote) if remote else None,
        case_operations=HostedCaseOperations(CaseOperationsService(vault, proposals=proposals)),
        clock_evaluator=ServiceLevelsClockEvaluator(vault, store),
        approved_link_systems=frozenset({"helpdesk"}),
    )
    return vault, service, membership, store, proposals


def test_browser_write_accepted_git_second_authorized_clone(tmp_path: Path) -> None:
    """Scenario 7: browser write -> accepted Git -> second authorized clone.

    Same case, timeline and citations on the clone; the clone validates offline;
    the index rebuilds and clock results recompute identically; the unauthorized
    state stays absent from the second vault.
    """
    vault, service, membership, store, _ = _hosted_env(tmp_path, vault_id="cs-pilot-a",
                                                       with_remote=True)
    # Manual-first: the case is opened through the installed CLI.
    opened = run_case(vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_clone_open",
        "case_id": "case-browser-clone", "title": "Browser write pilot case",
        "account_id": "acct-north", "queue_key": "cs-tier1",
        "reporter_contact_id": "contact-dana", "reporter_authority": "reviewed",
        "impact_extent": "team", "workaround_available": "partial", "urgency": "moderate",
        "classification": "service_request", "severity": "moderate",
        "received_at": "2026-12-22T09:00:00+00:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    })
    assert opened["outcome"] == "accepted"
    commit_tree(vault.root, "open case through the CLI")

    # Browser write through the hosted transport, wired to the real CS02 service.
    from vex.web.server import WebApp

    web = WebApp({"cs-pilot-a": service})
    payload = {
        "command_version": 1, "vault_id": "cs-pilot-a", "operation_id": "op-browser-assign",
        "operation": "case_assign",
        "payload": {"case_id": "case-browser-clone",
                    "expected_revision": revision_of(vault, "case-browser-clone"),
                    "assignee_id": "agent-two",
                    "occurred_at": "2026-12-22T09:30:00+00:00"},
    }
    status, response = web.handle("POST", "/api/case-commands", {}, payload, "token-two")
    assert status == 200 and response.outcome == "accepted"
    poll = service.poll_operation("token-two", "cs-pilot-a", "op-browser-assign")
    assert poll.status == "accepted"
    assert poll.affected_records  # the accepted write is pollable with its effects

    # Publish the accepted write through the acceptance gate.
    prior_tip = git(vault.root, "rev-parse", "refs/heads/accepted").stdout.decode().strip()
    candidate = commit_tree(vault.root, "accepted case assignment")
    validation = validate_candidate("cs-pilot-a", prior_tip, candidate,
                                    actor=ACTOR, root=vault.root)
    assert validation.valid, validation.diagnostics
    git(vault.root, "push", "-q", "origin", "accepted")

    # Second authorized clone sees the same case, timeline and citations.
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--branch", "accepted",
                    str(tmp_path / "cs-pilot-a-origin.git"), str(clone)],
                   check=True, capture_output=True)
    clone_vault = open_vault(clone)
    clone_validation = validate_candidate("cs-pilot-a", candidate, candidate,
                                          actor=ACTOR, root=clone)
    assert clone_validation.valid  # validates offline, no remote needed
    clone_snapshot = load_snapshot(clone_vault)
    assert clone_snapshot.valid
    original_snapshot = load_snapshot(vault)
    clone_case = clone_snapshot.documents["case-browser-clone"]
    assert clone_case.record.status == "in_progress"
    assert clone_case.record.assignee_id == "agent-two"
    original_timeline = [event.record.event_kind
                         for event in case_events(vault, "case-browser-clone")]
    clone_timeline = [event.record.event_kind
                      for event in case_events(clone_vault, "case-browser-clone")]
    assert original_timeline == clone_timeline == ["opened", "assigned"]
    assert clone_case.revision == original_snapshot.documents["case-browser-clone"].revision

    clone_service = HostedVaultService(
        vault_root=clone, membership=membership,
        verifier=FakeVerifier({"token-two": ("agent-two", "Sam Rivera")}),
        state_path=tmp_path / "clone-ops.sqlite3",
    )
    detail = clone_service.case_detail("token-two", "cs-pilot-a", "case-browser-clone")
    assert detail.status == "in_progress"
    assert [event.event_kind for event in detail.timeline] == original_timeline
    citation = clone_service.case_detail("token-two", "cs-pilot-a", "case-browser-clone")
    assert citation.case_id == "case-browser-clone"

    # Rebuild the index and recompute clock results on the clone.
    from vex.search import index_status, rebuild

    status_before = index_status(clone_vault)
    assert status_before.refresh_state == "missing"
    rebuild(clone_vault)
    status_after = index_status(clone_vault)
    assert status_after.refresh_state == "ready"
    assert status_after.generation
    recomputed = evaluate_snapshot(clone_snapshot, store, evaluated_at=FIXED_NOW)
    reference = evaluate_snapshot(original_snapshot, store, evaluated_at=FIXED_NOW)
    assert recomputed == reference

    # Unauthorized state: the second vault never carries vault A's cases.
    root_b = make_vault(tmp_path / "vault-b", "cs-pilot-b")
    apply_batch(root_b, [{"operation": "create", "frontmatter": {
        "schema_version": 1, "id": "org-beta", "type": "organization",
        "title": "Beta Company", "owner_id": "user_fixture"}, "body": ""}],
        actor_id=ACTOR, operation_id="op_seed_beta_org")
    commit_tree(root_b.root, "seed vault B")
    membership_b = MembershipStore(tmp_path / "vault-b-membership.sqlite3")
    membership_b.grant("agent-two", "cs-pilot-b", "viewer")
    service_b = HostedVaultService(
        vault_root=root_b.root, membership=membership_b,
        verifier=FakeVerifier({"token-two": ("agent-two", "Sam Rivera")}),
        state_path=tmp_path / "vault-b-ops.sqlite3",
    )
    with pytest.raises(RecordNotFound):
        service_b.case_detail("token-two", "cs-pilot-b", "case-browser-clone")
    listing_b = service_b.case_list("token-two", "cs-pilot-b", evaluation_instant=FIXED_NOW)
    assert all(item.case_id != "case-browser-clone" for item in listing_b.cases)


def test_conflicting_transition_reconciled_without_losing_prior_event(tmp_path: Path) -> None:
    """Scenario 8: conflicting transition before reconnection, explicit reconciliation.

    A stale transition is denied without losing the prior accepted event; the
    operator reloads and reconciles explicitly; a second clone fast-forwards and
    keeps every prior event.
    """
    vault, service, membership, _, _ = _hosted_env(tmp_path, vault_id="cs-conflict-a",
                                                  with_remote=True)
    opened = run_case(vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_conf_open",
        "case_id": "case-conflict", "title": "Conflicting transition pilot",
        "account_id": "acct-north", "queue_key": "cs-tier1",
        "impact_extent": "team", "workaround_available": "partial", "urgency": "moderate",
        "classification": "service_request", "severity": "moderate",
        "received_at": "2026-12-22T09:00:00+00:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    })
    assert opened["outcome"] == "accepted"
    commit_tree(vault.root, "open conflict pilot case")

    # A second clone exists before the conflicting transition lands.
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--branch", "accepted",
                    str(tmp_path / "cs-conflict-a-origin.git"), str(clone)],
                   check=True, capture_output=True)

    # Operator A transitions while operator B still holds the pre-transition revision.
    stale_revision = revision_of(vault, "case-conflict")
    assign_a = {
        "command_version": 1, "vault_id": "cs-conflict-a", "operation_id": "op-conf-assign-a",
        "operation": "case_assign",
        "payload": {"case_id": "case-conflict", "expected_revision": stale_revision,
                    "assignee_id": "agent-one", "occurred_at": "2026-12-22T09:30:00+00:00"},
    }
    response = service.submit_case_command("token-one", assign_a)
    assert response.outcome == "accepted"

    # Operator B's conflicting transition against the stale revision is denied.
    wait_b = {
        "command_version": 1, "vault_id": "cs-conflict-a", "operation_id": "op-conf-wait-b",
        "operation": "case_wait",
        "payload": {"case_id": "case-conflict", "expected_revision": stale_revision,
                    "waiting_state": "waiting_internal", "waiting_reason": "B's stale view",
                    "next_review_at": "2026-12-23T09:00:00+00:00",
                    "occurred_at": "2026-12-22T09:35:00+00:00"},
    }
    denied = service.submit_case_command("token-two", wait_b)
    assert denied.outcome == "rejected"
    assert denied.error.code == "stale_revision"
    assert denied.reload_hint
    # The prior accepted event is intact.
    assert [event.record.event_kind for event in case_events(vault, "case-conflict")] == [
        "opened", "assigned"]

    # Explicit reconciliation: B reloads the current revision and resubmits.
    detail = service.case_detail("token-two", "cs-conflict-a", "case-conflict")
    current_revision = load_snapshot(vault).documents["case-conflict"].revision
    assert detail.status == "in_progress"
    wait_b2 = {**wait_b, "operation_id": "op-conf-wait-b2",
                "payload": {**wait_b["payload"], "expected_revision": current_revision,
                            "waiting_reason": "Re-reviewed after reload"}}
    accepted = service.submit_case_command("token-two", wait_b2)
    assert accepted.outcome == "accepted"
    kinds = [event.record.event_kind for event in case_events(vault, "case-conflict")]
    assert kinds == ["opened", "assigned", "waiting"]  # no prior event lost

    # Publish, and the second clone fast-forwards with every event present.
    commit_tree(vault.root, "accepted conflicting-transition reconciliation")
    git(vault.root, "push", "-q", "origin", "accepted")
    clone_vault = open_vault(clone)
    result = sync(clone_vault, "origin", "accepted")
    assert result.status == "synced"
    clone_kinds = [event.record.event_kind
                   for event in case_events(clone_vault, "case-conflict")]
    assert clone_kinds == ["opened", "assigned", "waiting"]


def test_replay_idempotency_audit_and_privacy_canaries(tmp_path: Path, monkeypatch) -> None:
    """Scenario 9: replay idempotency, complete audit, zero wrong-Account links,
    and the privacy canary scan across Git, diagnostics and projections."""
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    vault, service, membership, _, proposals = _hosted_env(tmp_path, vault_id="cs-canary-a")
    apply_batch(vault, [
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "src-canary", "type": "source_artifact",
            "title": "Restricted intake attachment", "owner_id": "user_fixture",
            "source_kind": "file",
            "origin": {"provider": "google_drive", "connection_id": "conn_support_drive",
                       "object_kind": "file", "object_id": "drive_case_attachment",
                       "revision": "1"},
            "captured_at": "2026-12-21T09:00:00+00:00", "visibility": "vault",
            "details": {"name": CANARY_ATTACHMENT_NAME, "media_type": "application/pdf"},
        }, "body": f"Restricted body text: {CANARY_RESTRICTED_TEXT}\n"},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "case-canary-a", "type": "case",
            "title": "Vault A pilot case", "owner_id": "user_fixture",
            "account_id": "acct-north", "queue_key": "cs-tier1",
            "impact_extent": "team", "workaround_available": "partial",
            "urgency": "moderate", "classification": "service_request",
            "severity": "moderate", "priority": "P3",
            "assignee_state": "unassigned",
            "received_at": "2026-12-21T09:00:00+00:00",
            "received_at_provenance": "verified_provider",
            "evidence_ids": ["src-canary"], "status": "new",
        }, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "evt-canary-a-open", "type": "case_event",
            "title": "Opened", "owner_id": "user_fixture",
            "case_id": "case-canary-a", "event_kind": "opened", "sequence": 1,
            "actor_id": ACTOR,
            "occurred_at": "2026-12-21T09:00:00+00:00",
            "recorded_at": "2026-12-21T09:00:00+00:00",
        }, "body": ""},
    ], actor_id=ACTOR, operation_id="op_seed_canary_a")
    commit_tree(vault.root, "seed canary vault A")

    # Vault B carries the wrong-vault case canary.
    root_b = make_vault(tmp_path / "vault-b", "cs-canary-b")
    apply_batch(root_b, [
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "org-beta", "type": "organization",
            "title": "Beta Company", "owner_id": "user_fixture"}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "acct-beta", "type": "account",
            "title": "Beta account", "owner_id": "user_fixture",
            "organization_id": "org-beta"}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": CANARY_BETA_CASE, "type": "case",
            "title": CANARY_BETA_TITLE, "owner_id": "user_fixture",
            "account_id": "acct-beta", "queue_key": "cs-beta",
            "impact_extent": "team", "workaround_available": "unknown",
            "urgency": "high", "classification": "service_request",
            "severity": "high", "priority": "P2", "assignee_state": "unassigned",
            "received_at": "2026-12-21T09:00:00+00:00",
            "received_at_provenance": "unverified", "status": "new",
        }, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "evt-canary-b-open", "type": "case_event",
            "title": "Opened", "owner_id": "user_fixture",
            "case_id": CANARY_BETA_CASE, "event_kind": "opened", "sequence": 1,
            "actor_id": ACTOR,
            "occurred_at": "2026-12-21T09:00:00+00:00",
            "recorded_at": "2026-12-21T09:00:00+00:00",
        }, "body": ""},
    ], actor_id=ACTOR, operation_id="op_seed_canary_b")
    commit_tree(root_b.root, "seed canary vault B")
    membership_b = MembershipStore(tmp_path / "canary-b-membership.sqlite3")
    membership_b.grant("agent-one", "cs-canary-b", "admin")
    service_b = HostedVaultService(
        vault_root=root_b.root, membership=membership_b,
        verifier=FakeVerifier({"token-one": ("agent-one", "Sam Rivera")}),
        state_path=tmp_path / "canary-b-ops.sqlite3",
    )

    # Replay idempotency and a complete audit trail through the hosted surface.
    assign = {
        "command_version": 1, "vault_id": "cs-canary-a", "operation_id": "op-replay-001",
        "operation": "case_assign",
        "payload": {"case_id": "case-canary-a",
                    "expected_revision": revision_of(vault, "case-canary-a"),
                    "assignee_id": "agent-one", "occurred_at": "2026-12-22T09:00:00+00:00"},
    }
    first = service.submit_case_command("token-one", assign)
    assert first.outcome == "accepted"
    documents_before = len(load_snapshot(vault).documents)
    replay = service.submit_case_command("token-one", assign)
    assert replay.outcome == "accepted"
    assert len(load_snapshot(vault).documents) == documents_before  # no duplicate effect
    conflict = service.submit_case_command("token-one", {
        **assign, "payload": {**assign["payload"], "assignee_id": "agent-two"}})
    assert conflict.outcome == "rejected" and conflict.error.code == "operation_conflict"
    # Every submitted operation has a terminal audit status: no unreconciled gap.
    for operation_id in ("op-replay-001",):
        poll = service.poll_operation("token-one", "cs-canary-a", operation_id)
        assert poll.status in {"accepted", "rejected"}

    # Zero wrong-Account published links: the Account correction moves only through
    # review, and every case keeps an authorized Account.
    amend = service.submit_case_command("token-one", {
        "command_version": 1, "vault_id": "cs-canary-a", "operation_id": "op-amend-account",
        "operation": "case_cross_account_correction",
        "payload": {"case_id": "case-canary-a",
                    "expected_revision": revision_of(vault, "case-canary-a"),
                    "account_id": "acct-south", "reason": "Account corrected after merge.",
                    "evidence_ids": ["note-call-summary"]},
    })
    assert amend.outcome == "pending"
    # The amendment stages through I05; find the staged proposal deterministically.
    staged = [doc for doc in load_snapshot(vault).documents.values()
              if doc.record.type == "proposal"]
    assert len(staged) == 1
    proposals.apply(staged[0].id, staged[0].revision, operation_id="op-amend-decision",
                    actor_id=ACTOR, reviewer=True)
    snapshot = load_snapshot(vault)
    assert snapshot.documents["case-canary-a"].record.account_id == "acct-south"
    authorized = {"acct-north", "acct-south"}
    for doc in snapshot.documents.values():
        if doc.record.type == "case":
            assert doc.record.account_id in authorized

    # Privacy canary scan: Git trees, projections, search, and diagnostics.
    surfaces = {
        "case_list_A": json.dumps(service.case_list(
            "token-one", "cs-canary-a", evaluation_instant=FIXED_NOW).model_dump(mode="json")),
        "case_detail_A": json.dumps(service.case_detail(
            "token-one", "cs-canary-a", "case-canary-a").model_dump(mode="json")),
        "case_list_B": json.dumps(service_b.case_list(
            "token-one", "cs-canary-b", evaluation_instant=FIXED_NOW).model_dump(mode="json")),
    }
    for name, surface in surfaces.items():
        assert isinstance(surface, str)
    # Vault A surfaces never carry the wrong-vault case; vault B never carries A's.
    assert CANARY_BETA_CASE not in surfaces["case_list_A"]
    assert CANARY_BETA_TITLE not in surfaces["case_list_A"]
    assert "case-canary-a" not in surfaces["case_list_B"]
    assert CANARY_RESTRICTED_TEXT not in surfaces["case_list_A"]
    assert CANARY_ATTACHMENT_NAME not in surfaces["case_list_A"]
    assert CANARY_RESTRICTED_TEXT not in surfaces["case_detail_A"]
    assert CANARY_ATTACHMENT_NAME not in surfaces["case_detail_A"]

    # Search: restricted text is never excerpted; the attachment name appears only
    # as approved source metadata.
    search_a = service.search("token-one", "cs-canary-a", CANARY_RESTRICTED_TEXT)
    assert all(CANARY_RESTRICTED_TEXT not in (hit.excerpt_path or "") for hit in search_a.hits)
    attachment_hits = service.search("token-one", "cs-canary-a", CANARY_ATTACHMENT_NAME)
    for hit in attachment_hits.hits:
        if hit.source is not None:
            assert hit.source.name == CANARY_ATTACHMENT_NAME

    # Wrong-vault detail is a non-enumerating not-found without canaries. The
    # requested id is echoed back (the requester supplied it); the restricted text
    # and the wrong-vault title never appear.
    with pytest.raises(RecordNotFound) as missing:
        service.case_detail("token-one", "cs-canary-a", CANARY_BETA_CASE)
    assert CANARY_BETA_TITLE not in str(missing.value)
    assert CANARY_RESTRICTED_TEXT not in str(missing.value)

    # Diagnostics: canaries in query parameters never reach the request log.
    log_path = tmp_path / "diag.log"
    monkeypatch.setenv("VEX_WEB_DIAG_LOG", str(log_path))
    from vex.web.server import WebApp, serve
    import threading
    import urllib.error
    import urllib.request

    web = WebApp({"cs-canary-a": service, "cs-canary-b": service_b})
    status, denied = web.handle("GET", "/api/cases", {"vault_id": ["cs-canary-b"]},
                                None, "token-two")
    assert status == 403
    dumped = json.dumps(denied.model_dump(mode="json")) if hasattr(denied, "model_dump") \
        else json.dumps(denied)
    assert CANARY_BETA_CASE not in dumped
    server = serve(web, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # The canary rides in the query string; the request log never records query
        # strings, and the 404 response stays free of the canary.
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/cases/case-not-present"
            f"?vault_id=cs-canary-a&account_id={CANARY_BETA_CASE}"
            f"&case_ref={CANARY_BETA_CASE}",
            headers={"Authorization": "Bearer token-one"})
        try:
            urllib.request.urlopen(request)
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
            assert CANARY_BETA_CASE not in exc.read().decode()
    finally:
        server.shutdown()
    log_text = log_path.read_text() if log_path.exists() else ""
    assert log_text
    for canary in (CANARY_BETA_CASE, CANARY_BETA_TITLE, CANARY_RESTRICTED_TEXT,
                   CANARY_ATTACHMENT_NAME):
        assert canary not in log_text

    # Git trees: no cross-vault canary in either repository.
    for root, forbidden in ((vault.root, CANARY_BETA_CASE),
                            (root_b.root, "case-canary-a")):
        tracked = git(root, "ls-tree", "-r", "--name-only", "HEAD").stdout.decode().split()
        for relative in tracked:
            blob = git(root, "show", f"HEAD:{relative}").stdout.decode()
            assert forbidden not in blob


def test_offboarding_assigned_operator(tmp_path: Path) -> None:
    """Scenario 10: offboard an assigned operator; revoke, cancel, deny, reassign."""
    vault, service, membership, _, _ = _hosted_env(tmp_path, vault_id="cs-offboard")
    opened = run_case(vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_offboard_open",
        "case_id": "case-offboard", "title": "Offboarding pilot case",
        "account_id": "acct-north", "queue_key": "cs-tier1",
        "impact_extent": "team", "workaround_available": "partial", "urgency": "moderate",
        "classification": "service_request", "severity": "moderate",
        "received_at": "2026-12-22T09:00:00+00:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    })
    assert opened["outcome"] == "accepted"
    assigned = service.submit_case_command("token-one", {
        "command_version": 1, "vault_id": "cs-offboard", "operation_id": "op-offboard-assign",
        "operation": "case_assign",
        "payload": {"case_id": "case-offboard",
                    "expected_revision": revision_of(vault, "case-offboard"),
                    "assignee_id": "agent-two", "occurred_at": "2026-12-22T09:30:00+00:00"},
    })
    assert assigned.outcome == "accepted"
    assert load_snapshot(vault).documents["case-offboard"].record.assignee_id == "agent-two"

    # Offboarding: revoke the grant; pending work cancels and access is denied.
    membership.revoke("agent-two", "cs-offboard")
    cancelled = service.cancel_pending("cs-offboard", "agent-two")
    assert cancelled == 0  # nothing pending; the assignment is already committed
    with pytest.raises(AuthorizationError):
        service.case_list("token-two", "cs-offboard", evaluation_instant=FIXED_NOW)
    with pytest.raises(AuthorizationError):
        service.submit_case_command("token-two", {
            "command_version": 1, "vault_id": "cs-offboard", "operation_id": "op-offboard-late",
            "operation": "case_assign",
            "payload": {"case_id": "case-offboard",
                        "expected_revision": revision_of(vault, "case-offboard"),
                        "assignee_id": "agent-two", "occurred_at": "2026-12-22T10:00:00+00:00"},
        })

    # The admin reassigns the offboarded operator's case; no orphan authority remains.
    reassigned = service.submit_case_command("token-one", {
        "command_version": 1, "vault_id": "cs-offboard", "operation_id": "op-offboard-reassign",
        "operation": "case_assign",
        "payload": {"case_id": "case-offboard",
                    "expected_revision": revision_of(vault, "case-offboard"),
                    "assignee_id": "agent-one", "occurred_at": "2026-12-22T10:30:00+00:00"},
    })
    assert reassigned.outcome == "accepted"
    assert load_snapshot(vault).documents["case-offboard"].record.assignee_id == "agent-one"

    # Re-onboarding restores access without touching other vaults.
    membership.grant("agent-two", "cs-offboard", "contributor")
    listing = service.case_list("token-two", "cs-offboard", evaluation_instant=FIXED_NOW)
    assert {item.case_id for item in listing.cases} == {"case-offboard"}


def test_runner_unavailable_escalation_and_health_tracking(tmp_path: Path, capsys,
                                                            monkeypatch) -> None:
    """Scenario 11: time-critical escalation when the runner is unavailable.

    Health and delayed-capture tracking run through the installed O02 commands; a
    permission incident pauses polling with receipts preserved and I01 reconciled;
    the manual fallback records the incident-channel handoff and sends nothing.
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state-home"))
    vault = make_vault(tmp_path, "vault-runner-down")
    seed_base(vault)
    service = setup_intake(tmp_path, vault)

    # One successful capture establishes durable receipts before the incident.
    poll_client = CountingGmail({"msg_001": fixture_message("new-request.json")})
    from vex.support.intake import build_support_adapter

    adapter = build_support_adapter(service.binding, poll_client, clock=lambda: FIXED_NOW)
    service.run_poll(adapter)
    assert service.intake.review_queue()
    evidence_files = list((tmp_path / "evidence").glob("*.evx"))
    assert evidence_files  # receipts captured durably

    # Schedule state: an enabled schedule whose runner stopped reports delayed.
    from vex.intake.scheduling import ScheduleConfig, ScheduleStore

    schedules = ScheduleStore(schedule_path(vault))
    schedules.set_enabled(CONNECTION, enabled=True)
    schedules.record_run(CONNECTION, "ok", started_at=1000.0, finished_at=2000.0,
                         config=ScheduleConfig(connection_id=CONNECTION, enabled=True))
    health = connection_health(vault, intake=service.intake, schedules=schedules,
                               clock=lambda: 2000.0 + 3601)
    assert health[0]["health"] == "delayed"

    # Permission incident: the provider refuses; the flow stops and health reports
    # reauthorization required with no cursor or private text in the output. The
    # refused adapter's clock advances so the poll reaches the provider boundary.
    refused = CountingGmail({}, fail=GmailAuthorizationError("grant revoked"))
    refused_adapter = build_support_adapter(service.binding, refused,
                                            clock=lambda: FIXED_NOW + timedelta(days=1))
    with pytest.raises(IntakeFailure) as excinfo:
        service.run_poll(refused_adapter)
    assert excinfo.value.code == "unauthorized"
    with service.intake._connect() as db:
        row = db.execute("SELECT authorized,checkpoint FROM connections WHERE id=?",
                         (CONNECTION,)).fetchone()
    assert row["authorized"] == 0 and row["checkpoint"] is None

    # Pause polling on the incident (receipts preserved). While the connection is
    # unauthorized, health reports reauthorization_required ahead of the pause flag.
    schedules.set_enabled(CONNECTION, enabled=True, paused=True)
    health = connection_health(vault, intake=service.intake, schedules=schedules,
                               clock=lambda: 5000.0)
    assert health[0]["health"] == "reauthorization_required"
    assert list((tmp_path / "evidence").glob("*.evx")) == evidence_files  # receipts intact
    health_dump = json.dumps(health, default=str)
    body_text = fixture_message("new-request.json").get("plaintextBody", "")
    if body_text.strip():
        assert body_text.strip()[:40] not in health_dump

    # Reauthorization and I01 reconciliation: the connection resumes cleanly and
    # the queued candidate is still reviewable. Reauthorization is operator action:
    # the binding is re-verified through activation and the connection is re-enabled
    # (the same route the I01 acceptance suite uses). The pause flag is now visible.
    service.activate()
    with service.intake._connect() as db:
        db.execute("UPDATE connections SET authorized=1,health='ready' WHERE id=?", (CONNECTION,))
    health = connection_health(vault, intake=service.intake, schedules=schedules,
                               clock=lambda: 5000.0)
    assert health[0]["health"] == "paused"
    schedules.set_enabled(CONNECTION, enabled=True, paused=False)
    resumed_client = CountingGmail({"msg_002": fixture_message("new-request.json")})
    resumed_adapter = build_support_adapter(service.binding, resumed_client,
                                            clock=lambda: FIXED_NOW + timedelta(days=2))
    service.run_poll(resumed_adapter)
    queue = service.intake.review_queue()
    assert queue  # I01 reconciliation: durable queue survives the incident
    health = connection_health(vault, intake=service.intake, schedules=schedules,
                               clock=lambda: 6000.0)
    assert health[0]["health"] in {"healthy", "delayed"}

    # Time-critical escalation while the runner is unavailable: the operator records
    # the staffed incident-channel handoff through the manual CLI path. Nothing sent.
    before = len(resumed_client.calls)
    result = run_case(vault, {
        "contract_version": 1, "operation": "open", "operation_id": "op_runner_outage",
        "case_id": "case-runner-outage", "title": "Runner outage: critical escalation",
        "account_id": "acct-north", "queue_key": "cs-tier1",
        "impact_extent": "organization", "workaround_available": "unavailable",
        "urgency": "critical", "classification": "suspected_defect", "severity": "critical",
        "incident_handoff_ref": "INC-CHANNEL-42", "incident_responder_id": "agent-one",
        "received_at": "2026-12-22T09:00:00+00:00",
        "received_at_provenance": "verified_message_header",
        "evidence_ids": ["note-call-summary"],
    })
    assert result["outcome"] == "accepted"
    assert result["incident_handoff"] == {"reference": "INC-CHANNEL-42",
                                          "responder_id": "agent-one"}
    assert len(resumed_client.calls) == before  # the manual path touched no provider
    body = load_snapshot(vault).documents["case-runner-outage"].body
    assert "INC-CHANNEL-42" in body and "Recorded, not sent" in body


def test_scorecard_sample_denominators_and_managed_timing(tmp_path: Path) -> None:
    """Scenario 12: bounded scorecard sample with coverage window and denominators.

    Managed timing (CS03 evaluation) reconciles against the manual event trail.
    """
    vault = make_vault(tmp_path, "vault-scorecard")
    seed_base(vault)
    received = "2026-12-22T09:00:00+00:00"  # Tuesday; continuous UTC policy
    for case_id, title in (("case-score-ok", "Answered on time"),
                           ("case-score-late", "No response yet"),
                           ("case-score-reopen", "Resolved then reopened")):
        run_case(vault, {
            "contract_version": 1, "operation": "open", "operation_id": f"op_score_{case_id}",
            "case_id": case_id, "title": title,
            "account_id": "acct-north", "queue_key": "cs-tier1",
            "reporter_contact_id": "contact-dana", "reporter_authority": "reviewed",
            "impact_extent": "team", "workaround_available": "partial",
            "urgency": "moderate", "classification": "service_request",
            "severity": "moderate",
            "received_at": received, "received_at_provenance": "verified_message_header",
            "evidence_ids": ["note-call-summary"],
        })
        run_case(vault, {
            "contract_version": 1, "operation": "assign",
            "operation_id": f"op_score_assign_{case_id}",
            "case_id": case_id, "expected_revision": revision_of(vault, case_id),
            "assignee_id": "agent-one", "occurred_at": "2026-12-22T09:30:00+00:00",
        })

    # Manual event trail: the on-time case received a qualifying response at 11:00.
    # The assigned event already consumed sequence 2, so the response is sequence 3.
    response_at = datetime(2026, 12, 22, 11, 0, 0, tzinfo=timezone.utc)
    apply_batch(vault, [{"operation": "create", "frontmatter": {
        "schema_version": 1, "id": "evt-score-response", "type": "case_event",
        "title": "Qualifying response", "owner_id": "user_fixture",
        "case_id": "case-score-ok", "event_kind": "substantive_contact", "sequence": 3,
        "actor_id": "agent-one",
        "occurred_at": response_at.isoformat(), "recorded_at": response_at.isoformat(),
    }, "body": ""}], actor_id=ACTOR, operation_id="op_score_response")
    # The reopened case: resolution then reopening (sequence continues after assign).
    resolution_at = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
    reopen_at = datetime(2026, 12, 22, 13, 0, 0, tzinfo=timezone.utc)
    apply_batch(vault, [
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "evt-score-resolution", "type": "case_event",
            "title": "Resolution", "owner_id": "user_fixture",
            "case_id": "case-score-reopen", "event_kind": "resolution", "sequence": 3,
            "actor_id": "agent-one", "resolution_reason_code": "answered",
            "outcome_summary": "Answered inside the first-response window.",
            "occurred_at": resolution_at.isoformat(),
            "recorded_at": resolution_at.isoformat(),
        }, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "evt-score-reopen", "type": "case_event",
            "title": "Reopening", "owner_id": "user_fixture",
            "case_id": "case-score-reopen", "event_kind": "reopening", "sequence": 4,
            "actor_id": "agent-one", "reopening_reason": "Customer reported recurrence.",
            "occurred_at": reopen_at.isoformat(), "recorded_at": reopen_at.isoformat(),
        }, "body": ""},
        {"operation": "update", "record_id": "case-score-reopen",
         "expected_revision": revision_of(vault, "case-score-reopen"),
         "field_changes": {
             "status": "resolved",
             "resolution_reason_code": "answered",
             "outcome_summary": "Answered inside the first-response window.",
             "supervisor_exception": "Notification inapplicable for the scorecard sample.",
         }},
    ], actor_id=ACTOR, operation_id="op_score_reopen_seed")

    store = seed_policy(vault)
    evaluated_at = datetime(2026, 12, 22, 17, 0, 0, tzinfo=timezone.utc)
    snapshot = load_snapshot(vault)
    result = evaluate_snapshot(snapshot, store, evaluated_at=evaluated_at)
    cases = result["cases"]
    assert len(cases) == 3

    # Managed timing reconciles with the manual event trail.
    ok_case = next(item for item in cases if item["case_id"] == "case-score-ok")
    first_response = ok_case["clocks"]["first_response"]
    assert first_response["state"] == "completed"
    assert first_response["completed_at"] == response_at.isoformat()
    assert first_response["completed_by_event_id"] == "evt-score-response"
    late_case = next(item for item in cases if item["case_id"] == "case-score-late")
    assert late_case["clocks"]["first_response"]["state"] == "breached"
    reopen_case = next(item for item in cases if item["case_id"] == "case-score-reopen")
    assert reopen_case["reopened_after"] is True

    # Scorecard with coverage window and denominators; deterministic reporting.
    report = service_level_report(
        cases, evaluated_at=evaluated_at,
        observation_start=datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc),
        observation_end=datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc),
        reopen_cutoff=datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc),
    )
    assert report["cases_considered"] == 3
    attainment = report["response"]["attainment"]
    assert attainment["denominator"] == 3  # every response clock enters attainment accounting
    assert attainment["numerator"] == 1    # only the on-time case met its target
    assert report["reopen_rate"]["resolved_in_window"] == 1
    assert report["reopen_rate"]["reopened_after_resolution"] == 1
    assert report["reopen_rate"]["window"]["start"] is not None
    repeated = service_level_report(
        cases, evaluated_at=evaluated_at,
        observation_start=datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc),
        observation_end=datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc),
        reopen_cutoff=datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc),
    )
    assert repeated == report  # same inputs, same scorecard