"""Drive API v3 baseline transport for Picker-selected files.

Reads by ID with ``files.get`` and the C03 field mask, blob download with
``files.get?alt=media``, and native export with ``files.export`` against the
fixed MIME table. The transport issues only GET and export-POST calls, so the
read boundary holds even though ``drive.file`` grants more. The token provider
is injected; tokens, download URLs, and provider error bodies stay in memory.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from .client import EXPORT_MIME_TABLE, AuthorizationError, DriveClientError, FileUnavailableError, RetryableError

API_BASE = "https://www.googleapis.com/drive/v3"
FIELD_MASK = (
    "id,name,mimeType,version,modifiedTime,trashed,driveId,parents,"
    "size,md5Checksum,sha256Checksum,webViewLink,capabilities(canDownload)"
)
MAX_OUTPUT_BYTES = 12 * 1024 * 1024  # 10 MiB ceiling plus protocol overhead
_QUOTA_MARKERS = ("userratelimitexceeded", "ratelimitexceeded", "quota")


class DriveApiV3Client:
    """Drive API v3 read-only client with an injectable HTTP transport."""

    supports_versioned_polling = True

    def __init__(self, *, token_provider: Callable[[], str],
                 transport: Callable[..., tuple[int, bytes]] | None = None,
                 max_output_bytes: int = MAX_OUTPUT_BYTES):
        if max_output_bytes < 1024:
            raise ValueError("max_output_bytes must be at least 1024")
        self.token_provider = token_provider
        self.transport = transport or _urllib_transport
        self.max_output_bytes = max_output_bytes

    def get_metadata(self, file_id: str) -> dict[str, Any]:
        if not file_id:
            raise DriveClientError("invalid_file_id")
        body = self._request("GET", f"/files/{urllib.parse.quote(file_id)}",
                             {"fields": FIELD_MASK, "supportsAllDrives": "true"})
        if not isinstance(body, dict):
            raise DriveClientError("metadata_not_object")
        if body.get("id") != file_id:
            raise DriveClientError("identity_mismatch")
        return body

    def download_blob(self, file_id: str) -> bytes:
        if not file_id:
            raise DriveClientError("invalid_file_id")
        data = self._request("GET", f"/files/{urllib.parse.quote(file_id)}/",
                             {"alt": "media", "supportsAllDrives": "true"}, raw=True)
        if not isinstance(data, bytes):
            raise DriveClientError("download_not_bytes")
        return data

    def export_document(self, file_id: str, mime_type: str) -> bytes:
        if not file_id:
            raise DriveClientError("invalid_file_id")
        if mime_type not in set(EXPORT_MIME_TABLE.values()):
            raise DriveClientError("export_mime_not_approved")
        data = self._request("POST", f"/files/{urllib.parse.quote(file_id)}/export",
                             {"mimeType": mime_type, "supportsAllDrives": "true"}, raw=True)
        if not isinstance(data, bytes):
            raise DriveClientError("export_not_bytes")
        return data

    def _request(self, method: str, path: str, params: dict[str, str], *,
                 raw: bool = False) -> Any:
        url = API_BASE + path
        query = urllib.parse.urlencode(sorted(params.items()))
        token = self.token_provider()
        status, body = self.transport(method, f"{url}?{query}", token=token, params=None, body=None)
        if len(body) > self.max_output_bytes:
            raise DriveClientError("response_too_large")
        if status == 200:
            return body if raw else _parse_json(body)
        self._raise_status(status, body)

    @staticmethod
    def _raise_status(status: int, body: bytes) -> None:
        text = body.decode("utf-8", errors="replace").casefold()
        if status == 401:
            raise AuthorizationError("authorization_denied")
        if status == 403:
            if any(marker in text for marker in _QUOTA_MARKERS):
                raise RetryableError("quota_exceeded")
            raise FileUnavailableError("permission_denied")
        if status == 404:
            raise FileUnavailableError("not_found")
        if status == 429 or status >= 500:
            raise RetryableError("provider_unavailable")
        raise DriveClientError("provider_error")


def _parse_json(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise DriveClientError("response_not_json") from exc


def _urllib_transport(method: str, url: str, *, token: str,
                      params: dict[str, str] | None, body: bytes | None) -> tuple[int, bytes]:
    """Default transport; tests inject their own to assert call shapes."""
    request = urllib.request.Request(url, method=method, data=body)
    request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except urllib.error.URLError as exc:
        raise RetryableError("transport_unavailable") from exc