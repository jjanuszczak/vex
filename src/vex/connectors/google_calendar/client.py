"""Injected, read-only Google Calendar client boundary."""

from __future__ import annotations
from typing import Any, Protocol


class CalendarClientError(Exception):
    def __init__(self, code: str, message: str = "Calendar read failed"):
        super().__init__(message)
        self.code = code


class RetryableError(CalendarClientError):
    """Temporary provider or transport failure."""


class AuthorizationError(CalendarClientError):
    """Credential or effective grant failure."""


class SyncTokenExpiredError(CalendarClientError):
    """Provider rejected the calendar sync token (HTTP 410)."""


class CalendarClient(Protocol):
    """No write methods are exposed. IDs are always explicit calendar IDs."""

    def list_events(self, calendar_id: str, *, sync_token: str | None, page_token: str | None,
                    page_size: int, show_deleted: bool, single_events: bool) -> dict[str, Any]: ...

    def list_instances(self, calendar_id: str, event_id: str, *, time_min: str, time_max: str,
                       page_token: str | None, page_size: int) -> dict[str, Any]: ...

    def get_event(self, calendar_id: str, event_id: str) -> dict[str, Any]: ...
