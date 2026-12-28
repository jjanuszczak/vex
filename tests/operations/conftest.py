"""Shared fixtures for O01 operations tests: synthetic vaults and a fixed clock."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from vex.operations.service import WorkflowService
from vex.triage.service import ProposalService
from vex.vault import Vault, apply_batch, initialize_vault

TODAY = date(2026, 12, 28)
NOW = datetime(2026, 12, 28, 9, 0, tzinfo=ZoneInfo("Asia/Manila"))
ACTOR = "local:tester"

BASE_RECORDS = [
    {
        "id": "contact-ana",
        "type": "contact",
        "title": "Ana Reyes",
        "owner_id": "contact-ana",
        "email_addresses": ["ana@example.test"],
    },
    {
        "id": "contact-ben",
        "type": "contact",
        "title": "Ben Ito",
        "owner_id": "contact-ben",
        "email_addresses": ["ben@example.test"],
    },
    {
        "id": "org-acme",
        "type": "organization",
        "title": "Acme Industries",
        "owner_id": "contact-ana",
    },
    {
        "id": "acct-acme",
        "type": "account",
        "title": "Acme managed account",
        "owner_id": "contact-ana",
        "organization_id": "org-acme",
    },
    {
        "id": "lead-x",
        "type": "lead",
        "title": "Acme renewal",
        "owner_id": "contact-ana",
        "status": "prospect",
        "contact_id": "contact-ana",
        "organization_id": "org-acme",
    },
    {
        "id": "note-evidence",
        "type": "note",
        "title": "Call summary",
        "owner_id": "contact-ana",
    },
]


def seed(vault: Vault, records: list[dict], *, operation_id: str = "op_seed") -> None:
    changes = []
    for record in records:
        data = dict(record)
        body = data.pop("body", "")
        data["schema_version"] = 1
        changes.append({"operation": "create", "frontmatter": data, "body": body})
    apply_batch(vault, changes, actor_id=ACTOR, operation_id=operation_id)


@pytest.fixture
def make_vault(tmp_path: Path):
    def _make(records: list[dict] | None = None, vault_id: str | None = None) -> Vault:
        vault_id = vault_id or f"vault-ops-{uuid.uuid4().hex[:8]}"
        vault = initialize_vault(tmp_path / vault_id, vault_id)
        if records:
            seed(vault, records)
        return vault

    return _make


@pytest.fixture
def make_service(tmp_path: Path):
    def _make(vault: Vault, **kwargs) -> WorkflowService:
        proposals = ProposalService(vault, state_path=tmp_path / "triage-state")
        return WorkflowService(vault, proposals=proposals, now=kwargs.pop("now", NOW), **kwargs)

    return _make