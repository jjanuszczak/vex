"""I05 workflow acceptance: legacy proposal review, CLI review/dismiss, and identity staging.

Credential-free coverage for the remaining I05 acceptance bullets: a legacy/synced
canonical proposal is read-only and requires re-staging, the CLI supports text-mode
review and dismiss, and ambiguous identity plus commercial signals stay staged for review.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

from vex.record_contract import validate_record
from vex.triage import ProposalService, TriageService
from vex.vault import Vault, apply_batch, load_snapshot

ROOT = Path(__file__).parents[2]
EXIT_CONFLICT = 4


def vault_fixture(tmp_path: Path) -> Vault:
    root = tmp_path / "vault"
    shutil.copytree(ROOT / "tests/fixtures/local_vault", root)
    (root / "vex-vault.json").write_text('{"format_version": 1, "vault_id": "fixture-vault"}\n')
    return Vault(root, "fixture-vault")


def single_effect_payload(vault) -> dict:
    snap = load_snapshot(vault)
    target = snap.documents["org-example-capital"]
    return {
        "rationale": "Evidence supports this synthetic domain update.",
        "evidence_ids": ["src-gmail-proposal"],
        "suggested_commands": [{
            "operation": "update_record", "payload": {
                "record_id": target.id, "expected_revision": target.revision,
                "field_changes": {"domain": "updated.example.test"}}},
        ],
    }


def test_legacy_proposal_is_read_only_and_apply_requires_restage(tmp_path: Path, capsys, monkeypatch):
    from vex.cli.main import main

    vault = vault_fixture(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    service = ProposalService(vault)
    staged = service.propose(single_effect_payload(vault), operation_id="op-leg-stage", actor_id="user_fixture")
    # Simulate a legacy/synced canonical proposal: its review metadata row is gone.
    db_path = tmp_path / "state" / "vex" / "triage" / vault.vault_id / "state.sqlite3"
    db = sqlite3.connect(db_path)
    db.execute("DELETE FROM proposals WHERE proposal_id=?", (staged["proposal_id"],))
    db.commit()
    db.close()
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]

    # Read-only review still shows the legacy proposal.
    assert main(["--json", "--vault", str(vault.root), "review", staged["proposal_id"]]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["result"]["proposals"][0]["status"] == "pending"

    # Apply is blocked and requires a fresh prepared proposal with current evidence.
    assert main(["--json", "--vault", str(vault.root), "review", staged["proposal_id"],
                 "--apply", "--expected-revision", proposal.revision,
                 "--operation-id", "op-leg-apply"]) == EXIT_CONFLICT
    err = json.loads(capsys.readouterr().out)
    assert err["error"]["code"] == "stale_revision"
    assert "lacks current review metadata" in err["error"]["message"]
    assert load_snapshot(vault).documents["org-example-capital"].record.domain == "example.test"


def test_cli_text_mode_dismisses_a_pending_proposal(tmp_path: Path, capsys, monkeypatch):
    from vex.cli.main import main

    vault = vault_fixture(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    service = ProposalService(vault)
    staged = service.propose(single_effect_payload(vault), operation_id="op-txt-stage",
        actor_id="user_fixture", effect_key="effect-txt")
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    # Text (non-JSON) mode dismiss.
    assert main(["--vault", str(vault.root), "review", staged["proposal_id"], "--dismiss",
                 "--expected-revision", proposal.revision, "--operation-id", "op-txt-dismiss",
                 "--reason", "not needed"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "dismissed"
    assert load_snapshot(vault).documents[staged["proposal_id"]].frontmatter["status"] == "dismissed"


def test_duplicate_identity_and_commercial_signals_stay_staged(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    # Point the existing contact at the source sender so identity is shared.
    contact = load_snapshot(vault).documents["contact-jane-doe"]
    (vault.root / contact.path).write_bytes(contact.raw.replace(b"jane@example.test", b"buyer@example.test"))
    # A second contact with the same address makes identity ambiguous.
    duplicate = {"schema_version": 1, "id": "contact-duplicate", "type": "contact",
                 "title": "Jane Doe (duplicate)", "owner_id": "user_fixture",
                 "email_addresses": ["buyer@example.test"]}
    validate_record(duplicate)
    apply_batch(vault, [{"operation": "create", "frontmatter": duplicate, "body": ""}],
        actor_id="user_fixture", operation_id="op-dup-contact",
        expected_snapshot=load_snapshot(vault).fingerprint)
    # Add commercial signals to the source so staged commercial changes are observable.
    source = load_snapshot(vault).documents["src-gmail-proposal"]
    text = (vault.root / source.path).read_text()
    (vault.root / source.path).write_text(text.replace(
        "  thread_ref: thread_010", "  thread_ref: thread_010\n  commercial_signals:\n  - pricing"))

    service = TriageService(vault, intake_state_path=tmp_path / "intake.sqlite3")
    policy = {"auto_log": True, "policy_version": "rule-1", "actor_id": "user_fixture",
              "source_kind": "email_message", "activity_kind": "email_interaction",
              "approved_summary": "Received email"}
    result = service.triage("src-gmail-proposal", actor_id="user_fixture", policy=policy)
    assert result["outcome"] == "review_required"
    assert result["reason"] == "identity_ambiguous"
    # Commercial signals are staged, never auto-applied.
    analysis = result["email_analysis"]
    assert analysis["lead_opportunity_signals"] == ["pricing"]
    assert analysis["automatic_lead_or_opportunity_changes"] is False
    assert analysis["automatic_task_creation"] is False
    # Nothing was auto-logged while identity is ambiguous.
    snap = load_snapshot(vault)
    assert not [doc for doc in snap.documents.values()
                if doc.record.type == "activity" and "src-gmail-proposal" in (doc.record.evidence_ids or [])]