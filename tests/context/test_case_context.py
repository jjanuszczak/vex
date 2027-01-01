"""CS05 additive context tests: account support context with pinned citations."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))

from case_queue_fixtures import (
    CANARY_BETA_CASE,
    FIXED_NOW,
    build_git_vault,
    vault_a_records,
    _apply_case_review_times,
)

from vex.context.contract import ContextRequest
from vex.context.service import build_context
from vex.vault import load_snapshot, open_vault

VAULT_ID = "cs-context-a"


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    records = vault_a_records()
    _apply_case_review_times(records)
    return open_vault(build_git_vault(tmp_path / "vault", VAULT_ID, records))


def _relationship(vault, subject_id: str):
    request = ContextRequest(contract_version=1, view="relationship", vault_id=VAULT_ID,
                             subject_id=subject_id, as_of=FIXED_NOW)
    return build_context(vault, request)


def test_account_context_includes_open_cases_with_pinned_citations(vault):
    response = _relationship(vault, "acct-alpha")
    section_ids = {section.id for section in response.sections}
    assert {"open_cases", "highest_impact"} <= section_ids
    snapshot = load_snapshot(vault)
    case_citations = [c for c in response.citations if c.record_id.startswith("case-")]
    assert case_citations
    for citation in case_citations:
        assert citation.revision == snapshot.documents[citation.record_id].revision
        assert citation.snapshot_identity == snapshot.fingerprint
    # Highest known impact reflects the organization-extent open case.
    assert any("organization" in claim.text for claim in response.claims)


def test_account_context_is_explicitly_partial_when_freshness_unknown(vault):
    # No projection generation exists: coverage must be reported as partial.
    response = _relationship(vault, "acct-alpha")
    assert response.status == "partial"
    assert response.coverage.partial
    assert any("projection freshness" in note for note in response.coverage.notes)
    assert any("working-tree" in note for note in response.coverage.notes)


def test_wrong_vault_case_stays_out_of_brief(vault):
    response = _relationship(vault, "acct-alpha")
    dumped = json.dumps(response.model_dump(mode="json"))
    assert CANARY_BETA_CASE not in dumped
    assert "case-beta-secret" not in dumped


def test_account_context_is_scoped_to_its_own_cases(vault):
    response = _relationship(vault, "acct-gamma")
    section_ids = {section.id for section in response.sections}
    assert "open_cases" in section_ids
    case_claims = [claim.text for claim in response.claims if claim.citation_ids]
    # Gamma's own open case appears; Alpha's cases never leak into Gamma's brief.
    assert any("Gamma" in text for text in case_claims)
    assert not any("Checkout outage for Alpha" in text for text in case_claims)
