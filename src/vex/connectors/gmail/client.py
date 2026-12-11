"""Injected Gmail reads used by the adapter and credential-free fake clients."""

from __future__ import annotations

from typing import Any, Protocol


class GmailClientError(Exception):
    """Base error for a sanitized Gmail read failure."""

    def __init__(self, code: str, message: str = "Gmail read failed"):
        super().__init__(code if message == "Gmail read failed" else message)
        self.code = code


class RetryableError(GmailClientError):
    """Temporary API, transport, or quota failure."""


class AuthorizationError(GmailClientError):
    """Missing, revoked, or insufficient read authorization."""


class HistoryExpiredError(GmailClientError):
    """Gmail no longer retains the requested history start ID."""


class GmailClient(Protocol):
    """Narrow read boundary. Implementations must not expose write methods."""

    def list_messages(
        self, *, query: str, page_token: str | None, page_size: int
    ) -> dict[str, Any]: ...

    def get_message(self, message_id: str) -> dict[str, Any]: ...
