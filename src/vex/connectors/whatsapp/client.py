"""Injected, read-only wacli client boundary.

The client exposes only the actions C04 allows: health (doctor), the bootstrap
journal anchor, the incremental changes journal, scoped history reads, scoped
current reads, and the single bounded sync the supervisor owns. No write,
send, edit, delete, pairing, account-management, follow-mode, media-download,
webhook, or general-shell action is exposed. IDs are always explicit canonical
JIDs and native message IDs. Provider output and error bodies stay in memory
and are never included in raised diagnostics.
"""

from __future__ import annotations

from typing import Any, Protocol


class WacliClientError(Exception):
    """Base error for a sanitized wacli read failure."""

    def __init__(self, code: str, message: str = "wacli read failed"):
        super().__init__(code if message == "wacli read failed" else message)
        self.code = code


class RetryableError(WacliClientError):
    """Temporary provider, transport, store-lock, or deadline failure."""


class AuthorizationError(WacliClientError):
    """Session revoked, unauthenticated, or insufficient read authorization."""


class CursorExpiredError(WacliClientError):
    """Journal or list cursor expired, or the local store was replaced."""


class StoreUnavailableError(WacliClientError):
    """The bound local store is missing, unreadable, or not an archive."""


class MessageNotFound(WacliClientError):
    """The message row vanished between a journal entry and its lookup."""


class WacliClient(Protocol):
    """Narrow read boundary plus the one bounded sync the supervisor owns."""

    def doctor(self) -> dict[str, Any]: ...

    def changes_checkpoint(self) -> dict[str, Any]: ...

    def changes_since(self, token: str, *, limit: int) -> dict[str, Any]: ...

    def list_messages(self, chat_jid: str, *, limit: int,
                      cursor: str | None, after: str | None) -> dict[str, Any]: ...

    def show_message(self, chat_jid: str, msg_id: str) -> dict[str, Any]: ...

    def sync_once(self) -> dict[str, Any]: ...