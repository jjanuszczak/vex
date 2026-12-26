"""I04 replay and late-backfill integration with the I05 review flow."""
from __future__ import annotations

import getpass
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from vex.correlation import refresh_thread_brief
from vex.connectors.gmail import GmailAdapter
from vex.intake import IntakeFailure, IntakeService, PolicyRule
from vex.intake.evidence import EvidenceStore
from vex.record_contract import validate_record
from vex.source_contract import ConnectionConfig, PollRequest
from vex.triage import TriageService
from vex.vault import apply_batch, initialize_vault, load_snapshot

ROOT = Path(__file__).parents[2]
NOW = datetime(2026, 12, 11, 12, tzinfo=UTC)
CONNECTION = "conn_i04_mail"


class FakeGmail:
    def __init__(self, messages: dict[str, dict]):
        self.messages = messages

    def list_messages(self, *, query, page_token, page_size):
        return {"messages": [{"id": message_id} for message_id in self.messages]}

    def get_message(self, message_id):
        return self.messages[message_id]


def _fixture(path: str) -> dict:
    return json.loads((ROOT / path).read_text())


def _variant(message: dict, message_id: str, internal_date: str, subject: str) -> dict:
    copy = json.loads(json.dumps(message))
    copy["id"] = message_id
    copy["internalDate"] = internal_date
    for header in copy["payload"]["headers"]:
        if header["name"].lower() == "subject":
            header["value"] = subject
    return copy


def test_replay_and_late_backfill_keep_one_brief_and_bindings(tmp_path, monkeypatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "search"))
    vault = initialize_vault(tmp_path / "vault", "vault_i04_replay")
    state = tmp_path / "state"
    actor = f"local:{getpass.getuser()}"
    evidence = EvidenceStore(state / "evidence",
                             type("K", (), {"get_key": lambda self, vault_id: b"z" * 32})(),
                             clock=lambda: NOW, forbidden_roots=(vault.root,))
    intake = IntakeService(vault, state_path=state / "intake.sqlite3")
    intake.evidence_store = evidence
    config = ConnectionConfig(vault_id=vault.vault_id, provider="gmail",
                              connection_id=CONNECTION, account_ref="pilot@example.test")
    intake.configure(config, PolicyRule(vault_id=vault.vault_id, provider="gmail",
        connection_id=CONNECTION, source_kinds=frozenset({"email_message"}),
        owner_id="owner_local", version="i04-fixture-v1", confirm_audience=True,
        capture_review_evidence=True, actor_id=actor, evidence_audience="pilot-vault"))

    def deliver(message: dict, checkpoint: str | None) -> tuple[str | None, int]:
        adapter = GmailAdapter(FakeGmail({message["id"]: message}), config,
                               policy_version="i04-fixture-v1", clock=lambda: NOW,
                               lookback_days=30, page_size=1)
        adapter.evidence_capture = evidence.capture_callback(actor_id=actor, audience="pilot-vault")
        # Poll a fresh window each time; the intake checkpoint tracks acceptance state.
        polled = adapter.poll(PollRequest(connection=config, checkpoint=None))
        outcome = intake.accept_batch(config.connection_id, polled.batch,
                                      expected_checkpoint=checkpoint,
                                      next_checkpoint=polled.proposed_checkpoint)
        return polled.proposed_checkpoint, outcome["accepted"]

    received = _fixture("tests/fixtures/connectors/gmail/received-message.json")
    checkpoint, accepted = deliver(received, None)
    assert accepted == 1
    while intake.process_next():
        pass
    snapshot = load_snapshot(vault)
    source_a, = [doc for doc in snapshot.documents.values() if doc.source_fields]

    triage = TriageService(vault, intake_state_path=state / "intake.sqlite3",
                           triage_state_path=state / "triage.sqlite3")
    triage.evidence_store = evidence
    reviewed = triage.triage(source_a.id, actor_id=actor)
    assert reviewed["context"]["group_id"]

    first = refresh_thread_brief(vault, source_a.id, state_path=state / "intake.sqlite3",
                                 commitment_ids=["commit_intro"])
    assert first["changed"] is True
    assert first["brief"]["commitment_ids"] == ["commit_intro"]

    # Replay: the same message re-delivered yields no new job and no new brief revision.
    replay_checkpoint, replay_accepted = deliver(received, checkpoint)
    assert replay_accepted == 0
    while intake.process_next():
        pass
    unchanged = refresh_thread_brief(vault, source_a.id, state_path=state / "intake.sqlite3")
    assert unchanged["changed"] is False
    assert unchanged["revision"] == first["revision"]

    # Late backfill: a reply in the same thread publishes and updates the one brief once.
    sent = _variant(_fixture("tests/fixtures/connectors/gmail/sent-message.json"),
                    "gmail_message_backfill_001", "1797004800000", "Re: Project")
    backfill_checkpoint, backfill_accepted = deliver(sent, replay_checkpoint)
    assert backfill_accepted == 1
    while intake.process_next():
        pass
    snapshot = load_snapshot(vault)
    source_b, = [doc for doc in snapshot.documents.values()
                 if doc.source_fields and doc.id != source_a.id]
    backfilled = refresh_thread_brief(vault, source_a.id, state_path=state / "intake.sqlite3",
                                      commitment_ids=["commit_intro"])
    assert backfilled["changed"] is True
    assert backfilled["group_id"] == first["group_id"]
    assert backfilled["new_source_ids"] == [source_b.id]
    assert backfilled["brief"]["commitment_ids"] == ["commit_intro"]
    settled = refresh_thread_brief(vault, source_a.id, state_path=state / "intake.sqlite3")
    assert settled["changed"] is False

    # A binding on source A survives replay without a duplicate.
    activity = {"schema_version": 1, "id": "act_i04_intro", "type": "activity",
                "title": "Intro call", "owner_id": "owner_local", "activity_kind": "call",
                "status": "completed", "occurred_at": "2026-12-11T12:00:00+00:00",
                "evidence_ids": [source_a.id]}
    validate_record(activity)
    apply_batch(vault, [{"operation": "create", "frontmatter": activity, "body": "Logged intro."}],
                actor_id=actor, operation_id="op_i04_bind",
                expected_snapshot=load_snapshot(vault).fingerprint)
    deliver(received, backfill_checkpoint)
    while intake.process_next():
        pass
    after = load_snapshot(vault)
    bound = [doc.id for doc in after.documents.values()
             if doc.record.type == "activity" and source_a.id in (doc.record.evidence_ids or [])]
    assert bound == ["act_i04_intro"]
    assert not [doc for doc in after.documents.values()
                if doc.record.type == "task" and source_a.id in (doc.record.evidence_ids or [])]

    # A dismissed candidate is not revived by replay or re-triage.
    dismissed_message = _variant(received, "gmail_message_dismissed_001", "1797008400000",
                                 "Dismissed follow-up")
    deliver(dismissed_message, backfill_checkpoint)
    candidate, = [row for row in intake.review_queue() if row["source_kind"] == "email_message"]
    staged = triage.triage(candidate["candidate_id"], actor_id=actor)
    assert staged["status"] == "pending"
    decision = triage.decide_candidate(staged["proposal_id"], "dismiss",
                                       expected_revision=staged["review_revision"],
                                       operation_id="op_i04_dismiss", actor_id=actor,
                                       reason_code="not_actionable")
    assert decision["status"] == "dismissed"
    with pytest.raises(IntakeFailure, match="no longer reviewable"):
        triage.triage(candidate["candidate_id"], actor_id=actor)
    # An identical repeat decision stays terminal instead of reviving the dismissal.
    repeated = triage.decide_candidate(staged["proposal_id"], "dismiss",
                                       expected_revision=staged["review_revision"],
                                       operation_id="op_i04_dismiss", actor_id=actor,
                                       reason_code="not_actionable")
    assert repeated["status"] == "dismissed"
    replay_checkpoint, replay_accepted = deliver(dismissed_message, backfill_checkpoint)
    assert replay_accepted == 0