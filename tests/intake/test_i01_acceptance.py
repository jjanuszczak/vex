"""I01 acceptance matrix: identity/revision coverage, failure injection, and purge/erasure."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from vex.intake import IntakeFailure, IntakeService, PolicyRule, capture_manual
from vex.intake.evidence import EvidenceCapture, EvidenceError, EvidenceStore
from vex.source_contract import (
    AdapterBatch,
    ConnectionConfig,
    persisted_source_fields,
    validate_source_input,
)
from vex.vault import apply_batch, initialize_vault, load_snapshot, open_vault

ROOT = Path(__file__).parents[2]
VEX = Path(sys.executable).parent / "vex"


class TestKey:
    def get_key(self, vault_id: str) -> bytes:
        return b"k" * 32


def setup_service(tmp_path: Path, *, erasure: bool = False) -> tuple[IntakeService, object]:
    vault = initialize_vault(tmp_path / "vault", "vault_intake_test")
    service = IntakeService(vault, state_path=tmp_path / "state.sqlite3")
    config = ConnectionConfig(vault_id=vault.vault_id, provider="gmail", connection_id="conn_sales_mail")
    policy = PolicyRule(vault_id=vault.vault_id, provider="gmail", connection_id="conn_sales_mail",
        source_kinds=frozenset({"email_message"}), owner_id="owner_local", version="policy-1",
        confirm_audience=True, allowed_fields=frozenset({"sent_at", "direction", "subject", "sender", "recipients"}),
        erasure=erasure)
    service.configure(config, policy)
    return service, vault


def source(**overrides) -> dict:
    data = json.loads((ROOT / "tests/fixtures/sources/valid/email-message.json").read_text())
    for key, value in overrides.items():
        if key == "origin":
            data["origin"].update(value)
        else:
            data[key] = value
    return data


def evidence_store(tmp_path: Path) -> EvidenceStore:
    return EvidenceStore(tmp_path / "evidence", TestKey())


def artifact_record(data: dict, artifact_id: str, title: str, **extra) -> dict:
    """Build a source-artifact record exactly the way the service publication does."""
    item = validate_source_input(data)
    fields = persisted_source_fields(item).model_dump(mode="json", exclude_none=True)
    origin = fields["origin"]
    record = {
        "schema_version": 1, "id": artifact_id, "type": "source_artifact",
        "title": title, "owner_id": "owner_local", "source_system": origin["provider"],
        "source_type": item.source_kind, "external_id": origin["object_id"],
        "revision": origin.get("revision") or "1", **fields,
    }
    record["origin"].pop("url", None)
    record.update(extra)
    return record


# --- Identity and revision coverage (acceptance bullet 1) ---


def test_same_identity_different_operations_are_distinct_jobs(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path)
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(source(origin={"revision": "1"}))]))
    first = service.process_next()
    assert first and first["status"] == "processed"
    # The provider reuses the opaque revision on delete; the operation keeps them distinct.
    deleted = source(operation="delete", details=None,
        origin={"revision": "1", "source_updated_at": "2026-12-09T09:00:00+08:00"})
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(deleted)]))
    second = service.process_next()
    assert second and second["deleted"] is True
    with service._connect() as db:
        rows = db.execute("SELECT operation,status FROM jobs ORDER BY id").fetchall()
    assert [row["operation"] for row in rows] == ["upsert", "delete"]
    assert [row["status"] for row in rows] == ["processed", "processed"]
    with service._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM tombstones").fetchone()[0] == 1


def test_same_timestamp_different_revision_is_held_for_review(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path)
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(source(origin={"revision": "1"}))]))
    assert service.process_next()["status"] == "processed"
    # Same ordering evidence, different provider revision: hold for review, do not guess.
    tied = source(origin={"revision": "2"}, details={**source()["details"], "subject": "Different revision"})
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(tied)]))
    assert service.process_next() == {"status": "policy_review", "reason": "freshness_ambiguous"}
    documents = [d for d in load_snapshot(vault).documents.values() if d.source_fields]
    assert len(documents) == 1


def test_drive_numeric_version_ordering_resolves_equal_timestamps(tmp_path: Path) -> None:
    """C03 coordination: Drive versions are monotonic, so order them numerically."""
    service, vault = setup_service(tmp_path)
    drive = ConnectionConfig(vault_id=vault.vault_id, provider="google_drive", connection_id="conn_drive")
    service.configure(drive, PolicyRule(vault_id=vault.vault_id, provider="google_drive",
        connection_id="conn_drive", source_kinds=frozenset({"file"}), owner_id="owner_local",
        version="policy-1", confirm_audience=True, allowed_fields=frozenset({"name", "media_type"})))
    base = json.loads((ROOT / "tests/fixtures/sources/valid/drive-file.json").read_text())
    base["origin"]["connection_id"] = "conn_drive"
    v3 = json.loads(json.dumps(base))
    v3["origin"]["revision"] = "3"
    service.accept_batch("conn_drive", AdapterBatch(connection_id="conn_drive",
        items=[validate_source_input(v3)]))
    assert service.process_next()["status"] == "processed"
    # Same timestamp, newer Drive version: numeric ordering processes it.
    v4 = json.loads(json.dumps(base))
    v4["origin"]["revision"] = "4"
    v4["details"]["name"] = "Renamed.pdf"
    service.accept_batch("conn_drive", AdapterBatch(connection_id="conn_drive",
        items=[validate_source_input(v4)]))
    assert service.process_next()["status"] == "processed"
    # An older snapshot after the newer version is ignored, not held.
    v2 = json.loads(json.dumps(base))
    v2["origin"]["revision"] = "2"
    service.accept_batch("conn_drive", AdapterBatch(connection_id="conn_drive",
        items=[validate_source_input(v2)]))
    assert service.process_next()["status"] == "processed"
    documents = [d for d in load_snapshot(vault).documents.values() if d.source_fields]
    assert len(documents) == 1
    assert documents[0].source_fields.details.name == "Renamed.pdf"


def test_matching_source_across_differently_scoped_connections(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path)
    archive = ConnectionConfig(vault_id=vault.vault_id, provider="gmail",
        connection_id="conn_archive", collection_ref="archive")
    service.configure(archive, PolicyRule(vault_id=vault.vault_id, provider="gmail",
        connection_id="conn_archive", source_kinds=frozenset({"email_message"}),
        owner_id="owner_local", version="policy-1", confirm_audience=True,
        allowed_fields=frozenset({"sent_at", "direction", "subject", "sender", "recipients"})))
    for connection_id in ("conn_sales_mail", "conn_archive"):
        item = validate_source_input(source(origin={"connection_id": connection_id}))
        service.accept_batch(connection_id, AdapterBatch(connection_id=connection_id, items=[item]))
    assert service.process_next()["status"] == "processed"
    assert service.process_next()["status"] == "processed"
    snapshot = load_snapshot(vault)
    assert len([d for d in snapshot.documents.values() if d.source_fields]) == 2
    # A source outside the batch connection's scope is rejected at acceptance.
    outside = validate_source_input(source(origin={"connection_id": "conn_archive"}))
    bogus = AdapterBatch.model_construct(connection_id="conn_sales_mail", items=[outside], delivery_id=None)
    with pytest.raises(IntakeFailure, match="scope"):
        service.accept_batch("conn_sales_mail", bogus)


def test_git_delivered_artifact_without_ledger_reconciles(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path)
    data = source()
    record = artifact_record(data, "src_git_delivered", "Git delivered source")
    snapshot = load_snapshot(vault)
    apply_batch(vault, [{"operation": "create", "frontmatter": record, "body": "Arrived through Git."}],
                actor_id="test", operation_id="seed-git-artifact",
                expected_snapshot=snapshot.fingerprint)
    # An older incoming revision keeps the existing artifact.
    older = source(origin={"source_updated_at": "2026-12-07T09:00:00+08:00"})
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(older)]))
    assert service.process_next() == {"status": "processed", "artifact_id": "src_git_delivered"}
    assert len([d for d in load_snapshot(vault).documents.values() if d.source_fields]) == 1
    # A tied timestamp with a different revision stages for review.
    tied = source(origin={"source_updated_at": "2026-12-08T09:00:00+08:00", "revision": "2"})
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(tied)]))
    assert service.process_next() == {"status": "policy_review", "reason": "freshness_ambiguous"}


# --- Failure injection matrix (acceptance bullet 2) ---


def test_crash_after_state_commit_before_ack_replays_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, _ = setup_service(tmp_path)
    batch = AdapterBatch(connection_id="conn_sales_mail", delivery_id="delivery_ack",
        items=[validate_source_input(source())])
    real_accept = IntakeService.accept_batch

    def crash_after_commit(self, *args, **kwargs):
        real_accept(self, *args, **kwargs)
        raise RuntimeError("ack lost")

    with monkeypatch.context() as ctx:
        ctx.setattr(IntakeService, "accept_batch", crash_after_commit)
        with pytest.raises(RuntimeError, match="ack lost"):
            service.accept_batch("conn_sales_mail", batch, expected_checkpoint=None, next_checkpoint="cursor_1")
    replay = service.accept_batch("conn_sales_mail", batch, expected_checkpoint="cursor_1", next_checkpoint="cursor_1")
    assert replay["duplicate"] is True
    assert service.status()["counts"] == {"queued": 1}
    assert service.status()["connections"][0]["has_checkpoint"] is True


def test_crash_during_journal_install_retries_with_persisted_intent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, vault = setup_service(tmp_path)
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(source())]))
    real_replace = os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("simulated journal install failure")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    with pytest.raises(OSError, match="journal install"):
        service.process_next()
    with service._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 1
        db.execute("UPDATE jobs SET lease_until=0")
    outcome = service.process_next()
    assert outcome and outcome["status"] == "processed"
    assert len([d for d in load_snapshot(vault).documents.values() if d.source_fields]) == 1
    receipts = list((vault.root / ".vex-audit").glob("*.json"))
    assert len(receipts) == 1


def test_lease_expiry_and_two_concurrent_claimants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, vault = setup_service(tmp_path)
    other = IntakeService(vault, state_path=tmp_path / "state.sqlite3")
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(source())]))

    def crash_before_apply(*args, **kwargs):
        raise RuntimeError("crash before apply")

    with monkeypatch.context() as ctx:
        ctx.setattr("vex.intake.service.apply_batch", crash_before_apply)
        with pytest.raises(RuntimeError, match="crash before apply"):
            service.process_next()
    # The second runner cannot steal the leased job while its lease is live.
    assert other.process_next() is None
    with other._connect() as db:
        db.execute("UPDATE jobs SET lease_until=0")
    outcome = other.process_next()
    assert outcome and outcome["status"] == "processed"
    assert len([d for d in load_snapshot(vault).documents.values() if d.source_fields]) == 1
    receipts = list((vault.root / ".vex-audit").glob("*.json"))
    assert len(receipts) == 1


def test_concurrent_manual_edit_stale_snapshot_replans(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, vault = setup_service(tmp_path)
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(source())]))
    assert service.process_next()["status"] == "processed"
    note = next(vault.root.rglob("*.md"))
    from vex.intake import service as intake_module

    # Queue a later update so the next run reloads the snapshot and plans a field update.
    updated = source(origin={"revision": "2", "source_updated_at": "2026-12-09T09:00:00+08:00"},
                    details={**source()["details"], "subject": "Updated subject"})
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(updated)]))
    edited = {"done": False}
    real_apply = intake_module.apply_batch

    def edit_then_apply(*args, **kwargs):
        if not edited["done"]:
            edited["done"] = True
            note.write_bytes(note.read_bytes() + b"\nhuman edit between snapshot and apply\n")
        return real_apply(*args, **kwargs)

    with monkeypatch.context() as ctx:
        ctx.setattr(intake_module, "apply_batch", edit_then_apply)
        first = service.process_next()
    assert first and first["status"] == "retryable" and "stale_snapshot" in first["reason"]
    # The injected clock advances past the bounded backoff window.
    second = service.process_next(now=datetime.now(UTC) + timedelta(seconds=31))
    assert second and second["status"] == "processed"
    assert b"human edit between snapshot and apply" in note.read_bytes()
    assert len([d for d in load_snapshot(vault).documents.values() if d.source_fields]) == 1


def test_unauthorized_and_expired_connection_paths(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path)
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(source())]))
    service.revoke("conn_sales_mail")
    with service._connect() as db:
        job = db.execute("SELECT status,error_code FROM jobs").fetchone()
        conn = db.execute("SELECT authorized,checkpoint,health FROM connections").fetchone()
    assert job["status"] == "policy_review" and job["error_code"] == "revoked"
    assert conn["authorized"] == 0 and conn["checkpoint"] is None and conn["health"] == "revoked"
    with pytest.raises(IntakeFailure, match="authorized"):
        service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
            items=[validate_source_input(source())]))
    # An expired poll lease fences page acceptance.
    service.configure(ConnectionConfig(vault_id=vault.vault_id, provider="gmail",
        connection_id="conn_sales_mail"), PolicyRule(vault_id=vault.vault_id, provider="gmail",
        connection_id="conn_sales_mail", source_kinds=frozenset({"email_message"}),
        owner_id="owner_local", version="policy-1", confirm_audience=True))
    with service._connect() as db:
        db.execute("UPDATE connections SET authorized=1,health='ready',lease_owner='other',lease_until=?",
                   (time.time() - 10,))
    with pytest.raises(IntakeFailure, match="lease"):
        service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
            items=[validate_source_input(source(origin={"revision": "3"}))]),
            expected_checkpoint=None, next_checkpoint="c", _poll_owner="other")


# --- Manual capture, purge and erasure (acceptance bullet 3) ---


def test_manual_capture_sentinel_content_is_excluded(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault_manual_sentinel")
    secret = "SENTINEL-RAW-CONTENT-42"
    data = tmp_path / "brief.txt"
    data.write_text(secret)
    state = tmp_path / "state.sqlite3"
    request = {"file": str(data), "capture_id": "capture_sentinel", "owner_id": "owner_local",
        "summary": "Approved brief", "confirm_vault_audience": True}
    result = capture_manual(vault, request, "operator", state_path=state)
    assert result["result"]["status"] == "processed"
    replay = capture_manual(vault, request, "operator", state_path=state)
    assert replay["result"]["status"] == "processed"
    tracked = b"".join(p.read_bytes() for p in vault.root.rglob("*") if p.is_file())
    assert secret.encode() not in tracked
    assert secret not in state.read_text(errors="ignore")
    service = IntakeService(vault, state_path=state)
    assert secret not in json.dumps(service.status())
    assert secret not in json.dumps(result)
    assert len([d for d in load_snapshot(vault).documents.values() if d.source_fields]) == 1


def test_delete_purges_restricted_evidence(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path)
    store = evidence_store(tmp_path)
    service.evidence_store = store
    data = source()
    stored = store.put(EvidenceCapture(vault.vault_id, "conn_sales_mail", data["origin"]["object_id"],
        "1", "private canary"))
    assert len(list((tmp_path / "evidence").glob("*.evx"))) == 1
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(data)]))
    service.process_next()
    deleted = source(operation="delete", details=None,
        origin={"revision": "2", "source_updated_at": "2026-12-09T09:00:00+08:00"})
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(deleted)]))
    outcome = service.process_next()
    assert outcome and outcome["deleted"] is True
    assert not list((tmp_path / "evidence").glob("*.evx"))
    with pytest.raises(EvidenceError, match="unavailable"):
        store.read(reference=stored["reference"], revision=stored["revision"],
                   vault_id=vault.vault_id, connection_id="conn_sales_mail",
                   actor_id="operator", allowed_actor_id="operator")


def test_revoke_purges_restricted_evidence(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path)
    store = evidence_store(tmp_path)
    service.evidence_store = store
    kept_capture = store.put(EvidenceCapture(vault.vault_id, "conn_archive", "msg_2", "1", "canary two"))
    store.put(EvidenceCapture(vault.vault_id, "conn_sales_mail", "msg_1", "1", "canary one"))
    service.revoke("conn_sales_mail")
    assert len(list((tmp_path / "evidence").glob("*.evx"))) == 1
    kept = store.read(reference=kept_capture["reference"], revision=kept_capture["revision"],
                      vault_id=vault.vault_id, connection_id="conn_archive",
                      actor_id="operator", allowed_actor_id="operator")
    assert kept["content"] == "canary two"


def test_evidence_expiry_sweep_purges_only_expired(tmp_path: Path) -> None:
    now = datetime(2026, 12, 26, tzinfo=UTC)
    store = EvidenceStore(tmp_path / "evidence", TestKey(), clock=lambda: now)
    store.put(EvidenceCapture("vault_a", "conn_a", "src_1", "1", None, state="unavailable",
        retention_days=7))
    store.put(EvidenceCapture("vault_a", "conn_a", "src_2", "1", "still valid"))
    store.put(EvidenceCapture("vault_b", "conn_a", "src_3", "1", "other vault"))
    store.clock = lambda: now + timedelta(days=8)
    removed = store.purge_expired("vault_a", connection_id="conn_a")
    assert removed == 1
    assert len(list((tmp_path / "evidence").glob("*.evx"))) == 2


def test_erasure_removes_artifact_and_withholds_from_search(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path, erasure=True)
    seen: list[str] = []
    service.search_verifier = lambda record_id: seen.append(record_id) or True
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(source())]))
    assert service.process_next()["status"] == "processed"
    artifact_id = next(d.id for d in load_snapshot(vault).documents.values() if d.source_fields)
    deleted = source(operation="delete", details=None,
        origin={"revision": "2", "source_updated_at": "2026-12-09T09:00:00+08:00"})
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(deleted)]))
    outcome = service.process_next()
    assert outcome and outcome["deleted"] is True and outcome["erased"] is True
    assert seen == [artifact_id]
    assert artifact_id not in load_snapshot(vault).documents
    with service._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM tombstones").fetchone()[0] == 1


def test_erasure_stages_review_when_graph_references_exist(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path, erasure=True)
    service.search_verifier = lambda record_id: True
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(source())]))
    service.process_next()
    artifact_id = next(d.id for d in load_snapshot(vault).documents.values() if d.source_fields)
    # A second record references the artifact, so erasure must preserve the graph.
    data = source(origin={"object_id": "msg_002"})
    record = artifact_record(data, "src_reference_record", "Referencing source",
                             related_ids=[artifact_id])
    snapshot = load_snapshot(vault)
    apply_batch(vault, [{"operation": "create", "frontmatter": record, "body": ""}],
                actor_id="test", operation_id="seed-reference", expected_snapshot=snapshot.fingerprint)
    deleted = source(operation="delete", details=None,
        origin={"revision": "2", "source_updated_at": "2026-12-09T09:00:00+08:00"})
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(deleted)]))
    outcome = service.process_next()
    assert outcome and outcome["status"] == "policy_review" and outcome["reason"] == "erasure_graph_review"
    documents = load_snapshot(vault).documents
    assert artifact_id in documents
    assert "[Upstream source deleted]" in documents[artifact_id].body
    assert "src_reference_record" in documents


def test_erasure_flags_review_when_search_still_returns_record(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path, erasure=True)
    service.search_verifier = lambda record_id: False  # derived retrieval still returns it
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(source())]))
    service.process_next()
    artifact_id = next(d.id for d in load_snapshot(vault).documents.values() if d.source_fields)
    deleted = source(operation="delete", details=None,
        origin={"revision": "2", "source_updated_at": "2026-12-09T09:00:00+08:00"})
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(deleted)]))
    outcome = service.process_next()
    assert outcome and outcome["status"] == "policy_review" and outcome["reason"] == "erasure_search_not_safe"
    assert artifact_id not in load_snapshot(vault).documents


def test_takeover_quarantines_expired_coverage_and_resets_cursor(tmp_path: Path) -> None:
    service, vault = setup_service(tmp_path)
    service.accept_batch("conn_sales_mail", AdapterBatch(connection_id="conn_sales_mail",
        items=[validate_source_input(source())]), expected_checkpoint=None, next_checkpoint="cursor_old")
    with service._connect() as db:
        db.execute("UPDATE jobs SET created_at=?", (time.time() - 8 * 86400,))
    result = service.takeover("conn_sales_mail")
    assert result["quarantined_expired"] == 1
    assert result["checkpoint_reset"] is True
    assert result["health"] == "reconciliation_required"
    with service._connect() as db:
        conn = db.execute("SELECT checkpoint,health FROM connections").fetchone()
        job = db.execute("SELECT status,error_code FROM jobs").fetchone()
    assert conn["checkpoint"] is None and conn["health"] == "reconciliation_required"
    assert job["status"] == "quarantined" and job["error_code"] == "coverage_expired"
    assert service.status()["needs_review"] == 1


# --- Cursor reconciliation and sweep wiring ---


class ScriptedAdapter:
    def __init__(self, results):
        self.results = list(results)
        self.evidence_capture = None
        self.descriptor = None

    def poll(self, request):
        return self.results.pop(0)


def test_cursor_expired_resets_checkpoint_and_terminal_reconciliation_clears_it(tmp_path: Path) -> None:
    from vex.source_contract import (
        AdapterCapabilities,
        AdapterDescriptor,
        CursorExpired,
        PollBatch,
    )

    service, vault = setup_service(tmp_path)
    with service._connect() as db:
        db.execute("UPDATE connections SET checkpoint='cursor_old'")
    adapter = ScriptedAdapter([
        CursorExpired(connection_id="conn_sales_mail", expired_checkpoint="cursor_old", reason="expired"),
        PollBatch(batch=AdapterBatch(connection_id="conn_sales_mail",
            items=[validate_source_input(source(origin={"revision": "9"}))]),
            proposed_checkpoint="cursor_new", has_more=False),
    ])
    adapter.descriptor = AdapterDescriptor(provider="gmail", source_kinds=["email_message"],
        capabilities=AdapterCapabilities(polling=True))
    outcome = service.run_poll(adapter)
    assert outcome["status"] == "reconciliation_required"
    with service._connect() as db:
        conn = db.execute("SELECT checkpoint,health FROM connections").fetchone()
    assert conn["checkpoint"] is None and conn["health"] == "reconciliation_required"
    # The next poll starts its bounded full resync; a terminal page clears the status.
    outcome = service.run_poll(adapter)
    assert outcome["status"] == "ready"
    with service._connect() as db:
        conn = db.execute("SELECT checkpoint,health FROM connections").fetchone()
    assert conn["checkpoint"] == "cursor_new" and conn["health"] == "ready"


def test_run_poll_sweeps_expired_evidence_before_polling(tmp_path: Path) -> None:
    from vex.source_contract import AdapterCapabilities, AdapterDescriptor, PollBatch

    service, vault = setup_service(tmp_path)
    store = evidence_store(tmp_path)
    service.evidence_store = store
    with service._connect() as db:
        db.execute("UPDATE connections SET policy_json=? WHERE id='conn_sales_mail'", (
            PolicyRule(vault_id=vault.vault_id, provider="gmail", connection_id="conn_sales_mail",
                source_kinds=frozenset({"email_message"}), owner_id="owner_local", version="policy-2",
                confirm_audience=True, capture_review_evidence=True, actor_id="operator",
                evidence_audience="review").model_dump_json(),))
    now = datetime(2026, 12, 26, tzinfo=UTC)
    store.clock = lambda: now
    store.put(EvidenceCapture(vault.vault_id, "conn_sales_mail", "src_x", "1", None,
        state="unavailable", retention_days=7))
    store.clock = lambda: now + timedelta(days=8)
    adapter = ScriptedAdapter([
        PollBatch(batch=AdapterBatch(connection_id="conn_sales_mail",
            items=[validate_source_input(source())]), proposed_checkpoint="cursor_1", has_more=False),
    ])
    adapter.descriptor = AdapterDescriptor(provider="gmail", source_kinds=["email_message"],
        capabilities=AdapterCapabilities(polling=True))
    outcome = service.run_poll(adapter)
    assert outcome["status"] == "ready"
    assert not list((tmp_path / "evidence").glob("*.evx"))


def test_cli_takeover_entrypoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vault_path = tmp_path / "vault"
    state_home = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state_home))
    env = {**os.environ, "XDG_STATE_HOME": str(state_home)}
    init = subprocess.run([str(VEX), "--json", "init", str(vault_path), "--vault-id", "vault_takeover_cli"],
                          capture_output=True, text=True, env=env)
    assert init.returncode == 0, init.stderr
    service = IntakeService(open_vault(vault_path))
    service.configure(
        ConnectionConfig(vault_id="vault_takeover_cli", provider="gmail", connection_id="conn_cli"),
        PolicyRule(vault_id="vault_takeover_cli", provider="gmail", connection_id="conn_cli",
                   source_kinds=frozenset({"email_message"}), owner_id="owner_local",
                   version="policy-1", confirm_audience=True))
    result = subprocess.run([str(VEX), "--vault", str(vault_path), "--json", "intake", "takeover",
                             "--connection-id", "conn_cli"], capture_output=True, text=True, env=env)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["result"]["connection_id"] == "conn_cli"
    assert payload["result"]["checkpoint_reset"] is True