"""CS03 service levels and metrics: fixed-clock fixtures, clocks, policy, reporting.

Every clock expectation is a pure function of the fixture snapshot, the pinned
policy versions, and the supplied evaluation instant. Two callers holding the
same snapshot and instant must get identical results.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from vex.record_contract.models import CaseEventRecord, CaseRecord
from vex.support.service_levels import (
    ASSESSMENT_FLAG,
    ClockError,
    PolicyStore,
    ServiceCalendar,
    ServicePolicy,
    ServicePolicyError,
    WeeklyWindow,
    add_service_time,
    evaluate_case,
    evaluate_snapshot,
    map_priority,
    nearest_rank_percentile,
    open_intervals_utc,
    rebind_with_supervisor_decision,
    resolve_binding,
    service_level_report,
    service_seconds_between,
    supervisor_priority_override,
)
from vex.support.service_levels.policy import ExternalObservation, PolicyBinding
from vex.support.service_levels.priority import (
    PriorityMappingError,
    PriorityOverride,
)
from vex.support.service_levels.reporting import ReportingError
from vex.vault import Vault, apply_batch, initialize_vault, load_snapshot, validate_snapshot

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "service_levels"
SCENARIOS = FIXTURES / "scenarios"

ACTOR = "op-alice"
POLICY_OWNER = "policy-owner"


def timezone_utc():
    return UTC


# --- scenario harness ----------------------------------------------------------

def _scenario_names() -> list[str]:
    return sorted(p.name for p in SCENARIOS.iterdir() if p.is_dir())


def _evaluate_scenario(name: str, tmp_path: Path):
    data = json.loads((SCENARIOS / name / "input.json").read_text())
    case = CaseRecord.model_validate(data["case"])
    events = [CaseEventRecord.model_validate(item) for item in data["events"]]
    evaluated_at = datetime.fromisoformat(data["evaluated_at"])
    store = PolicyStore(tmp_path / "policy-store")
    binding = None
    for index, step in enumerate(data["policy_steps"]):
        policy = ServicePolicy.model_validate(json.loads((FIXTURES / step["path"]).read_text()))
        store.save_policy(policy)
        if step.get("activate"):
            store.activate(
                policy.policy_id, policy.version,
                actor_id=step["actor_id"],
                decided_at=datetime.fromisoformat(step["decided_at"]),
            )
        if index + 1 == data["bind_after_step"]:
            binding = _resolve(store, case, data, evaluated_at)
    if binding is None:
        binding = _resolve(store, case, data, evaluated_at)
    policy = None
    if binding.policy_id is not None and binding.policy_version is not None:
        policy = store.get_policy(binding.policy_id, binding.policy_version)
    result = evaluate_case(case, events, binding, policy, evaluated_at=evaluated_at)
    return result, data, evaluated_at


def _resolve(store: PolicyStore, case: CaseRecord, data: dict, evaluated_at: datetime) -> PolicyBinding:
    external = None
    if data.get("binding_external"):
        external = ExternalObservation.model_validate(data["binding_external"])
    return resolve_binding(case, store, bound_at=evaluated_at, external=external)


def _get_path(obj, dotted: str):
    current = obj
    for segment in dotted.split("."):
        if isinstance(current, dict) and segment in current:
            current = current[segment]
        elif isinstance(current, list) and segment.isdigit() and int(segment) < len(current):
            current = current[int(segment)]
        else:
            return None, True
    return current, False


def _check_expected(result: dict, expected: dict) -> None:
    for measure, subs in expected.get("clocks", {}).items():
        for dotted, wanted in subs.items():
            value, missing = _get_path(result["clocks"][measure], dotted)
            if wanted is None:
                assert missing or value is None, f"{measure}.{dotted}: expected absent/None"
            else:
                assert value == wanted, f"{measure}.{dotted}: expected {wanted!r}, got {value!r}"
    for dotted, wanted in expected.get("binding", {}).items():
        value, missing = _get_path(result["binding"], dotted)
        if wanted is None:
            assert missing or value is None
        else:
            assert value == wanted, f"binding.{dotted}: expected {wanted!r}, got {value!r}"
    for fragment in expected.get("flags_contain", []):
        assert any(fragment in flag for flag in result["evidence_flags"]), (
            f"expected flag {fragment!r} in {result['evidence_flags']}"
        )
    for entry in expected.get("trace", []):
        event_id = entry.pop("event_id")
        matches = [item for item in result["trace"] if item["event_id"] == event_id]
        assert matches, f"trace entry {event_id} missing"
        for key, wanted in entry.items():
            assert matches[0].get(key) == wanted, f"trace {event_id}.{key}: {matches[0].get(key)!r}"
    for key, wanted in expected.get("case_meta", {}).items():
        assert result.get(key) == wanted, f"case {key}: expected {wanted!r}, got {result.get(key)!r}"
    if "pause_history_count" in expected:
        history = result["clocks"]["next_update"]["pause_history"]
        assert len(history) == expected["pause_history_count"]


@pytest.mark.parametrize("name", _scenario_names())
def test_clock_scenarios(name: str, tmp_path: Path) -> None:
    result, data, _ = _evaluate_scenario(name, tmp_path)
    expected = json.loads((SCENARIOS / name / "expected.json").read_text())
    _check_expected(result, expected)


# --- DST and closed-day boundaries ---------------------------------------------

def test_dst_gap_window_is_three_real_hours() -> None:
    calendar = ServiceCalendar(
        calendar_id="cal-dst", version=1, timezone="America/New_York",
        weekly_windows=[WeeklyWindow(weekday="sun", start="00:00", end="04:00")],
    )
    day_start = datetime(2026, 3, 8, 5, 0, tzinfo=UTC)
    intervals = open_intervals_utc(calendar, day_start, day_start + timedelta(days=2))
    # The gap (02:00 -> 03:00 local) truncates the wall-clock window to 3 real hours.
    assert sunday_only(intervals) == [
        (datetime(2026, 3, 8, 5, 0, tzinfo=UTC), datetime(2026, 3, 8, 8, 0, tzinfo=UTC))
    ]


def sunday_only(intervals):
    return [i for i in intervals if i[0].astimezone(UTC).date().isoformat() == "2026-03-08"]


def test_dst_repeat_window_is_five_real_hours() -> None:
    calendar = ServiceCalendar(
        calendar_id="cal-dst", version=1, timezone="America/New_York",
        weekly_windows=[WeeklyWindow(weekday="sun", start="00:00", end="04:00")],
    )
    day_start = datetime(2026, 11, 1, 4, 0, tzinfo=UTC)
    intervals = open_intervals_utc(calendar, day_start, day_start + timedelta(hours=6))
    # The repeated hour (01:00 EDT -> 01:00 EST) extends the window to 5 real hours.
    assert intervals == [
        (datetime(2026, 11, 1, 4, 0, tzinfo=UTC), datetime(2026, 11, 1, 9, 0, tzinfo=UTC))
    ]


def test_closed_days_have_no_intervals() -> None:
    calendar = ServiceCalendar(
        calendar_id="cal-hol", version=1, timezone="America/New_York",
        weekly_windows=[WeeklyWindow(weekday="thu", start="09:00", end="17:00")],
        holidays=["2026-12-24"],
    )
    day_start = datetime(2026, 12, 24, 14, 0, tzinfo=UTC)
    assert open_intervals_utc(calendar, day_start, day_start + timedelta(hours=8)) == []


# --- policy store and activation -------------------------------------------------

def _standard_policy(tmp_path: Path, **overrides) -> ServicePolicy:
    doc = json.loads((FIXTURES / "policies" / "standard-business.json").read_text())
    doc.update(overrides)
    return ServicePolicy.model_validate(doc)


def test_policy_version_is_immutable(tmp_path: Path) -> None:
    store = PolicyStore(tmp_path / "store")
    policy = _standard_policy(tmp_path)
    store.save_policy(policy)
    store.save_policy(policy)  # identical re-save is idempotent
    changed = policy.model_copy(update={"name": "Different"})
    with pytest.raises(ServicePolicyError) as excinfo:
        store.save_policy(changed)
    assert excinfo.value.code == "immutable_version"


def test_only_activated_versions_resolve(tmp_path: Path) -> None:
    store = PolicyStore(tmp_path / "store")
    policy = _standard_policy(tmp_path)
    store.save_policy(policy)
    case = CaseRecord.model_validate(json.loads(
        (SCENARIOS / "entitlement-pending" / "input.json").read_text())["case"])
    # Same account as the policy: without activation the binding is pending.
    case_account = case.model_copy(update={"account_id": "acct-acme"})
    binding = resolve_binding(case_account, store, bound_at=datetime(2026, 12, 1, tzinfo=timezone_utc()))
    assert binding.state == "pending_entitlement"
    decision = store.activate(policy.policy_id, policy.version, actor_id=POLICY_OWNER,
                              decided_at=datetime(2026, 12, 2, tzinfo=timezone_utc()))
    assert decision.actor_id == POLICY_OWNER
    binding = resolve_binding(case_account, store, bound_at=datetime(2026, 12, 3, tzinfo=timezone_utc()))
    assert binding.state == "bound"
    assert binding.policy_version == 1
    assert binding.calendar_version == 1
    # The original receipt timestamp is preserved at binding time.
    assert binding.receipt_at == case_account.received_at


def test_activation_conflict_for_different_actor(tmp_path: Path) -> None:
    store = PolicyStore(tmp_path / "store")
    policy = _standard_policy(tmp_path)
    store.save_policy(policy)
    store.activate(policy.policy_id, policy.version, actor_id=POLICY_OWNER,
                   decided_at=datetime(2026, 12, 2, tzinfo=timezone_utc()))
    with pytest.raises(ServicePolicyError) as excinfo:
        store.activate(policy.policy_id, policy.version, actor_id="other-owner",
                       decided_at=datetime(2026, 12, 3, tzinfo=timezone_utc()))
    assert excinfo.value.code == "operation_conflict"


def test_invalid_policy_documents_rejected(tmp_path: Path) -> None:
    doc = json.loads((FIXTURES / "policies" / "standard-business.json").read_text())
    doc["unexpected_field"] = True
    with pytest.raises(ValidationError):
        ServicePolicy.model_validate(doc)
    bad_calendar = json.loads((FIXTURES / "policies" / "standard-business.json").read_text())
    bad_calendar["calendar"]["timezone"] = "Not/AZone"
    with pytest.raises(ValidationError):
        ServicePolicy.model_validate(bad_calendar)


def test_rebind_requires_supervisor_decision_and_preserves_outcomes(tmp_path: Path) -> None:
    store = PolicyStore(tmp_path / "store")
    policy = _standard_policy(tmp_path)
    store.save_policy(policy)
    store.activate(policy.policy_id, policy.version, actor_id=POLICY_OWNER,
                   decided_at=datetime(2026, 12, 2, tzinfo=timezone_utc()))
    case = CaseRecord.model_validate(json.loads(
        (SCENARIOS / "entitlement-pending" / "input.json").read_text())["case"])
    case = case.model_copy(update={"account_id": "acct-acme"})
    original = resolve_binding(case, store, bound_at=datetime(2026, 12, 3, tzinfo=timezone_utc()))
    v2 = ServicePolicy.model_validate(json.loads(
        (FIXTURES / "policies" / "standard-business-v2.json").read_text()))
    store.save_policy(v2)
    rebound = rebind_with_supervisor_decision(
        original, v2, supervisor_id="supervisor-1", reason="Entitlement amendment approved",
        decided_at=datetime(2026, 12, 20, tzinfo=timezone_utc()),
        evidence_ids=["evidence-1"],
        completed_outcomes=[{"measure": "first_response", "state": "completed"}],
        prior_due_times=["2026-12-23T18:00:00+00:00"],
    )
    assert rebound.policy_version == 2
    assert rebound.receipt_at == original.receipt_at  # original receipt preserved
    assert rebound.supervisor_decision is not None
    assert rebound.supervisor_decision.actor_id == "supervisor-1"
    history = rebound.history[-1]
    assert history["policy_version"] == 1
    assert history["completed_outcomes"][0]["state"] == "completed"
    assert history["prior_due_times"] == ["2026-12-23T18:00:00+00:00"]


def test_binding_precedence_product_over_account(tmp_path: Path) -> None:
    store = PolicyStore(tmp_path / "store")
    account_wide = _standard_policy(tmp_path)
    product_specific = account_wide.model_copy(deep=True)
    product_specific.policy_id = "pol-product"
    product_specific.version = 1
    product_specific.target.product_id = "prod-1"
    for policy in (account_wide, product_specific):
        store.save_policy(policy)
        store.activate(policy.policy_id, policy.version, actor_id=POLICY_OWNER,
                       decided_at=datetime(2026, 12, 2, tzinfo=timezone_utc()))
    case = CaseRecord.model_validate(json.loads(
        (SCENARIOS / "entitlement-pending" / "input.json").read_text())["case"])
    case = case.model_copy(update={"account_id": "acct-acme", "product_id": "prod-1"})
    binding = resolve_binding(case, store, bound_at=datetime(2026, 12, 3, tzinfo=timezone_utc()))
    assert binding.policy_id == "pol-product"
    assert binding.state == "bound"


# --- priority mapping -------------------------------------------------------------

@pytest.mark.parametrize(
    ("impact", "workaround", "urgency", "classification", "expected"),
    [
        ("organization", "unavailable", "critical", "suspected_defect", "P1"),
        ("team", "unavailable", "critical", "service_request", "P1"),
        ("department", "partial", "high", "service_request", "P2"),
        ("organization", "available", "moderate", "service_request", "P2"),
        ("single_user", "partial", "low", "enhancement", "P4"),
        ("single_user", "partial", "low", "question", "P3"),
        ("team", "available", "moderate", "service_request", "P3"),
    ],
)
def test_priority_mapping_rules(impact, workaround, urgency, classification, expected) -> None:
    priority, flags = map_priority(
        impact_extent=impact, workaround_available=workaround, urgency=urgency,
        classification=classification,
    )
    assert priority == expected


def test_unknown_impact_stays_in_assessment_and_flags_queue() -> None:
    priority, flags = map_priority(
        impact_extent="unknown", workaround_available="unknown", urgency="unknown",
        classification="unclassified",
    )
    assert priority == "unassessed"
    assert ASSESSMENT_FLAG in flags


def test_supervisor_override_with_reason_and_audit_fields() -> None:
    override = PriorityOverride(
        case_id="case-1", priority="P1", reason="Executive escalation approved",
        actor_id="supervisor-1",
    )
    fields = supervisor_priority_override(override)
    assert fields["event_kind"] == "classification_amended"
    assert fields["priority"] == "P1"
    assert fields["reason"] == "Executive escalation approved"
    assert fields["actor_id"] == "supervisor-1"


def test_unknown_priority_mapping_version_rejected() -> None:
    with pytest.raises(PriorityMappingError) as excinfo:
        map_priority(impact_extent="team", workaround_available="partial", urgency="moderate",
                     classification="service_request", mapping_version=2)
    assert excinfo.value.code == "unsupported_mapping"


# --- enhancement goal ---------------------------------------------------------------

def test_enhancement_goal_requires_acknowledgment_and_approved_routing(tmp_path: Path) -> None:
    policy = ServicePolicy.model_validate(json.loads(
        (FIXTURES / "policies" / "continuous-24x7.json").read_text()))
    store = PolicyStore(tmp_path / "store")
    store.save_policy(policy)
    store.activate(policy.policy_id, policy.version, actor_id=POLICY_OWNER,
                   decided_at=datetime(2026, 12, 2, tzinfo=timezone_utc()))
    case = CaseRecord.model_validate(json.loads(
        (SCENARIOS / "entitlement-pending" / "input.json").read_text())["case"])
    case = case.model_copy(update={"account_id": "acct-24x7", "classification": "enhancement"})
    binding = resolve_binding(case, store, bound_at=datetime(2026, 12, 3, tzinfo=timezone_utc()))
    evaluated_at = datetime(2026, 12, 25, tzinfo=timezone_utc())
    opened = CaseEventRecord.model_validate({
        "schema_version": 1, "id": "ev-open", "type": "case_event", "title": "opened",
        "owner_id": ACTOR, "case_id": case.id, "event_kind": "opened", "sequence": 1,
        "actor_id": ACTOR, "occurred_at": case.received_at.isoformat(),
        "recorded_at": case.received_at.isoformat(),
    })
    # Auto-reply only: an acknowledgment without approved routing satisfies neither.
    auto_reply = CaseEventRecord.model_validate({
        "schema_version": 1, "id": "ev-auto", "type": "case_event", "title": "auto reply",
        "owner_id": "mailbox", "case_id": case.id, "event_kind": "acknowledged", "sequence": 2,
        "actor_id": "mailbox", "occurred_at": "2026-12-23T15:00:00+00:00",
        "recorded_at": "2026-12-23T15:00:00+00:00",
    })
    result = evaluate_case(case, [opened, auto_reply], binding, policy, evaluated_at=evaluated_at)
    goal = result["clocks"]["enhancement_goal"]
    assert goal["state"] == "open"
    assert "approved_routing" in goal["missing_milestone"]
    assert goal["contractual"] is True  # this policy defines the goal as contractual
    # Operator acknowledgment plus approved routing to Product completes the milestone.
    routed = CaseEventRecord.model_validate({
        "schema_version": 1, "id": "ev-route", "type": "case_event", "title": "routed",
        "owner_id": ACTOR, "case_id": case.id, "event_kind": "classification_amended",
        "sequence": 3, "actor_id": ACTOR, "classification": "enhancement",
        "occurred_at": "2026-12-24T10:00:00+00:00", "recorded_at": "2026-12-24T10:05:00+00:00",
    })
    result = evaluate_case(case, [opened, auto_reply, routed], binding, policy,
                           evaluated_at=evaluated_at)
    goal = result["clocks"]["enhancement_goal"]
    assert goal["state"] == "completed"
    assert goal["completed_by_event_ids"] == ["ev-auto", "ev-route"]


# --- identical results for two callers; restart rebuilds -----------------------------

def _build_case_vault(tmp_path: Path) -> Vault:
    vault = initialize_vault(tmp_path / "vault", "vault-cs03")
    now = "2026-12-23T14:00:00+00:00"
    changes = [
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "org-acme", "type": "organization",
            "title": "Acme Industries", "owner_id": ACTOR}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "acct-acme", "type": "account",
            "title": "Acme managed account", "owner_id": ACTOR,
            "organization_id": "org-acme"}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "case-vault-1", "type": "case",
            "title": "Vault case", "owner_id": ACTOR, "account_id": "acct-acme",
            "queue_key": "support-general", "assignee_state": "assigned", "assignee_id": ACTOR,
            "received_at": now, "received_at_provenance": "verified_provider",
            "impact_extent": "team", "workaround_available": "partial", "urgency": "moderate",
            "classification": "service_request", "severity": "moderate", "priority": "P3",
            "status": "in_progress"}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "ev-vault-open", "type": "case_event",
            "title": "opened", "owner_id": ACTOR, "case_id": "case-vault-1",
            "event_kind": "opened", "sequence": 1, "actor_id": ACTOR,
            "occurred_at": now, "recorded_at": now}, "body": ""},
        {"operation": "create", "frontmatter": {
            "schema_version": 1, "id": "ev-vault-contact", "type": "case_event",
            "title": "contact", "owner_id": ACTOR, "case_id": "case-vault-1",
            "event_kind": "substantive_contact", "sequence": 2, "actor_id": ACTOR,
            "occurred_at": "2026-12-23T16:00:00+00:00",
            "recorded_at": "2026-12-23T16:05:00+00:00"}, "body": ""},
    ]
    apply_batch(vault, changes, actor_id=ACTOR, operation_id="op-seed")
    return vault


def test_local_and_hosted_callers_get_identical_results(tmp_path: Path) -> None:
    vault = _build_case_vault(tmp_path)
    store = PolicyStore(tmp_path / "store")
    policy = _standard_policy(tmp_path)
    store.save_policy(policy)
    store.activate(policy.policy_id, policy.version, actor_id=POLICY_OWNER,
                   decided_at=datetime(2026, 12, 20, tzinfo=timezone_utc()))
    evaluated_at = datetime(2026, 12, 23, 17, 0, tzinfo=UTC)
    # Two callers: one loads through the vault lock, one validates the same files directly.
    local = load_snapshot(vault)
    files = {path: (vault.root / path).read_bytes() for path in local.record_paths.values()}
    hosted = validate_snapshot(local.vault_id, files)
    first = evaluate_snapshot(local, store, evaluated_at=evaluated_at)
    second = evaluate_snapshot(hosted, store, evaluated_at=evaluated_at)
    assert first == second
    assert first["cases"][0]["clocks"]["first_response"]["state"] == "completed"
    assert first["freshness"]["ingestion"] is None  # shown separately from the service clock


def test_restart_rebuilds_from_canonical_events_and_pinned_versions(tmp_path: Path) -> None:
    vault = _build_case_vault(tmp_path)
    store = PolicyStore(tmp_path / "store")
    policy = _standard_policy(tmp_path)
    store.save_policy(policy)
    store.activate(policy.policy_id, policy.version, actor_id=POLICY_OWNER,
                   decided_at=datetime(2026, 12, 20, tzinfo=timezone_utc()))
    evaluated_at = datetime(2026, 12, 23, 17, 0, tzinfo=timezone_utc())
    before = evaluate_snapshot(load_snapshot(vault), store, evaluated_at=evaluated_at)
    # Restart: a fresh store over the same root and a fresh snapshot load.
    restarted_store = PolicyStore(tmp_path / "store")
    after = evaluate_snapshot(load_snapshot(vault), restarted_store, evaluated_at=evaluated_at)
    assert before == after


def test_future_events_are_flagged_and_excluded(tmp_path: Path) -> None:
    case = CaseRecord.model_validate(json.loads(
        (SCENARIOS / "on-time-exactly-due" / "input.json").read_text())["case"])
    events = [
        CaseEventRecord.model_validate({
            "schema_version": 1, "id": "ev-future-open", "type": "case_event", "title": "opened",
            "owner_id": ACTOR, "case_id": case.id, "event_kind": "opened", "sequence": 1,
            "actor_id": ACTOR, "occurred_at": case.received_at.isoformat(),
            "recorded_at": case.received_at.isoformat(),
        }),
        CaseEventRecord.model_validate({
            "schema_version": 1, "id": "ev-future-contact", "type": "case_event", "title": "contact",
            "owner_id": ACTOR, "case_id": case.id, "event_kind": "substantive_contact",
            "sequence": 2, "actor_id": ACTOR, "occurred_at": "2026-12-23T17:30:00+00:00",
            "recorded_at": "2026-12-23T17:35:00+00:00",
        }),
    ]
    evaluated_at = datetime(2026, 12, 23, 17, 0, tzinfo=timezone_utc())
    store = PolicyStore(tmp_path / "store")
    policy = _standard_policy(tmp_path)
    store.save_policy(policy)
    store.activate(policy.policy_id, policy.version, actor_id=POLICY_OWNER,
                   decided_at=datetime(2026, 12, 20, tzinfo=timezone_utc()))
    binding = resolve_binding(case, store, bound_at=evaluated_at)
    result = evaluate_case(case, events, binding, policy, evaluated_at=evaluated_at)
    assert "future_event:ev-future-contact" in result["evidence_flags"]
    # The future contact is excluded; the open cycle is inside the warning band.
    assert result["clocks"]["first_response"]["state"] == "warning"


# --- reporting ---------------------------------------------------------------------

def _report_for_example(example: dict, tmp_path: Path) -> dict:
    result, data, evaluated_at = _evaluate_scenario(example["scenario"], tmp_path)
    window = example.get("report_window")
    report = service_level_report(
        [result],
        evaluated_at=evaluated_at,
        observation_start=(datetime.fromisoformat(window["start"]) if window else None),
        observation_end=(datetime.fromisoformat(window["end"]) if window else None),
        reopen_cutoff=(datetime.fromisoformat(window["cutoff"]) if window else None),
    )
    if example["expected"].get("identical_results"):
        again, _, _ = _evaluate_scenario(example["scenario"], tmp_path / "again")
        assert again == result
        return report
    return report


def _check_subset(actual, expected, path="report") -> None:
    if isinstance(expected, dict):
        for key, wanted in expected.items():
            assert key in actual, f"{path}.{key} missing"
            _check_subset(actual[key], wanted, f"{path}.{key}")
    else:
        assert actual == expected, f"{path}: expected {expected!r}, got {actual!r}"


def _check_report(report: dict, expected: dict) -> None:
    for dotted, wanted in expected.items():
        subtree, missing = _get_path(report, dotted)
        assert not missing, f"report key {dotted} missing"
        _check_subset(subtree, wanted, f"report.{dotted}")


def test_reporting_worked_examples(tmp_path: Path) -> None:
    examples = json.loads((FIXTURES / "reporting" / "examples.json").read_text())["examples"]
    for example in examples:
        report = _report_for_example(example, tmp_path / example["name"])
        expected = {key: value for key, value in example["expected"].items()
                    if key != "identical_results"}
        _check_report(report, expected)


def test_percentile_helpers() -> None:
    assert nearest_rank_percentile([], 90) is None
    assert nearest_rank_percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 90) == 9
    assert nearest_rank_percentile([5], 50) == 5


def test_account_filter_requires_authorized_audience(tmp_path: Path) -> None:
    result, data, evaluated_at = _evaluate_scenario("on-time-exactly-due", tmp_path)
    with pytest.raises(ReportingError) as excinfo:
        service_level_report([result], evaluated_at=evaluated_at, account_id="acct-acme")
    assert excinfo.value.code == "forbidden"
    report = service_level_report([result], evaluated_at=evaluated_at,
                                  account_id="acct-acme", audience_authorized=True)
    assert report["cases_considered"] == 1
    report = service_level_report([result], evaluated_at=evaluated_at,
                                  account_id="acct-other", audience_authorized=True)
    assert report["cases_considered"] == 0


def test_aggregates_by_priority_and_channel(tmp_path: Path) -> None:
    result, data, evaluated_at = _evaluate_scenario("on-time-exactly-due", tmp_path)
    report = service_level_report([result], evaluated_at=evaluated_at)
    assert report["by_priority"]["P3"] == 1
    assert report["by_intake_channel"]["email"] == 1
    assert report["reopen_rate"]["window"]["start"] is None  # no window stated
    assert report["reopen_rate"]["rate"] is None  # empty denominator


def test_attainment_states_exclusions_and_unknown_coverage(tmp_path: Path) -> None:
    result, data, evaluated_at = _evaluate_scenario("entitlement-pending", tmp_path)
    report = service_level_report([result], evaluated_at=evaluated_at)
    attainment = report["response"]["attainment"]
    assert attainment["denominator"] == 0
    assert attainment["exclusions"]["pending_entitlement"] == 1
    assert attainment["unknown_coverage"] == 0
    assert report["response"]["percentiles"] == {"count": 0, "median": None, "p90": None}


def test_business_time_helpers() -> None:
    calendar = ServiceCalendar(
        calendar_id="cal-24x7", version=1, timezone="UTC", continuous=True,
    )
    start = datetime(2026, 12, 23, 14, 0, tzinfo=timezone_utc())
    assert add_service_time(start, 3600, calendar) == start + timedelta(hours=1)
    assert service_seconds_between(start, start + timedelta(hours=2), calendar) == 7200
    assert service_seconds_between(start + timedelta(hours=2), start, calendar) == 0


def test_clock_error_on_empty_calendar_horizon(tmp_path: Path) -> None:
    # A calendar with no windows at all is rejected at validation; an unreachable
    # horizon raises a typed clock error rather than looping forever.
    calendar = ServiceCalendar(
        calendar_id="cal-mon", version=1, timezone="UTC",
        weekly_windows=[WeeklyWindow(weekday="mon", start="09:00", end="10:00")],
    )
    start = datetime(2026, 12, 23, 14, 0, tzinfo=UTC)  # Wednesday
    with pytest.raises(ClockError):
        add_service_time(start, 800 * 3600, calendar)  # 1h available per week, horizon too small