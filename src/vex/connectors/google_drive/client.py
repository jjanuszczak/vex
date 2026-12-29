"""Injected, read-only Google Drive client boundary.

C03 admits only Picker-selected file IDs and three fixed reads: metadata,
blob download, and native-document export. ``drive.file`` permits operations
beyond reads on granted files, so the read boundary is enforced here and in
each transport: no update, trash, delete, share, or discovery method is
exposed. Provider output and error bodies stay in memory and are never
included in raised diagnostics.
"""

from __future__ import annotations

from typing import Any, Protocol

# Local ceiling for the approved content trial. Drive export is limited to
# 10 MB by the provider; the trial never asks for more and discards beyond it.
MAX_CONTENT_BYTES = 10 * 1024 * 1024

# Fixed export table: only these native MIME types may be exported, and only
# to these approved targets. Add types only with an approved format and fixture.
EXPORT_MIME_TABLE: dict[str, str] = {
    "application/vnd.google-apps.document": "application/pdf",
}


class DriveClientError(Exception):
    """Base error for a sanitized Drive read failure."""

    def __init__(self, code: str, message: str = "Drive read failed"):
        super().__init__(code if message == "Drive read failed" else message)
        self.code = code


class RetryableError(DriveClientError):
    """Temporary provider, transport, quota, or 5xx failure."""


class AuthorizationError(DriveClientError):
    """Connection-level authorization failure (revoked OAuth or missing scope)."""


class FileUnavailableError(DriveClientError):
    """One selected file is unavailable: 404 not found or 403 permission denied.

    Quota and connection-auth failures are distinguished before raising; this
    error never covers them. A lost permission cannot establish upstream deletion.
    """


class DriveClient(Protocol):
    """Narrow read boundary for Picker-selected files.

    ``supports_versioned_polling`` documents whether the transport returns the
    Drive ``version`` field. Revision polling requires it; a transport without
    it runs in current-state mode where ambiguous updates hold in review.
    """

    supports_versioned_polling: bool

    def get_metadata(self, file_id: str) -> dict[str, Any]: ...

    def download_blob(self, file_id: str) -> bytes: ...

    def export_document(self, file_id: str, mime_type: str) -> bytes: ...