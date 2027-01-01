"""CS05 additive search tests: safe case projections and canary containment."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))

from case_queue_fixtures import (
    CANARY_RESTRICTED_TEXT,
    CANARY_TENANT_LABEL,
    build_git_vault,
    vault_a_records,
)

from vex.search import SearchFilters, index_status, search, refresh
from vex.vault import open_vault

VAULT_ID = "cs-search-a"


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    root = build_git_vault(tmp_path / "vault", VAULT_ID, vault_a_records())
    return open_vault(root)


def test_case_queue_metadata_is_searchable(vault):
    refresh(vault)
    assert index_status(vault).refresh_state == "ready"
    response = search(vault, "cs-critical", filters=SearchFilters(types=("case",)))
    assert any(hit.record_id == "case-critical-p1" for hit in response.results)
    response = search(vault, "cs-tier1")
    assert {hit.record_id for hit in response.results} >= {"case-unassigned-p2"}


def test_restricted_and_tenant_canaries_stay_out_of_projection(vault):
    refresh(vault)
    restricted = search(vault, CANARY_RESTRICTED_TEXT)
    assert all(CANARY_RESTRICTED_TEXT not in hit.excerpt for hit in restricted.results)
    tenant = search(vault, CANARY_TENANT_LABEL)
    assert tenant.results == ()
    status = index_status(vault)
    # Indexing diagnostics never carry tenant/customer identifiers.
    for warning in status.validation_warnings:
        assert CANARY_TENANT_LABEL not in str(warning.get("message", ""))
