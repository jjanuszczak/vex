from __future__ import annotations

import json
from pathlib import Path

from vex.cli.main import main
from vex.vault import initialize_vault

URL = "https://drive.google.com/file/d/drive_trial_pdf_001/view?usp=drive_link"


def write_connection_file(tmp_path: Path, vault_id: str) -> Path:
    connection = {"vault_id": vault_id, "provider": "google_drive",
                  "connection_id": "conn_drive_cli", "account_ref": "pilot@example.test"}
    policy = {"vault_id": vault_id, "provider": "google_drive", "connection_id": "conn_drive_cli",
              "source_kinds": ["file"], "owner_id": "owner_local", "version": "policy-v1",
              "confirm_audience": True, "allowed_fields": ["name", "media_type", "checksum"],
              "capture_review_evidence": False}
    path = tmp_path / "drive.json"
    path.write_text(json.dumps({"connection": connection, "policy": policy,
                                "file_ids": [], "content_trial_file_ids": [], "publish_urls": False}),
                    encoding="utf-8")
    return path


def test_drive_ingestion_commands_require_confirmation(tmp_path, capsys):
    vault = initialize_vault(tmp_path / "vault", "vault_drive_cli")
    config = write_connection_file(tmp_path, vault.vault_id)
    code = main(["--vault", str(vault.root), "--json", "intake", "drive-link", URL,
                 "--connection-file", str(config)])
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["code"] == "confirmation_required"

    code = main(["--vault", str(vault.root), "--json", "intake", "drive-search", "Weekly Standup",
                 "--connection-file", str(config), "--confirm-ingestion", "--confirm-selection"])
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["code"] == "invalid_usage"


def test_drive_link_cli_persists_selection_and_hides_identifiers(tmp_path, capsys, monkeypatch):
    vault = initialize_vault(tmp_path / "vault", "vault_drive_cli")
    config = write_connection_file(tmp_path, vault.vault_id)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    class AuthClient:
        def session_status(self):
            return "pilot@example.test", {"https://www.googleapis.com/auth/drive.file"}

    class DriveClient:
        pass

    monkeypatch.setattr("vex.connectors.gmail.GwsCliGmailClient", AuthClient)
    monkeypatch.setattr("vex.connectors.google_drive.GwsCliDriveClient", DriveClient)

    def fake_ingest(service, **kwargs):
        service.configure_default(kwargs["connection"], kwargs["policy"])
        return {"accepted": 1, "duplicate": False, "job_ids": [99], "item_count": 1,
                "status": "queued", "selection_changed": True,
                "file_ids": ("drive_trial_pdf_001",)}

    monkeypatch.setattr("vex.connectors.google_drive.ingest_drive_link", fake_ingest)
    code = main(["--vault", str(vault.root), "--json", "intake", "drive-link", URL,
                 "--connection-file", str(config), "--confirm-ingestion", "--confirm-selection"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    result = payload["result"]
    assert result["accepted"] == 1
    assert result["status"] == "queued"
    assert "file_ids" not in result
    assert "job_ids" not in result
    assert URL not in json.dumps(payload)
    sidecar = tmp_path / "state" / "vex" / "intake" / vault.vault_id / "drive_connections" / "conn_drive_cli.json"
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved["file_ids"] == ["drive_trial_pdf_001"]


def test_drive_search_cli_persists_selection_and_hides_identifiers(tmp_path, capsys, monkeypatch):
    vault = initialize_vault(tmp_path / "vault", "vault_drive_cli")
    config = write_connection_file(tmp_path, vault.vault_id)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    class AuthClient:
        def session_status(self):
            return "pilot@example.test", {"https://www.googleapis.com/auth/drive.readonly"}

    class DriveClient:
        pass

    class SearchClient:
        def __init__(self, **kwargs):
            pass

    monkeypatch.setattr("vex.connectors.gmail.GwsCliGmailClient", AuthClient)
    monkeypatch.setattr("vex.connectors.google_drive.GwsCliDriveClient", DriveClient)
    monkeypatch.setattr("vex.connectors.google_drive.GwsCliDriveSearchClient", SearchClient)

    def fake_ingest(service, **kwargs):
        service.configure_default(kwargs["connection"], kwargs["policy"])
        return {"accepted": 1, "duplicate": False, "job_ids": [99], "item_count": 1,
                "status": "queued", "selection_changed": True, "candidate_count": 1,
                "selected_count": 1, "has_more": False, "unavailable_count": 0,
                "file_ids": ("drive_trial_pdf_001",)}

    monkeypatch.setattr("vex.connectors.google_drive.ingest_drive_search", fake_ingest)
    code = main(["--vault", str(vault.root), "--json", "intake", "drive-search", "Weekly Standup",
                 "--connection-file", str(config), "--search-enabled",
                 "--search-scope", "https://www.googleapis.com/auth/drive.readonly",
                 "--confirm-ingestion", "--confirm-selection"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    result = payload["result"]
    assert result["accepted"] == 1
    assert result["candidate_count"] == 1
    assert "file_ids" not in result
    assert "job_ids" not in result
    sidecar = tmp_path / "state" / "vex" / "intake" / vault.vault_id / "drive_connections" / "conn_drive_cli.json"
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved["file_ids"] == ["drive_trial_pdf_001"]
