"""Read-only Google Drive selected-file ingestion adapter (C03)."""

from .adapter import ADAPTER_VERSION, DriveAdapter, DriveCheckpoint, DriveProtocolError
from .client import (
    EXPORT_MIME_TABLE, MAX_CONTENT_BYTES, AuthorizationError, DriveClient,
    DriveClientError, FileUnavailableError, RetryableError,
)
from .content import ContentTrialResult, run_content_trial
from .drive_api import DriveApiV3Client
from .gwscli import PINNED_GWSCLI_VERSION, GwsCliDriveClient
from .mapper import MalformedMetadata, approved_view_url, map_file_metadata

__all__ = [
    "ADAPTER_VERSION",
    "AuthorizationError",
    "ContentTrialResult",
    "DriveAdapter",
    "DriveApiV3Client",
    "DriveCheckpoint",
    "DriveClient",
    "DriveClientError",
    "DriveProtocolError",
    "EXPORT_MIME_TABLE",
    "FileUnavailableError",
    "GwsCliDriveClient",
    "MAX_CONTENT_BYTES",
    "MalformedMetadata",
    "PINNED_GWSCLI_VERSION",
    "RetryableError",
    "approved_view_url",
    "map_file_metadata",
    "run_content_trial",
]