"""Exact Google Drive link parsing and metadata-only link review."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit
from typing import Callable

from vex.source_contract import ConnectionConfig
from vex.source_contract.models import FileInput

from .adapter import DriveProtocolError
from .client import AuthorizationError, DriveClient
from .mapper import map_file_metadata

_HOSTS = {"docs.google.com", "drive.google.com"}
_FILE_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")
_PATH_ID = re.compile(r"^/(?:document|file)/d/([A-Za-z0-9_-]+)(?:/.*)?$")
_BENIGN_QUERY_KEYS = {"usp", "drive_link"}
DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
SessionStatus = Callable[[], tuple[str | None, set[str]]]


def authorize_drive_link(connection: ConnectionConfig, session_status: SessionStatus) -> None:
    if connection.provider != "google_drive" or not connection.account_ref:
        raise AuthorizationError("account_binding_changed")
    try:
        account, grants = session_status()
    except Exception as exc:
        raise AuthorizationError("authorization_denied") from exc
    if not account or account.casefold() != connection.account_ref.casefold():
        raise AuthorizationError("account_binding_changed")
    if DRIVE_FILE_SCOPE not in grants:
        raise AuthorizationError("drive_file_scope_missing")


def parse_drive_file_url(url: str) -> str:
    """Extract one exact file ID from an approved HTTPS Drive/Docs URL.

    Resource keys and other access parameters are rejected. The ID is only an
    identity hint; a metadata read determines whether the session can access it.
    """
    if not isinstance(url, str) or not url.strip():
        raise DriveProtocolError("invalid_drive_link")
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError as exc:
        raise DriveProtocolError("invalid_drive_link") from exc
    if (
        parsed.scheme != "https"
        or parsed.hostname not in _HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        raise DriveProtocolError("invalid_drive_link")

    query = parse_qs(parsed.query, keep_blank_values=True)
    match = _PATH_ID.fullmatch(parsed.path)
    if match:
        if any(key not in _BENIGN_QUERY_KEYS for key in query):
            raise DriveProtocolError("unsupported_drive_link_parameters")
        file_id = match.group(1)
    elif parsed.path == "/open":
        if any(key not in _BENIGN_QUERY_KEYS | {"id"} for key in query):
            raise DriveProtocolError("unsupported_drive_link_parameters")
        ids = query.get("id", [])
        if len(ids) != 1:
            raise DriveProtocolError("invalid_drive_link")
        file_id = ids[0]
    else:
        raise DriveProtocolError("invalid_drive_link")
    if not _FILE_ID.fullmatch(file_id):
        raise DriveProtocolError("invalid_drive_link")
    return file_id


def read_drive_link(
    client: DriveClient,
    url: str,
    *,
    connection: ConnectionConfig,
    session_status: SessionStatus,
    clock=None,
) -> FileInput:
    """Read and normalize one exact link without queueing or publishing it."""
    file_id = parse_drive_file_url(url)
    authorize_drive_link(connection, session_status)
    metadata = client.get_metadata(file_id)
    if metadata.get("id") != file_id:
        raise DriveProtocolError("identity_mismatch")
    return map_file_metadata(
        metadata,
        connection_id=connection.connection_id,
        require_version=bool(getattr(client, "supports_versioned_polling", False)),
        clock=clock or (lambda: datetime.now(UTC)),
        publish_urls=False,
    )
