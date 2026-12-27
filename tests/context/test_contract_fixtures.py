"""Published K01 read-contract fixtures validate against the versioned contract."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vex.context import ContextRequest, ContextResponse

FIXTURE_ROOT = Path(__file__).parents[1] / "fixtures" / "context" / "v1"
REQUESTS = sorted((FIXTURE_ROOT / "requests").glob("*.json"))
RESPONSES = sorted((FIXTURE_ROOT / "responses").glob("*.json"))

EXPECTED_SCENARIOS = {
    "relationship",
    "ambiguous-subject",
    "contradictory-sources",
    "absent-model",
    "meeting",
    "daily",
    "answer",
    "out-of-coverage",
}


def test_fixture_pairs_cover_every_scenario():
    assert {path.stem for path in REQUESTS} == EXPECTED_SCENARIOS
    assert {path.stem for path in RESPONSES} == EXPECTED_SCENARIOS


@pytest.mark.parametrize("path", REQUESTS, ids=lambda path: path.stem)
def test_request_fixtures_validate(path: Path):
    request = ContextRequest.model_validate(json.loads(path.read_text(encoding="utf-8")))
    assert request.contract_version == 1
    assert request.as_of.tzinfo is not None


@pytest.mark.parametrize("path", RESPONSES, ids=lambda path: path.stem)
def test_response_fixtures_validate(path: Path):
    response = ContextResponse.model_validate(json.loads(path.read_text(encoding="utf-8")))
    assert response.contract_version == 1
    assert response.snapshot.fingerprint
    for citation in response.citations:
        assert citation.snapshot_identity == response.snapshot.fingerprint or citation.snapshot_identity
    for claim in response.claims:
        assert claim.citation_ids, "every claim must cite at least one passage"
        assert all(cid in {citation.id for citation in response.citations} for cid in claim.citation_ids)


def test_request_response_pairs_agree_on_view_and_vault():
    allowed_views = {"relationship", "meeting", "daily", "answer"}
    for request_path in REQUESTS:
        request = ContextRequest.model_validate(json.loads(request_path.read_text(encoding="utf-8")))
        assert request.view in allowed_views
        assert request.vault_id
        response_path = FIXTURE_ROOT / "responses" / f"{request_path.stem}.json"
        response = ContextResponse.model_validate(json.loads(response_path.read_text(encoding="utf-8")))
        assert response.status in {"ok", "partial", "no_results", "insufficient_evidence", "stale_projection"}


def test_naive_as_of_is_rejected():
    with pytest.raises(ValueError):
        ContextRequest.model_validate(
            {
                "contract_version": 1,
                "view": "daily",
                "vault_id": "vault_fixture",
                "as_of": "2026-12-10T09:00:00",
            }
        )


def test_view_requirements_are_enforced():
    base = {"contract_version": 1, "vault_id": "vault_fixture", "as_of": "2026-12-10T09:00:00+08:00"}
    with pytest.raises(ValueError):
        ContextRequest.model_validate({**base, "view": "relationship"})
    with pytest.raises(ValueError):
        ContextRequest.model_validate({**base, "view": "meeting"})
    with pytest.raises(ValueError):
        ContextRequest.model_validate({**base, "view": "answer"})
    with pytest.raises(ValueError):
        ContextRequest.model_validate({**base, "view": "daily", "subject_id": "contact-x"})
    with pytest.raises(ValueError):
        ContextRequest.model_validate({**base, "view": "answer", "question": "  "})