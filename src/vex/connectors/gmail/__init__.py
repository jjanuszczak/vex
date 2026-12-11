"""Gmail message mapping and incremental polling adapter."""

from .adapter import GmailAdapter, GmailCheckpoint, GmailProtocolError
from .client import (
    AuthorizationError,
    GmailClient,
    GmailClientError,
    HistoryExpiredError,
    RetryableError,
)
from .gwscli import GwsCliGmailClient

__all__ = [
    "AuthorizationError",
    "GmailAdapter",
    "GmailCheckpoint",
    "GmailClient",
    "GmailClientError",
    "GmailProtocolError",
    "GwsCliGmailClient",
    "HistoryExpiredError",
    "RetryableError",
]
