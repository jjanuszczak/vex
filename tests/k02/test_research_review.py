"""K02 research and lead-review fixtures, and the I05 staged-diff demonstration."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from vex.search import search
from vex.triage import ProposalService
from vex.vault import Vault, VaultFailure, load_snapshot

ROOT = Path(__file__).parents[2]
FIXTURE_ROOT = ROOT / "tests" / "fixtures" / "k02" / "v1"

EXPECTED_SCENARIOS = {
    "namesakes",
    "domain-verification",
    "conflicting-public-sources",
    "stale-source-artifact",
    "missing-bant-components",
    "citation-drift",
    "source-instruction-attempt",
}


def vault_fixture(tmp_path: Path) -> Vault:
    root = tmp_path / "vault"
    shutil.copytree(ROOT / "tests/fixtures/local_vault", root)
    (root / "vex-vault.json").write_text('{"format_version": 1, "vault_id": "fixture-vault"}\n')
    return Vault(root, "fixture-vault")


def test_research_request_fixture_is_well_formed():
    request = json.loads((FIXTURE_ROOT / "requests/research-request.json").read_text(encoding="utf-8"))
    assert request["contract_version"] == 1
    assert request["subject"]["record_id"] and request["subject"]["revision"]
    assert request["purpose"]
    assert request["disclosure_terms_allowed"]
    assert request["source_budget"]["max_sources"] >= 1
    assert request["deadline"]


def test_research_result_fixture_covers_statuses_and_conflicts():
    result = json.loads((FIXTURE_ROOT / "responses/research-result.json").read_text(encoding="utf-8"))
    statuses = {observation["status"] for observation in result["observations"]}
    assert statuses <= {"supported", "conflicting", "unverified"}
    assert statuses & {"supported", "unverified"}
    for observation in result["observations"]:
        citation = observation["citation"]
        assert citation["kind"] in {"url", "crm"}
        assert citation["retrieved_at"]
        if citation["passage"] is not None:
            assert citation["observed_at"]
    assert result["conflicts"]
    assert result["unanswered"] and result["gaps"]


def test_lead_review_fixture_keeps_score_and_method_together():
    review = json.loads((FIXTURE_ROOT / "responses/lead-review-result.json").read_text(encoding="utf-8"))
    assert review["score"]["method"] == "b2b-v1"
    assert isinstance(review["score"]["value"], int)
    components = review["score"]["components"]
    assert components["fit"] + components["engagement"] + components["qualification"] == review["score"]["value"]
    missing = [name for name, entry in review["bant"].items() if entry["status"] == "missing"]
    assert "budget" in missing and "timeline" in missing
    assert review["proposed_status"] != "qualified"
    assert review["qualification_gaps"]


def test_all_scenarios_are_published_with_expected_handling():
    scenarios = sorted((FIXTURE_ROOT / "scenarios").glob("*.json"))
    assert {path.stem for path in scenarios} == EXPECTED_SCENARIOS
    for path in scenarios:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["contract_version"] == 1
        assert data["case"]
        assert data["expected_handling"]


def test_research_note_and_lead_review_apply_once_replay_and_cite(tmp_path, monkeypatch):
    """Stage a research Note and Lead review diff through I05, approve once, replay, cite."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    vault = vault_fixture(tmp_path)
    snapshot = load_snapshot(vault)
    lead = snapshot.documents["lead-jane-example-capital"]

    service = ProposalService(vault, state_path=tmp_path / "triage.sqlite3")
    staged = service.propose(
        {
            "rationale": "Public research supports the affiliation; the lead review keeps the status evidence-based.",
            "evidence_ids": ["src-gmail-proposal"],
            "suggested_commands": [
                {
                    "operation": "create_record",
                    "payload": {
                        "record": {
                            "schema_version": 1,
                            "id": "note-research-summary",
                            "type": "note",
                            "title": "Research summary: Example Capital",
                            "owner_id": "user_fixture",
                            "evidence_ids": ["src-gmail-proposal"],
                        },
                        "body": (
                            "# Research summary\n\n"
                            "Example Capital is an investment firm active in fintech series A rounds "
                            "(source: https://example.test/about, observed 2026-12-10). "
                            "Headcount conflict: 45 (2026-11-01) vs 60 (2026-12-01); unresolved.\n"
                        ),
                    },
                },
                {
                    "operation": "update_record",
                    "payload": {
                        "record_id": lead.id,
                        "expected_revision": lead.revision,
                        "field_changes": {"related_ids": ["note-research-summary"]},
                    },
                },
            ],
        },
        operation_id="op-k02-stage",
        actor_id="user_fixture",
    )
    proposal = load_snapshot(vault).documents[staged["proposal_id"]]

    applied = service.apply(
        staged["proposal_id"], proposal.revision, operation_id="op-k02-apply", actor_id="user_fixture"
    )
    assert applied["status"] == "applied"

    # Replay the identical decision: no second write, same outcome.
    replayed = service.apply(
        staged["proposal_id"], proposal.revision, operation_id="op-k02-apply", actor_id="user_fixture"
    )
    assert replayed["status"] == "applied"

    after = load_snapshot(vault)
    assert after.valid
    note = after.documents["note-research-summary"]
    assert note.record.evidence_ids == ["src-gmail-proposal"]
    lead_after = after.documents["lead-jane-example-capital"]
    assert "note-research-summary" in lead_after.record.related_ids
    assert lead_after.record.status == lead.record.status

    # The accepted research Note is retrievable by citation with its exact revision.
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "index"))
    hits = search(vault, "headcount conflict")
    hit = next((row for row in hits.results if row.record_id == "note-research-summary"), None)
    assert hit is not None
    assert hit.citation.revision == note.revision
    assert hit.citation.relative_path == note.path

    # A conflicting target revision requires fresh review: staging rejects the stale basis.
    stale_payload = {
        "rationale": "Stale basis.",
        "evidence_ids": ["src-gmail-proposal"],
        "suggested_commands": [
            {
                "operation": "update_record",
                "payload": {
                    "record_id": lead.id,
                    "expected_revision": "sha256:stale",
                    "field_changes": {"status": "engaged"},
                },
            }
        ],
    }
    with pytest.raises(VaultFailure) as excinfo:
        service.propose(stale_payload, operation_id="op-k02-stale", actor_id="user_fixture")
    assert excinfo.value.code == "stale_revision"
