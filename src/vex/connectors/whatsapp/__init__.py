"""Read-only WhatsApp ingestion adapter over the pinned local wacli CLI."""

from .adapter import (
    ADAPTER_VERSION,
    WhatsAppAdapter,
    WhatsAppCheckpoint,
    WhatsAppProtocolError,
)
from .client import (
    AuthorizationError,
    CursorExpiredError,
    MessageNotFound,
    RetryableError,
    StoreUnavailableError,
    WacliClient,
    WacliClientError,
)
from .identity import IdentityError, IdentityMapper, MacOSKeychainSecret
from .mapper import MalformedMessage, map_message
from .sync import SyncResult, SyncSupervisor
from .wacli import PINNED_WACLI_VERSION, WacliCliClient

__all__ = [
    "ADAPTER_VERSION",
    "AuthorizationError",
    "CursorExpiredError",
    "IdentityError",
    "IdentityMapper",
    "MacOSKeychainSecret",
    "MalformedMessage",
    "MessageNotFound",
    "PINNED_WACLI_VERSION",
    "RetryableError",
    "StoreUnavailableError",
    "SyncResult",
    "SyncSupervisor",
    "WacliCliClient",
    "WacliClient",
    "WacliClientError",
    "WhatsAppAdapter",
    "WhatsAppCheckpoint",
    "WhatsAppProtocolError",
    "map_message",
]