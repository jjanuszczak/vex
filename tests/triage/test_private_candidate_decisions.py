from __future__ import annotations

import getpass
import importlib
import json
import sqlite3
from pathlib import Path
from datetime import UTC, datetime, timedelta

import pytest

import vex.triage.private_candidates as private_module
from vex.cli.main import main
from vex.record_contract import validate_record
from vex.intake import IntakeService, PolicyRule
from vex.intake.evidence import EvidenceCapture, EvidenceStore, MacOSKeychain
from vex.source_contract import AdapterBatch, ConnectionConfig, validate_source_input
from vex.triage import TriageService
from vex.vault import VaultFailure, apply_batch, initialize_vault, load_snapshot


ROOT = Path(__file__).parents[2]


def _setup(tmp_path, monkeypatch):
    vault = initialize_vault(tmp_path / "vault", "vault_private_decisions")
    state = tmp_path / "state"
    evidence_root = tmp_path / "evidence"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("VEX_EVIDENCE_DIR", str(evidence_root))
    monkeypatch.setattr(MacOSKeychain, "get_key", lambda self, vault_id: b"d" * 32)
    actor = f"local:{getpass.getuser()}"
    connection = ConnectionConfig(vault_id=vault.vault_id, provider="gmail",
        connection_id="conn_private_decision", account_ref="pilot@example.test")
    policy = PolicyRule(vault_id=vault.vault_id, provider="gmail",
        connection_id=connection.connection_id, source_kinds=frozenset({"email_message"}),
        owner_id="owner_local", version="decision-v1", confirm_audience=True,
        allowed_fields=frozenset(), actor_id=actor, capture_review_evidence=True,
        evidence_audience="private-vault")
    intake = IntakeService(vault, state_path=state / "vex" / "intake" / vault.vault_id / "state.sqlite3")
    intake.configure(connection, policy)
    data = json.loads((ROOT / "tests/fixtures/sources/valid/email-message.json").read_text())
    data["origin"]["connection_id"] = connection.connection_id
    source = validate_source_input(data)
    store = EvidenceStore(evidence_root, MacOSKeychain(), forbidden_roots=(vault.root,))
    evidence = store.put(EvidenceCapture(vault.vault_id, connection.connection_id,
        source.origin.object_id, source.origin.revision, "PRIVATE_DECISION_CANARY", "present"))
    source = source.model_copy(update={"evidence_ref": f"{evidence['reference']}@{evidence['revision']}"})
    intake.accept_batch(connection.connection_id,
        AdapterBatch(connection_id=connection.connection_id, items=[source]),
        expected_checkpoint=None, next_checkpoint="checkpoint-1")
    triage = TriageService(vault,
        intake_state_path=state / "vex" / "intake" / vault.vault_id / "state.sqlite3",
        triage_state_path=state / "vex" / "triage" / vault.vault_id / "state.sqlite3")
    triage.evidence_store = store
    return vault, state, evidence_root, actor, connection, intake, triage, store


def _stage(vault, triage, actor):
    row = triage._private_candidates().intake.review_queue()[0]
    result = triage.triage(row["candidate_id"], actor_id=actor)
    proposal = triage.private_review(result["proposal_id"], actor_id=actor)
    return row, proposal


def test_private_apply_publishes_source_and_is_idempotent(tmp_path, monkeypatch):
    vault, _, evidence_root, actor, _, intake, triage, _ = _setup(tmp_path, monkeypatch)
    row = triage._private_candidates().intake.review_queue()[0]
    staged = triage.stage_candidate(row["candidate_id"], actor_id=actor, effects={"effects": [
        {"effect_id": "create_follow_up", "label": "Create a follow-up task", "operation": "create",
         "record": {"schema_version": 1, "id": "task_after_source", "type": "task",
                    "title": "Follow up", "owner_id": "owner_local", "status": "todo"}}
    ]})
    proposal = triage.private_review(staged["proposal_id"], actor_id=actor)
    result = triage.decide_candidate(proposal["proposal_id"], "apply",
        expected_revision=proposal["review_revision"], operation_id="op_private_apply_1",
        actor_id=actor)
    assert result["status"] == "source_published"
    source_id = proposal["diff"]["frontmatter"]["id"]
    snapshot = load_snapshot(vault)
    assert snapshot.documents[source_id].source_fields.source_kind == "email_message"
    assert len(intake.review_queue()) == 1
    assert intake.review_queue()[0]["status"] == "source_published"
    assert "PRIVATE_DECISION_CANARY" not in "".join(p.read_text(errors="ignore") for p in vault.root.rglob("*.md"))
    assert len(list((vault.root / ".vex-audit").glob("*.json"))) == 1
    replay = triage.decide_candidate(proposal["proposal_id"], "apply",
        expected_revision=proposal["review_revision"], operation_id="op_private_apply_1",
        actor_id=actor)
    assert replay["status"] == "source_published"
    assert len(list((vault.root / ".vex-audit").glob("*.json"))) == 1
    assert list(evidence_root.glob("*.evx"))
    assert row["candidate_id"] in [item["candidate_id"] for item in intake.review_queue()]

    reviewed = triage.private_review(proposal["proposal_id"], actor_id=actor)
    assert reviewed["source_published"] is True
    assert reviewed["diff"]["operation"] == "existing"
    assert reviewed["source_artifact_revision"] == snapshot.documents[source_id].revision
    assert reviewed["review_revision"] != proposal["review_revision"]
    assert [item["effect_id"] for item in reviewed["diff"]["effects"]] == ["create_follow_up"]
    approved = triage.decide_candidate(proposal["proposal_id"], "apply",
        expected_revision=reviewed["review_revision"], operation_id="op_followup_effects",
        actor_id=actor, effect_ids=["create_follow_up"])
    assert approved["status"] == "applied"
    assert source_id in load_snapshot(vault).documents
    assert "task_after_source" in load_snapshot(vault).documents
    assert len(list((vault.root / ".vex-audit").glob("*.json"))) == 2
    assert intake.review_queue() == []
    assert not list(evidence_root.glob("*.evx"))


def test_private_apply_includes_only_selected_crm_effects(tmp_path, monkeypatch):
    vault, _, _, actor, _, _, triage, _ = _setup(tmp_path, monkeypatch)
    row = triage._private_candidates().intake.review_queue()[0]
    effects_file = {
        "rationale": "One proposed follow-up is supported by the source.",
        "effects": [
            {"effect_id": "task_follow_up", "label": "Create follow-up task", "operation": "create",
             "record": {"schema_version": 1, "id": "task_follow_up", "type": "task",
                        "title": "Follow up", "owner_id": "owner_local", "status": "todo"}},
            {"effect_id": "task_second", "label": "Create another task", "operation": "create",
             "record": {"schema_version": 1, "id": "task_second", "type": "task",
                        "title": "Second task", "owner_id": "owner_local", "status": "todo"}},
        ],
    }
    result = triage.stage_candidate(row["candidate_id"], actor_id=actor, effects=effects_file)
    proposal = triage.private_review(result["proposal_id"], actor_id=actor)
    assert [effect["effect_id"] for effect in proposal["diff"]["effects"]] == ["task_follow_up", "task_second"]
    applied = triage.decide_candidate(result["proposal_id"], "apply",
        expected_revision=proposal["review_revision"], operation_id="op_selected_effect",
        actor_id=actor, effect_ids=["task_follow_up"])
    assert applied["status"] == "applied"
    snapshot = load_snapshot(vault)
    assert "task_follow_up" in snapshot.documents
    assert "task_second" not in snapshot.documents
    assert proposal["diff"]["frontmatter"]["id"] in snapshot.documents["task_follow_up"].record.evidence_ids


@pytest.mark.parametrize("action,expected_status", [("dismiss", "dismissed"), ("defer", "deferred")])
def test_private_dismiss_and_defer_have_distinct_queue_semantics(tmp_path, monkeypatch, action, expected_status):
    vault, _, evidence_root, actor, _, intake, triage, _ = _setup(tmp_path, monkeypatch)
    _, proposal = _stage(vault, triage, actor)
    result = triage.decide_candidate(proposal["proposal_id"], action,
        expected_revision=proposal["review_revision"], operation_id=f"op_{action}",
        actor_id=actor, reason_code="not_actionable" if action == "dismiss" else "operator_deferred")
    assert result["status"] == expected_status
    queue = intake.review_queue()
    if action == "defer":
        assert len(queue) == 1 and queue[0]["status"] == "deferred"
        assert triage.private_review(proposal["proposal_id"], actor_id=actor)["status"] == "deferred"
        assert list(evidence_root.glob("*.evx"))
    else:
        assert queue == []
        assert not list(evidence_root.glob("*.evx"))
        assert not list(vault.root.rglob("*.md"))


def test_private_apply_recovers_after_l01_receipt_before_local_finalization(tmp_path, monkeypatch):
    vault, _, _, actor, _, intake, triage, _ = _setup(tmp_path, monkeypatch)
    _, proposal = _stage(vault, triage, actor)
    real_apply = private_module.apply_batch

    def commit_then_crash(*args, **kwargs):
        real_apply(*args, **kwargs)
        raise RuntimeError("injected post-receipt crash")

    monkeypatch.setattr(private_module, "apply_batch", commit_then_crash)
    with pytest.raises(RuntimeError, match="injected post-receipt crash"):
        triage.decide_candidate(proposal["proposal_id"], "apply",
            expected_revision=proposal["review_revision"], operation_id="op_recover_receipt",
            actor_id=actor)
    assert intake.review_queue()[0]["status"] == "applying"
    monkeypatch.setattr(private_module, "apply_batch", real_apply)
    triage.recover_private_candidates()
    assert len(intake.review_queue()) == 1
    assert intake.review_queue()[0]["status"] == "source_published"
    assert proposal["diff"]["frontmatter"]["id"] in load_snapshot(vault).documents
    assert len(list((vault.root / ".vex-audit").glob("*.json"))) == 1


def test_source_published_followup_reopens_offline_and_expires(tmp_path, monkeypatch):
    vault, state, evidence_root, actor, _, intake, triage, _ = _setup(tmp_path, monkeypatch)
    row, proposal = _stage(vault, triage, actor)
    source_id = proposal["diff"]["frontmatter"]["id"]
    effects = {"effects": [{"effect_id": "later_contact", "label": "Create contact later",
        "operation": "create", "record": {"schema_version": 1, "id": "contact_later",
        "type": "contact", "title": "Later Contact", "owner_id": "owner_local"}}]}
    staged = triage.stage_candidate(row["candidate_id"], actor_id=actor, effects=effects)
    proposal = triage.private_review(staged["proposal_id"], actor_id=actor)
    triage.decide_candidate(proposal["proposal_id"], "apply",
        expected_revision=proposal["review_revision"], operation_id="op_source_only_retained",
        actor_id=actor)
    assert intake.review_queue()[0]["status"] == "source_published"
    assert intake.review_queue()[0]["proposal_id"] == proposal["proposal_id"]
    assert "contact_later" not in load_snapshot(vault).documents

    reopened = TriageService(vault,
        intake_state_path=state / "vex" / "intake" / vault.vault_id / "state.sqlite3",
        triage_state_path=state / "vex" / "triage" / vault.vault_id / "state.sqlite3")
    reopened.evidence_store = triage.evidence_store
    reopened.recover_private_candidates()
    queue = reopened._private_candidates().intake.review_queue()
    assert queue[0]["candidate_id"] == row["candidate_id"]
    assert reopened.private_review(proposal["proposal_id"], actor_id=actor)["source_published"] is True
    assert source_id in load_snapshot(vault).documents
    assert list(evidence_root.glob("*.evx"))

    expired = EvidenceStore(evidence_root, MacOSKeychain(),
        clock=lambda: datetime.now(UTC) + timedelta(days=31), forbidden_roots=(vault.root,))
    reopened.evidence_store = expired
    reopened.recover_private_candidates()
    assert reopened._private_candidates().intake.review_queue() == []
    assert not list(evidence_root.glob("*.evx"))


def test_migrates_legacy_private_proposal_rows_without_changing_ids_or_payload(tmp_path, monkeypatch):
    vault, state, _, actor, _, intake, triage, _ = _setup(tmp_path, monkeypatch)
    _, proposal = _stage(vault, triage, actor)
    with intake._connect() as db:
        row = db.execute("SELECT * FROM private_candidates WHERE proposal_id=?",
                         (proposal["proposal_id"],)).fetchone()
        db.execute("DELETE FROM private_candidates WHERE proposal_id=?", (proposal["proposal_id"],))
    legacy = state / "vex" / "triage" / vault.vault_id / "state.sqlite3"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    import sqlite3
    with sqlite3.connect(legacy) as db:
        db.execute("CREATE TABLE private_candidates(proposal_id TEXT PRIMARY KEY,candidate_id TEXT NOT NULL UNIQUE,"
            "connection_id TEXT NOT NULL,evidence_ref TEXT NOT NULL,evidence_revision TEXT NOT NULL,status TEXT NOT NULL)")
        db.execute("INSERT INTO private_candidates VALUES(?,?,?,?,?,?)",
            (row["proposal_id"], row["candidate_id"], row["connection_id"], row["proposal_ref"],
             row["proposal_revision"], "pending"))
    migrated = TriageService(vault,
        intake_state_path=state / "vex" / "intake" / vault.vault_id / "state.sqlite3",
        triage_state_path=legacy)
    migrated.evidence_store = triage.evidence_store
    reopened = migrated.private_review(proposal["proposal_id"], actor_id=actor)
    assert reopened["candidate_id"] == proposal["candidate_id"]
    assert reopened["review_revision"] == proposal["review_revision"]
    assert reopened["status"] == "pending"


def test_stale_effect_target_blocks_source_and_effect_batch(tmp_path, monkeypatch):
    vault, _, _, actor, _, _, triage, _ = _setup(tmp_path, monkeypatch)
    task = validate_record({"schema_version": 1, "id": "task_existing", "type": "task",
        "title": "Existing follow-up", "owner_id": "owner_local", "status": "todo"})
    created = apply_batch(vault, [{"operation": "create", "frontmatter": task.model_dump(mode="json"), "body": ""}],
        actor_id=actor, operation_id="op_seed_task")
    target_revision = created.affected_records[0].revision
    candidate = triage._private_candidates().intake.review_queue()[0]
    effects = {"effects": [{"effect_id": "complete_task", "label": "Complete existing task",
        "operation": "update", "record_id": "task_existing", "expected_revision": target_revision,
        "field_changes": {"status": "completed"}}]}
    staged = triage.stage_candidate(candidate["candidate_id"], actor_id=actor, effects=effects)
    proposal = triage.private_review(staged["proposal_id"], actor_id=actor)
    latest = load_snapshot(vault).documents["task_existing"]
    apply_batch(vault, [{"operation": "update", "record_id": "task_existing",
        "expected_revision": latest.revision, "field_changes": {"title": "Edited while pending"}}],
        actor_id=actor, operation_id="op_edit_target")
    with pytest.raises(VaultFailure, match="stale"):
        triage.decide_candidate(staged["proposal_id"], "apply",
            expected_revision=proposal["review_revision"], operation_id="op_stale_target",
            actor_id=actor, effect_ids=["complete_task"])
    snapshot = load_snapshot(vault)
    assert proposal["diff"]["frontmatter"]["id"] not in snapshot.documents
    assert snapshot.documents["task_existing"].record.status == "todo"
    assert triage.private_review(staged["proposal_id"], actor_id=actor)["status"] == "pending"


def test_revoked_connection_blocks_private_apply(tmp_path, monkeypatch):
    vault, _, _, actor, connection, intake, triage, _ = _setup(tmp_path, monkeypatch)
    _, proposal = _stage(vault, triage, actor)
    intake.revoke(connection.connection_id)
    with pytest.raises(VaultFailure, match="no longer valid"):
        triage.decide_candidate(proposal["proposal_id"], "apply",
            expected_revision=proposal["review_revision"], operation_id="op_revoked_apply",
            actor_id=actor)
    assert proposal["diff"]["frontmatter"]["id"] not in load_snapshot(vault).documents


@pytest.mark.parametrize(("decision_args", "expected_status"), [
    (["--apply"], "source_published"),
    (["--dismiss", "--reason", "not_actionable"], "dismissed"),
    (["--defer"], "deferred"),
])
def test_cli_routes_private_decisions_and_reports_current_revision(
        tmp_path, monkeypatch, capsys, decision_args, expected_status):
    vault, _, _, actor, _, _, triage, _ = _setup(tmp_path, monkeypatch)
    candidate, _ = _stage(vault, triage, actor)
    cli_module = importlib.import_module("vex.cli.main")
    monkeypatch.setattr(cli_module, "TriageService", lambda _vault: triage)
    assert main(["--vault", str(vault.root), "--json", "triage", "--source",
                 candidate["candidate_id"]]) == 0
    staged = json.loads(capsys.readouterr().out)["result"]
    assert staged["status"] == "pending"
    assert main(["--vault", str(vault.root), "--json", "review", staged["proposal_id"]]) == 0
    review = json.loads(capsys.readouterr().out)["result"]
    assert review["review_revision"] == staged["review_revision"]
    assert main(["--vault", str(vault.root), "--json", "review", staged["proposal_id"],
        *decision_args, "--expected-revision", review["review_revision"],
        "--operation-id", "op_cli_defer"]) == 0
    decision = json.loads(capsys.readouterr().out)["result"]
    assert decision["status"] == expected_status


def test_ordinary_outputs_do_not_leak_raw_text(tmp_path, monkeypatch, capsys):
    """Bullet 4 leak inspection: vault, review queue and CLI listing stay free of raw text."""
    vault, state, evidence_root, actor, connection, intake, triage, store = _setup(tmp_path, monkeypatch)
    _stage(vault, triage, actor)
    # The vault Markdown carries no raw evidence text.
    tracked = b"".join(p.read_bytes() for p in vault.root.rglob("*") if p.is_file())
    assert b"PRIVATE_DECISION_CANARY" not in tracked
    # The local review queue and status carry no raw text.
    assert "PRIVATE_DECISION_CANARY" not in json.dumps(intake.review_queue())
    assert "PRIVATE_DECISION_CANARY" not in json.dumps(intake.status())
    # The ordinary CLI review listing carries no raw text.
    assert main(["--json", "--vault", str(vault.root), "intake", "review"]) == 0
    assert "PRIVATE_DECISION_CANARY" not in capsys.readouterr().out
    # The restricted evidence store still retains the raw text for explicit review.
    db = sqlite3.connect(state / "vex" / "intake" / vault.vault_id / "state.sqlite3")
    payload_row = db.execute("SELECT payload FROM jobs LIMIT 1").fetchone()
    db.close()
    reference, revision = json.loads(payload_row[0])["evidence_ref"].split("@")
    payload = store.read(reference=reference, revision=revision, vault_id=vault.vault_id,
        connection_id=connection.connection_id, actor_id=actor, allowed_actor_id=actor)
    assert "PRIVATE_DECISION_CANARY" in payload["content"]
