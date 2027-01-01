"""CS07 acceptance suite: internal reminders and engineering integration, all fakes.

Every scenario is credential-free: no network, no live sends, no customer contact, and
no automation enabled without authorization. Delivery uses fake internal destination
transports; clock results come from the real CS03 evaluator over a fixture policy store;
case reads and revisions come from the real CS02 operations service; actors are
authorized through the existing T01 membership grants.

Acceptance proofs (each test or group): reviewed preview, activation, deduplication
across concurrent workers, restart, pause, bounded retry, revoked grants, rollback,
uncertain-delivery holds with operator recovery, missed-job view, manual fallback,
engineering observation with freshness/provenance/safe errors, the two-institution
single-issue case, prohibited destinations, outbound scope gates, stable action IDs,
aggregate outcomes without leaks, and operator sign-off recorded as pending before a
live rule is enabled.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from vex.hosted.auth import MembershipStore
from vex.support.automation import (
    AWAITING_LIVE_REASON,
    AutomationError,
    AutomationStore,
    DestinationRegistry,
    EngineeringIntegration,
    EngineeringSystemRegistry,
    PermanentDeliveryError,
    ReminderRule,
    ReminderService,
    RetryableDeliveryError,
    RuleAdministration,
    RuleStore,
    UncertainDeliveryError,
    VaultCaseBoundary,
    VaultClockBoundary,
    action_key,
    automation_state_path,
)
from vex.support.service_levels import PolicyStore, ServicePolicy
from vex.vault import apply_batch, initialize_vault, load_snapshot

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "support_automation"
VAULT_ID = "vault-fixture"
NOW = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)

ADMIN = "subject-admin"
REVIEWER = "subject-reviewer"
OPERATOR = "subject-operator"
OPERATOR_TWO = "subject-operator-two"
UNAUTHORIZED = "subject-unauthorized"

CANARY_PRIVATE = "CANARY-PRIVATE-CS07"
CANARY_EXTERNAL = "CANARY-EXTERNAL-PAYLOAD-CS07"


# --- harness ------------------------------------------------------------------

def fixture_policy() -> ServicePolicy:
    """Continuous-UTC internal default so clock arithmetic is exact and deterministic."""
    return ServicePolicy.model_validate({
        "contract_version": 1,
        "policy_id": "pol-fixture",
        "version": 1,
        "name": "Fixture continuous policy",
        "applies_as": "internal_default",
        "target": {"account_id": "*"},
        "calendar": {"calendar_id": "cal-continuous", "version": 1,
                     "timezone": "UTC", "continuous": True},
        "clocks": {
            "first_response": {"target_seconds": 14400, "pause_allowed": False},
            "next_update": {"target_seconds": 86400, "pause_allowed": False},
            "resolution": {"target_seconds": 172800, "pause_allowed": False},
        },
    })


def case_frontmatter(case_id: str, title: str, received: datetime, *,
                     account: str = "acct-north", body: str = "") -> dict[str, Any]:
    return {
        "operation": "create",
        "frontmatter": {
            "schema_version": 1, "id": case_id, "type": "case", "title": title,
            "owner_id": ADMIN, "account_id": account,
            "impact_extent": "team", "workaround_available": "unknown",
            "urgency": "moderate", "classification": "question",
            "queue_key": "cs-general", "assignee_state": "unassigned",
            "received_at": received.isoformat(),
            "received_at_provenance": "verified_provider",
            "status": "new", "severity": "high", "priority": "P2",
        },
        "body": body,
    }


def opened_event(case_id: str, at: datetime) -> dict[str, Any]:
    return {
        "operation": "create",
        "frontmatter": {
            "schema_version": 1, "id": f"evt-{case_id}", "type": "case_event",
            "title": f"Case opened {case_id}", "owner_id": ADMIN,
            "case_id": case_id, "event_kind": "opened", "sequence": 1,
            "actor_id": ADMIN, "occurred_at": at.isoformat(),
            "recorded_at": at.isoformat(),
        },
        "body": "",
    }


class FakeDestinationTransport:
    """Fake internal destination: records calls, never sends anything real."""

    def __init__(self, outcomes: list[str] | None = None):
        self.outcomes = list(outcomes or ["delivered"])
        self.calls: list[dict[str, Any]] = []

    def deliver(self, *, destination_id: str, payload: dict, idempotency_key: str) -> dict:
        self.calls.append({
            "destination_id": destination_id,
            "idempotency_key": idempotency_key,
            "payload": payload,
        })
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if outcome == "delivered":
            return {"outcome": "delivered", "receipt": f"receipt-{len(self.calls)}"}
        if outcome == "retryable":
            raise RetryableDeliveryError("retryable")
        if outcome == "uncertain":
            raise UncertainDeliveryError("uncertain")
        if outcome == "permanent":
            raise PermanentDeliveryError("rejected")
        raise RuntimeError(f"unknown fake outcome: {outcome}")


class FakeClock:
    """Injected clock boundary for identity/stability tests without a policy store."""

    def __init__(self, results: dict[str, dict[str, Any]]):
        self.results = results

    def clock_result(self, case_id: str, measure: str, evaluated_at: datetime):
        return self.results.get(case_id)


class Harness:
    """One fixture vault, one administration, one reminder service, all injected."""

    def __init__(self, tmp_path: Path, *, outcomes: list[str] | None = None,
                 seed_cases: bool = True):
        self.vault = initialize_vault(tmp_path / "vault", VAULT_ID)
        self.membership = MembershipStore(tmp_path / "membership.sqlite3")
        self.membership.grant(ADMIN, VAULT_ID, "admin")
        self.membership.grant(REVIEWER, VAULT_ID, "reviewer")
        self.membership.grant(OPERATOR, VAULT_ID, "contributor")
        self.membership.grant(OPERATOR_TWO, VAULT_ID, "contributor")
        if seed_cases:
            self._seed_cases()
        self.policy_store = PolicyStore(tmp_path / "policy-store")
        policy = fixture_policy()
        self.policy_store.save_policy(policy)
        self.policy_store.activate(policy.policy_id, policy.version,
                                   actor_id=ADMIN, decided_at=NOW)
        state_root = automation_state_path(self.vault)
        self.rule_store = RuleStore(state_root)
        self.automation = AutomationStore(state_root / "automation.sqlite3")
        self.destinations = DestinationRegistry.from_json(FIXTURES / "destinations.json")
        self.administration = RuleAdministration(
            vault_id=VAULT_ID, rules=self.rule_store, automation=self.automation,
            membership=self.membership, destinations=self.destinations,
        )
        self.cases = VaultCaseBoundary(self.vault)
        self.clock = VaultClockBoundary(self.vault, self.policy_store)
        self.transport = FakeDestinationTransport(outcomes)
        self.service = ReminderService(
            administration=self.administration, automation=self.automation,
            cases=self.cases, clock=self.clock, transport=self.transport,
        )

    def _seed_cases(self) -> None:
        changes: list[dict[str, Any]] = [
            {"operation": "create", "frontmatter": {
                "schema_version": 1, "id": "org-fixture", "type": "organization",
                "title": "Fixture Org", "owner_id": ADMIN,
                "domain": "fixture.example.test"}, "body": ""},
            {"operation": "create", "frontmatter": {
                "schema_version": 1, "id": "acct-north", "type": "account",
                "title": "North Account", "owner_id": ADMIN,
                "organization_id": "org-fixture"}, "body": ""},
            # Warning: due in 1h, inside the warning band and the rule threshold.
            case_frontmatter("case-warn", "Warn case", NOW - timedelta(hours=23),
                             body=f"Private operator notes {CANARY_PRIVATE}. Do not leak."),
            opened_event("case-warn", NOW - timedelta(hours=23)),
            # Breached: due 1h ago.
            case_frontmatter("case-breached", "Breached case", NOW - timedelta(hours=25)),
            opened_event("case-breached", NOW - timedelta(hours=25)),
            # On track: due in 23h.
            case_frontmatter("case-ontrack", "On-track case", NOW - timedelta(hours=1)),
            opened_event("case-ontrack", NOW - timedelta(hours=1)),
        ]
        apply_batch(self.vault, changes, actor_id=ADMIN, operation_id="op_cs07_seed")

    def activate_breached(self, *, actor: str = ADMIN, version: int = 1) -> None:
        rule = load_rule("update_breached_v1.json" if version == 1
                         else "update_breached_v2.json")
        self.administration.save_rule(rule, actor_id=actor)
        self.administration.activate(rule.rule_id, version, actor_id=actor, decided_at=NOW)

    def signoff(self, rule_id: str, *, actor: str = ADMIN) -> None:
        self.administration.enable_live(rule_id, actor_id=actor, decided_at=NOW)


def load_rule(name: str, **overrides: Any) -> ReminderRule:
    data = json.loads((FIXTURES / "rules" / name).read_text(encoding="utf-8"))
    data["vault_id"] = VAULT_ID
    data.update(overrides)
    return ReminderRule.model_validate(data)


def revision_of(vault, record_id: str) -> str:
    return load_snapshot(vault).documents[record_id].revision


# --- fixture and contract validation ------------------------------------------

def test_rule_fixtures_validate_and_disallowed_action_is_rejected() -> None:
    for name in ("update_due_soon_v1.json", "update_breached_v1.json",
                 "update_breached_v2.json", "equal_precedence_overlap.json"):
        rule = load_rule(name)
        assert rule.action == "operator_reminder"
    with pytest.raises(ValidationError):
        load_rule("page_action_rejected.json")  # paging stays with the staffed process
    with pytest.raises(ValidationError):
        load_rule("update_breached_v1.json", eligible_actors=[])
    with pytest.raises(ValidationError):
        load_rule("update_breached_v1.json",
                  conditions={"statuses": ["bogus_status"]})


def test_save_rule_requires_authorized_reviewer_and_approved_destination(
    tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    rule = load_rule("update_breached_v1.json")
    harness.administration.save_rule(rule, actor_id=ADMIN)  # exact repeat is fine
    with pytest.raises(AutomationError) as denied:
        harness.administration.save_rule(rule, actor_id=UNAUTHORIZED)
    assert denied.value.code == "forbidden"
    prohibited = load_rule("update_breached_v1.json",
                           rule_id="rule-prohibited-dest",
                           destination_id="dest-personal-email")
    with pytest.raises(AutomationError) as bad_dest:
        harness.administration.save_rule(prohibited, actor_id=ADMIN)
    assert bad_dest.value.code == "prohibited_destination"


# --- administration slice ------------------------------------------------------

def test_ambiguous_precedence_blocks_overlapping_activation(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()  # precedence 10, breached
    overlap = load_rule("equal_precedence_overlap.json")  # precedence 10, breached
    harness.administration.save_rule(overlap, actor_id=ADMIN)
    with pytest.raises(AutomationError) as ambiguous:
        harness.administration.activate(overlap.rule_id, 1, actor_id=ADMIN, decided_at=NOW)
    assert ambiguous.value.code == "ambiguous_precedence"
    # A distinct precedence is resolvable: the higher rule wins, activation proceeds.
    higher = load_rule("equal_precedence_overlap.json", precedence=20,
                       rule_id="rule-high-precedence")
    harness.administration.save_rule(higher, actor_id=ADMIN)
    result = harness.administration.activate(higher.rule_id, 1, actor_id=ADMIN,
                                             decided_at=NOW)
    assert result["status"] == "activated"


def test_warning_and_breached_rules_do_not_overlap(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.administration.save_rule(load_rule("update_due_soon_v1.json"), actor_id=ADMIN)
    harness.administration.activate("rule-update-due-soon", 1, actor_id=ADMIN,
                                    decided_at=NOW)
    # Same precedence, different trigger state: distinct, non-overlapping activation.
    harness.administration.save_rule(load_rule("update_breached_v1.json"), actor_id=ADMIN)
    harness.administration.activate("rule-update-breached", 1, actor_id=ADMIN,
                                    decided_at=NOW)
    assert harness.administration.current_version("rule-update-due-soon") == 1
    assert harness.administration.current_version("rule-update-breached") == 1


def test_pending_decisions_stay_bound_to_their_rule_version(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached(version=1)
    harness.administration.save_rule(load_rule("update_breached_v2.json"), actor_id=ADMIN)
    assert harness.administration.current_version("rule-update-breached") == 1
    pending = harness.administration.pending_versions("rule-update-breached")
    assert any(item["version"] == 2 and not item["decided"] for item in pending)
    # Activating v2 makes it current; v1 stays recorded but replaced.
    harness.administration.activate("rule-update-breached", 2, actor_id=ADMIN,
                                    decided_at=NOW)
    assert harness.administration.current_version("rule-update-breached") == 2


def test_activation_denied_for_unauthorized_and_revoked_actors(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.administration.save_rule(load_rule("update_breached_v1.json"), actor_id=ADMIN)
    with pytest.raises(AutomationError):
        harness.administration.activate("rule-update-breached", 1,
                                        actor_id=UNAUTHORIZED, decided_at=NOW)
    harness.administration.activate("rule-update-breached", 1, actor_id=REVIEWER,
                                    decided_at=NOW)
    harness.membership.revoke(REVIEWER, VAULT_ID)
    with pytest.raises(AutomationError) as revoked:
        harness.administration.pause("rule-update-breached", actor_id=REVIEWER,
                                     decided_at=NOW)
    assert revoked.value.code == "forbidden"


# --- preview and delivery gates ---------------------------------------------------

def test_dry_run_preview_targets_exclusions_and_creates_no_jobs(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()
    preview = harness.service.preview(now=NOW)
    assert preview["dry_run"] is True
    by_case = {item["case_id"]: item for item in preview["items"]}
    assert by_case["case-breached"]["target"] is True
    assert by_case["case-breached"]["decision"] == "schedule"
    assert by_case["case-ontrack"]["target"] is False
    assert by_case["case-ontrack"]["reason"] == "clock_state_is_on_track"
    assert by_case["case-warn"]["reason"] == "clock_state_is_warning"
    assert harness.automation.job_counts() == {}  # preview changes nothing
    assert len(harness.transport.calls) == 0


def test_preview_shows_recipients_and_approved_payload_without_private_text(
    tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()
    preview = harness.service.preview(now=NOW)
    target = next(item for item in preview["items"] if item["case_id"] == "case-breached")
    assert target["recipients"] == [OPERATOR, OPERATOR_TWO]
    payload = target["payload"]
    assert payload["kind"] == "operator_reminder"
    assert payload["page"] is False
    assert payload["recipients"] == [OPERATOR, OPERATOR_TWO]
    assert CANARY_PRIVATE not in json.dumps(preview, sort_keys=True)


def test_signoff_pending_blocks_live_delivery_until_authorized(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()  # activated, not live
    scan = harness.service.scan(now=NOW)
    assert scan["scheduled"] == 1
    delivery = harness.service.deliver_due(now=NOW)
    assert delivery == {"awaiting_signoff": 1}
    assert len(harness.transport.calls) == 0
    pending = harness.administration.pending_live_enablements()
    assert pending[0]["rule_id"] == "rule-update-breached"
    assert pending[0]["awaiting"] == AWAITING_LIVE_REASON
    # Operator sign-off enables the live rule; held work returns to scheduled.
    harness.signoff("rule-update-breached")
    delivery = harness.service.deliver_due(now=NOW)
    assert delivery == {"delivered": 1}
    assert len(harness.transport.calls) == 1


def test_deduplication_across_concurrent_workers(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    worker_b = ReminderService(
        administration=harness.administration, automation=harness.automation,
        cases=harness.cases, clock=harness.clock, transport=harness.transport,
    )
    first = harness.service.scan(now=NOW)
    second = worker_b.scan(now=NOW)
    assert first["scheduled"] == 1
    assert second["scheduled"] == 0
    assert second["deduped"] == 1
    # A concurrent claim on the same job coalesces instead of double-delivering.
    job = harness.automation.jobs_for_case("case-breached")[0]
    claimed = harness.automation.claim_job(job["action_key"], NOW)
    assert claimed is not None
    assert harness.automation.claim_job(job["action_key"], NOW) is None


def test_restart_preserves_durable_state_and_does_not_redeliver(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    # Simulate a restart: fresh service and store objects over the same durable path.
    restarted_automation = AutomationStore(automation_state_path(harness.vault)
                                           / "automation.sqlite3")
    restarted = ReminderService(
        administration=harness.administration, automation=restarted_automation,
        cases=harness.cases, clock=harness.clock, transport=harness.transport,
    )
    delivery = restarted.deliver_due(now=NOW)
    assert delivery == {"delivered": 1}
    # A second pass after restart never re-delivers the delivered job.
    assert restarted.deliver_due(now=NOW) == {}
    assert len(harness.transport.calls) == 1


def test_pause_stops_scheduling_and_holds_scheduled_jobs(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    harness.administration.pause("rule-update-breached", actor_id=ADMIN, decided_at=NOW)
    assert harness.service.scan(now=NOW)["scheduled"] == 0  # paused rule schedules nothing
    delivery = harness.service.deliver_due(now=NOW)
    assert delivery == {"paused": 1}
    assert len(harness.transport.calls) == 0
    harness.administration.resume("rule-update-breached", actor_id=ADMIN, decided_at=NOW)
    delivery = harness.service.deliver_due(now=NOW)
    assert delivery == {"delivered": 1}
    assert len(harness.transport.calls) == 1


def test_bounded_retry_then_success(tmp_path: Path) -> None:
    harness = Harness(tmp_path, outcomes=["retryable", "retryable", "delivered"])
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    first = harness.service.deliver_due(now=NOW)
    assert first == {"retry_pending": 1}
    later = harness.service.deliver_due(now=NOW + timedelta(minutes=1))
    assert later == {"retry_pending": 1}
    final = harness.service.deliver_due(now=NOW + timedelta(minutes=2))
    assert final == {"delivered": 1}
    assert len(harness.transport.calls) == 3


def test_retry_exhaustion_ends_failed_final(tmp_path: Path) -> None:
    harness = Harness(tmp_path, outcomes=["retryable"])
    harness.service.max_attempts = 2
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    harness.service.deliver_due(now=NOW)
    delivery = harness.service.deliver_due(now=NOW + timedelta(minutes=1))
    assert delivery == {"retry_exhausted": 1}
    job = harness.automation.jobs_for_case("case-breached")[0]
    assert job["status"] == "failed_final"
    assert job["error_code"] == "retryable"
    assert len(harness.transport.calls) == 2


def test_uncertain_without_dedup_holds_for_operator_reconciliation(tmp_path: Path) -> None:
    harness = Harness(tmp_path, outcomes=["uncertain", "delivered"])
    rule = load_rule("update_breached_v1.json", rule_id="rule-board",
                     destination_id="dest-no-dedup-board")
    harness.administration.save_rule(rule, actor_id=ADMIN)
    harness.administration.activate(rule.rule_id, 1, actor_id=ADMIN, decided_at=NOW)
    harness.signoff(rule.rule_id)
    harness.service.scan(now=NOW)
    delivery = harness.service.deliver_due(now=NOW)
    assert delivery == {"held_uncertain": 1}
    assert len(harness.transport.calls) == 1  # held before any resend
    key = harness.automation.jobs_for_case("case-breached")[0]["action_key"]
    # Resend only after operator reconciliation; the rebind re-passes every gate.
    harness.service.reconcile(key, decision="resend", actor_id=OPERATOR, now=NOW)
    delivery = harness.service.deliver_due(now=NOW)
    assert delivery == {"delivered": 1}
    assert len(harness.transport.calls) == 2


def test_uncertain_hold_can_be_dismissed_instead_of_resent(tmp_path: Path) -> None:
    harness = Harness(tmp_path, outcomes=["uncertain"])
    rule = load_rule("update_breached_v1.json", rule_id="rule-board",
                     destination_id="dest-no-dedup-board")
    harness.administration.save_rule(rule, actor_id=ADMIN)
    harness.administration.activate(rule.rule_id, 1, actor_id=ADMIN, decided_at=NOW)
    harness.signoff(rule.rule_id)
    harness.service.scan(now=NOW)
    assert harness.service.deliver_due(now=NOW) == {"held_uncertain": 1}
    key = harness.automation.jobs_for_case("case-breached")[0]["action_key"]
    harness.service.reconcile(key, decision="dismiss", actor_id=OPERATOR, now=NOW)
    job = harness.automation.get_job(key)
    assert job["status"] == "dismissed"
    assert len(harness.transport.calls) == 1  # never resent after dismissal


def test_destination_dedup_allows_safe_retry_with_same_key(tmp_path: Path) -> None:
    harness = Harness(tmp_path, outcomes=["uncertain", "delivered"])
    harness.activate_breached()  # dest-operator-queue has dedup_support
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    first = harness.service.deliver_due(now=NOW)
    assert first == {"retry_pending": 1}  # dedup makes the resend safe
    second = harness.service.deliver_due(now=NOW + timedelta(minutes=1))
    assert second == {"delivered": 1}
    keys = [call["idempotency_key"] for call in harness.transport.calls]
    assert len(keys) == 2 and keys[0] == keys[1]  # same idempotency key, no double send


def test_revoked_grant_blocks_delivery_and_regrant_resends(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    harness.membership.revoke(OPERATOR, VAULT_ID)
    harness.membership.revoke(OPERATOR_TWO, VAULT_ID)
    delivery = harness.service.deliver_due(now=NOW)
    assert delivery == {"blocked_revoked_grant": 1}
    assert len(harness.transport.calls) == 0
    harness.membership.grant(OPERATOR, VAULT_ID, "contributor")
    key = harness.automation.jobs_for_case("case-breached")[0]["action_key"]
    harness.service.reconcile(key, decision="resend", actor_id=ADMIN, now=NOW)
    delivery = harness.service.deliver_due(now=NOW)
    assert delivery == {"delivered": 1}
    assert harness.transport.calls[0]["payload"]["recipients"] == [OPERATOR]


def test_stale_revision_holds_and_operator_reconciles(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    # The case changes before delivery: re-evaluation holds the reminder.
    apply_batch(harness.vault, [{
        "operation": "update", "record_id": "case-breached",
        "expected_revision": revision_of(harness.vault, "case-breached"),
        "body_replacement": "Updated operator notes after the schedule.",
    }], actor_id=ADMIN, operation_id="op_cs07_case_change")
    delivery = harness.service.deliver_due(now=NOW)
    assert delivery == {"stale_revision": 1}
    assert len(harness.transport.calls) == 0
    key = harness.automation.jobs_for_case("case-breached")[0]["action_key"]
    harness.service.reconcile(key, decision="resend", actor_id=ADMIN, now=NOW)
    delivery = harness.service.deliver_due(now=NOW)
    assert delivery == {"delivered": 1}
    job = harness.automation.get_job(key)
    assert job["case_revision"] == revision_of(harness.vault, "case-breached")


def test_rollback_stops_future_actions_and_preserves_delivered(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached(version=1)
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    harness.service.deliver_due(now=NOW)  # v1 job delivered and preserved
    harness.administration.save_rule(load_rule("update_breached_v2.json"), actor_id=ADMIN)
    harness.administration.activate("rule-update-breached", 2, actor_id=ADMIN,
                                    decided_at=NOW)
    harness.service.scan(now=NOW)  # v2 schedules a new action key
    v2_jobs = [job for job in harness.automation.jobs_for_case("case-breached")
               if job["rule_version"] == 2]
    assert len(v2_jobs) == 1
    # Rollback to v1: the replaced version's future actions stop.
    harness.administration.rollback("rule-update-breached", 1, actor_id=ADMIN,
                                    decided_at=NOW)
    assert harness.administration.current_version("rule-update-breached") == 1
    delivery = harness.service.deliver_due(now=NOW)
    assert delivery == {"superseded": 1}
    delivered = [job for job in harness.automation.jobs_for_case("case-breached")
                 if job["status"] == "delivered"]
    assert len(delivered) == 1  # already-approved writes preserved
    assert delivered[0]["rule_version"] == 1


# --- missed work, manual fallback, paging boundary --------------------------------

def test_missed_jobs_view_and_manual_fallback_recorded_not_sent(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    # The worker was down: the scheduled job is missed, not silently dropped.
    missed = harness.service.missed_jobs(NOW + timedelta(hours=2), grace_seconds=3600)
    assert len(missed) == 1
    marked = harness.service.mark_missed(NOW + timedelta(hours=2), grace_seconds=3600)
    assert marked["missed"] == 1
    assert harness.automation.jobs_for_case("case-breached")[0]["status"] == "missed"
    fallback = harness.service.record_manual_fallback(
        "case-breached", actor_id=OPERATOR, note="Operator followed up by phone.",
        now=NOW + timedelta(hours=2))
    assert fallback["recorded"] is True
    assert fallback["sent"] is False
    assert len(harness.transport.calls) == 0
    events = harness.automation.recent_events("manual_fallback")
    assert events and json.loads(events[0]["detail_json"])["case_id"] == "case-breached"
    # The missed job is reconcilable: resend returns it to scheduled.
    key = missed[0]["action_key"]
    harness.service.reconcile(key, decision="resend", actor_id=OPERATOR,
                              now=NOW + timedelta(hours=2))
    assert harness.automation.get_job(key)["status"] == "scheduled"


def test_reminders_never_page_and_leave_case_records_untouched(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    before = revision_of(harness.vault, "case-breached")
    harness.service.scan(now=NOW)
    harness.service.deliver_due(now=NOW)
    after = revision_of(harness.vault, "case-breached")
    assert before == after  # automation never mutates the case record
    payload = harness.transport.calls[0]["payload"]
    assert payload["page"] is False
    assert "staffed incident process" in payload["note"]
    # A paging rule cannot even be stored: disallowed action stops at validation.
    with pytest.raises(ValidationError):
        load_rule("page_action_rejected.json")


# --- CS03 integration and stable identity -----------------------------------------

def test_real_cs03_clock_drives_scheduled_cycle(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    rule = load_rule("update_due_soon_v1.json")  # warning, threshold 7200
    harness.administration.save_rule(rule, actor_id=ADMIN)
    harness.administration.activate(rule.rule_id, 1, actor_id=ADMIN, decided_at=NOW)
    harness.signoff(rule.rule_id)
    harness.service.scan(now=NOW)
    job = harness.automation.jobs_for_case("case-warn")[0]
    expected_due = (NOW - timedelta(hours=23)) + timedelta(hours=24)  # CS03 due instant
    assert job["cycle_due_at"] == expected_due.isoformat()
    assert job["payload"]["due_at"] == expected_due.isoformat()
    assert job["payload"]["clock_state"] == "warning"
    # The on-track case is excluded; the breached case is a different state.
    assert harness.automation.jobs_for_case("case-ontrack") == []


def test_action_key_is_stable_and_cycle_sensitive(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    key_a = action_key("rule-x", 1, "case-y", "2026-01-01T00:00:00+00:00",
                       "2026-01-02T00:00:00+00:00", None)
    key_b = action_key("rule-x", 1, "case-y", "2026-01-01T00:00:00+00:00",
                       "2026-01-02T00:00:00+00:00", None)
    assert key_a == key_b  # same inputs, same stable action ID
    key_cycle = action_key("rule-x", 1, "case-y", "2026-01-01T00:00:00+00:00",
                           "2026-01-03T00:00:00+00:00", None)
    assert key_cycle != key_a  # a new milestone cycle gets a new key
    # Stability across service instances over the same durable state.
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    worker_b = ReminderService(
        administration=harness.administration, automation=harness.automation,
        cases=harness.cases, clock=harness.clock, transport=harness.transport,
    )
    second = worker_b.scan(now=NOW)
    assert second["deduped"] == 1  # the same stable key deduplicates the second worker


def test_failed_rule_cannot_weaken_review_or_make_content_public(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    # Conditions can only narrow; an unknown status value fails validation.
    with pytest.raises(ValidationError):
        load_rule("update_breached_v1.json",
                  conditions={"statuses": ["archived"]})
    # The payload builder emits IDs, clock facts, and recipients only.
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    harness.service.deliver_due(now=NOW)
    payload = harness.transport.calls[0]["payload"]
    assert CANARY_PRIVATE not in json.dumps(payload)
    assert set(payload) <= {
        "kind", "page", "action_key", "rule_id", "rule_version", "case_id",
        "case_status", "severity", "priority", "measure", "clock_state", "due_at",
        "remaining_seconds", "recipients", "note",
    }


# --- engineering integration ------------------------------------------------------

def seed_engineering_cases(harness: Harness) -> None:
    changes: list[dict[str, Any]] = [
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "org-fixture", "type": "organization",
            "title": "Fixture Org", "owner_id": ADMIN,
            "domain": "fixture.example.test"}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "acct-north", "type": "account",
            "title": "North Account", "owner_id": ADMIN,
            "organization_id": "org-fixture"}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "org-south", "type": "organization",
            "title": "South Org", "owner_id": ADMIN}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "acct-south", "type": "account",
            "title": "South Account", "owner_id": ADMIN,
            "organization_id": "org-south"}, "body": ""},
    ]
    for case_id, account in (("case-north", "acct-north"), ("case-south", "acct-south")):
        changes.append({
            "operation": "create",
            "frontmatter": {
                "schema_version": 1, "id": case_id, "type": "case",
                "title": f"Shared issue {case_id}", "owner_id": ADMIN,
                "account_id": account, "impact_extent": "team",
                "workaround_available": "unknown", "urgency": "moderate",
                "classification": "suspected_defect", "queue_key": "cs-general",
                "assignee_state": "unassigned",
                "received_at": (NOW - timedelta(hours=1)).isoformat(),
                "received_at_provenance": "verified_provider", "status": "new",
                "severity": "high", "priority": "P2",
                "external_links": [
                    {"namespace": "eng-tracker", "kind": "incident",
                     "external_id": "ENG-100"}
                ],
            },
            "body": "",
        })
        changes.append(opened_event(case_id, NOW - timedelta(hours=1)))
    changes.append({
        "operation": "create",
        "frontmatter": {
            "schema_version": 1, "id": "case-prohibited", "type": "case",
            "title": "Prohibited link case", "owner_id": ADMIN,
            "account_id": "acct-north", "impact_extent": "team",
            "workaround_available": "unknown", "urgency": "moderate",
            "classification": "question", "queue_key": "cs-general",
            "assignee_state": "unassigned",
            "received_at": (NOW - timedelta(hours=1)).isoformat(),
            "received_at_provenance": "verified_provider", "status": "new",
            "severity": "high", "priority": "P2",
            "external_links": [
                {"namespace": "personal-github", "kind": "defect",
                 "external_id": "GH-1"}
            ],
        },
        "body": "",
    })
    changes.append(opened_event("case-prohibited", NOW - timedelta(hours=1)))
    apply_batch(harness.vault, changes, actor_id=ADMIN, operation_id="op_cs07_eng_seed")


class FakeEngineeringTransport:
    def __init__(self, statuses: list[Any]):
        self.statuses = list(statuses)
        self.calls: list[tuple[str, str]] = []

    def fetch_status(self, system_id: str, external_id: str) -> dict[str, Any]:
        self.calls.append((system_id, external_id))
        result = (self.statuses.pop(0) if len(self.statuses) > 1
                  else self.statuses[0])
        if isinstance(result, Exception):
            raise result
        return result


def engineering(harness: Harness, statuses: list[Any],
                credential_ok: bool = True) -> EngineeringIntegration:
    return EngineeringIntegration(
        cases=harness.cases,
        registry=EngineeringSystemRegistry.from_json(
            FIXTURES / "systems" / "engineering_systems.json"),
        transport=FakeEngineeringTransport(statuses),
        credential_resolver=lambda credential_id: credential_ok,
        automation=harness.automation,
        membership=harness.membership,
        vault_id=VAULT_ID,
    )


def test_engineering_observation_freshness_provenance_and_safe_errors(tmp_path: Path) -> None:
    harness = Harness(tmp_path, seed_cases=False)
    seed_engineering_cases(harness)
    integration = engineering(harness, [
        {"status": "open", "observed_at": NOW.isoformat(), "detail": "normal"},
    ])
    result = integration.observe("case-north", now=NOW)
    observation = result["observations"][0]
    assert observation["outcome"] == "observed"
    assert observation["stale"] is False
    assert observation["provenance"]["system_id"] == "eng-tracker"
    assert observation["provenance"]["observed_at"] == NOW.isoformat()
    # Stale observation: older than the system's maximum age.
    stale = engineering(harness, [
        {"status": "open", "observed_at": (NOW - timedelta(hours=2)).isoformat()},
    ])
    stale_result = stale.observe("case-north", now=NOW)
    assert stale_result["observations"][0]["stale"] is True
    # Safe error: the raw provider payload never escapes.
    broken = engineering(harness, [
        RuntimeError(f"raw provider body {CANARY_EXTERNAL} must not leak"),
    ])
    error_result = broken.observe("case-north", now=NOW)
    assert error_result["observations"][0]["outcome"] == "observation_failed"
    assert error_result["observations"][0]["error_code"] == "observation_failed"
    assert CANARY_EXTERNAL not in json.dumps(error_result)


def test_engineering_close_does_not_close_case_or_mark_customer_informed(
    tmp_path: Path) -> None:
    harness = Harness(tmp_path, seed_cases=False)
    seed_engineering_cases(harness)
    before = revision_of(harness.vault, "case-north")
    integration = engineering(harness, [
        {"status": "open", "observed_at": (NOW - timedelta(minutes=5)).isoformat()},
        {"status": "closed", "observed_at": NOW.isoformat(), "detail": "fixed"},
    ])
    integration.observe("case-north", now=NOW - timedelta(minutes=5))
    second = integration.observe("case-north", now=NOW)
    assert second["observations"][0]["status"] == "closed"
    assert "suggestion_id" in second["observations"][0]
    after = revision_of(harness.vault, "case-north")
    assert before == after  # engineering closure cannot close the Vex case
    record = load_snapshot(harness.vault).documents["case-north"].record
    assert record.status == "new"
    assert record.customer_notified_event_id is None  # customer not marked informed
    suggestions = integration.follow_ups("case-north")
    assert suggestions
    note = suggestions[-1]["note"]
    assert "not closed" in note and "not marked informed" in note


def test_single_issue_linked_to_two_institution_cases_stays_per_case(tmp_path: Path) -> None:
    harness = Harness(tmp_path, seed_cases=False)
    seed_engineering_cases(harness)
    south_before = revision_of(harness.vault, "case-south")
    integration = engineering(harness, [
        {"status": "open", "observed_at": (NOW - timedelta(minutes=5)).isoformat()},
        {"status": "closed", "observed_at": NOW.isoformat()},
    ])
    integration.observe("case-north", now=NOW - timedelta(minutes=5))
    integration.observe("case-north", now=NOW)  # status change -> suggestion on case-north
    south_result = integration.observe("case-south", now=NOW)
    assert south_result["observations"][0]["outcome"] == "observed"
    assert south_result["observations"][0]["system_id"] == "eng-tracker"
    # The south case keeps its own state: no broadcast, no cross-Account effect.
    assert revision_of(harness.vault, "case-south") == south_before
    north_suggestions = integration.follow_ups("case-north")
    assert "case-south" not in json.dumps(north_suggestions)
    south_suggestions = integration.follow_ups("case-south")
    assert all("case-north" not in json.dumps(item) for item in south_suggestions)


def test_prohibited_destination_and_credential_gate(tmp_path: Path) -> None:
    harness = Harness(tmp_path, seed_cases=False)
    seed_engineering_cases(harness)
    integration = engineering(harness, [{"status": "open", "observed_at": NOW.isoformat()}])
    prohibited = integration.observe("case-prohibited", now=NOW)
    assert prohibited["observations"][0]["outcome"] == "prohibited_destination"
    assert prohibited["observations"][0]["namespace"] == "personal-github"
    no_credential = engineering(harness, [{"status": "open"}], credential_ok=False)
    gated = no_credential.observe("case-north", now=NOW)
    assert gated["observations"][0]["outcome"] == "credential_required"


def test_outbound_requires_own_authorization_and_explicit_scope(tmp_path: Path) -> None:
    harness = Harness(tmp_path, seed_cases=False)
    seed_engineering_cases(harness)
    integration = engineering(harness, [{"status": "open", "observed_at": NOW.isoformat()}])
    denied = integration.request_outbound("eng-tracker", "create_issue", actor_id=OPERATOR)
    assert denied["outcome"] == "outbound_not_authorized"
    with pytest.raises(AutomationError) as forbidden:
        integration.grant_outbound_scope("eng-tracker", "create_issue",
                                         actor_id=UNAUTHORIZED, granted_at=NOW)
    assert forbidden.value.code == "forbidden"
    integration.grant_outbound_scope("eng-tracker", "create_issue",
                                     actor_id=ADMIN, granted_at=NOW, note="pilot scope")
    allowed = integration.request_outbound("eng-tracker", "create_issue", actor_id=ADMIN)
    assert allowed["outcome"] == "authorized_pending"
    assert allowed["sent"] is False  # recorded, not sent
    prohibited = integration.request_outbound("personal-github", "create_issue",
                                              actor_id=ADMIN)
    assert prohibited["outcome"] == "prohibited_destination"


# --- aggregate safety and staging rehearsal -----------------------------------------

def test_metrics_aggregate_without_leaking_evidence_or_payloads(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.activate_breached()
    harness.signoff("rule-update-breached")
    harness.service.scan(now=NOW)
    harness.service.deliver_due(now=NOW)
    preview = harness.service.preview(now=NOW)
    metrics = harness.administration.metrics()
    surfaces = json.dumps([metrics, preview, harness.automation.job_counts()],
                          sort_keys=True)
    assert CANARY_PRIVATE not in surfaces
    assert CANARY_EXTERNAL not in surfaces
    assert metrics["jobs"]["delivered"] == 1
    assert metrics["rules"]["activated"] == 1
    assert "aggregate only" in metrics["note"]


def test_staging_rehearsal_records_receipt_and_operator_recovery(tmp_path: Path) -> None:
    """Rehearse delivery in an authorized staging destination (fake) end to end."""
    harness = Harness(tmp_path, outcomes=["uncertain", "delivered"])
    harness.activate_breached()
    preview = harness.service.preview(now=NOW)
    assert any(item["target"] for item in preview["items"])
    harness.service.scan(now=NOW)
    held = harness.service.deliver_due(now=NOW)
    assert held == {"awaiting_signoff": 1}  # sign-off pending: nothing sent
    harness.signoff("rule-update-breached")
    # The authorized staging queue dedups, so the uncertain delivery retries safely.
    uncertain = harness.service.deliver_due(now=NOW)
    assert uncertain == {"retry_pending": 1}
    recovered = harness.service.deliver_due(now=NOW + timedelta(minutes=1))
    assert recovered == {"delivered": 1}
    job = harness.automation.jobs_for_case("case-breached")[0]
    assert job["status"] == "delivered"
    assert job["receipt"]  # recorded receipt from the staging destination
    events = harness.automation.recent_events("reminder_delivered")
    assert events
    # Operator recovery on the rehearsal trail is recorded, not sent.
    harness.automation.record_event("operator_recovery", actor_id=OPERATOR,
                                    occurred_at=NOW, detail={"case_id": "case-breached"})
    recovery_events = harness.automation.recent_events("operator_recovery")
    assert recovery_events
    assert len(harness.transport.calls) == 2  # uncertain attempt + safe dedup resend