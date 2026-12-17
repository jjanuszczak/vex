from datetime import UTC, datetime, timedelta

import pytest

from vex.intake.evidence import EvidenceCapture, EvidenceError, EvidenceStore


class TestKey:
    def get_key(self, vault_id: str) -> bytes:
        return b"k" * 32


def test_encrypted_evidence_is_scoped_revision_pinned_and_expires(tmp_path):
    now = datetime(2026, 12, 13, tzinfo=UTC)
    store = EvidenceStore(tmp_path / "evidence", TestKey(), clock=lambda: now)
    result = store.put(EvidenceCapture("vault_a", "conn_a", "source_a", "rev1", "private canary"))
    path = next((tmp_path / "evidence").glob("*.evx"))
    assert b"private canary" not in path.read_bytes()
    opened = store.read(reference=result["reference"], revision=result["revision"],
                         vault_id="vault_a", connection_id="conn_a", actor_id="actor_a",
                         allowed_actor_id="actor_a")
    assert opened["content"] == "private canary"
    with pytest.raises(EvidenceError, match="actor_scope"):
        store.read(reference=result["reference"], revision=result["revision"],
                   vault_id="vault_a", connection_id="conn_a", actor_id="actor_b",
                   allowed_actor_id="actor_a")
    with pytest.raises(EvidenceError, match="scope"):
        store.read(reference=result["reference"], revision=result["revision"],
                   vault_id="vault_b", connection_id="conn_a", actor_id="actor_a",
                   allowed_actor_id="actor_a")
    store.clock = lambda: now + timedelta(days=31)
    with pytest.raises(EvidenceError, match="expired"):
        store.read(reference=result["reference"], revision=result["revision"],
                   vault_id="vault_a", connection_id="conn_a", actor_id="actor_a",
                   allowed_actor_id="actor_a")
    assert not path.exists()


def test_unavailable_content_is_durable_without_text(tmp_path):
    store = EvidenceStore(tmp_path / "evidence", TestKey())
    result = store.put(EvidenceCapture("vault_a", "conn_a", "source_a", None, None,
                                       state="unavailable", retention_days=7))
    opened = store.read(reference=result["reference"], revision=result["revision"],
                         vault_id="vault_a", connection_id="conn_a", actor_id="actor_a",
                         allowed_actor_id="actor_a")
    assert opened["state"] == "unavailable"
    assert opened["content"] is None
