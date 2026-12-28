"""O02 intake health and scheduling: credential-free tests with injected boundaries."""

from __future__ import annotations

import itertools
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from vex.intake import IntakeService, PolicyRule
from vex.intake.evidence import EvidenceCapture, EvidenceStore
from vex.intake.scheduling import (
    ScheduleConfig, ScheduleStore, ScheduledRunner, connection_health, scorecard_input,
)
from vex.source_contract import (
    AdapterBatch, ConnectionConfig, PollBatch, PollRequest, RetryableAdapterError,
    validate_source_input,
)
from vex.vault import initialize_vault

_DELIVERY_SEQ = itertools.count(1)

ROOT = Path(__file__).parents[2]


def source_item(subject: str = "Quarterly review", connection_id: str = "conn_gmail",
                object_id: str = "msg_001", revision: str = "1") -> object:
    data = json.loads((ROOT / "tests/fixtures/sources/valid/email-message.json").read_text())
    data["details"]["subject"] = subject
    data["origin"]["connection_id"] = connection_id
    data["origin"]["object_id"] = object_id
    data["origin"]["revision"] = revision
    return validate_source_input(data)


class FakeAdapter:
    """Injected provider boundary: scripted pages and failures, no network or credentials."""

    def __init__(self, provider: str = "gmail"):
        self.provider = provider
        self.descriptor = SimpleNamespace(provider=provider)
        self.calls = 0
        self.script: list = []

    def poll(self, request: PollRequest) -> PollBatch:
        self.calls += 1
        step = self.script.pop(0) if self.script else None
        if isinstance(step, Exception):
            raise step
        if step is None:
            return PollBatch(batch=AdapterBatch(connection_id=request.connection.connection_id, items=[]))
        items, has_more, checkpoint = step
        return PollBatch(
            batch=AdapterBatch(connection_id=request.connection.connection_id,
                               delivery_id=f"d{next(_DELIVERY_SEQ)}", items=items),
            proposed_checkpoint=checkpoint,
            has_more=has_more,
        )


def setup(tmp_path: Path, *, providers=("gmail",)):
    vault = initialize_vault(tmp_path / "vault", "vault_o02")
    service = IntakeService(vault, state_path=tmp_path / "state.sqlite3")
    for provider in providers:
        connection_id = f"conn_{provider}"
        connection = ConnectionConfig(vault_id=vault.vault_id, provider=provider,
                                      connection_id=connection_id, account_ref="acct_1",
                                      collection_ref="coll_1")
        kind = "email_message" if provider == "gmail" else "calendar_event"
        policy = PolicyRule(vault_id=vault.vault_id, provider=provider, connection_id=connection_id,
                            source_kinds=frozenset({kind}), owner_id="owner_local", version="policy-1")
        service.configure(connection, policy)
    schedules = ScheduleStore(tmp_path / "schedules.sqlite3")
    return vault, service, schedules


class Clock:
    def __init__(self, start: float = 1000.0):
        self.value = start

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


def enable(schedules: ScheduleStore, connection_id: str, **kwargs) -> None:
    schedules.upsert(ScheduleConfig(connection_id=connection_id, enabled=True, **kwargs))


def test_schedule_must_be_explicitly_enabled_and_pause_resume_is_clean(tmp_path: Path):
    vault, service, schedules = setup(tmp_path)
    adapter = FakeAdapter()
    adapter.script = [([source_item("hello")], False, "c1")]
    clock = Clock()
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=lambda cid: adapter)
    # No schedule at all: nothing runs.
    assert runner.run_due() == [{"connection_id": "conn_gmail", "outcome": "no_schedule"}]
    # A created-but-unenabled schedule does not run.
    schedules.upsert(ScheduleConfig(connection_id="conn_gmail"))
    assert runner.run_due()[0]["outcome"] == "disabled"
    # Explicitly enabled: the first bounded run executes.
    enable(schedules, "conn_gmail", interval_seconds=3600, page_budget=2)
    result = runner.run_due()[0]
    assert result["outcome"] == "ready" and result["accepted"] == 1
    # Paused connections are skipped without provider reads.
    schedules.set_enabled("conn_gmail", enabled=True, paused=True)
    calls_before = adapter.calls
    assert runner.run_due()[0]["outcome"] == "paused"
    assert adapter.calls == calls_before
    # Clean resume: the schedule is due again after the interval.
    schedules.set_enabled("conn_gmail", enabled=True, paused=False)
    clock.advance(3600)
    adapter.script = [([source_item("hello again", object_id="msg_002", revision="2")], False, "c2")]
    assert runner.run_due()[0]["outcome"] == "ready"


def test_overlapping_triggers_coalesce_through_the_existing_lease(tmp_path: Path):
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail")
    with service._connect() as db:
        db.execute("UPDATE connections SET lease_owner=?,lease_until=? WHERE id=?",
                   ("other_poller", time.time() + 600, "conn_gmail"))
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=Clock(),
                             adapter_factory=lambda cid: FakeAdapter())
    assert runner.run_due()[0]["outcome"] == "coalesced"


def test_catch_up_is_bounded_and_stops_at_a_terminal_page(tmp_path: Path):
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail", page_budget=2)
    adapter = FakeAdapter()
    adapter.script = [([source_item(f"page {i}", object_id=f"msg_{i}", revision=str(i))], True, f"c{i}")
                      for i in range(10)]
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=Clock(),
                             adapter_factory=lambda cid: adapter)
    result = runner.catch_up("conn_gmail", max_pages=5)
    assert result["pages"] == 5 and result["bounded_by"] == 5
    # A terminal page ends catch-up before spending the budget.
    adapter2 = FakeAdapter()
    adapter2.script = [([source_item("only page", object_id="msg_050", revision="50")], False, "c0")]
    runner2 = ScheduledRunner(vault, intake=service, schedules=schedules, clock=Clock(),
                              adapter_factory=lambda cid: adapter2)
    result2 = runner2.catch_up("conn_gmail", max_pages=10)
    assert result2["pages"] == 1 and result2["accepted"] == 1


def test_rate_limit_backoff_grows_with_injected_jitter_and_resets_on_success(tmp_path: Path):
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail", backoff_base_seconds=30, backoff_max_seconds=120,
           interval_seconds=60)
    adapter = FakeAdapter()
    clock = Clock()
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=lambda cid: adapter, jitter=lambda: 0.5)
    adapter.script = [RetryableAdapterError("rate limited")]
    first = runner.run_due()[0]
    assert first["outcome"] == "failed" and first["error_code"] == "retryable"
    assert first["next_attempt"] == clock.value + 30
    # The next attempt is blocked until the backoff elapses.
    assert runner.run_due()[0]["outcome"] == "backoff"
    clock.advance(31)
    adapter.script = [RetryableAdapterError("rate limited")]
    second = runner.run_due()[0]
    assert second["next_attempt"] == clock.value + 60  # doubled, still under the 120 cap
    # Success resets the failure streak and backoff.
    clock.advance(61)
    adapter.script = [([source_item("recovered", object_id="msg_009", revision="9")], False, "c9")]
    third = runner.run_due()[0]
    assert third["outcome"] == "ready"
    assert schedules.state("conn_gmail")["consecutive_failures"] == 0
    assert schedules.state("conn_gmail")["backoff_until"] is None


def test_revoked_connection_requires_reauthorization_and_health_leaks_nothing_private(tmp_path: Path):
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail")
    adapter = FakeAdapter()
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=Clock(),
                             adapter_factory=lambda cid: adapter)
    with service._connect() as db:
        db.execute("UPDATE connections SET checkpoint=? WHERE id=?", ("cursor-secret-value", "conn_gmail"))
    service.revoke("conn_gmail")
    result = runner.run_due()[0]
    assert result["outcome"] == "reauthorization_required"
    assert adapter.calls == 0  # no unauthorized reads
    health = connection_health(vault, intake=service, schedules=schedules, clock=Clock())[0]
    assert health["health"] == "reauthorization_required"
    dumped = json.dumps(health)
    assert "cursor-secret-value" not in dumped
    assert "checkpoint" not in dumped


def test_a_failed_connection_does_not_block_unrelated_connections(tmp_path: Path):
    vault, service, schedules = setup(tmp_path, providers=("gmail", "google_calendar"))
    enable(schedules, "conn_gmail")
    enable(schedules, "conn_google_calendar")
    healthy = FakeAdapter("gmail")
    healthy.script = [([source_item("calendar follow-up", object_id="msg_007", revision="7")], False, "c1")]
    broken = FakeAdapter("google_calendar")
    broken.script = [RuntimeError("internal")]
    clock = Clock()

    def factory(connection_id: str):
        return healthy if connection_id == "conn_gmail" else broken

    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=factory, jitter=lambda: 0.5)
    results = {row["connection_id"]: row for row in runner.run_due()}
    assert results["conn_gmail"]["outcome"] == "ready"
    assert results["conn_google_calendar"]["outcome"] == "failed"


def test_partial_page_replay_neither_loses_nor_duplicates(tmp_path: Path):
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail", page_budget=2, interval_seconds=60)
    adapter = FakeAdapter()
    clock = Clock()
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=lambda cid: adapter, jitter=lambda: 0.5)
    # First page persists, then the provider fails mid-stream.
    adapter.script = [([source_item("page one", object_id="msg_001", revision="1")], True, "c1"),
                      RetryableAdapterError("interrupted")]
    first = runner.run_due()[0]
    assert first["outcome"] == "failed"
    assert service.status()["counts"] == {"queued": 1}
    clock.advance(61)
    # Replay after the interruption resumes from the durable checkpoint.
    adapter.script = [([source_item("page two", object_id="msg_002", revision="2")], False, "c2")]
    second = runner.run_due()[0]
    assert second["outcome"] == "ready"
    assert service.status()["counts"] == {"queued": 2}


def test_credential_resolver_blocks_unauthorized_reads(tmp_path: Path):
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail")
    adapter = FakeAdapter()
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=Clock(),
                             adapter_factory=lambda cid: adapter,
                             credential_resolver=lambda cid: False)
    result = runner.run_due()[0]
    assert result["outcome"] == "reauthorization_required"
    assert adapter.calls == 0


def test_health_classifies_every_operator_state(tmp_path: Path):
    vault, service, schedules = setup(tmp_path, providers=("gmail", "google_calendar"))
    clock = Clock()
    gmail_adapter = FakeAdapter("gmail")
    calendar_adapter = FakeAdapter("google_calendar")

    def factory(connection_id: str):
        return gmail_adapter if connection_id == "conn_gmail" else calendar_adapter

    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=factory, jitter=lambda: 0.5)

    def health_for(connection_id: str) -> str:
        rows = connection_health(vault, intake=service, schedules=schedules, clock=clock)
        return next(row["health"] for row in rows if row["connection_id"] == connection_id)

    # Never run: no schedule, no success.
    assert health_for("conn_gmail") == "never_run"
    # Healthy: an enabled schedule with a successful run that accepted items.
    enable(schedules, "conn_gmail", interval_seconds=3600)
    gmail_adapter.script = [([source_item("healthy run", object_id="msg_001", revision="1")], False, "c1")]
    assert runner.run_due()[0]["outcome"] == "ready"
    assert health_for("conn_gmail") == "healthy"
    # Empty: successful runs that accepted nothing.
    enable(schedules, "conn_google_calendar", interval_seconds=3600)
    clock.advance(3600)
    outcomes = {row["connection_id"]: row["outcome"] for row in runner.run_due()}
    assert outcomes["conn_gmail"] == "empty"
    assert outcomes["conn_google_calendar"] == "empty"
    assert health_for("conn_gmail") == "empty"
    assert health_for("conn_google_calendar") == "empty"
    # Paused.
    schedules.set_enabled("conn_google_calendar", enabled=True, paused=True)
    assert health_for("conn_google_calendar") == "paused"
    schedules.set_enabled("conn_google_calendar", enabled=True, paused=False)
    # Backoff after a retryable failure.
    clock.advance(3600)
    gmail_adapter.script = [RetryableAdapterError("limited")]
    assert runner.run_due()[0]["outcome"] == "failed"
    assert health_for("conn_gmail") == "backoff"
    # Delayed: the durable schedule is overdue.
    clock.advance(31)
    gmail_adapter.script = [([source_item("delayed check", object_id="msg_003", revision="3")], False, "c2")]
    runner.run_connection("conn_gmail", now=clock.value)
    schedules.record_run("conn_gmail", "ready", started_at=clock.value - 7200,
                         finished_at=clock.value - 7200, config=schedules.get("conn_gmail"))
    assert health_for("conn_gmail") == "delayed"
    # Policy hold: two deliveries of the same identity under one revision wait for review.
    service.accept_batch("conn_gmail", AdapterBatch(connection_id="conn_gmail",
                                                   items=[source_item("hold")]),
                         expected_checkpoint="c2", next_checkpoint="c2")
    changed = source_item("hold").model_dump(mode="json")
    changed["details"]["subject"] = "Changed under the same revision"
    service.accept_batch("conn_gmail", AdapterBatch(connection_id="conn_gmail",
                                                   items=[validate_source_input(changed)]),
                         expected_checkpoint="c2", next_checkpoint="c2")
    assert health_for("conn_gmail") == "policy_hold"


def test_evidence_expiry_counts_are_read_only_and_connection_scoped(tmp_path: Path):
    vault, service, schedules = setup(tmp_path, providers=("gmail", "google_calendar"))
    clock = Clock()
    store = EvidenceStore(tmp_path / "evidence", SimpleNamespace(get_key=lambda vault_id: b"k" * 32),
                          clock=lambda: datetime.fromtimestamp(clock.value, tz=UTC))
    store.put(EvidenceCapture(vault_id=vault.vault_id, connection_id="conn_gmail", source_id="src_1",
                              provider_revision="1", content="private text", state="present",
                              retention_days=30))
    store.put(EvidenceCapture(vault_id=vault.vault_id, connection_id="conn_google_calendar",
                              source_id="src_2", provider_revision="1", content="other text",
                              state="present", retention_days=30))
    files_before = sorted(path.name for path in (tmp_path / "evidence").glob("*.evx"))
    count = store.count_expiring(vault.vault_id, connection_id="conn_gmail", within_days=31)
    assert count == 1
    assert sorted(path.name for path in (tmp_path / "evidence").glob("*.evx")) == files_before


def test_scorecard_input_is_a_sanitized_aggregate(tmp_path: Path):
    vault, service, schedules = setup(tmp_path)
    clock = Clock()
    adapter = FakeAdapter()
    adapter.script = [RetryableAdapterError("limited")]
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=lambda cid: adapter, jitter=lambda: 0.5)
    enable(schedules, "conn_gmail", interval_seconds=60)
    runner.run_due()
    clock.advance(61)
    adapter.script = [([source_item("private canary subject", object_id="msg_005", revision="5")],
                       False, "cursor-secret")]
    runner.run_due()
    data = scorecard_input(vault, schedules=schedules)
    assert data["window"] is not None
    assert data["denominators"]["attempts"] == 2
    entry = data["connections"]["conn_gmail"]
    assert entry["failed"] == 1 and entry["ready"] == 1 and entry["accepted_total"] == 1
    dumped = json.dumps(data)
    assert "private canary subject" not in dumped
    assert "cursor-secret" not in dumped


def test_scheduled_observation_covers_both_google_transports(tmp_path: Path):
    vault, service, schedules = setup(tmp_path, providers=("gmail", "google_calendar"))
    clock = Clock()
    gmail_adapter = FakeAdapter("gmail")
    gmail_adapter.script = [([source_item("gmail run", object_id="msg_008", revision="8")], False, "c1")]
    calendar_adapter = FakeAdapter("google_calendar")

    def factory(connection_id: str):
        return gmail_adapter if connection_id == "conn_gmail" else calendar_adapter

    enable(schedules, "conn_gmail", interval_seconds=3600, page_budget=2)
    enable(schedules, "conn_google_calendar", interval_seconds=3600, page_budget=2)
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=factory, jitter=lambda: 0.5)
    first = {row["connection_id"]: row for row in runner.run_due()}
    assert first["conn_gmail"]["outcome"] == "ready"
    assert first["conn_google_calendar"]["outcome"] == "empty"
    # Cadence: the next attempt is one interval after the last durable run.
    assert first["conn_gmail"]["next_attempt"] == clock.value + 3600
    # Coverage recovery: a provider refusal on one transport does not stop the other.
    gmail_adapter.script = [RetryableAdapterError("provider refused")]
    clock.advance(3600)
    second = {row["connection_id"]: row for row in runner.run_due()}
    assert second["conn_gmail"]["outcome"] == "failed"
    assert second["conn_google_calendar"]["outcome"] == "empty"
    data = scorecard_input(vault, schedules=schedules)
    assert set(data["connections"]) == {"conn_gmail", "conn_google_calendar"}
    assert data["denominators"]["attempts"] == 4


def test_cli_health_and_schedule_commands(tmp_path, capsys, monkeypatch):
    from vex.cli.main import EXIT_OK, main

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    vault = initialize_vault(tmp_path / "cli-vault", "vault_o02_cli")
    service = IntakeService(vault)
    connection = ConnectionConfig(vault_id=vault.vault_id, provider="gmail",
                                  connection_id="conn_cli", account_ref="acct_1",
                                  collection_ref="coll_1")
    policy = PolicyRule(vault_id=vault.vault_id, provider="gmail", connection_id="conn_cli",
                        source_kinds=frozenset({"email_message"}), owner_id="owner_local",
                        version="policy-1")
    service.configure(connection, policy)
    root = str(vault.root)

    code = main(["--vault", root, "--json", "intake", "health"])
    assert code == EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    entry = payload["result"]["connections"][0]
    assert entry["health"] == "never_run"
    assert "checkpoint" not in json.dumps(entry)

    code = main(["--vault", root, "--json", "intake", "schedule", "enable",
                 "--connection", "conn_cli", "--interval", "3600", "--page-budget", "2"])
    assert code == EXIT_OK
    json.loads(capsys.readouterr().out)

    code = main(["--vault", root, "--json", "intake", "schedule", "show"])
    assert code == EXIT_OK
    shown = json.loads(capsys.readouterr().out)["result"]["schedules"][0]
    assert shown["schedule"]["enabled"] is True and shown["schedule"]["paused"] is False

    code = main(["--vault", root, "--json", "intake", "schedule", "pause", "--connection", "conn_cli"])
    assert code == EXIT_OK
    assert json.loads(capsys.readouterr().out)["result"]["schedule"]["paused"] is True

    code = main(["--vault", root, "--json", "intake", "schedule", "resume", "--connection", "conn_cli"])
    assert code == EXIT_OK
    assert json.loads(capsys.readouterr().out)["result"]["schedule"]["paused"] is False