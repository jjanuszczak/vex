from __future__ import annotations

import json
from pathlib import Path

import pytest

from vex.intake import IntakeFailure, IntakeService, PolicyRule, capture_manual
from vex.source_contract import AdapterBatch, ConnectionConfig, validate_source_input
from vex.vault import initialize_vault, load_snapshot

ROOT = Path(__file__).parents[2]


def setup_service(tmp_path: Path, *, state: Path | None = None) -> tuple[IntakeService, object]:
    vault = initialize_vault(tmp_path / "vault", "vault_intake_test")
    service = IntakeService(vault, state_path=state or tmp_path / "state.sqlite3")
    config = ConnectionConfig(vault_id=vault.vault_id, provider="gmail", connection_id="conn_sales_mail")
    policy = PolicyRule(vault_id=vault.vault_id, provider="gmail", connection_id="conn_sales_mail",
        source_kinds=frozenset({"email_message"}), owner_id="owner_local", version="policy-1",
        confirm_audience=True, allowed_fields=frozenset({"sent_at", "direction", "subject", "sender", "recipients"}))
    service.configure(config, policy)
    return service, vault


def source() -> dict:
    return json.loads((ROOT / "tests/fixtures/sources/valid/email-message.json").read_text())


def test_acceptance_is_durable_and_page_checkpoint_is_atomic(tmp_path: Path) -> None:
    service, _ = setup_service(tmp_path)
    item = validate_source_input(source())
    batch = AdapterBatch(connection_id="conn_sales_mail", delivery_id="delivery_1", items=[item])
    result = service.accept_batch("conn_sales_mail", batch, expected_checkpoint=None, next_checkpoint="cursor_1")
    assert result["accepted"] == 1
    duplicate = service.accept_batch("conn_sales_mail", batch, expected_checkpoint="cursor_1", next_checkpoint="cursor_1")
    assert duplicate["duplicate"] is True
    assert service.status()["counts"] == {"queued": 1}
    with pytest.raises(IntakeFailure, match="reused"):
        service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
            delivery_id="delivery_1", items=[]), expected_checkpoint="cursor_1", next_checkpoint="cursor_2")


def test_same_opaque_revision_with_changed_material_content_is_held(tmp_path: Path) -> None:
    service, _ = setup_service(tmp_path)
    first = source()
    second = json.loads(json.dumps(first))
    second["details"]["subject"] = "Changed under the same provider revision"
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(first)]))
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(second)]))
    assert service.status()["counts"] == {"policy_review": 1}
    with service._connect() as db:
        row = db.execute("SELECT payload,error_code FROM jobs").fetchone()
    assert row["payload"] == ""
    assert row["error_code"] == "same_revision_conflict"


def test_processing_publishes_one_source_and_drops_queue_payload(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path)
    item = validate_source_input(source())
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail", items=[item]))
    result = service.process_next()
    assert result and result["status"] == "processed"
    snapshot = load_snapshot(vault)
    assert len([d for d in snapshot.documents.values() if d.source_fields]) == 1
    assert service.status()["counts"] == {"processed": 1}


def test_policy_default_holds_publication(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path)
    with service._connect() as db:
        db.execute("UPDATE connections SET policy_json=? WHERE id=?", (
            PolicyRule(vault_id=vault.vault_id, provider="gmail", connection_id="conn_sales_mail",
                source_kinds=frozenset({"email_message"}), owner_id="owner_local", version="policy-2",
                confirm_audience=False).model_dump_json(), "conn_sales_mail"))
    item = validate_source_input(source())
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail", items=[item]))
    result = service.process_next()
    assert result == {"status": "policy_review", "reason": "audience_confirmation_required"}
    assert not load_snapshot(vault).documents


def test_manual_capture_requires_confirmation_and_replays_safely(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault_manual_test")
    data = tmp_path / "brief.txt"
    data.write_text("private raw content")
    state = tmp_path / "state.sqlite3"
    request = {"file": str(data), "capture_id": "capture_1", "owner_id": "owner_local",
        "summary": "Approved summary", "confirm_vault_audience": True}
    with pytest.raises(IntakeFailure, match="confirmation"):
        capture_manual(vault, {**request, "confirm_vault_audience": False}, "operator", state_path=state)
    first = capture_manual(vault, request, "operator", state_path=state)
    second = capture_manual(vault, request, "operator", state_path=state)
    assert first["result"]["status"] == "processed"
    assert second["result"]["status"] == "processed"
    snapshot = load_snapshot(vault)
    artifacts = [doc for doc in snapshot.documents.values() if doc.source_fields]
    assert len(artifacts) == 1
    assert artifacts[0].body == "Approved summary"
    assert "private raw content" not in state.read_text(errors="ignore")


def test_deletion_tombstones_and_marks_existing_canonical_artifact(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path)
    data = source()
    item = validate_source_input(data)
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail", items=[item]))
    service.process_next()
    deleted = {**data, "operation": "delete", "details": None,
        "origin": {**data["origin"], "revision": "2", "source_updated_at": "2026-12-09T09:00:00+08:00"}}
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail", items=[validate_source_input(deleted)]))
    outcome = service.process_next()
    assert outcome and outcome["deleted"] is True
    artifact = load_snapshot(vault).documents[outcome["artifact_id"]]
    assert "[Upstream source deleted]" in artifact.body
    accepted = service.accepted_sources()
    assert accepted[0]["deleted"] is True
    assert accepted[0]["evidence_available"] is False
    assert accepted[0]["fields"] is None


def test_retry_after_vault_receipt_reuses_the_exact_operation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import vex.intake.service as intake_module

    service, vault = setup_service(tmp_path)
    item = validate_source_input(source())
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail", items=[item]))
    real_apply = intake_module.apply_batch
    did_crash = False

    def crash_after_receipt(*args, **kwargs):
        nonlocal did_crash
        result = real_apply(*args, **kwargs)
        if not did_crash:
            did_crash = True
            raise RuntimeError("simulated process crash")
        return result

    monkeypatch.setattr(intake_module, "apply_batch", crash_after_receipt)
    with pytest.raises(RuntimeError, match="simulated"):
        service.process_next()
    with service._connect() as db:
        db.execute("UPDATE jobs SET lease_until=0")
    result = service.process_next()
    assert result and result["status"] == "processed"
    assert len([d for d in load_snapshot(vault).documents.values() if d.source_fields]) == 1
    receipt_files = list((vault.root / ".vex-audit").glob("*.json"))
    assert len(receipt_files) == 1
