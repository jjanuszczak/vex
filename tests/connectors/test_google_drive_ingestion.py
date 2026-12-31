from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from vex.connectors.google_drive import (
    AuthorizationError,
    DriveProtocolError,
    DriveSearchAuthorization,
    DriveSearchResult,
    GwsCliDriveClient,
    GwsCliDriveSearchClient,
    IngestionConfirmationRequired,
    ingest_drive_link,
    ingest_drive_search,
    parse_drive_file_url,
    read_drive_link,
)
from vex.intake import IntakeService, PolicyRule
from vex.intake.evidence import MacOSKeychain
from vex.source_contract import ConnectionConfig
from vex.vault import initialize_vault, load_snapshot

NOW = datetime(2026, 12, 31, 12, tzinfo=UTC)
FIXTURES = Path(__file__).parents[1] / "fixtures" / "connectors" / "google_drive"
DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
DRIVE_READ_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
URL = "https://drive.google.com/file/d/drive_trial_pdf_001/view?usp=drive_link"


def metadata() -> dict:
    return json.loads((FIXTURES / "metadata-pdf.json").read_text(encoding="utf-8"))


def connection(vault_id: str) -> ConnectionConfig:
    return ConnectionConfig(vault_id=vault_id, provider="google_drive",
                            connection_id="conn_drive_one_off", account_ref="pilot@example.test")


def policy(vault_id: str, connection_id: str, *, capture: bool = False) -> PolicyRule:
    return PolicyRule(vault_id=vault_id, provider="google_drive", connection_id=connection_id,
                      source_kinds=frozenset({"file"}), owner_id="owner_local", version="policy-v1",
                      confirm_audience=True, allowed_fields=frozenset({"name", "media_type", "checksum"}),
                      capture_review_evidence=capture,
                      actor_id="local:test" if capture else None,
                      evidence_audience="private-vault" if capture else None)


def setup(tmp_path: Path, *, capture: bool = False):
    vault = initialize_vault(tmp_path / "vault", "vault_drive_one_off")
    service = IntakeService(vault, state_path=tmp_path / "state.sqlite3")
    conn = connection(vault.vault_id)
    pol = policy(vault.vault_id, conn.connection_id, capture=capture)
    service.configure_default(conn, pol)
    with service._connect() as db:
        db.execute("UPDATE connections SET checkpoint=? WHERE id=?", ("sentinel-checkpoint", conn.connection_id))
    return service, vault, conn, pol


def checkpoint(service: IntakeService, connection_id: str):
    with service._connect() as db:
        return db.execute("SELECT checkpoint FROM connections WHERE id=?", (connection_id,)).fetchone()["checkpoint"]


def valid_session():
    return "pilot@example.test", {DRIVE_FILE_SCOPE}


class FakeDriveClient:
    supports_versioned_polling = True

    def __init__(self, files: dict[str, dict] | None = None):
        self.files = files or {"drive_trial_pdf_001": metadata()}
        self.metadata_calls: list[str] = []

    def get_metadata(self, file_id: str) -> dict:
        self.metadata_calls.append(file_id)
        if file_id not in self.files:
            from vex.connectors.google_drive import FileUnavailableError
            raise FileUnavailableError("not_found")
        return dict(self.files[file_id])

    def download_blob(self, file_id: str) -> bytes:
        return b"synthetic"

    def export_document(self, file_id: str, mime_type: str) -> bytes:
        return b"%PDF-synthetic"


class FakeSearchClient:
    supports_versioned_polling = False

    def __init__(self, files: dict[str, dict] | None = None, connection_id: str = "conn_drive_one_off",
                 has_more: bool = False):
        self.files = files or {"drive_trial_pdf_001": metadata()}
        self.connection_id = connection_id
        self.has_more = has_more
        self.search_calls = 0
        self.authorize_calls = 0

    def authorize(self) -> None:
        self.authorize_calls += 1

    def search(self, query: str, *, page_size: int = 10) -> DriveSearchResult:
        self.search_calls += 1
        from vex.connectors.google_drive import map_file_metadata
        items = tuple(map_file_metadata(self.files[file_id], connection_id=self.connection_id,
                                        require_version=False, clock=lambda: NOW, publish_urls=False)
                      for file_id in sorted(self.files))
        return DriveSearchResult(items, self.has_more)

    def get_metadata(self, file_id: str) -> dict:
        return dict(self.files[file_id])

    def download_blob(self, file_id: str) -> bytes:
        return b"synthetic"

    def export_document(self, file_id: str, mime_type: str) -> bytes:
        return b"%PDF-synthetic"


def test_drive_link_parser_accepts_docs_and_rejects_access_parameters():
    assert parse_drive_file_url("https://docs.google.com/document/d/abc_123/edit?usp=drive_link") == "abc_123"
    assert parse_drive_file_url("https://drive.google.com/open?id=abc_123&usp=drive_link") == "abc_123"
    for bad in (
        "https://example.test/document/d/abc_123/edit",
        "https://docs.google.com/document/d/abc_123/edit?resourceKey=secret",
        "https://docs.google.com/document/d/abc_123/edit?authuser=1",
        "http://docs.google.com/document/d/abc_123/edit",
    ):
        with pytest.raises(DriveProtocolError):
            parse_drive_file_url(bad)


def test_link_review_requires_account_and_drive_file_grant(tmp_path):
    service, vault, conn, pol = setup(tmp_path)
    client = FakeDriveClient()
    with pytest.raises(AuthorizationError):
        read_drive_link(client, URL, connection=conn, session_status=lambda: ("pilot@example.test", set()))
    assert client.metadata_calls == []
    source = read_drive_link(client, URL, connection=conn, session_status=valid_session)
    assert source.origin.object_id == "drive_trial_pdf_001"
    assert source.details.name == "Trial notes.pdf"


def test_link_ingestion_requires_confirmations_preserves_checkpoint_and_replays(tmp_path):
    service, vault, conn, pol = setup(tmp_path)
    client = FakeDriveClient()
    with pytest.raises(IngestionConfirmationRequired):
        ingest_drive_link(service, connection=conn, policy=pol, client=client, url=URL,
                          confirm_ingestion=False, session_status=valid_session)
    with pytest.raises(IngestionConfirmationRequired):
        ingest_drive_link(service, connection=conn, policy=pol, client=client, url=URL,
                          confirm_ingestion=True, confirm_selection=False, session_status=valid_session)
    assert client.metadata_calls == []

    result = ingest_drive_link(service, connection=conn, policy=pol, client=client, url=URL,
                               confirm_ingestion=True, confirm_selection=True, session_status=valid_session,
                               clock=lambda: NOW)
    assert result["accepted"] == 1
    assert result["selection_changed"] is True
    assert checkpoint(service, conn.connection_id) == "sentinel-checkpoint"
    assert service.status()["counts"]["queued"] == 1

    replay = ingest_drive_link(service, connection=conn, policy=pol, client=client, url=URL,
                               file_ids=result["file_ids"], confirm_ingestion=True,
                               confirm_selection=True, session_status=valid_session, clock=lambda: NOW)
    assert replay["accepted"] == 0
    assert replay["duplicate"] is True
    assert checkpoint(service, conn.connection_id) == "sentinel-checkpoint"
    assert service.status()["counts"]["queued"] == 1

    processed = service.process_next()
    assert processed["status"] == "processed"
    snapshot = load_snapshot(vault)
    assert any(doc.source_fields and doc.source_fields.origin.object_id == "drive_trial_pdf_001"
               for doc in snapshot.documents.values())


def test_link_ingestion_captures_sanitized_evidence_before_queue(tmp_path, monkeypatch):
    monkeypatch.setenv("VEX_EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setattr(MacOSKeychain, "get_key", lambda self, vault_id: b"k" * 32)
    service, vault, conn, pol = setup(tmp_path, capture=True)
    client = FakeDriveClient()
    result = ingest_drive_link(service, connection=conn, policy=pol, client=client, url=URL,
                               confirm_ingestion=True, confirm_selection=True,
                               session_status=valid_session, clock=lambda: NOW)
    assert result["accepted"] == 1
    with service._connect() as db:
        payload = json.loads(db.execute("SELECT payload FROM jobs").fetchone()["payload"])
    assert payload["evidence_ref"]
    assert payload["details"]["name"] == "Trial notes.pdf"


def test_search_ingestion_requires_confirmation_and_preserves_checkpoint(tmp_path):
    service, vault, conn, pol = setup(tmp_path)
    client = FakeSearchClient(connection_id=conn.connection_id)
    with pytest.raises(IngestionConfirmationRequired):
        ingest_drive_search(service, connection=conn, policy=pol, client=client, query="Weekly Standup",
                            confirm_ingestion=False, confirm_selection=True)
    with pytest.raises(IngestionConfirmationRequired):
        ingest_drive_search(service, connection=conn, policy=pol, client=client, query="Weekly Standup",
                            confirm_ingestion=True, confirm_selection=False)
    assert client.search_calls == 0

    result = ingest_drive_search(service, connection=conn, policy=pol, client=client,
                                 query="Weekly Standup", selected_ids=["drive_trial_pdf_001"],
                                 confirm_ingestion=True, confirm_selection=True, clock=lambda: NOW)
    assert result["accepted"] == 1
    assert result["candidate_count"] == 1
    assert result["selected_count"] == 1
    assert checkpoint(service, conn.connection_id) == "sentinel-checkpoint"

    replay = ingest_drive_search(service, connection=conn, policy=pol, client=client,
                                 query="Weekly Standup", selected_ids=["drive_trial_pdf_001"],
                                 file_ids=result["file_ids"], confirm_ingestion=True,
                                 confirm_selection=True, clock=lambda: NOW)
    assert replay["accepted"] == 0
    assert replay["duplicate"] is True
    assert checkpoint(service, conn.connection_id) == "sentinel-checkpoint"


def test_search_ingestion_rejects_ids_outside_bounded_results(tmp_path):
    service, vault, conn, pol = setup(tmp_path)
    client = FakeSearchClient(connection_id=conn.connection_id)
    with pytest.raises(DriveProtocolError):
        ingest_drive_search(service, connection=conn, policy=pol, client=client, query="Weekly Standup",
                            selected_ids=["not-in-results"], confirm_ingestion=True,
                            confirm_selection=True)
    assert service.status()["counts"].get("queued", 0) == 0


def test_search_ingestion_rejects_automatic_partial_page(tmp_path):
    service, vault, conn, pol = setup(tmp_path)
    client = FakeSearchClient(connection_id=conn.connection_id, has_more=True)
    with pytest.raises(DriveProtocolError):
        ingest_drive_search(service, connection=conn, policy=pol, client=client, query="Weekly Standup",
                            confirm_ingestion=True, confirm_selection=True)
    assert client.search_calls == 1
    assert service.status()["counts"].get("queued", 0) == 0


def test_gwscli_search_client_enforces_authorization_and_maps_metadata():
    calls = []
    raw = {
        "id": "drive_trial_pdf_001", "title": "Trial notes.pdf", "mimeType": "application/pdf",
        "trashed": False, "modifiedTime": "2026-12-08T10:45:00+08:00", "etag": "etag-3",
        "fileSize": "123", "viewUrl": "https://drive.google.com/file/d/drive_trial_pdf_001/view",
        "capabilities": {"canDownload": True},
    }

    def runner(argv, **kwargs):
        calls.append(argv)
        payload = {"files": [raw], "nextPageToken": "next-page"}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload), stderr="")

    underlying = GwsCliDriveClient(binary="/usr/local/bin/gwscli", runner=runner)
    conn = connection("vault_drive_one_off")
    auth = DriveSearchAuthorization(enabled=True, scope=DRIVE_READ_SCOPE,
                                    account_ref="pilot@example.test", vault_id=conn.vault_id,
                                    connection_id=conn.connection_id)
    client = GwsCliDriveSearchClient(authorization=auth, connection=conn, client=underlying,
                                     session_status=lambda: ("pilot@example.test", {DRIVE_READ_SCOPE}),
                                     clock=lambda: NOW)
    result = client.search("Weekly Standup", page_size=5)
    assert len(result.items) == 1
    assert result.items[0].origin.object_id == "drive_trial_pdf_001"
    assert result.has_more is True
    argv = calls[0]
    assert argv[1:3] == ["drive", "search_files"]
    assert "title contains 'Weekly Standup' and trashed = false" in argv
    assert "5" in argv
    assert "--excludeContentSnippets=true" in argv

    disabled = DriveSearchAuthorization(enabled=False, scope=DRIVE_READ_SCOPE,
                                        account_ref="pilot@example.test", vault_id=conn.vault_id,
                                        connection_id=conn.connection_id)
    denied = GwsCliDriveSearchClient(authorization=disabled, connection=conn, client=underlying,
                                     session_status=lambda: ("pilot@example.test", {DRIVE_READ_SCOPE}))
    with pytest.raises(AuthorizationError):
        denied.search("Weekly Standup")
    assert len(calls) == 1
