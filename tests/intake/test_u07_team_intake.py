"""U07 team intake ownership rehearsals against O02 fixture outcomes.

Scenarios: a second operator claiming the same scope, a reviewer who lacks
local evidence access, an ordinary handover, and an interrupted handover.
Each rehearsal records one designated runner, the pending work disposition,
and any unknown coverage, and drives only existing services (intake
scheduling, takeover, health). Shared schedulers, routing engines, and
monitored cross-device leases are separate platform changes.
"""

from __future__ import annotations

import itertools
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from vex.intake import IntakeService, PolicyRule
from vex.intake.evidence import EvidenceCapture, EvidenceError, EvidenceStore
from vex.intake.roster import (
    RecoveryHandoff,
    RosterEntry,
    RosterError,
    resolve_escalation_contact,
    validate_handoff,
    validate_roster,
)
from vex.intake.scheduling import ScheduleConfig, ScheduleStore, ScheduledRunner, connection_health
from vex.intake.service import MAX_QUEUE_AGE
from vex.source_contract import (
    AdapterBatch, ConnectionConfig, PollBatch, PollRequest, validate_source_input,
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
    """Injected provider boundary: scripted pages, no network or credentials (O02 fixture)."""

    def __init__(self, provider: str = "gmail"):
        self.provider = provider
        self.descriptor = SimpleNamespace(provider=provider)
        self.calls = 0
        self.script: list = []

    def poll(self, request: PollRequest) -> PollBatch:
        self.calls += 1
        step = self.script.pop(0) if self.script else None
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


def setup(tmp_path: Path):
    """O02 fixture setup: one vault, one configured gmail connection, local schedule store."""
    vault = initialize_vault(tmp_path / "vault", "vault_o02")
    service = IntakeService(vault, state_path=tmp_path / "state.sqlite3")
    connection_id = "conn_gmail"
    connection = ConnectionConfig(vault_id=vault.vault_id, provider="gmail",
                                  connection_id=connection_id, account_ref="acct_1",
                                  collection_ref="coll_1")
    policy = PolicyRule(vault_id=vault.vault_id, provider="gmail", connection_id=connection_id,
                        source_kinds=frozenset({"email_message"}), owner_id="owner_local",
                        version="policy-1")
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
    fields = dict(vault_id="vault_o02", provider="gmail", scope_label="shared team mailbox",
                  responsible_operator=runner, designated_runner=runner, primary_reviewer=runner,
                  schedule_mode="none", status="active")
    fields.update(overrides)
    return RosterEntry(**fields)


def test_second_operator_claiming_the_same_scope_records_one_designated_runner(tmp_path: Path):
    # Operator A already runs the scope. Operator B claims the same scope with its own runner.
    entry_a = roster_entry("operator_a", schedule_mode="scheduled", last_verification_date="2027-01-10")
    claim_b = roster_entry("operator_b", schedule_mode="manual")
    with pytest.raises(RosterError, match="multiple_designated_runners"):
        validate_roster([entry_a, claim_b])
    # Resolution: B joins as a co-runner; the scope keeps exactly one designated runner.
    claim_b.designated_runner = "operator_a"
    validate_roster([entry_a, claim_b])
    assert len({entry.designated_runner for entry in (entry_a, claim_b)}) == 1
    # A second active schedule for the same scope is rejected until coordinated.
    claim_b.schedule_mode = "scheduled"
    claim_b.last_verification_date = "2027-01-11"
    with pytest.raises(RosterError, match="multiple_schedules"):
        validate_roster([entry_a, claim_b])
    claim_b.schedule_mode = "manual"
    validate_roster([entry_a, claim_b])
    # Secrets cannot ride along: raw IDs and credentials are forbidden extra fields.
    with pytest.raises(ValidationError):
        roster_entry("operator_a", account_ref="acct_1")
    with pytest.raises(ValidationError):
        RecoveryHandoff(vault_id="vault_o02", provider="gmail", scope_label="shared team mailbox",
                        previous_owner="operator_a", new_designated_runner="operator_c",
                        pending_work_disposition="none", coverage="verified",
                        cursor_consequence="preserved", smoke_test="passed", credential="token")
    # Overlapping triggers coalesce through the existing I01 lease within the
    # documented state scope; the second claimant does not double-capture.
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail")
    with service._connect() as db:
        db.execute("UPDATE connections SET lease_owner=?,lease_until=? WHERE id=?",
                   ("other_device_poller", time.time() + 600, "conn_gmail"))
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=Clock(),
                             adapter_factory=lambda cid: FakeAdapter())
    assert runner.run_due()[0]["outcome"] == "coalesced"


def test_reviewer_without_local_evidence_access_defaults_to_the_capture_device_operator(tmp_path: Path):
    vault, service, schedules = setup(tmp_path)
    store_a = EvidenceStore(tmp_path / "device_a_evidence", TestKey(),
                            clock=lambda: datetime(2027, 1, 10, tzinfo=UTC))
    result = store_a.put(EvidenceCapture(vault.vault_id, "conn_gmail", "src_001", "rev1",
                                         "private canary text"))
    # The remote reviewer on the capture device's store is denied: evidence is actor-scoped.
    with pytest.raises(EvidenceError, match="actor_scope"):
        store_a.read(reference=result["reference"], revision=result["revision"],
                     vault_id=vault.vault_id, connection_id="conn_gmail",
                     actor_id="reviewer_b", allowed_actor_id="operator_a")
    # A reviewer device with its own store holds no copy of the private candidate.
    store_b = EvidenceStore(tmp_path / "device_b_evidence", TestKey())
    with pytest.raises(EvidenceError, match="evidence_unavailable|actor_scope"):
        store_b.read(reference=result["reference"], revision=result["revision"],
                     vault_id=vault.vault_id, connection_id="conn_gmail",
                     actor_id="reviewer_b", allowed_actor_id="operator_a")
    # The roster defaults review to the authorized operator on the capture device.
    entry = roster_entry("operator_a", primary_reviewer="operator_a", schedule_mode="manual")
    validate_roster([entry])
    assert entry.primary_reviewer == "operator_a"
    assert resolve_escalation_contact(entry) == "operator_a"
    # Health output stays sanitized: no private text, no cursor, no evidence paths.
    with service._connect() as db:
        db.execute("UPDATE connections SET checkpoint=? WHERE id=?", ("cursor-secret-value", "conn_gmail"))
    dumped = json.dumps(connection_health(vault, intake=service, schedules=schedules, clock=Clock()))
    assert "private canary text" not in dumped
    assert "cursor-secret-value" not in dumped


def test_ordinary_handover_records_one_runner_and_a_clean_pending_disposition(tmp_path: Path):
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail")
    clock = Clock()
    adapter = FakeAdapter()  # no new mail: empty terminal page
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=lambda cid: adapter)
    assert runner.run_due()[0]["outcome"] == "empty"
    assert service.status()["counts"].get("queued", 0) == 0  # no outstanding work at handover

    # 1. Pause the old schedule and verify through health; paused runs read nothing.
    schedules.set_enabled("conn_gmail", enabled=True, paused=True)
    health = connection_health(vault, intake=service, schedules=schedules, clock=clock)[0]
    assert health["health"] == "paused"
    calls_before = adapter.calls
    assert runner.run_due()[0]["outcome"] == "paused"
    assert adapter.calls == calls_before

    # 2. Roster transition: the claim and the retirement must not leave two active runners.
    old_entry = roster_entry("operator_a", schedule_mode="paused")
    new_entry = roster_entry("operator_c", schedule_mode="paused")
    with pytest.raises(RosterError, match="multiple_designated_runners"):
        validate_roster([old_entry, new_entry])
    old_entry.status = "retired"
    validate_roster([old_entry, new_entry])  # exactly one active runner: operator_c

    # 3. Verify replacement access, then run a bounded smoke test on the new runner.
    schedules.set_enabled("conn_gmail", enabled=True, paused=False)
    clock.advance(3600)
    adapter.script = [([source_item("handover item", object_id="msg_002", revision="2")], False, "c2")]
    result = runner.run_due()[0]
    assert result["outcome"] == "ready" and result["accepted"] == 1
    # 4. Deduplication where supported: replaying the same source revision creates no duplicate.
    clock.advance(3600)
    adapter.script = [([source_item("handover item", object_id="msg_002", revision="2")], False, "c3")]
    replay = runner.run_due()[0]
    assert replay["outcome"] == "empty" and replay["accepted"] == 0
    assert service.status()["counts"].get("queued", 0) == 1  # the item, not a duplicate

    # 5. Handoff input: pending work disposition, verified coverage, preserved cursor.
    handoff = RecoveryHandoff(vault_id=vault.vault_id, provider="gmail",
                              scope_label="shared team mailbox", previous_owner="operator_a",
                              new_designated_runner="operator_c", pending_work_disposition="none",
                              coverage="verified", cursor_consequence="preserved",
                              smoke_test="passed")
    validate_handoff(handoff)
    new_entry.schedule_mode = "scheduled"
    new_entry.last_verification_date = "2027-01-12"
    validate_roster([old_entry, new_entry])


def test_interrupted_handover_marks_the_gap_and_records_pending_disposition(tmp_path: Path):
    vault, service, schedules = setup(tmp_path)
    enable(schedules, "conn_gmail")
    clock = Clock()
    adapter = FakeAdapter()
    adapter.script = [([source_item("queued item", object_id="msg_001", revision="1")], False, "c1")]
    runner = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                             adapter_factory=lambda cid: adapter)
    assert runner.run_due()[0]["outcome"] == "ready"
    assert service.status()["counts"].get("queued", 0) == 1

    # The old device becomes unavailable with outstanding work past the coverage window.
    with service._connect() as db:
        db.execute("UPDATE jobs SET created_at=? WHERE connection_id='conn_gmail'",
                   (time.time() - MAX_QUEUE_AGE - 10,))
        db.execute("UPDATE connections SET checkpoint=? WHERE id='conn_gmail'", ("cursor-secret-value",))

    # Mark the gap while the old device is unavailable; coverage is unknown.
    gap_entry = roster_entry("operator_a", schedule_mode="paused", status="gap")
    intermediate = RecoveryHandoff(vault_id=vault.vault_id, provider="gmail",
                                   scope_label="shared team mailbox", previous_owner="operator_a",
                                   new_designated_runner="operator_c",
                                   pending_work_disposition="unknown", coverage="unknown",
                                   cursor_consequence="preserved", smoke_test="not_run")
    validate_roster([gap_entry])
    validate_handoff(intermediate)

    # Do not copy secrets or queue files to the replacement device.
    replacement_state = tmp_path / "replacement" / "state.sqlite3"
    assert not replacement_state.exists()
    handoff_dump = json.dumps(intermediate.model_dump())
    assert "cursor-secret-value" not in handoff_dump

    # Existing takeover only when prerequisites apply: expired coverage quarantined,
    # cursor reset, connection marked for reconciliation.
    takeover = service.takeover("conn_gmail")
    assert takeover["quarantined_expired"] == 1
    assert takeover["checkpoint_reset"] is True
    assert takeover["health"] == "reconciliation_required"

    # Approved bounded catch-up with deduplication verification: replaying the same
    # item after the cursor reset creates no duplicate of the quarantined work.
    schedules.set_enabled("conn_gmail", enabled=True, paused=False)
    clock.advance(3600)
    replay_adapter = FakeAdapter()
    replay_adapter.script = [([source_item("queued item", object_id="msg_001", revision="1")], False, "c2")]
    replacement = ScheduledRunner(vault, intake=service, schedules=schedules, clock=clock,
                                  adapter_factory=lambda cid: replay_adapter)
    result = replacement.run_due()[0]
    assert result["outcome"] == "empty" and result["accepted"] == 0
    counts = service.status()["counts"]
    assert counts.get("quarantined", 0) == 1
    assert counts.get("queued", 0) == 0

    # Ownership update and designated schedule once responsibilities and coverage are clear.
    final = RecoveryHandoff(vault_id=vault.vault_id, provider="gmail",
                            scope_label="shared team mailbox", previous_owner="operator_a",
                            new_designated_runner="operator_c",
                            pending_work_disposition="quarantined", coverage="verified",
                            cursor_consequence="reset", quarantined_expired=1,
                            smoke_test="passed")
    validate_handoff(final)
    with pytest.raises(RosterError, match="unverified_coverage"):
        validate_handoff(final.model_copy(update={"smoke_test": "not_run"}))
    gap_entry.status = "active"
    gap_entry.designated_runner = "operator_c"
    gap_entry.schedule_mode = "scheduled"
    gap_entry.last_verification_date = "2027-01-13"
    validate_roster([gap_entry])