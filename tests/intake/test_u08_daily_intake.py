"""U08 daily intake routine acceptance tests.

Credential-free rehearsals of the daily intake workflow against O02 fixtures:
the read-only health/schedule/review/brief pass makes no provider calls and no
approval writes; healthy, empty, overdue, backoff, revoked, and expiring
evidence states are each reported distinctly; overlapping triggers coalesce;
and authorized recovery resumes from the durable checkpoint. Runner ownership
and recovery disposition consume the U07 roster and RecoveryHandoff inputs;
scheduling, health, leases, and capture come from O02 and I01.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import socket
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from vex.intake import IntakeService, PolicyRule
from vex.intake.evidence import EvidenceCapture, EvidenceStore
from vex.intake.roster import (
    RecoveryHandoff,
    RosterEntry,
    RosterError,
    validate_handoff,
    validate_roster,
)
from vex.intake.scheduling import ScheduleConfig, ScheduleStore, ScheduledRunner, connection_health
from vex.intake.service import MAX_QUEUE_AGE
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
    """Injected provider boundary: scripted pages, no network or credentials (O02 fixture).

    ``seen_checkpoints`` records the checkpoint each poll started from so a safe
    resume can be proven to continue from the durable checkpoint.
    """

    def __init__(self, provider: str = "gmail"):
        self.provider = provider
        self.descriptor = SimpleNamespace(provider=provider)
        self.calls = 0
        self.script: list = []
        self.seen_checkpoints: list = []

    def poll(self, request: PollRequest) -> PollBatch:
        self.calls += 1
        self.seen_checkpoints.append(request.checkpoint)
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


class TestKey:
    def get_key(self, vault_id: str) -> bytes:
        return b"k" * 32


def setup(tmp_path: Path, *, providers=("gmail",)):
    """O02 fixture setup: configured connections, isolated intake state, local schedule store."""
    vault = initialize_vault(tmp_path / "vault", "vault_u08")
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


def roster_entry(runner: str, **overrides) -> RosterEntry:
    fields = dict(vault_id="vault_u08", provider="gmail", scope_label="shared team mailbox",
                  responsible_operator=runner, designated_runner=runner, primary_reviewer=runner,
                  schedule_mode="none", status="active")
    fields.update(overrides)
    return RosterEntry(**fields)


def tree_snapshot(root: Path) -> dict[str, str]:
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def test_readonly_daily_review_makes_no_provider_calls_or_approval_writes(tmp_path, capsys, monkeypatch):
    """The daily survey (health, schedule show, review, brief daily) is read-only:
    no provider reads, no network, no approval writes, and no cursor or text leakage."""
    from vex.cli.main import EXIT_OK, main

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "search"))
    vault = initialize_vault(tmp_path / "vault", "vault_u08_cli")
    service = IntakeService(vault)
    connection = ConnectionConfig(vault_id=vault.vault_id, provider="gmail",
                                  connection_id="conn_gmail", account_ref="acct_1",
                                  collection_ref="coll_1")
    policy = PolicyRule(vault_id=vault.vault_id, provider="gmail", connection_id="conn_gmail",
                        source_kinds=frozenset({"email_message"}), owner_id="owner_local",
                        version="policy-1")
    service.configure(connection, policy)
    service.accept_batch("conn_gmail",
                         AdapterBatch(connection_id="conn_gmail", items=[source_item("Daily review canary")]),
                         expected_checkpoint=None, next_checkpoint="c1")
    with service._connect() as db:
        db.execute("UPDATE connections SET checkpoint=? WHERE id=?", ("cursor-secret-value", "conn_gmail"))
    root = str(vault.root)

    # Intercept every provider client boundary: construction counts as a provider call.
    instantiations: list[str] = []

    def recorder(name: str):
        class _RecordingClient:
            def __init__(self, *args, **kwargs):
                instantiations.append(name)

        return _RecordingClient

    monkeypatch.setattr("vex.connectors.gmail.GwsCliGmailClient", recorder("gmail"))
    monkeypatch.setattr("vex.connectors.google_calendar.GwsCliCalendarClient", recorder("calendar"))
    monkeypatch.setattr("vex.connectors.google_drive.GwsCliDriveClient", recorder("drive"))

    def no_network(*args, **kwargs):
        raise AssertionError("read-only mode must not use the network")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    commands: list[list[str]] = []
    real_run = subprocess.run

    def recording_run(cmd, *args, **kwargs):
        commands.append([str(part) for part in cmd])
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording_run)

    before = tree_snapshot(vault.root)
    before.pop(".git/vex-write.lock", None)  # the ephemeral checkout lock is compared separately
    outputs = []
    for argv in (["intake", "health"], ["intake", "schedule", "show"],
                 ["intake", "review"], ["brief", "daily"]):
        code = main(["--vault", root, "--json", *argv])
        assert code == EXIT_OK, argv
        outputs.append(capsys.readouterr().out)

    # No provider calls and no network; only read-only local git probes are allowed.
    assert instantiations == []
    assert all(command[0] == "git" for command in commands), commands
    after = tree_snapshot(vault.root)
    lock = after.pop(".git/vex-write.lock", None)
    assert after == before  # vault records and receipts unchanged; no approval writes
    # The brief's snapshot load touches the empty shared-checkout lock; no managed write occurred.
    assert lock is None or lock == hashlib.sha256(b"").hexdigest()
    for output in outputs:
        assert "cursor-secret-value" not in output  # no checkpoint leakage
        assert "Daily review canary" not in output  # no private source text
    review_items = json.loads(outputs[2])["result"]["items"]
    assert len(review_items) == 1
    item = review_items[0]
    assert item["status"] == "queued" and item["proposal_id"] is None  # nothing staged or approved
    health_entry = json.loads(outputs[0])["result"]["connections"][0]
    assert health_entry["actionable"] == 1
    assert "checkpoint" not in health_entry


def test_healthy_and_empty_runs_are_distinct_from_a_missed_run(tmp_path: Path):
    """A healthy run and a healthy empty run carry durable success and a future next
    attempt; a missed run (overdue, never run) is reported as requiring action."""
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail", interval_seconds=3600)
    clock = Clock()
    adapter = FakeAdapter()
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=lambda cid: adapter, jitter=lambda: 0.5)
    adapter.script = [([source_item("healthy run", object_id="msg_001", revision="1")], False, "c1")]
    ready = runner.run_due()[0]
    assert ready["outcome"] == "ready" and ready["accepted"] == 1
    health = connection_health(vault, intake=service, schedules=schedules, clock=clock)[0]
    assert health["health"] == "healthy" and health["last_success"] is not None

    # Healthy empty run: a successful durable run that accepted nothing.
    clock.advance(3600)
    empty = runner.run_due()[0]  # empty script: empty terminal page
    assert empty["outcome"] == "empty" and empty["accepted"] == 0
    health = connection_health(vault, intake=service, schedules=schedules, clock=clock)[0]
    assert health["health"] == "empty"
    assert health["last_success"] is not None
    assert health["next_attempt"] == clock.value + 3600  # scheduled future attempt

    # Missed run: the interval elapsed with no scheduled run; distinct from empty.
    clock.advance(3601)
    missed = connection_health(vault, intake=service, schedules=schedules, clock=clock)[0]
    assert missed["health"] == "delayed"
    assert missed["next_attempt"] < clock.value  # overdue; requires operator action


def test_overdue_connection_is_reported_and_recovers_when_due(tmp_path: Path):
    """An overdue connection is classified delayed with a past next attempt, and an
    authorized due run executes and restores healthy status."""
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail", interval_seconds=60, page_budget=2)
    clock = Clock()
    adapter = FakeAdapter()
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=lambda cid: adapter, jitter=lambda: 0.5)
    adapter.script = [([source_item("first run", object_id="msg_001", revision="1")], False, "c1")]
    assert runner.run_due()[0]["outcome"] == "ready"
    clock.advance(61)
    overdue = connection_health(vault, intake=service, schedules=schedules, clock=clock)[0]
    assert overdue["health"] == "delayed"
    assert overdue["next_attempt"] < clock.value  # overdue, surfaced for action
    # The operator-authorized due run executes because the schedule is due.
    adapter.script = [([source_item("recovered run", object_id="msg_002", revision="2")], False, "c2")]
    result = runner.run_due()[0]
    assert result["outcome"] == "ready" and result["accepted"] == 1
    health = connection_health(vault, intake=service, schedules=schedules, clock=clock)[0]
    assert health["health"] == "healthy"


def test_backoff_waits_with_a_reason_and_retry_is_bounded(tmp_path: Path):
    """Backoff is a wait with the available reason: no provider call inside the window,
    bounded growth, and a reset on success."""
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail", backoff_base_seconds=30, backoff_max_seconds=120,
           interval_seconds=60)
    clock = Clock()
    adapter = FakeAdapter()
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=lambda cid: adapter, jitter=lambda: 0.5)
    adapter.script = [RetryableAdapterError("provider rate limited")]
    first = runner.run_due()[0]
    assert first["outcome"] == "failed" and first["error_code"] == "retryable"
    assert first["next_attempt"] == clock.value + 30  # wait with the available reason
    health = connection_health(vault, intake=service, schedules=schedules, clock=clock)[0]
    assert health["health"] == "backoff"
    calls_before = adapter.calls
    waiting = runner.run_due()[0]  # inside the backoff window: wait, no provider call
    assert waiting["outcome"] == "backoff"
    assert adapter.calls == calls_before
    clock.advance(31)
    adapter.script = [([source_item("recovered", object_id="msg_003", revision="3")], False, "c3")]
    retry = runner.run_due()[0]
    assert retry["outcome"] == "ready"
    state = schedules.state("conn_gmail")
    assert state["consecutive_failures"] == 0 and state["backoff_until"] is None


def test_revoked_connection_requires_operator_reauthorization(tmp_path: Path):
    """Revocation stops the connection, requires operator reauthorization, and leaks
    nothing private. Re-enabling the schedule or re-configuring does not re-authorize."""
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
    assert "cursor-secret-value" not in dumped and "checkpoint" not in dumped
    # The operator route is reauthorization (setup), not a schedule flag.
    schedules.set_enabled("conn_gmail", enabled=True)
    assert runner.run_due()[0]["outcome"] == "reauthorization_required"
    connection = ConnectionConfig(vault_id=vault.vault_id, provider="gmail",
                                  connection_id="conn_gmail", account_ref="acct_1",
                                  collection_ref="coll_1")
    policy = PolicyRule(vault_id=vault.vault_id, provider="gmail", connection_id="conn_gmail",
                        source_kinds=frozenset({"email_message"}), owner_id="owner_local",
                        version="policy-1")
    service.configure(connection, policy)  # filed I01 re-enable gap: configure stays unauthorized
    assert connection_health(vault, intake=service, schedules=schedules, clock=Clock())[0][
        "health"] == "reauthorization_required"


def test_expiring_evidence_is_reported_read_only_and_connection_scoped(tmp_path: Path):
    """Evidence nearing expiry is reported per connection, read-only, and never as text."""
    vault, service, schedules = setup(tmp_path, providers=("gmail", "google_calendar"))
    clock = Clock()
    store = EvidenceStore(tmp_path / "evidence", TestKey(),
                          clock=lambda: datetime.fromtimestamp(clock.value, tz=UTC))
    store.put(EvidenceCapture(vault.vault_id, "conn_gmail", "src_1", "rev1",
                              "private canary text", retention_days=2))
    store.put(EvidenceCapture(vault.vault_id, "conn_google_calendar", "src_2", "rev1",
                              "other private text", retention_days=30))
    files_before = sorted(path.name for path in (tmp_path / "evidence").iterdir())
    rows = connection_health(vault, intake=service, schedules=schedules, clock=clock,
                             evidence_counter=lambda vault_id, connection_id:
                             store.count_expiring(vault_id, connection_id=connection_id, within_days=3))
    by_id = {row["connection_id"]: row for row in rows}
    assert by_id["conn_gmail"]["evidence_nearing_expiry"] == 1
    assert by_id["conn_google_calendar"]["evidence_nearing_expiry"] == 0
    # Read-only: the count changes nothing on disk.
    assert sorted(path.name for path in (tmp_path / "evidence").iterdir()) == files_before
    dumped = json.dumps(rows)
    assert "private canary text" not in dumped and "cursor" not in dumped


def test_overlapping_triggers_coalesce_without_double_capture(tmp_path: Path):
    """An overlapping trigger coalesces through the existing I01 lease: no provider
    read and no duplicate capture while the lease is held."""
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail")
    with service._connect() as db:
        db.execute("UPDATE connections SET lease_owner=?,lease_until=? WHERE id=?",
                   ("other_device_poller", time.time() + 600, "conn_gmail"))
    adapter = FakeAdapter()
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=Clock(),
                             adapter_factory=lambda cid: adapter)
    result = runner.run_due()[0]
    assert result["outcome"] == "coalesced"
    assert adapter.calls == 0  # the lease held: no provider read
    assert service.status()["counts"].get("queued", 0) == 0  # nothing double-captured


def test_partial_page_resumes_safely_and_authorized_recovery_continues_from_the_durable_checkpoint(
    tmp_path: Path,
):
    """A partial page leaves durable queued work; the operator-authorized recovery run
    resumes from the durable checkpoint with no loss or duplication, and returns safe
    counts and remaining decisions without cursors or private text."""
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail", page_budget=2, interval_seconds=60)
    clock = Clock()
    adapter = FakeAdapter()
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=lambda cid: adapter, jitter=lambda: 0.5)
    # The first page is durably accepted, then the provider fails mid-stream.
    adapter.script = [([source_item("page one", object_id="msg_001", revision="1")], True, "c1"),
                      RetryableAdapterError("interrupted")]
    first = runner.run_due()[0]
    assert first["outcome"] == "failed" and first["error_code"] == "retryable"
    assert service.status()["counts"] == {"queued": 1}  # the durable page survived the interruption
    health = connection_health(vault, intake=service, schedules=schedules, clock=clock)[0]
    assert health["health"] == "backoff"
    # The operator authorizes recovery; it resumes from the durable checkpoint.
    clock.advance(31)
    adapter.seen_checkpoints.clear()
    adapter.script = [([source_item("page two", object_id="msg_002", revision="2")], False, "c2")]
    resumed = runner.run_due()[0]
    assert resumed["outcome"] == "ready" and resumed["accepted"] == 1
    assert adapter.seen_checkpoints[-1] == "c1"  # resumed from the durable checkpoint, not a reset
    counts = service.status()["counts"]
    assert counts == {"queued": 2}  # no lost or duplicated items
    # Safe counts and remaining decisions: queued metadata only, no approvals applied.
    review_items = service.review_queue()
    assert len(review_items) == 2
    assert all(row["status"] == "queued" and row["proposal_id"] is None for row in review_items)
    dumped = json.dumps(connection_health(vault, intake=service, schedules=schedules, clock=clock))
    assert "checkpoint" not in dumped
    assert "page one" not in dumped and "page two" not in dumped


def test_recovery_routes_runner_ownership_and_disposition_through_roster_and_handoff_inputs(
    tmp_path: Path,
):
    """Failure recovery consumes the U07 roster and RecoveryHandoff inputs: one
    designated runner per scope, an explicit disposition for pending work, and the
    explicit takeover left to its own workflow."""
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail")
    clock = Clock()
    adapter = FakeAdapter()
    adapter.script = [([source_item("queued item", object_id="msg_001", revision="1")], False, "c1")]
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=lambda cid: adapter)
    assert runner.run_due()[0]["outcome"] == "ready"
    with service._connect() as db:
        db.execute("UPDATE connections SET checkpoint=? WHERE id=?", ("cursor-secret-value", "conn_gmail"))
    # The runner's device becomes unavailable past the coverage window: the daily
    # routine reports the failure and routes ownership through the U07 roster.
    adapter.script = [RetryableAdapterError("device unavailable")]
    clock.advance(3600)
    assert runner.run_due()[0]["outcome"] == "failed"
    entry = roster_entry("operator_a", schedule_mode="paused")
    validate_roster([entry])
    with pytest.raises(RosterError, match="multiple_designated_runners"):
        validate_roster([entry, roster_entry("operator_b")])
    # Handoff inputs carry the disposition, coverage, and cursor consequence.
    intermediate = RecoveryHandoff(vault_id=vault.vault_id, provider="gmail",
                                   scope_label="shared team mailbox", previous_owner="operator_a",
                                   new_designated_runner="operator_c",
                                   pending_work_disposition="unknown", coverage="unknown",
                                   cursor_consequence="preserved", smoke_test="not_run")
    validate_handoff(intermediate)
    assert "cursor-secret-value" not in json.dumps(intermediate.model_dump())
    # Takeover is the explicit I01 operation the daily routine leaves to U07.
    with service._connect() as db:
        db.execute("UPDATE jobs SET created_at=? WHERE connection_id='conn_gmail'",
                   (time.time() - MAX_QUEUE_AGE - 10,))
    takeover = service.takeover("conn_gmail")
    assert takeover["quarantined_expired"] == 1
    assert takeover["checkpoint_reset"] is True
    final = RecoveryHandoff(vault_id=vault.vault_id, provider="gmail",
                            scope_label="shared team mailbox", previous_owner="operator_a",
                            new_designated_runner="operator_c",
                            pending_work_disposition="quarantined", coverage="verified",
                            cursor_consequence="reset", quarantined_expired=1,
                            smoke_test="passed")
    validate_handoff(final)
    with pytest.raises(RosterError, match="unverified_coverage"):
        validate_handoff(final.model_copy(update={"smoke_test": "not_run"}))
    # Ownership updates and the designated schedule once coverage is verified.
    entry.designated_runner = "operator_c"
    entry.schedule_mode = "scheduled"
    entry.last_verification_date = "2027-01-02"
    validate_roster([entry])