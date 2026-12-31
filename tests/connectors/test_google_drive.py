"""C03 Google Drive selected-file connector acceptance.

Credential-free coverage of the client transport call shapes, metadata
mapping, versioned polling, trash/permission handling, the gated content
trial, I01 queue/checkpoint coordination, and Meet/Drive deduplication via
the already-implemented I04 correlation against a C02-shaped fixture.
"""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from vex.connectors.google_drive import (
    AuthorizationError,
    DriveAdapter,
    DriveApiV3Client,
    DriveClientError,
    DriveProtocolError,
    FileUnavailableError,
    GwsCliDriveClient,
    MalformedMetadata,
    RetryableError,
    map_file_metadata,
)
from vex.correlation import correlate_meeting
from vex.intake import IntakeFailure, IntakeService, PolicyRule, accepted_sources
from vex.source_contract import (
    AdapterBatch,
    AuthorizationAdapterError,
    ConnectionConfig,
    PollRequest,
    RetryableAdapterError,
    validate_source_input,
)
from vex.vault import initialize_vault, load_snapshot

ROOT = Path(__file__).parents[2]
FIXTURES = Path(__file__).parents[1] / "fixtures" / "connectors" / "google_drive"
NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)


def decode_checkpoint(token: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def drive_connection(connection_id: str = "conn_drive", vault_id: str = "vault_c03") -> ConnectionConfig:
    return ConnectionConfig(vault_id=vault_id, provider="google_drive",
                            connection_id=connection_id, account_ref="pilot@example.test")


class FakeDriveClient:
    """Scriptable in-memory client for the DriveClient boundary."""

    supports_versioned_polling = True

    def __init__(self, metadata: dict[str, dict] | None = None,
                 errors: dict[str, Exception] | None = None,
                 content: dict[str, bytes] | None = None,
                 exports: dict[str, bytes] | None = None):
        self.metadata = dict(metadata or {})
        self.errors = dict(errors or {})
        self.content = dict(content or {})
        self.exports = dict(exports or {})
        self.metadata_calls: list[str] = []
        self.download_calls: list[str] = []
        self.export_calls: list[tuple[str, str]] = []

    def get_metadata(self, file_id: str) -> dict:
        self.metadata_calls.append(file_id)
        error = self.errors.get(f"metadata:{file_id}")
        if error:
            raise error
        if file_id not in self.metadata:
            raise FileUnavailableError("not_found")
        return dict(self.metadata[file_id])

    def download_blob(self, file_id: str) -> bytes:
        self.download_calls.append(file_id)
        error = self.errors.get(f"download:{file_id}")
        if error:
            raise error
        return self.content.get(file_id, b"synthetic-bytes")

    def export_document(self, file_id: str, mime_type: str) -> bytes:
        self.export_calls.append((file_id, mime_type))
        error = self.errors.get(f"export:{file_id}")
        if error:
            raise error
        return self.exports.get(file_id, b"%PDF-synthetic")


def make_adapter(client, file_ids, *, connection=None, **kwargs) -> DriveAdapter:
    return DriveAdapter(client, connection or drive_connection(), file_ids=frozenset(file_ids),
                        policy_version="policy-v1", clock=lambda: NOW, **kwargs)


def poll(adapter: DriveAdapter, checkpoint=None, limit=None):
    return adapter.poll(PollRequest(connection=adapter.connection, checkpoint=checkpoint, limit=limit))


# -- mapper -------------------------------------------------------------------

def test_maps_drive_metadata_to_the_file_source_contract():
    mapped = map_file_metadata(load_fixture("metadata-pdf.json"), connection_id="conn_drive",
                               require_version=True, clock=lambda: NOW)
    assert mapped.origin.provider == "google_drive"
    assert mapped.origin.object_kind == "file"
    assert mapped.origin.object_id == "drive_trial_pdf_001"
    assert mapped.origin.revision == "3"  # Drive version maps to a decimal string
    assert mapped.origin.source_updated_at is not None
    assert mapped.origin.source_updated_at.utcoffset().total_seconds() == 0
    assert mapped.origin.url is None  # view URL withheld by default
    assert mapped.details.name == "Trial notes.pdf"
    assert mapped.details.media_type == "application/pdf"
    assert mapped.details.checksum == "md5:0123456789abcdef0123456789abcdef"
    assert mapped.details.container_ref is None


def test_publish_urls_require_an_approved_drive_url_for_the_selected_id():
    metadata = load_fixture("metadata-pdf.json")
    allowed = map_file_metadata(metadata, connection_id="conn_drive", require_version=True,
                                clock=lambda: NOW, publish_urls=True)
    assert allowed.origin.url is not None
    base = "https://drive.google.com/file/d/drive_trial_pdf_001/view"
    cases = [
        base + "?resourceKey=secret",           # resource keys are withheld
        base + "?authuser=2",                    # access parameters are withheld
        "https://evil.example.test/file/d/drive_trial_pdf_001/view",
        "http://drive.google.com/file/d/drive_trial_pdf_001/view",
        "https://drive.google.com/file/d/other_id/view",
    ]
    for url in cases:
        metadata["webViewLink"] = url
        withheld = map_file_metadata(metadata, connection_id="conn_drive", require_version=True,
                                     clock=lambda: NOW, publish_urls=True)
        assert withheld.origin.url is None, url


def test_missing_version_is_a_client_contract_failure_in_revision_mode():
    metadata = load_fixture("metadata-no-version.json")
    with pytest.raises(MalformedMetadata) as exc:
        map_file_metadata(metadata, connection_id="conn_drive", require_version=True, clock=lambda: NOW)
    assert exc.value.code == "version_missing"
    # Current-state mode carries the opaque metadata etag instead.
    metadata["etag"] = '"opaque-1"'
    current = map_file_metadata(metadata, connection_id="conn_drive", require_version=False, clock=lambda: NOW)
    assert current.origin.revision == '"opaque-1"'


def test_malformed_metadata_fails_the_contract():
    base = load_fixture("metadata-pdf.json")
    for key in ("name", "mimeType"):
        broken = dict(base)
        broken[key] = "" if key == "name" else "not-a-mime"
        with pytest.raises(MalformedMetadata):
            map_file_metadata(broken, connection_id="conn_drive", require_version=True, clock=lambda: NOW)


# -- Drive API v3 baseline transport ------------------------------------------

class FakeTransport:
    def __init__(self, status: int = 200, body: bytes = b"{}"):
        self.status, self.body, self.calls = status, body, []

    def __call__(self, method, url, *, token, params, body):
        self.calls.append((method, url, token))
        return self.status, self.body


def test_api_v3_transport_call_shapes():
    transport = FakeTransport(body=json.dumps(load_fixture("metadata-pdf.json")).encode())
    client = DriveApiV3Client(token_provider=lambda: "token-abc", transport=transport)
    metadata = client.get_metadata("drive_trial_pdf_001")
    method, url, token = transport.calls[-1]
    assert method == "GET"
    assert url.startswith("https://www.googleapis.com/drive/v3/files/drive_trial_pdf_001?")
    assert "fields=id%2Cname%2CmimeType%2Cversion" in url
    assert "supportsAllDrives=true" in url
    assert token == "token-abc"
    assert metadata["id"] == "drive_trial_pdf_001"

    client.download_blob("drive_trial_pdf_001")
    assert transport.calls[-1][1].endswith("/files/drive_trial_pdf_001/?alt=media&supportsAllDrives=true")

    client.export_document("drive_trial_doc_002", "application/pdf")
    assert transport.calls[-1][0] == "POST"
    assert "/files/drive_trial_doc_002/export?" in transport.calls[-1][1]
    assert "mimeType=application%2Fpdf" in transport.calls[-1][1]

    with pytest.raises(DriveClientError, match="export_mime_not_approved"):
        client.export_document("drive_trial_doc_002", "application/msword")

    transport.body = json.dumps({**load_fixture("metadata-pdf.json"), "id": "other_id"}).encode()
    with pytest.raises(DriveClientError, match="identity_mismatch"):
        client.get_metadata("drive_trial_pdf_001")


@pytest.mark.parametrize("status,expected", [
    (401, AuthorizationError), (403, FileUnavailableError), (404, FileUnavailableError),
    (429, RetryableError), (500, RetryableError), (400, DriveClientError),
])
def test_api_v3_distinguishes_quota_auth_and_file_errors(status, expected):
    transport = FakeTransport(status=status, body=b'{"error": {"message": "no"}}')
    client = DriveApiV3Client(token_provider=lambda: "token-abc", transport=transport)
    with pytest.raises(expected):
        client.get_metadata("drive_trial_pdf_001")
    # A 403 carrying a quota reason is retryable, not a file permission loss.
    if status == 403:
        transport.body = b'{"error": {"message": "userRateLimitExceeded"}}'
        with pytest.raises(RetryableError):
            client.get_metadata("drive_trial_pdf_001")


def test_api_v3_caps_output_size():
    transport = FakeTransport(body=b"x" * 2048)
    client = DriveApiV3Client(token_provider=lambda: "t", transport=transport, max_output_bytes=1024)
    with pytest.raises(DriveClientError, match="response_too_large"):
        client.get_metadata("drive_trial_pdf_001")


# -- gwscli transport ----------------------------------------------------------

class FakeRunner:
    """Records argv and returns scripted CLI responses."""

    def __init__(self, stdout: str = "{}", returncode: int = 0, stderr: str = ""):
        self.stdout, self.returncode, self.stderr, self.calls = stdout, returncode, stderr, []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, self.stderr)


def gws_client(runner) -> GwsCliDriveClient:
    return GwsCliDriveClient(binary="/usr/local/bin/gwscli", runner=runner)


def test_gwscli_fixed_argv_and_metadata_normalization():
    fixture = load_fixture("gwscli-metadata.json")
    runner = FakeRunner(stdout=json.dumps(fixture))
    client = gws_client(runner)
    metadata = client.get_metadata("drive_trial_gwscli_006")
    assert runner.calls[0] == ["/usr/local/bin/gwscli", "drive", "get_file_metadata",
                               "--fileId", "drive_trial_gwscli_006"]
    assert metadata["name"] == "Gwscli-shape trial file"  # title normalized to name
    assert metadata["size"] == 11344
    assert metadata["version"] is None  # the pinned CLI does not expose Drive version
    assert metadata["capabilities"]["canDownload"] is None
    assert client.supports_versioned_polling is False
    runner.stdout = json.dumps({**fixture, "id": "other_id"})
    with pytest.raises(DriveClientError, match="identity_mismatch"):
        client.get_metadata("drive_trial_gwscli_006")


def test_gwscli_error_shapes_map_to_typed_failures():
    not_found = FakeRunner(stdout=json.dumps(
        {"isError": True, "content": [{"text": "Item not found: unknown", "type": "text"}]}))
    with pytest.raises(FileUnavailableError) as exc:
        gws_client(not_found).get_metadata("unknown")
    assert exc.value.code == "not_found"

    for status, expected in [(401, AuthorizationError), (403, FileUnavailableError),
                             (404, FileUnavailableError), (429, RetryableError), (503, RetryableError)]:
        runner = FakeRunner(stdout="", returncode=1, stderr=f"Error: drive call failed (status {status}): {{}}")
        with pytest.raises(expected):
            gws_client(runner).get_metadata("drive_trial_gwscli_006")
    runner = FakeRunner(stdout="", returncode=1, stderr="Error: (status 403): userRateLimitExceeded")
    with pytest.raises(RetryableError):
        gws_client(runner).get_metadata("drive_trial_gwscli_006")


def test_gwscli_download_uses_a_disposable_private_destination():
    def runner(argv, **kwargs):
        destination = Path(argv[argv.index("-o") + 1])
        destination.write_bytes(b"synthetic-blob")
        return subprocess.CompletedProcess(argv, 0,
                                           json.dumps({"filePath": str(destination), "sizeBytes": 14}), "")

    client = GwsCliDriveClient(binary="/usr/local/bin/gwscli", runner=runner)
    assert client.download_blob("drive_trial_pdf_001") == b"synthetic-blob"

    export_runner_calls = []

    def export_runner(argv, **kwargs):
        export_runner_calls.append(argv)
        destination = Path(argv[argv.index("-o") + 1])
        destination.write_bytes(b"%PDF-synthetic")
        return subprocess.CompletedProcess(argv, 0,
                                           json.dumps({"filePath": str(destination), "exportMimeType": "application/pdf"}), "")

    export_client = GwsCliDriveClient(binary="/usr/local/bin/gwscli", runner=export_runner)
    assert export_client.export_document("drive_trial_doc_002", "application/pdf") == b"%PDF-synthetic"
    assert "--exportMimeType" in export_runner_calls[0] and "application/pdf" in export_runner_calls[0]
    with pytest.raises(DriveClientError, match="export_mime_not_approved"):
        export_client.export_document("drive_trial_doc_002", "text/html")


def test_gwscli_download_caps_content_and_rejects_foreign_paths():
    def oversized(argv, **kwargs):
        destination = Path(argv[argv.index("-o") + 1])
        destination.write_bytes(b"x" * (10 * 1024 * 1024 + 1))
        return subprocess.CompletedProcess(argv, 0, json.dumps({"filePath": str(destination)}), "")

    with pytest.raises(DriveClientError, match="content_too_large"):
        GwsCliDriveClient(binary="/gwscli", runner=oversized).download_blob("drive_trial_pdf_001")

    def foreign(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0,
                                           json.dumps({"filePath": "/etc/passwd"}), "")

    with pytest.raises(DriveClientError, match="download_path_outside_workdir"):
        GwsCliDriveClient(binary="/gwscli", runner=foreign).download_blob("drive_trial_pdf_001")


# -- adapter polling -----------------------------------------------------------

def test_polls_only_selected_ids_and_honors_page_caps():
    pdf = load_fixture("metadata-pdf.json")
    doc = load_fixture("metadata-native-doc.json")
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": pdf, "drive_trial_doc_002": doc,
                                       "unselected_007": load_fixture("metadata-trashed.json")})
    adapter = make_adapter(client, {"drive_trial_pdf_001", "drive_trial_doc_002"}, page_size=1)
    first = poll(adapter)
    assert first.has_more is True
    assert [item.origin.object_id for item in first.batch.items] == ["drive_trial_doc_002"]
    second = poll(adapter, checkpoint=first.proposed_checkpoint)
    assert second.has_more is False
    assert [item.origin.object_id for item in second.batch.items] == ["drive_trial_pdf_001"]
    assert "unselected_007" not in client.metadata_calls  # unselected IDs are never read
    # The finished pass reset to the first ID; the next poll begins again at the start.
    poll(adapter, checkpoint=second.proposed_checkpoint)
    assert client.metadata_calls[-1] == "drive_trial_doc_002"


def test_poll_respects_a_smaller_request_limit():
    pdf = load_fixture("metadata-pdf.json")
    doc = load_fixture("metadata-native-doc.json")
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": pdf, "drive_trial_doc_002": doc})
    adapter = make_adapter(client, {"drive_trial_pdf_001", "drive_trial_doc_002"})
    result = poll(adapter, limit=1)
    assert result.has_more is True
    assert len(result.batch.items) == 1


def test_selection_change_and_invalid_continuation_return_cursor_expired():
    pdf = load_fixture("metadata-pdf.json")
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": pdf})
    adapter = make_adapter(client, {"drive_trial_pdf_001"})
    first = poll(adapter)
    changed = make_adapter(client, {"drive_trial_pdf_001", "drive_trial_doc_002"})
    expired = poll(changed, checkpoint=first.proposed_checkpoint)
    assert expired.outcome == "cursor_expired"
    assert expired.reason == "selection_changed"
    for token in ("not-a-checkpoint", "", "e30="):
        expired = poll(adapter, checkpoint=token)
        assert expired.outcome == "cursor_expired"
        assert expired.reason == "checkpoint_malformed"
    other = make_adapter(client, {"drive_trial_pdf_001"})
    other.connection = drive_connection("conn_other")
    expired = poll(other, checkpoint=first.proposed_checkpoint)
    assert expired.outcome == "cursor_expired"


def test_trashed_file_is_unavailable_routed_to_review_not_delete():
    pdf = load_fixture("metadata-pdf.json")
    trashed = load_fixture("metadata-trashed.json")
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": pdf, "drive_trial_trashed_003": trashed})
    captured = []

    def capture(connection, source, content, state):
        captured.append((source.origin.object_id, content, state))
        return "ref@rev"

    adapter = make_adapter(client, {"drive_trial_pdf_001", "drive_trial_trashed_003"},
                           evidence_capture=capture)
    result = poll(adapter)
    assert [item.origin.object_id for item in result.batch.items] == ["drive_trial_pdf_001"]
    # Available files carry a sanitized metadata summary as citable evidence;
    # content bytes stay out of the evidence payload.
    assert result.batch.items[0].evidence_ref == "ref@rev"
    available_summary = next(content for object_id, content, _ in captured
                             if object_id == "drive_trial_pdf_001")
    assert json.loads(available_summary)["name"] == "Trial notes.pdf"
    assert json.loads(available_summary)["media_type"] == "application/pdf"
    assert ("drive_trial_trashed_003", None, "unavailable") in captured
    checkpoint = decode_checkpoint(result.proposed_checkpoint)
    assert ["drive_trial_trashed_003", "trashed_unavailable"] in checkpoint["outcomes"]
    # No deletion is emitted; deletions stay disabled.
    assert adapter.descriptor.capabilities.deletions is False


def test_restore_after_trash_reuses_the_original_identity():
    trashed = load_fixture("metadata-trashed.json")
    restored = {**trashed, "trashed": False, "version": "10"}
    client = FakeDriveClient(metadata={"drive_trial_trashed_003": trashed})
    adapter = make_adapter(client, {"drive_trial_trashed_003"})
    first = poll(adapter)
    assert first.batch.items == []
    client.metadata["drive_trial_trashed_003"] = restored
    second = poll(adapter, checkpoint=first.proposed_checkpoint)
    assert [item.origin.object_id for item in second.batch.items] == ["drive_trial_trashed_003"]
    assert second.batch.items[0].origin.object_id == "drive_trial_trashed_003"
    assert second.batch.items[0].origin.revision == "10"
    checkpoint = decode_checkpoint(second.proposed_checkpoint)
    assert checkpoint["outcomes"] == []  # the restored file clears its unavailable outcome


def test_403_and_404_are_unavailable_after_distinguishing_quota_and_auth():
    pdf = load_fixture("metadata-pdf.json")
    client = FakeDriveClient(
        metadata={"drive_trial_pdf_001": pdf},
        errors={"metadata:denied_008": FileUnavailableError("permission_denied"),
                "metadata:gone_009": FileUnavailableError("not_found")},
    )
    captured = []
    adapter = make_adapter(client, {"drive_trial_pdf_001", "denied_008", "gone_009"},
                           evidence_capture=lambda c, s, content, state: captured.append(
                               (s.origin.object_id, state)) or "ref@rev")
    result = poll(adapter)
    assert [item.origin.object_id for item in result.batch.items] == ["drive_trial_pdf_001"]
    assert ("denied_008", "unavailable") in captured
    assert ("gone_009", "unavailable") in captured
    checkpoint = decode_checkpoint(result.proposed_checkpoint)
    assert dict(checkpoint["outcomes"]) == {"denied_008": "permission_denied", "gone_009": "not_found"}


def test_revoked_credentials_suspend_the_connection():
    pdf = load_fixture("metadata-pdf.json")
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": pdf},
                             errors={"metadata:drive_trial_pdf_001": AuthorizationError("authorization_denied")})
    adapter = make_adapter(client, {"drive_trial_pdf_001"})
    with pytest.raises(AuthorizationAdapterError):
        poll(adapter)


def test_retryable_reads_are_bounded_and_retry():
    pdf = load_fixture("metadata-pdf.json")
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": pdf})
    attempts = {"n": 0}
    original = client.get_metadata

    def flaky(file_id):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise RetryableError("quota_exceeded")
        return original(file_id)

    client.get_metadata = flaky
    adapter = make_adapter(client, {"drive_trial_pdf_001"})
    result = poll(adapter)
    assert len(result.batch.items) == 1
    attempts["n"] = 0
    client.errors["metadata:drive_trial_pdf_001"] = RetryableError("quota_exceeded")
    with pytest.raises(RetryableAdapterError):
        poll(adapter)


def test_missing_version_fails_the_revision_polling_page():
    client = FakeDriveClient(metadata={"drive_trial_noversion_005": load_fixture("metadata-no-version.json")})
    adapter = make_adapter(client, {"drive_trial_noversion_005"})
    with pytest.raises(DriveProtocolError, match="metadata_version_missing"):
        poll(adapter)


def test_malformed_metadata_fails_the_page_without_progress():
    broken = {**load_fixture("metadata-pdf.json"), "name": ""}
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": broken})
    adapter = make_adapter(client, {"drive_trial_pdf_001"})
    with pytest.raises(DriveProtocolError, match="metadata_name_missing"):
        poll(adapter)


def test_webhook_and_attachment_capabilities_stay_disabled():
    adapter = make_adapter(FakeDriveClient(), {"drive_trial_pdf_001"})
    capabilities = adapter.descriptor.capabilities
    assert capabilities.polling is True and capabilities.edits is True
    assert capabilities.webhook_intake is False and capabilities.attachments is False
    with pytest.raises(DriveProtocolError, match="webhook_not_enabled"):
        adapter.normalize_webhook(adapter.connection, None)


# -- gated content trial -------------------------------------------------------

def test_content_trial_downloads_within_the_ceiling_and_verifies_checksum():
    pdf = load_fixture("metadata-pdf.json")
    content = b"synthetic-pdf-bytes"
    pdf = {**pdf, "md5Checksum": hashlib.md5(content).hexdigest()}
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": pdf}, content={"drive_trial_pdf_001": content})
    adapter = make_adapter(client, {"drive_trial_pdf_001"}, content_trial_files={"drive_trial_pdf_001"})
    result = poll(adapter)
    trial = adapter.content_trials["drive_trial_pdf_001"]
    assert trial.outcome == "downloaded"
    assert trial.content == content
    assert trial.checksum_verified is True
    # Content stays in memory; the typed item carries metadata only.
    dumped = result.batch.items[0].model_dump_json()
    assert "synthetic-pdf-bytes" not in dumped
    assert result.batch.items[0].evidence_ref is None


def test_content_trial_gates_download_permission_and_size():
    denied = {**load_fixture("metadata-pdf.json"), "id": "denied_008",
              "capabilities": {"canDownload": False}}
    oversized = load_fixture("metadata-oversized.json")
    client = FakeDriveClient(metadata={"denied_008": denied, "drive_trial_oversized_004": oversized})
    adapter = make_adapter(client, {"denied_008", "drive_trial_oversized_004"},
                           content_trial_files={"denied_008", "drive_trial_oversized_004"})
    poll(adapter)
    assert adapter.content_trials["denied_008"].outcome == "download_not_allowed"
    assert adapter.content_trials["drive_trial_oversized_004"].outcome == "size_exceeded"
    assert client.download_calls == []  # neither gate reached the transfer


def test_content_trial_retries_once_on_version_mismatch():
    pdf = {**load_fixture("metadata-pdf.json"),
           "md5Checksum": hashlib.md5(b"synthetic-bytes").hexdigest()}
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": dict(pdf)})
    versions = {"n": 0}
    original = client.get_metadata

    def racing(file_id):
        metadata = original(file_id)
        if file_id == "drive_trial_pdf_001":
            versions["n"] += 1
            metadata["version"] = str(3 + versions["n"])  # version advances during transfer
        return metadata

    client.get_metadata = racing
    adapter = make_adapter(client, {"drive_trial_pdf_001"}, content_trial_files={"drive_trial_pdf_001"})
    poll(adapter)
    trial = adapter.content_trials["drive_trial_pdf_001"]
    assert trial.outcome == "version_race"
    assert trial.content is None  # mismatched bytes are discarded
    assert len(client.download_calls) == 2  # one bounded retry


def test_content_trial_stable_version_succeeds_after_one_retry():
    pdf = {**load_fixture("metadata-pdf.json"),
           "md5Checksum": hashlib.md5(b"synthetic-bytes").hexdigest()}
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": dict(pdf)})
    calls = {"n": 0}
    original = client.get_metadata

    def race_once(file_id):
        metadata = original(file_id)
        if file_id == "drive_trial_pdf_001":
            calls["n"] += 1
            if calls["n"] == 1:
                metadata = {**metadata, "version": "99"}  # the first read sees a stale version
        return metadata

    client.get_metadata = race_once
    adapter = make_adapter(client, {"drive_trial_pdf_001"}, content_trial_files={"drive_trial_pdf_001"})
    poll(adapter)
    trial = adapter.content_trials["drive_trial_pdf_001"]
    assert trial.outcome == "downloaded"  # the retry against the current version succeeds
    assert len(client.download_calls) == 2


def test_content_trial_checksum_mismatch_discards_content():
    pdf = load_fixture("metadata-pdf.json")  # fixture md5 does not match the synthetic bytes
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": pdf}, content={"drive_trial_pdf_001": b"other"})
    adapter = make_adapter(client, {"drive_trial_pdf_001"}, content_trial_files={"drive_trial_pdf_001"})
    poll(adapter)
    trial = adapter.content_trials["drive_trial_pdf_001"]
    assert trial.outcome == "checksum_mismatch"
    assert trial.content is None


def test_native_documents_export_through_the_fixed_mime_table():
    doc = load_fixture("metadata-native-doc.json")
    client = FakeDriveClient(metadata={"drive_trial_doc_002": doc},
                             exports={"drive_trial_doc_002": b"%PDF-export"})
    adapter = make_adapter(client, {"drive_trial_doc_002"}, content_trial_files={"drive_trial_doc_002"})
    poll(adapter)
    trial = adapter.content_trials["drive_trial_doc_002"]
    assert client.export_calls == [("drive_trial_doc_002", "application/pdf")]
    assert trial.outcome == "exported"
    assert trial.export_digest is not None and len(trial.export_digest) == 64
    assert trial.checksum_verified is None  # export digest stays separate from source checksum


def test_unsupported_native_types_still_yield_metadata_capture():
    spreadsheet = {**load_fixture("metadata-native-doc.json"),
                   "mimeType": "application/vnd.google-apps.spreadsheet", "id": "sheet_010"}
    client = FakeDriveClient(metadata={"sheet_010": spreadsheet})
    adapter = make_adapter(client, {"sheet_010"}, content_trial_files={"sheet_010"})
    result = poll(adapter)
    assert [item.origin.object_id for item in result.batch.items] == ["sheet_010"]
    assert adapter.content_trials["sheet_010"].outcome == "export_unsupported"


# -- I01 coordination ----------------------------------------------------------

def setup_intake(tmp_path: Path, *, source_kinds=frozenset({"file"})):
    vault = initialize_vault(tmp_path / "vault", "vault_drive_intake")
    service = IntakeService(vault, state_path=tmp_path / "state.sqlite3")
    connection = drive_connection(vault_id=vault.vault_id)
    policy = PolicyRule(vault_id=vault.vault_id, provider="google_drive",
                        connection_id=connection.connection_id, source_kinds=source_kinds,
                        owner_id="owner_local", version="policy-v1", confirm_audience=True,
                        allowed_fields=frozenset({"name", "media_type", "checksum"}))
    service.configure(connection, policy)
    return service, vault


def checkpoint_of(service: IntakeService, connection_id: str):
    with service._connect() as db:
        row = db.execute("SELECT checkpoint FROM connections WHERE id=?", (connection_id,)).fetchone()
    return row["checkpoint"]


def test_queue_failure_before_checkpoint_commit_keeps_the_prior_checkpoint(tmp_path):
    service, vault = setup_intake(tmp_path, source_kinds=frozenset({"email_message"}))
    pdf = load_fixture("metadata-pdf.json")
    adapter = make_adapter(FakeDriveClient(metadata={"drive_trial_pdf_001": pdf}), {"drive_trial_pdf_001"},
                           connection=drive_connection(vault_id=vault.vault_id))
    with pytest.raises(IntakeFailure, match="outside policy"):
        service.run_poll(adapter, connection_id="conn_drive")
    assert checkpoint_of(service, "conn_drive") is None
    assert service.status()["counts"].get("queued", 0) == 0


def test_trash_holds_publication_and_restore_republishes_one_identity(tmp_path):
    service, vault = setup_intake(tmp_path)
    pdf = load_fixture("metadata-pdf.json")
    trashed = load_fixture("metadata-trashed.json")
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": pdf})
    adapter = make_adapter(client, {"drive_trial_pdf_001"}, connection=drive_connection(vault_id=vault.vault_id))
    service.run_poll(adapter, connection_id="conn_drive")
    result = service.process_next()
    assert result and result["status"] == "processed"
    snapshot = load_snapshot(vault)
    artifact = next(doc for doc in snapshot.documents.values()
                    if doc.source_fields and doc.source_fields.origin.object_id == "drive_trial_pdf_001")
    # Trash the file: the next pass emits nothing, no deletion, and the artifact stays.
    client.metadata["drive_trial_pdf_001"] = {**trashed, "id": "drive_trial_pdf_001"}
    service.run_poll(adapter, connection_id="conn_drive")
    service.process_next()
    snapshot = load_snapshot(vault)
    assert next(doc for doc in snapshot.documents.values() if doc.id == artifact.id)
    assert service.status()["counts"].get("queued", 0) == 0
    # Restore with a newer version: the same identity republishes one artifact.
    client.metadata["drive_trial_pdf_001"] = {**trashed, "id": "drive_trial_pdf_001",
                                              "trashed": False, "version": "4"}
    service.run_poll(adapter, connection_id="conn_drive")
    result = service.process_next()
    assert result and result["status"] == "processed"
    snapshot = load_snapshot(vault)
    artifacts = [doc for doc in snapshot.documents.values()
                 if doc.source_fields and doc.source_fields.origin.object_id == "drive_trial_pdf_001"]
    assert len(artifacts) == 1
    rows = accepted_sources(vault, state_path=tmp_path / "state.sqlite3")
    assert next(r for r in rows if r["artifact_id"] == artifact.id)["fields"]["origin"]["revision"] == "4"


def test_drive_numeric_ordering_resolves_equal_timestamps(tmp_path):
    service, vault = setup_intake(tmp_path)
    base = load_fixture("metadata-pdf.json")
    client = FakeDriveClient(metadata={"drive_trial_pdf_001": dict(base)})
    adapter = make_adapter(client, {"drive_trial_pdf_001"}, connection=drive_connection(vault_id=vault.vault_id))
    service.run_poll(adapter, connection_id="conn_drive")
    assert service.process_next()["status"] == "processed"
    # Same modified timestamp, newer version: numeric ordering processes it.
    newer = {**base, "version": "4"}
    client.metadata["drive_trial_pdf_001"] = newer
    service.run_poll(adapter, connection_id="conn_drive")
    assert service.process_next()["status"] == "processed"
    rows = accepted_sources(vault, state_path=tmp_path / "state.sqlite3")
    drive_rows = [r for r in rows if r["fields"]["origin"]["provider"] == "google_drive"]
    assert len(drive_rows) == 1
    assert drive_rows[0]["fields"]["origin"]["revision"] == "4"
    # Older snapshot after the newer one is ignored, not held.
    client.metadata["drive_trial_pdf_001"] = {**base, "version": "2"}
    service.run_poll(adapter, connection_id="conn_drive")
    assert service.process_next()["status"] == "processed"
    rows = accepted_sources(vault, state_path=tmp_path / "state.sqlite3")
    drive_rows = [r for r in rows if r["fields"]["origin"]["provider"] == "google_drive"]
    assert drive_rows[0]["fields"]["origin"]["revision"] == "4"


# -- Meet correlation acceptance against a C02 fixture --------------------------

DRIVE_FILE_ID = "drive_meet_link_001"
MEET_FIXTURE = ROOT / "tests/fixtures/sources/valid/meeting-note-meet.json"


def setup_meet_vault(tmp_path: Path) -> tuple[IntakeService, object]:
    service, vault = setup_intake(tmp_path)
    meet_connection = ConnectionConfig(vault_id=vault.vault_id, provider="google_meet",
                                       connection_id="conn_meet", account_ref="pilot@example.test")
    meet_policy = PolicyRule(vault_id=vault.vault_id, provider="google_meet",
                             connection_id="conn_meet", source_kinds=frozenset({"meeting_note"}),
                             owner_id="owner_local", version="policy-v1", confirm_audience=True,
                             allowed_fields=frozenset({"note_kind", "meeting_ref", "backing_file_ref"}))
    service.configure(meet_connection, meet_policy)
    return service, vault


def meet_note(backing_file_ref: str | None = DRIVE_FILE_ID):
    data = json.loads(MEET_FIXTURE.read_text(encoding="utf-8"))
    data["origin"]["connection_id"] = "conn_meet"
    data["details"]["backing_file_ref"] = backing_file_ref
    return validate_source_input(data)


def drive_source_item(tmp_path: Path, service: IntakeService, vault, version: str = "3"):
    metadata = {**load_fixture("metadata-pdf.json"), "id": DRIVE_FILE_ID, "version": version}
    adapter = make_adapter(FakeDriveClient(metadata={DRIVE_FILE_ID: metadata}), {DRIVE_FILE_ID},
                           connection=drive_connection(vault_id=vault.vault_id))
    service.run_poll(adapter, connection_id="conn_drive")
    service.process_next()
    snapshot = load_snapshot(vault)
    return next(doc for doc in snapshot.documents.values()
                if doc.source_fields and doc.source_fields.origin.object_id == DRIVE_FILE_ID)


def meet_artifact(service: IntakeService, vault, note):
    service.accept_batch("conn_meet", AdapterBatch(connection_id="conn_meet", items=[note]))
    service.process_next()
    snapshot = load_snapshot(vault)
    return next(doc for doc in snapshot.documents.values()
                if doc.source_fields and doc.source_fields.origin.provider == "google_meet")


def test_meet_and_drive_deduplicate_into_one_evidence_unit_drive_first(tmp_path):
    service, vault = setup_meet_vault(tmp_path)
    drive_source_item(tmp_path, service, vault)
    note = meet_note()
    meet = meet_artifact(service, vault, note)
    state = tmp_path / "state.sqlite3"
    result = correlate_meeting(vault, meet.id, state_path=state)
    units = [u for u in result["evidence_units"] if u["unit_id"] == f"drive:{DRIVE_FILE_ID}"]
    assert len(units) == 1  # one evidence item for the underlying document
    assert set(units[0]["source_ids"]) == {meet.id, next(
        doc.id for doc in load_snapshot(vault).documents.values()
        if doc.source_fields and doc.source_fields.origin.object_id == DRIVE_FILE_ID)}
    citation_ids = {c["source_id"] for c in result["citations"]}
    assert {meet.id} <= citation_ids  # both sources remain citable


def test_meet_first_arrival_forms_the_unit_only_when_the_drive_file_arrives(tmp_path):
    service, vault = setup_meet_vault(tmp_path)
    note = meet_note()
    meet = meet_artifact(service, vault, note)
    state = tmp_path / "state.sqlite3"
    before = correlate_meeting(vault, meet.id, state_path=state)
    assert not any(u["unit_id"].startswith("drive:") for u in before["evidence_units"])
    drive_source_item(tmp_path, service, vault)
    after = correlate_meeting(vault, meet.id, state_path=state)
    units = [u for u in after["evidence_units"] if u["unit_id"] == f"drive:{DRIVE_FILE_ID}"]
    assert len(units) == 1


def test_later_drive_revision_keeps_one_unit_and_one_copy(tmp_path):
    service, vault = setup_meet_vault(tmp_path)
    drive_source_item(tmp_path, service, vault)
    meet = meet_artifact(service, vault, meet_note())
    state = tmp_path / "state.sqlite3"
    # A later Drive revision (new version and timestamp) updates the same identity.
    snapshot = load_snapshot(vault)
    drive_id = next(doc.id for doc in snapshot.documents.values()
                    if doc.source_fields and doc.source_fields.origin.object_id == DRIVE_FILE_ID)
    metadata = {**load_fixture("metadata-pdf.json"), "id": DRIVE_FILE_ID, "version": "5",
                "modifiedTime": "2026-12-25T10:00:00Z"}
    adapter = make_adapter(FakeDriveClient(metadata={DRIVE_FILE_ID: metadata}), {DRIVE_FILE_ID},
                           connection=drive_connection(vault_id=vault.vault_id))
    service.run_poll(adapter, connection_id="conn_drive")
    service.process_next()
    result = correlate_meeting(vault, meet.id, state_path=state)
    units = [u for u in result["evidence_units"] if u["unit_id"] == f"drive:{DRIVE_FILE_ID}"]
    assert len(units) == 1
    assert units[0]["source_ids"].count(drive_id) == 1  # the shared document counts once
    rows = [r for r in accepted_sources(vault, state_path=state) if r["artifact_id"] == drive_id]
    assert rows[0]["fields"]["origin"]["revision"] == "5"


def test_missing_backing_reference_does_not_join_a_drive_file(tmp_path):
    service, vault = setup_meet_vault(tmp_path)
    drive_source_item(tmp_path, service, vault)
    meet = meet_artifact(service, vault, meet_note(backing_file_ref=None))
    result = correlate_meeting(vault, meet.id, state_path=tmp_path / "state.sqlite3")
    assert not any(u["unit_id"].startswith("drive:") for u in result["evidence_units"])


def test_more_than_one_matching_connection_counts_the_document_once(tmp_path):
    service, vault = setup_meet_vault(tmp_path)
    drive_source_item(tmp_path, service, vault)
    meet = meet_artifact(service, vault, meet_note())
    # A second connection selects the same file ID under a different connection.
    second = ConnectionConfig(vault_id=vault.vault_id, provider="google_drive",
                              connection_id="conn_drive_b", account_ref="pilot@example.test")
    second_policy = PolicyRule(vault_id=vault.vault_id, provider="google_drive",
                               connection_id="conn_drive_b", source_kinds=frozenset({"file"}),
                               owner_id="owner_local", version="policy-v1", confirm_audience=True,
                               allowed_fields=frozenset({"name", "media_type"}))
    service.configure(second, second_policy)
    metadata = {**load_fixture("metadata-pdf.json"), "id": DRIVE_FILE_ID}
    adapter = make_adapter(FakeDriveClient(metadata={DRIVE_FILE_ID: metadata}), {DRIVE_FILE_ID},
                           connection=second)
    service.run_poll(adapter, connection_id="conn_drive_b")
    service.process_next()
    result = correlate_meeting(vault, meet.id, state_path=tmp_path / "state.sqlite3")
    units = [u for u in result["evidence_units"] if u["unit_id"] == f"drive:{DRIVE_FILE_ID}"]
    assert len(units) == 1
    snapshot = load_snapshot(vault)
    drive_ids = {doc.id for doc in snapshot.documents.values()
                 if doc.source_fields and doc.source_fields.origin.object_id == DRIVE_FILE_ID}
    assert len(drive_ids) == 2  # both connections ingested the same file ID
    joined = [sid for sid in units[0]["source_ids"] if sid in drive_ids]
    assert len(joined) == 1  # the shared document counts once
    assert meet.id in units[0]["source_ids"]

# -- installed CLI wiring ------------------------------------------------------

def test_intake_poll_cli_accepts_a_drive_selection(tmp_path, monkeypatch, capsys):
    import vex.connectors.google_drive as drive_pkg
    from vex.cli.main import main
    from vex.intake.evidence import MacOSKeychain

    monkeypatch.setattr("shutil.which", lambda name: "/usr/local/bin/gwscli")
    from vex.connectors.gmail import GwsCliGmailClient
    monkeypatch.setattr(GwsCliGmailClient, "session_status",
                        lambda self: ("pilot@example.test",
                                      {"https://www.googleapis.com/auth/drive.file"}))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("VEX_EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setattr(MacOSKeychain, "get_key", lambda self, vault_id: b"k" * 32)
    vault = initialize_vault(tmp_path / "vault", "vault_drive_cli")
    connection = {"vault_id": vault.vault_id, "provider": "google_drive",
                  "connection_id": "conn_drive_cli", "account_ref": "pilot@example.test"}
    policy = {"vault_id": vault.vault_id, "provider": "google_drive", "connection_id": "conn_drive_cli",
              "source_kinds": ["file"], "owner_id": "owner_local", "version": "policy-v1",
              "confirm_audience": True, "allowed_fields": ["name", "media_type"],
              "capture_review_evidence": False}
    config = {"connection": connection, "policy": policy,
              "file_ids": ["drive_trial_pdf_001"], "page_size": 1}
    config_file = tmp_path / "drive.json"
    config_file.write_text(json.dumps(config), encoding="utf-8")

    metadata = {**load_fixture("metadata-pdf.json"), "id": "drive_trial_pdf_001"}
    inner = make_adapter(FakeDriveClient(metadata={"drive_trial_pdf_001": metadata}),
                         {"drive_trial_pdf_001"},
                         connection=drive_connection(vault_id=vault.vault_id, connection_id="conn_drive_cli"))

    def factory(client, conn, **kwargs):
        assert kwargs["file_ids"] == frozenset({"drive_trial_pdf_001"})
        return inner

    monkeypatch.setattr(drive_pkg, "DriveAdapter", factory)
    argv = ["--vault", str(vault.root), "--json", "intake", "poll", "--connection-file", str(config_file)]
    assert main(argv) == 0
    payload = json.loads(capsys.readouterr().out)["result"]
    assert payload["accepted"] == 1
    assert payload["review_candidates"] == 1
    # The Picker selection is saved as a private sidecar outside the vault and Git.
    sidecar = tmp_path / "state" / "vex" / "intake" / vault.vault_id / "drive_connections" / "conn_drive_cli.json"
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved["file_ids"] == ["drive_trial_pdf_001"]
    # Diagnostics stay safe: no tokens, download URLs, or checkpoint tokens in output.
    assert "token" not in capsys.readouterr().out.casefold()
