"""Map Drive file metadata onto the shared F03 ``file`` source contract.

Drive ``version`` becomes ``origin.revision`` as a decimal string; aware UTC
``modifiedTime`` becomes ``origin.source_updated_at`` when present. Checksums
carry their algorithm prefix and appear only when the algorithm and input are
known. The view URL is withheld by default; when publication is approved it
must be a recognized HTTPS Google Drive or Docs URL for the selected ID with
no resource keys or other access parameters.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

from vex.source_contract import Origin
from vex.source_contract.models import FileDetails, FileInput

from .client import MAX_CONTENT_BYTES  # noqa: F401  (re-exported for adapters)

_DRIVE_VIEW_HOSTS = {"drive.google.com", "docs.google.com"}
# Only benign, non-access parameters survive; resource keys and grants are withheld.
_ALLOWED_URL_PARAMS = {"usp"}


class MalformedMetadata(ValueError):
    """Provider metadata cannot satisfy the source contract."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def map_file_metadata(metadata: dict[str, Any], *, connection_id: str,
                      require_version: bool, clock, publish_urls: bool = False) -> FileInput:
    file_id = metadata.get("id")
    if not isinstance(file_id, str) or not file_id:
        raise MalformedMetadata("file_id_missing")
    name = metadata.get("name")
    if not isinstance(name, str) or not name.strip():
        raise MalformedMetadata("name_missing")
    mime_type = metadata.get("mimeType")
    if not isinstance(mime_type, str) or not mime_type:
        raise MalformedMetadata("mime_type_missing")
    version = metadata.get("version")
    revision = _revision(version, metadata.get("etag"), require_version)
    updated_at = _updated_at(metadata.get("modifiedTime"))
    try:
        details = FileDetails(
            name=name,
            media_type=mime_type,
            container_ref=None,  # folder selection is outside the trial
            checksum=_checksum(metadata),
        )
    except ValueError as exc:
        raise MalformedMetadata("details_invalid") from exc
    url = approved_view_url(metadata.get("webViewLink"), file_id) if publish_urls else None
    return FileInput(
        intake_version=1,
        operation="upsert",
        source_kind="file",
        origin=Origin(provider="google_drive", connection_id=connection_id,
                      object_kind="file", object_id=file_id,
                      revision=revision, source_updated_at=updated_at, url=url),
        captured_at=clock(),
        details=details,
    )


def _revision(version: Any, etag: Any, require_version: bool) -> str | None:
    """Drive version is monotonic per file; map it to a decimal string.

    A transport without version support falls back to the opaque metadata etag
    so current-state mode still carries a revision; ordering then relies on
    timestamps and ambiguous updates hold in review.
    """
    if version is not None:
        text = str(version)
        if text.isdigit():
            return text
        raise MalformedMetadata("version_not_numeric")
    if require_version:
        raise MalformedMetadata("version_missing")
    if isinstance(etag, str) and etag:
        return etag
    return None


def _updated_at(value: Any) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise MalformedMetadata("modified_time_invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MalformedMetadata("modified_time_invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise MalformedMetadata("modified_time_naive")
    return parsed.astimezone(UTC)


def _checksum(metadata: dict[str, Any]) -> str | None:
    """Include a checksum only when its algorithm and input are known."""
    sha256 = metadata.get("sha256Checksum")
    if isinstance(sha256, str) and sha256:
        return f"sha256:{sha256}"
    md5 = metadata.get("md5Checksum")
    if isinstance(md5, str) and md5:
        return f"md5:{md5}"
    return None


def approved_view_url(url: Any, file_id: str) -> str | None:
    """Return the view URL only when publication of it is safe for the selected ID."""
    if not isinstance(url, str) or not url:
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme != "https" or parsed.hostname not in _DRIVE_VIEW_HOSTS:
        return None
    if set(parse_qs(parsed.query)) - _ALLOWED_URL_PARAMS:
        return None  # resource keys and other access parameters are withheld
    if f"/d/{file_id}/" not in parsed.path:
        return None
    return url