"""Gated content trial for individually approved files.

The trial runs only per approved file and only after its destination, byte
limit, and handling are approved. It checks ``canDownload`` and the declared
size, enforces a local 10 MiB ceiling before and during transfer, fetches
metadata before and after reading bytes, discards and retries once on a
version mismatch, and verifies an available blob checksum. The export digest
stays separate from the source revision and MIME. Bytes live in memory only;
durable raw-evidence storage stays disabled until F04 controls exist.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from .client import EXPORT_MIME_TABLE, MAX_CONTENT_BYTES, DriveClientError, FileUnavailableError

#: Sanitized outcome codes; never include content, URLs, or tokens.
OUTCOME_DOWNLOADED = "downloaded"
OUTCOME_EXPORTED = "exported"
OUTCOME_SIZE_EXCEEDED = "size_exceeded"
OUTCOME_DOWNLOAD_NOT_ALLOWED = "download_not_allowed"
OUTCOME_VERSION_RACE = "version_race"
OUTCOME_CHECKSUM_MISMATCH = "checksum_mismatch"
OUTCOME_CONTENT_TOO_LARGE = "content_too_large"
OUTCOME_EXPORT_UNSUPPORTED = "export_unsupported"
OUTCOME_FILE_UNAVAILABLE = "file_unavailable"


@dataclass(frozen=True)
class ContentTrialResult:
    file_id: str
    outcome: str
    content: bytes | None = None
    export_digest: str | None = None  # sha256 of exported bytes; distinct from source revision
    checksum_verified: bool | None = None


def run_content_trial(client, file_id: str, metadata: dict[str, Any], *,
                      max_bytes: int = MAX_CONTENT_BYTES, attempts: int = 2) -> ContentTrialResult:
    capabilities = metadata.get("capabilities")
    can_download = capabilities.get("canDownload") if isinstance(capabilities, dict) else None
    size = metadata.get("size")
    if isinstance(size, str) and size.isdigit():
        size = int(size)
    if not isinstance(size, int):
        size = None
    if can_download is False:
        return ContentTrialResult(file_id, OUTCOME_DOWNLOAD_NOT_ALLOWED)
    if size is not None and size > max_bytes:
        return ContentTrialResult(file_id, OUTCOME_SIZE_EXCEEDED)
    mime_type = metadata.get("mimeType")
    if isinstance(mime_type, str) and mime_type.startswith("application/vnd.google-apps."):
        target = EXPORT_MIME_TABLE.get(mime_type)
        if target is None:
            return ContentTrialResult(file_id, OUTCOME_EXPORT_UNSUPPORTED)
        return _attempt_content(client, file_id, metadata, target, export=True,
                                max_bytes=max_bytes, attempts=attempts)
    return _attempt_content(client, file_id, metadata, None, export=False,
                            max_bytes=max_bytes, attempts=attempts)


def _attempt_content(client, file_id: str, metadata: dict[str, Any], export_mime: str | None, *,
                     max_bytes: int, attempts: int, export: bool) -> ContentTrialResult:
    before = metadata
    for attempt in range(attempts):
        try:
            if export:
                data = client.export_document(file_id, export_mime)
            else:
                data = client.download_blob(file_id)
        except FileUnavailableError:
            return ContentTrialResult(file_id, OUTCOME_FILE_UNAVAILABLE)
        except DriveClientError as exc:
            if exc.code == "content_too_large":
                return ContentTrialResult(file_id, OUTCOME_CONTENT_TOO_LARGE)
            raise
        if len(data) > max_bytes:
            return ContentTrialResult(file_id, OUTCOME_CONTENT_TOO_LARGE)  # discard
        after = client.get_metadata(file_id)
        if _revision_key(before) != _revision_key(after):
            before = after  # discard and retry against the current version
            continue
        return _finalize(file_id, data, before, export=export)
    return ContentTrialResult(file_id, OUTCOME_VERSION_RACE)  # content discarded


def _revision_key(metadata: dict[str, Any]) -> tuple[Any, ...]:
    return (metadata.get("version"), metadata.get("modifiedTime"), metadata.get("etag"))


def _finalize(file_id: str, data: bytes, before: dict[str, Any], *, export: bool) -> ContentTrialResult:
    checksum_verified: bool | None = None
    if not export:
        md5 = before.get("md5Checksum")
        if isinstance(md5, str) and md5:
            checksum_verified = hashlib.md5(data).hexdigest() == md5
            if not checksum_verified:
                return ContentTrialResult(file_id, OUTCOME_CHECKSUM_MISMATCH, checksum_verified=False)
    digest = hashlib.sha256(data).hexdigest() if export else None
    outcome = OUTCOME_EXPORTED if export else OUTCOME_DOWNLOADED
    return ContentTrialResult(file_id, outcome, content=data, export_digest=digest,
                              checksum_verified=checksum_verified)