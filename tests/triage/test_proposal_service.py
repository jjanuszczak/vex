from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from vex.triage import ProposalService
from vex.vault import Vault, VaultFailure, load_snapshot

ROOT = Path(__file__).parents[2]


def vault_fixture(tmp_path: Path):
    root = tmp_path / "vault"
    shutil.copytree(ROOT / "tests/fixtures/local_vault", root)
    (root / "vex-vault.json").write_text('{"format_version": 1, "vault_id": "fixture-vault"}\n')
    return Vault(root, "fixture-vault")


def proposal_payload(vault):
    snap = load_snapshot(vault)
    target = snap.documents["org-example-capital"]
    return {
        "rationale": "Evidence supports this synthetic domain update.",
        "evidence_ids": ["src-gmail-proposal"],
        "suggested_commands": [{
            "operation": "update_record",
            "payload": {"record_id": target.id, "expected_revision": target.revision,
                        "field_changes": {"domain": "updated.example.test"}},
        }],
    }


def test_stage_apply_updates_target_and_proposal_once(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    staged = service.propose(proposal_payload(vault), operation_id="op-stage-01", actor_id="user_fixture")
    assert staged["status"] == "pending"
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    result = service.apply(proposal.id, proposal.revision, operation_id="op-apply-01", actor_id="user_fixture")
    assert result["status"] == "applied"
    snap = load_snapshot(vault)
    assert snap.documents["org-example-capital"].record.domain == "updated.example.test"
    assert snap.documents[proposal.id].frontmatter["status"] == "applied"
    replay = service.apply(proposal.id, "old-revision", operation_id="op-apply-01", actor_id="user_fixture")
    assert replay == result


def test_stale_evidence_blocks_all_proposal_effects(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    staged = service.propose(proposal_payload(vault), operation_id="op-stage-02", actor_id="user_fixture")
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    evidence = load_snapshot(vault).documents["src-gmail-proposal"]
    (vault.root / evidence.path).write_bytes(evidence.raw + b"\ncontext edit\n")
    with pytest.raises(VaultFailure, match="evidence changed"):
        service.apply(proposal.id, proposal.revision, operation_id="op-apply-02", actor_id="user_fixture")
    assert load_snapshot(vault).documents["org-example-capital"].record.domain == "example.test"


def test_dismissal_is_revision_checked_and_not_reopened(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    staged = service.propose(proposal_payload(vault), operation_id="op-stage-03", actor_id="user_fixture", effect_key="effect-03")
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    service.dismiss(proposal.id, proposal.revision, operation_id="op-dismiss-03", actor_id="user_fixture", reason="Not supported")
    with pytest.raises(VaultFailure, match="dismissed"):
        service.propose(proposal_payload(vault), operation_id="op-stage-04", actor_id="user_fixture", effect_key="effect-03")
    assert load_snapshot(vault).documents["org-example-capital"].record.domain == "example.test"


def test_routine_received_email_requires_unique_exact_contact_and_is_idempotent(tmp_path: Path):
    from vex.triage import TriageService

    vault = vault_fixture(tmp_path)
    contact = load_snapshot(vault).documents["contact-jane-doe"]
    contact_path = vault.root / contact.path
    contact_path.write_bytes(contact.raw.replace(b"jane@example.test", b"buyer@example.test"))
    service = TriageService(vault, intake_state_path=tmp_path / "intake.sqlite3")
    policy = {"auto_log": True, "policy_version": "rule-1", "actor_id": "user_fixture",
              "source_kind": "email_message", "activity_kind": "email_interaction",
              "approved_summary": "Received email"}
    first = service.triage("src-gmail-proposal", actor_id="user_fixture", policy=policy)
    second = service.triage("src-gmail-proposal", actor_id="user_fixture", policy=policy)
    assert first["outcome"] == "auto_logged"
    assert second["duplicate"] is True
    snapshot = load_snapshot(vault)
    activities = [doc for doc in snapshot.documents.values() if doc.record.type == "activity"
                  and "src-gmail-proposal" in doc.record.evidence_ids]
    assert len(activities) == 1


def test_f02_propose_command_and_cli_review_apply(tmp_path: Path, capsys, monkeypatch):
    import json
    from vex.cli.main import main

    vault = vault_fixture(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    target = load_snapshot(vault).documents["org-example-capital"]
    request = {"command_version": 1, "vault_id": vault.vault_id, "operation_id": "op-cli-propose",
               "operation": "propose_changes", "payload": {
                   "rationale": "Synthetic, evidence-backed update.", "evidence_ids": ["src-gmail-proposal"],
                   "suggested_commands": [{"operation": "update_record", "payload": {
                       "record_id": target.id, "expected_revision": target.revision,
                       "field_changes": {"domain": "cli.example.test"}}}]}}
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps(request))
    assert main(["--json", "--vault", str(vault.root), "execute", str(request_path)]) == 0
    staged = json.loads(capsys.readouterr().out)
    proposal_id, revision = (staged["affected_records"][0]["record_id"], staged["affected_records"][0]["revision"])
    assert main(["--json", "--vault", str(vault.root), "review", proposal_id, "--apply",
                 "--expected-revision", revision, "--operation-id", "op-cli-apply"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["result"]["status"] == "applied"
    assert load_snapshot(vault).documents["org-example-capital"].record.domain == "cli.example.test"
