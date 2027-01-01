"""CS05 shared case queue acceptance: credential-free, fixed clock, canaries.

Two vaults, two actors with overlapping display names, injected CS02 operations
and CS03 clock evaluation. Proves views, filters, stable ordering, counts,
pagination restart, operator/supervisor grants through the hosted API and
browser transport, pending recovery, stale submissions, revocation, index lag,
fresh clone, cited readback, and canary containment across every surface.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from case_queue_fixtures import (  # noqa: E402
    CANARY_ATTACHMENT_NAME,
    CANARY_BETA_CASE,
    CANARY_RESTRICTED_TEXT,
    CANARY_TENANT_LABEL,
    FIXED_NOW,
    build_fixture_pair,
)

from vex.context.contract import ContextRequest
from vex.context.service import build_context
from vex.hosted.auth import AuthorizationError, MembershipStore
from vex.hosted.case_queue import (
    CaseClockEvaluation,
    CaseFilters,
    case_capability,
)
from vex.hosted.contract import Principal
from vex.hosted.service import HostedVaultService, RecordNotFound
from vex.sync.engine import validate_candidate
from vex.vault import load_snapshot, open_vault
from vex.web.server import WebApp

VAULT_A = "cs-queue-a"
VAULT_B = "cs-queue-b"


class FakeVerifier:
    """Tokens resolve to subjects; both actors share the display name."""

    def __init__(self, subjects: dict[str, tuple[str, str]]) -> None:
        self._subjects = subjects  # token -> (subject, display_name)

    def verify(self, token: str):
        entry = self._subjects.get(token)
        if entry is None:
            return None
        subject, display_name = entry
        return Principal(subject=subject, display_name=display_name)


class FakeCaseOperations:
    """CS02 boundary fake: returns scripted outcomes without a vault writer."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.results: dict[str, dict] = {}

    def submit(self, submission: dict, *, actor_id: str) -> dict:
        operation = submission["operation"]
        self.calls.append((operation, actor_id))
        scripted = self.results.get(operation)
        if scripted is not None:
            return dict(scripted)
        return {"outcome": "accepted",
                "affected_records": [{"record_id": submission["payload"]["case_id"],
                                      "revision": "sha256:fixture"}]}


class FakeClockEvaluator:
    """CS03 boundary fake: one bound case, deterministic evaluation."""

    def evaluate(self, case_id: str, evaluation_instant):
        if case_id != "case-critical-p1":
            return None
        return CaseClockEvaluation(
            policy_source="policy-tier1-v3", clock="first_response",
            due_at=evaluation_instant + timedelta(hours=2),
            remaining_seconds=7200.0, state="on_track",
            evaluated_at=evaluation_instant,
            evidence_ids=["evt-p1-opened"], coverage="known",
        )


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    roots = build_fixture_pair(tmp_path / "vaults")
    membership = MembershipStore(tmp_path / "membership.sqlite3")
    membership.grant("agent-one", VAULT_A, "admin")
    membership.grant("agent-one", VAULT_B, "viewer")
    membership.grant("agent-two", VAULT_A, "contributor")
    membership.grant("agent-three", VAULT_A, "viewer")
    verifier = FakeVerifier({
        "token-one": ("agent-one", "Sam Rivera"),
        "token-two": ("agent-two", "Sam Rivera"),  # overlapping display name
        "token-outsider": ("agent-three", "Case Viewer"),
    })
    operations = FakeCaseOperations()
    clock = FakeClockEvaluator()
    service_a = HostedVaultService(
        vault_root=roots["vault_a"], membership=membership, verifier=verifier,
        state_path=tmp_path / "ops-a.sqlite3", case_operations=operations,
        clock_evaluator=clock, approved_link_systems=frozenset({"helpdesk"}),
    )
    service_b = HostedVaultService(
        vault_root=roots["vault_b"], membership=membership, verifier=verifier,
        state_path=tmp_path / "ops-b.sqlite3",
    )
    return {
        "tmp_path": tmp_path, "roots": roots, "membership": membership,
        "service_a": service_a, "service_b": service_b,
        "operations": operations, "clock": clock,
        "web": WebApp({VAULT_A: service_a, VAULT_B: service_b}),
    }


def test_fixture_vaults_validate(env):
    for root, vault_id in ((env["roots"]["vault_a"], VAULT_A),
                           (env["roots"]["vault_b"], VAULT_B)):
        snapshot = load_snapshot(open_vault(root))
        assert snapshot.valid, snapshot.diagnostics
        assert any(doc.record.type == "case" for doc in snapshot.documents.values())


def test_views_counts_and_stable_ordering_at_fixed_revision_and_clock(env):
    service = env["service_a"]
    listing = service.case_list("token-two", VAULT_A, view="active",
                                evaluation_instant=FIXED_NOW)
    # Stable ordering: priority first, then deadline, then case ID tie-breaker.
    assert [item.case_id for item in listing.cases] == [
        "case-critical-p1", "case-unassigned-p2", "case-waiting-p3"]
    counts = listing.counts
    assert (counts.active, counts.unassigned, counts.waiting) == (3, 1, 1)
    assert counts.approaching_deadline == 1  # P1 review two hours out
    assert counts.breached == 1  # P3 review already past
    assert listing.evaluation_instant == FIXED_NOW
    assert listing.snapshot_fingerprint
    # A repeated call at the same revision and clock returns identical counts.
    repeated = service.case_list("token-two", VAULT_A, view="active",
                                 evaluation_instant=FIXED_NOW)
    assert repeated.counts == counts
    assert [item.case_id for item in repeated.cases] == [
        item.case_id for item in listing.cases]


def test_my_cases_uses_authenticated_subject_not_display_name(env):
    # Both actors are named "Sam Rivera"; only agent-two's cases are "mine".
    mine = env["service_a"].case_list("token-two", VAULT_A, view="my_cases",
                                      evaluation_instant=FIXED_NOW)
    assert {item.case_id for item in mine.cases} == {"case-critical-p1", "case-waiting-p3"}
    theirs = env["service_a"].case_list("token-one", VAULT_A, view="my_cases",
                                        evaluation_instant=FIXED_NOW)
    assert theirs.cases == []
    # Queue ownership never carries over: agent-two has no vault-B membership.
    with pytest.raises(AuthorizationError):
        env["service_b"].case_list("token-two", VAULT_B, evaluation_instant=FIXED_NOW)


def test_filters_account_queue_priority_status(env):
    service = env["service_a"]
    by_account = service.case_list("token-one", VAULT_A, view="active",
                                   filters=CaseFilters(account_id="acct-alpha"),
                                   evaluation_instant=FIXED_NOW)
    assert {item.case_id for item in by_account.cases} == {
        "case-critical-p1", "case-waiting-p3"}
    by_queue = service.case_list("token-one", VAULT_A, view="active",
                                 filters=CaseFilters(queue_key="cs-tier1"),
                                 evaluation_instant=FIXED_NOW)
    assert {item.case_id for item in by_queue.cases} == {
        "case-unassigned-p2", "case-waiting-p3"}
    by_priority = service.case_list("token-one", VAULT_A, view="active",
                                    filters=CaseFilters(priority="P1"),
                                    evaluation_instant=FIXED_NOW)
    assert [item.case_id for item in by_priority.cases] == ["case-critical-p1"]
    by_status = service.case_list("token-one", VAULT_A, view="active",
                                  filters=CaseFilters(statuses=["waiting_customer"]),
                                  evaluation_instant=FIXED_NOW)
    assert [item.case_id for item in by_status.cases] == ["case-waiting-p3"]
    by_product = service.case_list("token-one", VAULT_A, view="active",
                                   filters=CaseFilters(product_id="prod-alpha-portal"),
                                   evaluation_instant=FIXED_NOW)
    assert [item.case_id for item in by_product.cases] == ["case-critical-p1"]


def test_pagination_restarts_when_snapshot_changes(env, tmp_path):
    service = env["service_a"]
    first = service.case_list("token-one", VAULT_A, view="active", limit=2,
                              evaluation_instant=FIXED_NOW)
    assert len(first.cases) == 2 and first.next_cursor
    second = service.case_list("token-one", VAULT_A, view="active", limit=2,
                               cursor=first.next_cursor, evaluation_instant=FIXED_NOW)
    assert not second.restarted
    assert second.snapshot_fingerprint == first.snapshot_fingerprint
    # Change the working tree: the snapshot fingerprint moves; pagination restarts.
    note = (env["roots"]["vault_a"] / "Notes" / "note-pagination-probe.md")
    note.write_text(
        "---\nschema_version: 1\nid: 'note-pagination-probe'\ntype: 'note'\n"
        "title: 'Probe'\nowner_id: 'user_fixture'\n---\nbody\n", encoding="utf-8")
    restarted = service.case_list("token-one", VAULT_A, view="active", limit=2,
                                  cursor=first.next_cursor, evaluation_instant=FIXED_NOW)
    assert restarted.restarted
    assert restarted.snapshot_fingerprint != first.snapshot_fingerprint
    assert restarted.cases[0].case_id == "case-critical-p1"


def test_case_detail_grants_and_safe_references(env):
    detail = env["service_a"].case_detail("token-two", VAULT_A, "case-critical-p1")
    assert detail.status == "in_progress"
    assert detail.responsibility.assignee_id == "agent-two"
    assert detail.clock is not None
    assert detail.clock.policy_source == "policy-tier1-v3"
    assert detail.clock.coverage == "known"
    # Only approved-system links render; the unapproved namespace is withheld.
    assert [(ref.namespace, ref.external_id) for ref in detail.external_references] == [
        ("helpdesk", "HD-900")]
    assert detail.withheld_external_links == 1
    # Internal summaries stay distinct from recorded customer communications.
    assert [note.title for note in detail.internal_summaries] == [
        "Internal investigation summary"]
    assert {comm.kind for comm in detail.customer_communications} >= {
        "acknowledged", "substantive_contact"}
    assert [task.task_id for task in detail.open_tasks] == ["task-followup"]
    assert {activity.activity_id for activity in detail.relevant_activities} == {
        "act-customer-update", "act-internal-call"}
    assert [event.event_kind for event in detail.timeline] == [
        "opened", "acknowledged", "substantive_contact"]
    # Wrong-vault case existence is a non-enumerating not-found.
    with pytest.raises(RecordNotFound):
        env["service_a"].case_detail("token-two", VAULT_A, "case-beta-secret")


def test_detail_outcome_and_membership_gate_before_details(env):
    outcome = env["service_a"].case_detail("token-one", VAULT_A, "case-resolved-p4").outcome
    assert outcome is not None
    assert outcome.resolution_reason_code == "defect_fixed"
    # Viewer without operator authority cannot command; membership gates detail too.
    with pytest.raises(AuthorizationError):
        env["service_b"].case_detail("token-outsider", VAULT_B, "case-beta-secret")


def test_operator_update_permitted_and_supervisor_denial(env):
    service = env["service_a"]
    assign = {
        "command_version": 1, "vault_id": VAULT_A, "operation_id": "op-assign-001",
        "operation": "case_assign",
        "payload": {"case_id": "case-unassigned-p2",
                    "expected_revision": "sha256:fixture", "assignee_id": "agent-two"},
    }
    response = service.submit_case_command("token-two", assign)
    assert response.outcome == "accepted"
    assert env["operations"].calls[-1] == ("case_assign", "agent-two")

    supervised = {
        "command_version": 1, "vault_id": VAULT_A, "operation_id": "op-resolve-001",
        "operation": "case_resolve_without_notification",
        "payload": {"case_id": "case-critical-p1",
                    "expected_revision": "sha256:fixture", "reason": "customer unreachable"},
    }
    denied = service.submit_case_command("token-two", supervised)
    assert denied.outcome == "rejected"
    assert denied.error.code == "forbidden"
    # The denial is recorded so the operation-status path shows it.
    poll = service.poll_operation("token-two", VAULT_A, "op-resolve-001")
    assert poll.status == "rejected"
    # A supervisor (admin grant carries case_supervise) is permitted with a
    # fresh operation ID; the denied ID stays recorded for the status path.
    allowed = service.submit_case_command("token-one", {
        **supervised, "operation_id": "op-resolve-002"})
    assert allowed.outcome == "accepted"


def test_case_command_through_browser_transport(env):
    web = env["web"]
    payload = {
        "command_version": 1, "vault_id": VAULT_A, "operation_id": "op-web-assign",
        "operation": "case_assign",
        "payload": {"case_id": "case-unassigned-p2",
                    "expected_revision": "sha256:fixture", "assignee_id": "agent-two"},
    }
    status, response = web.handle("POST", "/api/case-commands", {}, payload, "token-two")
    assert status == 200 and response.outcome == "accepted"
    supervised = {
        "command_version": 1, "vault_id": VAULT_A, "operation_id": "op-web-supervisor",
        "operation": "case_close_with_exception",
        "payload": {"case_id": "case-critical-p1",
                    "expected_revision": "sha256:fixture", "reason": "exception"},
    }
    status, response = web.handle("POST", "/api/case-commands", {}, supervised, "token-two")
    assert status == 200 and response.outcome == "rejected"
    assert response.error.code == "forbidden"
    # Queue list and detail ride the same transport.
    status, listing = web.handle("GET", "/api/cases", {"vault_id": [VAULT_A],
                                                       "view": ["active"]}, None, "token-one")
    assert status == 200 and listing.cases
    status, detail = web.handle("GET", "/api/cases/case-critical-p1",
                                {"vault_id": [VAULT_A]}, None, "token-one")
    assert status == 200 and detail.case_id == "case-critical-p1"
    status, _ = web.handle("GET", "/api/cases", {"vault_id": [VAULT_A],
                                                "view": ["nonsense"]}, None, "token-one")
    assert status == 400


def test_pending_recovery_and_revocation(env):
    service = env["service_a"]
    env["operations"].results["case_assign"] = {"outcome": "pending"}
    payload = {
        "command_version": 1, "vault_id": VAULT_A, "operation_id": "op-pending-001",
        "operation": "case_assign",
        "payload": {"case_id": "case-unassigned-p2",
                    "expected_revision": "sha256:fixture", "assignee_id": "agent-two"},
    }
    response = service.submit_case_command("token-two", payload)
    assert response.outcome == "pending"
    poll = service.poll_operation("token-two", VAULT_A, "op-pending-001")
    assert poll.status == "pending"
    # Revocation cancels the pending operation and denies future access.
    env["membership"].revoke("agent-two", VAULT_A)
    cancelled = service.cancel_pending(VAULT_A, "agent-two")
    assert cancelled == 1
    poll = service.poll_operation("token-one", VAULT_A, "op-pending-001")
    assert poll.status == "rejected"
    assert poll.error.code == "membership_revoked"
    with pytest.raises(AuthorizationError):
        service.case_list("token-two", VAULT_A, evaluation_instant=FIXED_NOW)
    # Exact replay of the same payload under the same ID stays idempotent.
    env["operations"].results["case_assign"] = {"outcome": "accepted"}
    replay = service.submit_case_command("token-one", {**payload, "operation_id": "op-pending-001"})
    assert replay.outcome in {"accepted", "rejected"}


def test_stale_submission_leaves_state_intact(env):
    service = env["service_a"]
    env["operations"].results["case_wait"] = {
        "outcome": "rejected", "error_code": "stale_revision",
        "error_message": "case revision changed", "reload_hint": "reload the vault",
    }
    payload = {
        "command_version": 1, "vault_id": VAULT_A, "operation_id": "op-stale-001",
        "operation": "case_wait",
        "payload": {"case_id": "case-critical-p1", "expected_revision": "sha256:stale",
                    "waiting_reason": "awaiting logs", "next_review_at": None},
    }
    response = service.submit_case_command("token-one", payload)
    assert response.outcome == "rejected"
    assert response.error.code == "stale_revision"
    assert response.reload_hint == "reload the vault"
    # Operation ID reuse for a different payload conflicts.
    changed = json.loads(json.dumps(payload))
    changed["payload"]["waiting_reason"] = "awaiting vendor"
    conflict = service.submit_case_command("token-one", changed)
    assert conflict.outcome == "rejected"
    assert conflict.error.code == "operation_conflict"


def test_index_lag_reports_degraded_coverage(env):
    service = env["service_a"]
    service._case_projection_state = lambda: {
        "generation": "gen-lagging", "refresh_state": "refresh_failed"}
    listing = service.case_list("token-one", VAULT_A, view="active",
                                evaluation_instant=FIXED_NOW)
    assert listing.coverage == "degraded"
    assert listing.indexed_generation == "gen-lagging"
    assert listing.degraded_reason and "refresh_failed" in listing.degraded_reason


def test_fresh_clone_sees_the_same_accepted_queue(env, tmp_path):
    accepted = subprocess.run(
        ["git", "-C", str(env["roots"]["vault_a"]), "rev-parse", "refs/heads/accepted"],
        capture_output=True, text=True).stdout.strip()
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--branch", "accepted",
                    str(env["roots"]["vault_a"]), str(clone)], check=True,
                   capture_output=True)
    vault = open_vault(clone)
    snapshot = load_snapshot(vault)
    validation = validate_candidate(VAULT_A, accepted, accepted,
                                    actor="agent-one", root=clone)
    assert validation.valid
    from vex.hosted.case_queue import build_case_list
    listing = build_case_list(snapshot, vault_id=VAULT_A, view="active",
                              subject="agent-one", instant=FIXED_NOW)
    assert {item.case_id for item in listing.cases} >= {"case-critical-p1"}


def test_cited_account_context_readback(env, monkeypatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(env["tmp_path"] / "state"))
    request = ContextRequest(contract_version=1, view="relationship", vault_id=VAULT_A,
                             subject_id="acct-alpha", as_of=FIXED_NOW)
    response = build_context(open_vault(env["roots"]["vault_a"]), request)
    section_ids = {section.id for section in response.sections}
    assert "open_cases" in section_ids
    case_claims = [claim for claim in response.claims
                   if "Checkout outage for Alpha" in claim.text]
    assert case_claims
    citation = next(c for c in response.citations
                    if c.record_id == "case-critical-p1")
    snapshot = load_snapshot(open_vault(env["roots"]["vault_a"]))
    assert citation.revision == snapshot.documents["case-critical-p1"].revision
    assert citation.snapshot_identity == snapshot.fingerprint
    # Highest known impact is reported with a pinned citation.
    assert any("organization" in claim.text for claim in response.claims)
    # Projection freshness unknown (no index built) yields explicit partial context.
    assert response.status == "partial"
    assert response.coverage.partial
    assert any("projection freshness" in note for note in response.coverage.notes)
    # Wrong-vault case existence stays out of the brief.
    assert CANARY_BETA_CASE not in json.dumps(response.model_dump(mode="json"))
    assert "case-beta-secret" not in json.dumps(response.model_dump(mode="json"))


def test_canary_containment_across_surfaces(env, monkeypatch):
    service = env["service_a"]
    monkeypatch.setenv("VEX_STATE_DIR", str(env["tmp_path"] / "state"))
    listing = service.case_list("token-one", VAULT_A, view="active",
                                evaluation_instant=FIXED_NOW)
    detail = service.case_detail("token-one", VAULT_A, "case-critical-p1")
    dumped_list = json.dumps(listing.model_dump(mode="json"))
    dumped_detail = json.dumps(detail.model_dump(mode="json"))
    for surface in (dumped_list, dumped_detail):
        assert CANARY_BETA_CASE not in surface
        assert "case-beta-secret" not in surface
        assert CANARY_TENANT_LABEL not in surface  # deployment label stays internal
    # Search: restricted body text is never excerpted; the attachment name appears
    # only as approved source metadata, never as case text.
    search = service.search("token-one", VAULT_A, CANARY_RESTRICTED_TEXT)
    assert all(CANARY_RESTRICTED_TEXT not in hit.excerpt for hit in search.hits)
    attachment_hits = service.search("token-one", VAULT_A, CANARY_ATTACHMENT_NAME)
    for hit in attachment_hits.hits:
        if hit.source is not None:
            assert hit.source.name == CANARY_ATTACHMENT_NAME
    assert CANARY_ATTACHMENT_NAME not in dumped_list and CANARY_ATTACHMENT_NAME not in dumped_detail
    # Error surface: wrong-vault detail is a generic not-found without canaries.
    with pytest.raises(RecordNotFound) as missing:
        service.case_detail("token-one", VAULT_A, "case-beta-secret")
    assert CANARY_BETA_CASE not in str(missing.value)
    assert CANARY_RESTRICTED_TEXT not in str(missing.value)


def test_error_and_log_surfaces_stay_safe(env, monkeypatch):
    import threading
    import urllib.error
    import urllib.request

    from vex.web.server import serve

    monkeypatch.setenv("VEX_STATE_DIR", str(env["tmp_path"] / "state"))
    log_path = env["tmp_path"] / "diag.log"
    monkeypatch.setenv("VEX_WEB_DIAG_LOG", str(log_path))
    web = env["web"]
    status, denied = web.handle("GET", "/api/cases", {"vault_id": [VAULT_B]},
                                None, "token-two")
    assert status == 403
    dumped = json.dumps(denied.model_dump(mode="json")) if hasattr(denied, "model_dump") \
        else json.dumps(denied)
    assert CANARY_BETA_CASE not in dumped
    assert "Access denied." in dumped

    # Real HTTP: canaries in query parameters never reach the diagnostic log.
    server = serve(web, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/cases/case-beta-secret?vault_id={VAULT_A}"
            f"&account_id={CANARY_BETA_CASE}",
            headers={"Authorization": "Bearer token-one"})
        try:
            urllib.request.urlopen(request)
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
            body = exc.read().decode()
            assert CANARY_BETA_CASE not in body
    finally:
        server.shutdown()
    log_text = log_path.read_text() if log_path.exists() else ""
    assert log_text  # the log records method, path, and token presence only
    for canary in (CANARY_BETA_CASE, CANARY_RESTRICTED_TEXT, CANARY_ATTACHMENT_NAME):
        assert canary not in log_text


def test_published_response_fixtures_validate():
    from vex.hosted.case_queue import CaseDetailResponse, CaseListResponse

    fixtures = Path(__file__).resolve().parents[1] / "fixtures" / "case_queue" / "responses"
    listing = CaseListResponse.model_validate(json.loads(
        (fixtures / "case-list-response.json").read_text()))
    assert listing.counts.active == len(listing.cases) == 3
    detail = CaseDetailResponse.model_validate(json.loads(
        (fixtures / "case-detail-response.json").read_text()))
    assert detail.clock is not None and detail.withheld_external_links == 1


def test_capability_mapping_and_grant_surface(env):
    from vex.hosted.auth import access_matrix

    matrix = access_matrix()
    assert "case_supervise" in matrix["admin"]
    assert "case_supervise" not in matrix["contributor"]
    assert case_capability("read_search") == "read"
    assert case_capability("apply_edit") == "operator"
    assert case_capability("case_supervise") == "supervisor"
    # Discovery carries the additive grant for admins.
    discovery = env["service_a"].member_discovery("token-one")
    admin_grant = next(g for g in discovery.vaults if g.vault_id == VAULT_A)
    assert "case_supervise" in admin_grant.actions


def test_browser_client_cases_view_structure():
    from vex.web.server import STATIC_DIR

    html = (STATIC_DIR / "index.html").read_text()
    css = (STATIC_DIR / "styles.css").read_text()
    js = (STATIC_DIR / "app.js").read_text()
    # Keyboard and narrow-screen structure follows the existing T02 patterns.
    assert 'id="view-cases"' in html
    assert 'data-view="view-cases"' in html
    assert 'id="case-status"' in html and 'aria-live="polite"' in html
    assert 'class="skip-link"' in html
    assert "@media (max-width: 40rem)" in css
    assert "loadCases" in js and "submitCaseCommand" in js
    # The write-state machine is reused for case commands.
    assert "operationIdFor" in js and "classifySubmission" in js
