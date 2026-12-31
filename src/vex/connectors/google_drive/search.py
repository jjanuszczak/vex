"""Explicitly authorized, bounded Drive metadata search for review."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

from vex.source_contract import ConnectionConfig
from vex.source_contract.models import FileInput

from .adapter import DriveProtocolError
from .client import AuthorizationError, DriveClientError
from .gwscli import GwsCliDriveClient
from .mapper import MalformedMetadata, map_file_metadata

SEARCH_SCOPES = frozenset(
    {
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/drive.metadata.readonly",
    }
)
_MAX_QUERY_CHARS = 200
_MAX_PAGE_SIZE = 25


@dataclass(frozen=True)
class DriveSearchAuthorization:
    """Operator-approved search scope and exact connection binding."""

    enabled: bool
    scope: str
    account_ref: str
    vault_id: str
    connection_id: str


@dataclass(frozen=True)
class DriveSearchResult:
    items: tuple[FileInput, ...]
    has_more: bool


class GwsCliDriveSearchClient:
    """Bounded metadata search plus the existing selected-file read boundary."""

    supports_versioned_polling = False

    def __init__(
        self,
        *,
        authorization: DriveSearchAuthorization,
        connection: ConnectionConfig,
        binary: str | None = None,
        client: GwsCliDriveClient | None = None,
        session_status: Callable[[], tuple[str | None, set[str]]] | None = None,
        clock=None,
        timeout: float = 30.0,
    ) -> None:
        self.authorization = authorization
        self.connection = connection
        self._client = client or GwsCliDriveClient(binary, timeout=timeout)
        self._clock = clock or (lambda: datetime.now(UTC))
        if session_status is None:
            binary_path = str(Path(self._client.binary).resolve())
            from vex.connectors.gmail import GwsCliGmailClient

            gmail = GwsCliGmailClient(binary_path=binary_path)
            session_status = gmail.session_status
        self._session_status = session_status

    def authorize(self) -> None:
        """Recheck operator enablement, account binding, and broad-read grant."""
        auth = self.authorization
        connection = self.connection
        if auth.enabled is not True:
            raise AuthorizationError("search_not_authorized")
        if auth.scope not in SEARCH_SCOPES:
            raise AuthorizationError("search_scope_not_approved")
        if (
            auth.vault_id != connection.vault_id
            or auth.connection_id != connection.connection_id
            or not connection.account_ref
            or not auth.account_ref
            or auth.account_ref.casefold() != connection.account_ref.casefold()
        ):
            raise AuthorizationError("search_connection_mismatch")
        try:
            account, grants = self._session_status()
        except Exception as exc:
            raise AuthorizationError("authorization_denied") from exc
        if not account or account.casefold() != connection.account_ref.casefold():
            raise AuthorizationError("account_binding_changed")
        if auth.scope not in grants:
            raise AuthorizationError("search_scope_missing")

    def search(self, query: str, *, page_size: int = 10) -> DriveSearchResult:
        self.authorize()
        if (
            not isinstance(query, str)
            or not query.strip()
            or len(query.strip()) > _MAX_QUERY_CHARS
            or any(ord(char) < 32 for char in query)
        ):
            raise DriveClientError("invalid_search_query")
        if isinstance(page_size, bool) or not 1 <= page_size <= _MAX_PAGE_SIZE:
            raise DriveClientError("invalid_page_size")
        escaped = query.strip().replace("\\", "\\\\").replace("'", "\\'")
        cli_query = f"title contains '{escaped}' and trashed = false"
        data = self._client._run(
            [
                "drive",
                "search_files",
                "--query",
                cli_query,
                "--pageSize",
                str(page_size),
                "--orderBy",
                "modifiedTime desc",
                "--excludeContentSnippets=true",
            ]
        )
        files = data.get("files")
        if not isinstance(files, list):
            raise DriveProtocolError("search_response_invalid")
        next_token = data.get("nextPageToken")
        if next_token is not None and not isinstance(next_token, str):
            raise DriveProtocolError("search_response_invalid")
        items: list[FileInput] = []
        seen: set[str] = set()
        for raw in files:
            if not isinstance(raw, dict):
                raise DriveProtocolError("search_response_invalid")
            if raw.get("trashed") is True:
                continue
            if raw.get("mimeType") in {
                "application/vnd.google-apps.folder",
                "application/vnd.google-apps.shortcut",
            }:
                continue
            metadata = self._client._normalize_metadata(raw)
            file_id = metadata.get("id")
            if not isinstance(file_id, str) or not file_id or file_id in seen:
                raise DriveProtocolError("search_identity_invalid")
            seen.add(file_id)
            try:
                item = map_file_metadata(
                    metadata,
                    connection_id=self.connection.connection_id,
                    require_version=False,
                    clock=self._clock,
                    publish_urls=False,
                )
            except MalformedMetadata as exc:
                raise DriveProtocolError(f"search_{exc.code}") from exc
            items.append(item)
        return DriveSearchResult(tuple(items), bool(next_token))

    # Search results can subsequently be polled through the existing adapter.
    def get_metadata(self, file_id: str) -> dict:
        self.authorize()
        return self._client.get_metadata(file_id)

    def download_blob(self, file_id: str) -> bytes:
        self.authorize()
        return self._client.download_blob(file_id)

    def export_document(self, file_id: str, mime_type: str) -> bytes:
        self.authorize()
        return self._client.export_document(file_id, mime_type)


def search_drive_files(
    client: GwsCliDriveSearchClient,
    query: str,
    *,
    page_size: int = 10,
) -> DriveSearchResult:
    """Return normalized candidates for review; never queue them implicitly."""
    return client.search(query, page_size=page_size)
