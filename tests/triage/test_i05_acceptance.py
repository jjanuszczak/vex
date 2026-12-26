"""I05 triage and proposal review acceptance (credential-free).

Covers the proposal-service atomicity, reviewer race, dismissal-vs-apply,
different-intent reuse, and receipt-recovery guarantees from the I05
acceptance criteria.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from vex.triage import ProposalService
from vex.vault import Vault, VaultFailure, apply_batch, load_snapshot

ROOT = Path(__file__).parents[2]


def vault_fixture(tmp_path: Path) -> Vault:
    root = tmp_path / "vault"
    shutil.copytree(ROOT / "tests/fixtures/local_vault", root)
    (root / "vex-vault.json").write_text('{"format_version": 1, "vault_id": "fixture-vault"}\n')
    return Vault(root, "fixture-vault")


def two_effect_payload(vault) -> dict:
    snap = load_snapshot(vault)
    org = snap.documents["org-example-capital"]
    contact = snap.documents["contact-jane-doe"]
    return {
        "rationale": "Two synthetic effects backed by the same evidence.",
        "evidence_ids": ["src-gmail-proposal"],
        "suggested_commands": [
            {"operation": "update_record", "payload": {
                "record_id": org.id, "expected_revision": org.revision,
                "field_changes": {"domain": "updated.example.test"}}},
            {"operation": "update_record", "payload": {
                "record_id": contact.id, "expected_revision": contact.revision,
                "field_changes": {"title": "Jane Doe (reviewed)"}}},
        ],
    }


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


def test_two_effect_apply_lands_together_with_terminal_status(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    staged = service.propose(two_effect_payload(vault), operation_id="op-two-stage", actor_id="user_fixture")
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    result = service.apply(proposal.id, proposal.revision, operation_id="op-two-apply", actor_id="user_fixture")
    assert result["status"] == "applied"
    snap = load_snapshot(vault)
    # Both effects and the terminal proposal status land in the same batch.
    assert snap.documents["org-example-capital"].record.domain == "updated.example.test"
    assert snap.documents["contact-jane-doe"].record.title == "Jane Doe (reviewed)"
    assert snap.documents[staged["proposal_id"]].frontmatter["status"] == "applied"
    assert "src-gmail-proposal" in snap.documents  # evidence untouched


def test_stale_target_produces_zero_partial_effects(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    staged = service.propose(two_effect_payload(vault), operation_id="op-stale-stage", actor_id="user_fixture")
    # Stale one target after staging so the batch must fail closed.
    contact = load_snapshot(vault).documents["contact-jane-doe"]
    (vault.root / contact.path).write_bytes(contact.raw + b"\nedited after review\n")
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    with pytest.raises(VaultFailure, match="target changed"):
        service.apply(proposal.id, proposal.revision, operation_id="op-stale-apply", actor_id="user_fixture")
    snap = load_snapshot(vault)
    # Neither effect landed: all-or-nothing.
    assert snap.documents["org-example-capital"].record.domain == "example.test"
    assert snap.documents[staged["proposal_id"]].frontmatter["status"] == "pending"


def test_second_reviewer_cannot_double_apply(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    staged = service.propose(single_effect_payload(vault), operation_id="op-race-stage", actor_id="user_fixture")
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    reviewed_revision = proposal.revision
    service.apply(proposal.id, reviewed_revision, operation_id="op-race-a", actor_id="reviewer_a")
    # The second reviewer still holds the pre-apply revision.
    with pytest.raises(VaultFailure, match="changed since review"):
        service.apply(proposal.id, reviewed_revision, operation_id="op-race-b", actor_id="reviewer_b")
    snap = load_snapshot(vault)
    assert snap.documents["org-example-capital"].record.domain == "updated.example.test"  # applied once
    assert snap.documents[staged["proposal_id"]].frontmatter["status"] == "applied"


def test_dismiss_after_apply_is_terminal_conflict(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    staged = service.propose(single_effect_payload(vault), operation_id="op-d-stage", actor_id="user_fixture",
        effect_key="effect-d")
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    service.apply(proposal.id, proposal.revision, operation_id="op-d-apply", actor_id="user_fixture")
    applied = load_snapshot(vault).documents[staged["proposal_id"]]
    with pytest.raises(VaultFailure, match="already terminal"):
        service.dismiss(applied.id, applied.revision, operation_id="op-d-dismiss",
            actor_id="user_fixture", reason="too late")
    assert load_snapshot(vault).documents[staged["proposal_id"]].frontmatter["status"] == "applied"


def test_replay_same_operation_with_different_intent_conflicts(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    # A prior operation already consumed this operation id with different changes.
    target = load_snapshot(vault).documents["org-example-capital"]
    apply_batch(vault, [{"operation": "update", "record_id": target.id,
        "expected_revision": target.revision, "field_changes": {"domain": "prior.example.test"}}],
        actor_id="user_fixture", operation_id="op-shared")
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    staged = service.propose(single_effect_payload(vault), operation_id="op-shared-stage", actor_id="user_fixture")
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    with pytest.raises(VaultFailure, match="different intent"):
        service.apply(proposal.id, proposal.revision, operation_id="op-shared", actor_id="user_fixture")
    # The conflicting apply wrote nothing; the proposal is still pending.
    assert load_snapshot(vault).documents[staged["proposal_id"]].frontmatter["status"] == "pending"


def test_policy_change_blocks_apply(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    staged = service.propose(single_effect_payload(vault), operation_id="op-pol-stage", actor_id="user_fixture")
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    changed = ProposalService(vault, state_path=tmp_path / "state.sqlite3", policy_version="policy-v2")
    with pytest.raises(VaultFailure, match="policy changed"):
        changed.apply(proposal.id, proposal.revision, operation_id="op-pol-apply", actor_id="user_fixture")
    assert load_snapshot(vault).documents["org-example-capital"].record.domain == "example.test"


def test_loss_of_reviewer_capability_blocks_apply(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    staged = service.propose(single_effect_payload(vault), operation_id="op-acc-stage", actor_id="user_fixture")
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    with pytest.raises(VaultFailure, match="reviewer capability"):
        service.apply(proposal.id, proposal.revision, operation_id="op-acc-apply",
            actor_id="user_fixture", reviewer=False)
    assert load_snapshot(vault).documents["org-example-capital"].record.domain == "example.test"


def test_distinct_commitment_creates_its_own_proposal(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    first = service.propose(single_effect_payload(vault), operation_id="op-c1-stage",
        actor_id="user_fixture", effect_key="commit-1")
    second = service.propose(single_effect_payload(vault), operation_id="op-c2-stage",
        actor_id="user_fixture", effect_key="commit-2")
    assert first["proposal_id"] != second["proposal_id"]  # a distinct commitment is its own proposal
    # Replaying the same commitment returns the existing pending proposal, not a duplicate.
    replay = service.propose(single_effect_payload(vault), operation_id="op-c1-replay",
        actor_id="user_fixture", effect_key="commit-1")
    assert replay["proposal_id"] == first["proposal_id"]
    assert replay["status"] == "pending"


def test_retry_after_receipt_recovers_idempotently(tmp_path: Path):
    vault = vault_fixture(tmp_path)
    service = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    staged = service.propose(single_effect_payload(vault), operation_id="op-crash-stage", actor_id="user_fixture")
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]
    first = service.apply(proposal.id, proposal.revision, operation_id="op-crash", actor_id="user_fixture")
    # Simulate a restart over the same durable state and replay the operation.
    restarted = ProposalService(vault, state_path=tmp_path / "state.sqlite3")
    retry = restarted.apply(proposal.id, proposal.revision, operation_id="op-crash", actor_id="user_fixture")
    assert retry == first
    snap = load_snapshot(vault)
    assert snap.documents["org-example-capital"].record.domain == "updated.example.test"
    assert snap.documents[staged["proposal_id"]].frontmatter["status"] == "applied"