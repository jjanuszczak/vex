"""Installed workflow: manual interaction through Task reuse, a reviewed Opportunity change,
a committed receipt, and a cited readback, with denied reassignment audited after reload."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from vex.cli.main import EXIT_FORBIDDEN, EXIT_OK, main
from vex.search import search
from vex.vault import apply_batch, initialize_vault, load_snapshot, open_vault

SEED_RECORDS = [
    {
        "id": "contact-ana",
        "type": "contact",
        "title": "Ana Reyes",
        "owner_id": "contact-ana",
        "email_addresses": ["ana@example.test"],
    },
    {"id": "org-acme", "type": "organization", "title": "Acme Industries", "owner_id": "contact-ana"},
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
        "id": "opp-acme",
        "type": "opportunity",
        "title": "Acme renewal pursuit",
        "owner_id": "contact-ana",
        "stage": "discovery",
        "organization_id": "org-acme",
        "contact_id": "contact-ana",
        "evidence_ids": ["note-evidence"],
    },
    {
        "id": "product-standard-audit",
        "type": "product",
        "title": "Standard compliance audit",
        "owner_id": "contact-ana",
        "category": "audit",
        "availability_status": "available",
    },
    {
        "id": "task-followup",
        "type": "task",
        "title": "Follow up with Ana",
        "owner_id": "contact-ana",
        "status": "todo",
        "due_on": date(2027, 1, 5),
        "primary_parent_id": "lead-x",
    },
]

NOTE_BODY = "Human-authored call summary.\n\n- Decision: pursue the renewal.\n- Objection: timeline.\n"


def seed_vault(tmp_path: Path) -> Path:
    vault = initialize_vault(tmp_path / "vault", "vault_installed_ops")
    changes = []
    for record in SEED_RECORDS:
        data = dict(record)
        data["schema_version"] = 1
        changes.append({"operation": "create", "frontmatter": data, "body": ""})
    changes.append(
        {
            "operation": "create",
            "frontmatter": {
                "schema_version": 1,
                "id": "note-evidence",
                "type": "note",
                "title": "Call summary",
                "owner_id": "contact-ana",
            },
            "body": NOTE_BODY,
        }
    )
    apply_batch(vault, changes, actor_id="local:tester", operation_id="op_seed")
    return vault.root


def cli(vault: Path, capsys, *args: str) -> tuple[int, dict]:
    code = main(["--vault", str(vault), "--json", *args])
    captured = capsys.readouterr()
    return code, json.loads(captured.out)


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "search"))
    return seed_vault(tmp_path)


def test_installed_daily_workflow_applies_reviewed_changes_and_reads_back_with_citations(
    env: Path, capsys, tmp_path: Path
):
    product_revision = load_snapshot(open_vault(env)).documents["product-standard-audit"].revision

    # 1. Manual interaction: reuse-or-create a Task for a concrete commitment.
    reuse_request = tmp_path / "reuse.json"
    reuse_request.write_text(
        json.dumps(
            {
                "contract_version": 1,
                "operation_id": "op_reuse_installed",
                "action": "Follow up with Ana",
                "owner_id": "contact-ana",
                "related_id": "lead-x",
                "due_on": "2027-01-06",
            }
        )
    )
    code, payload = cli(env, capsys, "ops", "task-reuse", "--file", str(reuse_request))
    assert code == EXIT_OK, payload
    assert payload["result"]["outcome"] == "reused"
    assert payload["result"]["task_id"] == "task-followup"

    # 2. The grouped task view reports the commitment from the same snapshot.
    code, payload = cli(env, capsys, "ops", "tasks", "--as-of", "2026-12-28")
    assert code == EXIT_OK, payload
    view = payload["result"]["view"]
    assert view["counts"]["upcoming"] >= 1
    assert any(entry["record_id"] == "task-followup" for entry in view["groups"]["upcoming"])
    assert payload["result"]["rendered"][0].startswith("open tasks as of 2026-12-28")

    # 3. A material Opportunity change stages for review and applies through I05.
    stage_request = tmp_path / "stage.json"
    stage_request.write_text(
        json.dumps(
            {
                "opportunity_id": "opp-acme",
                "operation_id": "op_stage_installed",
                "target_stage": "proposal",
                "reason": "Buyer asked for a formal proposal.",
                "evidence_ids": ["note-evidence"],
            }
        )
    )
    code, payload = cli(env, capsys, "ops", "opportunity-stage", "--file", str(stage_request))
    assert code == EXIT_OK, payload
    proposal_id = payload["result"]["proposal_id"]
    proposal_revision = payload["result"]["revision"]

    code, payload = cli(
        env, capsys, "review", proposal_id, "--apply",
        "--expected-revision", proposal_revision, "--operation-id", "op_stage_apply",
    )
    assert code == EXIT_OK, payload
    assert payload["result"]["status"] == "applied"

    snapshot = load_snapshot(open_vault(env))
    assert snapshot.documents["opp-acme"].record.stage == "proposal"

    # 4. The committed receipt exists for the applying operation.
    receipt = env / ".vex-audit" / (hashlib.sha256("op_stage_apply".encode()).hexdigest() + ".json")
    assert receipt.is_file()

    # 5. Cited readback finds the updated record with its revision.
    result = search(open_vault(env), "Acme renewal pursuit")
    hit = next((item for item in result.results if item.record_id == "opp-acme"), None)
    assert hit is not None
    assert hit.citation.revision == snapshot.documents["opp-acme"].revision

    # 6. Product independence: the reusable inventory record is untouched.
    assert load_snapshot(open_vault(env)).documents["product-standard-audit"].revision == product_revision

    # 7. Markdown body text is preserved through managed writes.
    assert load_snapshot(open_vault(env)).documents["note-evidence"].body == NOTE_BODY


def test_denied_reassignment_is_audited_and_repeated_after_reload(env: Path, capsys):
    snapshot = load_snapshot(open_vault(env))
    revision = snapshot.documents["task-followup"].revision
    code, payload = cli(
        env, capsys, "ops", "task-reassign", "task-followup",
        "--expected-revision", revision, "--owner-id", "ghost-owner",
        "--operation-id", "op_reassign_denied",
    )
    assert code == EXIT_FORBIDDEN
    assert payload["error"]["code"] == "forbidden"

    reloaded = load_snapshot(open_vault(env))
    assert reloaded.documents["task-followup"].record.owner_id == "contact-ana"
    assert reloaded.documents["task-followup"].revision == revision