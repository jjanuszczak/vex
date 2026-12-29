"""Fixed read-only transport for the pinned Google Workspace CLI Drive surface.

Qualified against ``gwscli`` 1.0.6.1026726559 (live, 2026-12-29): the CLI
exposes ``drive get_file_metadata`` (id, title, mimeType, trashed,
modifiedTime, etag, fileSize, viewUrl, capabilities) and
``drive download_file_content`` with ``--exportMimeType`` for native export.
The metadata read does **not** return the Drive ``version`` field, so this
transport cannot satisfy revision-polling mode; it runs in current-state mode
and ambiguous updates hold in review. Arguments are fixed here: the worker
cannot reach a mutation, discovery, sharing, or general-shell action. Content
downloads land in a disposable private directory and are cleaned up on success
and failure. Provider output and error bodies stay in memory.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from .client import EXPORT_MIME_TABLE, AuthorizationError, DriveClientError, FileUnavailableError, RetryableError

PINNED_GWSCLI_VERSION = "1.0.6.1026726559"
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
MAX_CONTENT_BYTES = 10 * 1024 * 1024
_STATUS_PATTERN = re.compile(r"\(status\s*(\d{3})\)")


class GwsCliDriveClient:
    """Read Picker-selected Drive files through fixed gwscli actions only."""

    supports_versioned_polling = False

    def __init__(self, binary: str | None = None, *, timeout: float = 30.0,
                 runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
                 expected_version: str = PINNED_GWSCLI_VERSION):
        resolved = binary or shutil.which("gwscli")
        if not resolved:
            raise ValueError("gwscli executable was not found")
        self.binary = resolved
        self.timeout = timeout
        self.runner = runner or subprocess.run
        self.expected_version = expected_version

    def get_metadata(self, file_id: str) -> dict[str, Any]:
        if not file_id:
            raise DriveClientError("invalid_file_id")
        data = self._run(["drive", "get_file_metadata", "--fileId", file_id])
        if data.get("id") != file_id:
            raise DriveClientError("identity_mismatch")
        return self._normalize_metadata(data)

    def download_blob(self, file_id: str) -> bytes:
        return self._fetch_content(file_id, export_mime_type=None)

    def export_document(self, file_id: str, mime_type: str) -> bytes:
        if mime_type not in set(EXPORT_MIME_TABLE.values()):
            raise DriveClientError("export_mime_not_approved")
        return self._fetch_content(file_id, export_mime_type=mime_type)

    def _fetch_content(self, file_id: str, *, export_mime_type: str | None) -> bytes:
        if not file_id:
            raise DriveClientError("invalid_file_id")
        with tempfile.TemporaryDirectory(prefix="vex-drive-") as workdir:
            destination = Path(workdir) / "content.bin"
            args = ["drive", "download_file_content", "--fileId", file_id,
                    "-o", str(destination)]
            if export_mime_type:
                args.extend(["--exportMimeType", export_mime_type])
            data = self._run(args)
            file_path = data.get("filePath")
            if not isinstance(file_path, str) or not file_path:
                raise DriveClientError("download_path_missing")
            resolved = Path(file_path).resolve()
            if resolved.parent != Path(workdir).resolve():
                raise DriveClientError("download_path_outside_workdir")
            try:
                content = resolved.read_bytes()
            except OSError as exc:
                raise DriveClientError("download_file_unreadable") from exc
        if len(content) > MAX_CONTENT_BYTES:
            raise DriveClientError("content_too_large")
        return content

    @staticmethod
    def _normalize_metadata(data: dict[str, Any]) -> dict[str, Any]:
        """Project the CLI response onto the Drive API v3 metadata shape.

        The pinned CLI reports ``title``/``fileSize``/``viewUrl`` and omits
        ``version`` and checksums; absent fields stay absent rather than guessed.
        """
        size = data.get("fileSize")
        capabilities = data.get("capabilities")
        return {
            "id": data.get("id"),
            "name": data.get("title") or data.get("name"),
            "mimeType": data.get("mimeType"),
            "trashed": data.get("trashed"),
            "modifiedTime": data.get("modifiedTime"),
            "version": None,  # the pinned CLI metadata read does not expose Drive version
            "size": int(size) if isinstance(size, (int, str)) and str(size).isdigit() else None,
            "md5Checksum": None,
            "sha256Checksum": None,
            "webViewLink": data.get("viewUrl"),
            "capabilities": {"canDownload": isinstance(capabilities, dict) and capabilities.get("canDownload")},
            "etag": data.get("etag"),
        }

    def _run(self, args: list[str]) -> dict[str, Any]:
        argv = [self.binary, *args]
        try:
            result = self.runner(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                 text=True, timeout=self.timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RetryableError("timeout") from exc
        except OSError as exc:
            raise DriveClientError("process_unavailable") from exc
        if len(result.stdout.encode("utf-8")) > MAX_OUTPUT_BYTES:
            raise DriveClientError("response_too_large")
        try:
            payload = json.loads(result.stdout)
        except (json.JSONDecodeError, TypeError) as exc:
            # CLI transport errors print "(status NNN)" on stderr with a nonzero exit.
            if result.returncode:
                _raise_status_from_text(result.stderr, result.returncode)
            raise DriveClientError("response_not_json") from exc
        if not isinstance(payload, dict):
            raise DriveClientError("response_not_object")
        if payload.get("isError") is True:
            _raise_envelope_error(payload)
        if result.returncode:
            _raise_status_from_text(result.stderr or result.stdout, result.returncode)
        return payload


def _raise_envelope_error(payload: dict[str, Any]) -> None:
    text = " ".join(
        block["text"] for block in payload.get("content", [])
        if isinstance(block, dict) and isinstance(block.get("text"), str)
    )
    _classify_text(text)


def _raise_status_from_text(text: str, returncode: int) -> None:
    match = _STATUS_PATTERN.search(text or "")
    if match:
        _classify_status(int(match.group(1)), text)
        return
    lowered = (text or "").casefold()
    if any(word in lowered for word in ("confirmation required", "approval_choice")):
        raise DriveClientError("interactive_confirmation_required")
    if any(word in lowered for word in ("rate limit", "quota", "temporarily unavailable", "timeout")):
        raise RetryableError("provider_unavailable")
    if any(word in lowered for word in ("unauthorized", "unauthenticated", "insufficient scope",
                                        "failed to obtain token", "run gwscli auth login", "revoked")):
        raise AuthorizationError("authorization_denied")
    if returncode:
        raise DriveClientError("command_failed")
    raise DriveClientError("provider_error")


def _classify_status(status: int, text: str) -> None:
    if status == 401:
        raise AuthorizationError("authorization_denied")
    if status == 403:
        lowered = (text or "").casefold()
        if any(word in lowered for word in ("quota", "rate limit", "userratelimitexceeded")):
            raise RetryableError("quota_exceeded")
        raise FileUnavailableError("permission_denied")
    if status == 404:
        raise FileUnavailableError("not_found")
    if status == 429 or status >= 500:
        raise RetryableError("provider_unavailable")
    raise DriveClientError("provider_error")


def _classify_text(text: str) -> None:
    lowered = (text or "").casefold()
    if "item not found" in lowered or "not found" in lowered:
        raise FileUnavailableError("not_found")
    if any(word in lowered for word in ("quota", "rate limit", "temporarily unavailable", "timeout")):
        raise RetryableError("provider_unavailable")
    if any(word in lowered for word in ("unauthorized", "unauthenticated", "insufficient scope",
                                        "failed to obtain", "revoked", "token")):
        raise AuthorizationError("authorization_denied")
    if "permission" in lowered or "forbidden" in lowered:
        raise FileUnavailableError("permission_denied")
    raise DriveClientError("provider_error")