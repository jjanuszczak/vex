"""Google Drive selected-file polling over the F03 adapter contract.

Poll a sorted, bounded list of Picker-selected file IDs with a 25-item page
cap, honoring smaller ``PollRequest.limit`` values. The versioned checkpoint
binds to vault, provider, connection, account, policy, and selection version;
an unfinished pass carries the next ID offset, a finished pass resets to the
first ID, and a selection change or invalid continuation returns
``CursorExpired`` so I01 restarts a selected-ID pass. Explicit trash and
403/404 are unavailable sources: content reads stop, sanitized availability
outcomes persist before the pass moves past them, and no deletion is emitted
(``deletions=false``). A missing response or lost permission cannot establish
upstream deletion.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Callable

from vex.source_contract import (
    AdapterBatch, AdapterCapabilities, AdapterDescriptor, AuthorizationAdapterError,
    ConnectionConfig, CursorExpired, Origin, PollBatch, PollRequest,
    RetryableAdapterError, SourceInput, VerifiedWebhookDelivery,
)
from vex.source_contract.models import FileDetails, FileInput

from .client import (
    AuthorizationError, DriveClientError, FileUnavailableError, RetryableError,
)
from .content import run_content_trial
from .mapper import MalformedMetadata, map_file_metadata

ADAPTER_VERSION = 1
MAX_PAGE_SIZE = 25
MAX_READ_ATTEMPTS = 3


class DriveProtocolError(ValueError):
    """Unknown provider shape or invalid checkpoint; no progress is committed."""


@dataclass(frozen=True)
class DriveCheckpoint:
    version: int
    scope: str
    selection_version: str
    index: int  # next selected-ID offset; 0 after a finished pass
    outcomes: tuple[tuple[str, str], ...] = ()  # sanitized per-file availability outcomes


def _encode(cp: DriveCheckpoint) -> str:
    raw = json.dumps(dataclasses.asdict(cp), sort_keys=True, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode(token: str) -> dict[str, Any]:
    try:
        value = json.loads(base64.urlsafe_b64decode((token + "=" * (-len(token) % 4)).encode()))
    except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise DriveProtocolError("checkpoint_malformed") from exc
    if not isinstance(value, dict):
        raise DriveProtocolError("checkpoint_malformed")
    return value


class DriveAdapter:
    """Poll one bound set of Picker-selected Drive files."""

    def __init__(self, client, connection: ConnectionConfig, *,
                 file_ids: frozenset[str], policy_version: str,
                 content_trial_files: frozenset[str] = frozenset(),
                 publish_urls: bool = False,
                 clock: Callable[[], datetime] | None = None,
                 evidence_capture: Callable[[ConnectionConfig, SourceInput, str | None, str], str] | None = None,
                 page_size: int = MAX_PAGE_SIZE,
                 max_read_attempts: int = MAX_READ_ATTEMPTS):
        if connection.provider != "google_drive":
            raise ValueError("Drive adapter requires a google_drive connection")
        if not file_ids:
            raise ValueError("an explicit Picker-selected file allowlist is required")
        if not policy_version:
            raise ValueError("policy version is required")
        if not content_trial_files <= file_ids:
            raise ValueError("content trial files must be a subset of the selection")
        if not 1 <= page_size <= MAX_PAGE_SIZE or max_read_attempts < 1:
            raise ValueError("invalid provider work bound")
        self.client = client
        self.connection = connection
        self.file_ids = frozenset(file_ids)
        self.policy_version = policy_version
        self.content_trial_files = frozenset(content_trial_files)
        self.publish_urls = publish_urls
        self.clock = clock or (lambda: datetime.now(UTC))
        self.evidence_capture = evidence_capture
        self.page_size = page_size
        self.max_read_attempts = max_read_attempts
        self._ordered_ids = tuple(sorted(self.file_ids))
        #: Sanitized content-trial outcomes for the current run; bytes stay in memory.
        self.content_trials: dict[str, Any] = {}

    @property
    def descriptor(self) -> AdapterDescriptor:
        # Polling, current-state bootstrap, and edits are declared; webhook and
        # attachment capabilities stay disabled and deletions stay off.
        return AdapterDescriptor(
            provider="google_drive", source_kinds=["file"],
            capabilities=AdapterCapabilities(polling=True, backfill=True, edits=True,
                                             deletions=False, attachments=False,
                                             webhook_intake=False),
        )

    def _scope(self) -> str:
        data = {"vault_id": self.connection.vault_id, "provider": self.connection.provider,
                "connection_id": self.connection.connection_id,
                "account_ref": self.connection.account_ref,
                "policy_version": self.policy_version, "adapter_version": ADAPTER_VERSION}
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @property
    def _selection_version(self) -> str:
        data = {"file_ids": sorted(self.file_ids)}
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _checkpoint(self, token: str | None) -> DriveCheckpoint | None:
        if token is None:
            return None
        obj = _decode(token)
        fields = set(DriveCheckpoint.__dataclass_fields__)
        if set(obj) != fields or obj.get("version") != ADAPTER_VERSION:
            raise DriveProtocolError("checkpoint_malformed")
        if obj.get("scope") != self._scope():
            raise DriveProtocolError("checkpoint_scope_mismatch")
        if obj.get("selection_version") != self._selection_version:
            raise DriveProtocolError("selection_changed")
        if not isinstance(obj.get("index"), int) or not isinstance(obj.get("outcomes"), list):
            raise DriveProtocolError("checkpoint_malformed")
        try:
            return DriveCheckpoint(**{**obj, "outcomes": tuple(tuple(x) for x in obj["outcomes"])})
        except (TypeError, ValueError) as exc:
            raise DriveProtocolError("checkpoint_malformed") from exc

    def poll(self, request: PollRequest) -> PollBatch | CursorExpired:
        if request.connection != self.connection:
            raise DriveProtocolError("connection_scope_mismatch")
        page_size = min(request.limit or self.page_size, MAX_PAGE_SIZE)
        try:
            cp = self._checkpoint(request.checkpoint)
        except DriveProtocolError as exc:
            reason = str(exc)
            return CursorExpired(connection_id=self.connection.connection_id,
                                 expired_checkpoint=request.checkpoint, reason=reason)
        if cp is None:
            cp = DriveCheckpoint(ADAPTER_VERSION, self._scope(), self._selection_version, 0)
        items: list[SourceInput] = []
        outcomes = dict(cp.outcomes)
        index = cp.index
        processed = 0
        while index < len(self._ordered_ids) and processed < page_size:
            self._process_file(self._ordered_ids[index], items, outcomes)
            index += 1
            processed += 1
        if index >= len(self._ordered_ids):
            # The pass finished on has_more=false; the next poll begins at the first ID.
            return self._batch(items, dataclasses.replace(cp, index=0,
                                                           outcomes=tuple(sorted(outcomes.items()))), False)
        return self._batch(items, dataclasses.replace(cp, index=index,
                                                      outcomes=tuple(sorted(outcomes.items()))), True)

    def _process_file(self, file_id: str, items: list[SourceInput], outcomes: dict[str, str]) -> None:
        try:
            metadata = self._read_with_retry(self.client.get_metadata, file_id)
        except AuthorizationError as exc:
            raise AuthorizationAdapterError("Google Drive authorization is unavailable") from exc
        except RetryableError:
            raise RetryableAdapterError("Drive read can be retried") from None
        except FileUnavailableError as exc:
            outcomes[file_id] = exc.code  # unavailable after distinguishing quota and auth
            self._capture_availability(file_id, exc.code, metadata=None)
            return
        except DriveClientError as exc:
            raise DriveProtocolError(f"drive_{exc.code}") from exc
        if metadata.get("id") != file_id:
            raise DriveProtocolError("identity_mismatch")
        if metadata.get("trashed") is True:
            # Explicit trash is an unavailable source routed to review, not a deletion.
            outcomes[file_id] = "trashed_unavailable"
            self._capture_availability(file_id, "trashed_unavailable", metadata=metadata)
            return
        outcomes.pop(file_id, None)  # a restored or available file clears its prior outcome
        try:
            require_version = bool(getattr(self.client, "supports_versioned_polling", False))
            mapped = map_file_metadata(metadata, connection_id=self.connection.connection_id,
                                       require_version=require_version, clock=self.clock,
                                       publish_urls=self.publish_urls)
        except MalformedMetadata as exc:
            raise DriveProtocolError(f"metadata_{exc.code}") from exc
        trial = None
        if file_id in self.content_trial_files:
            trial = run_content_trial(self.client, file_id, metadata)
            self.content_trials[file_id] = trial
            outcomes[file_id] = trial.outcome
        if self.evidence_capture is not None:
            # Available files hand off a sanitized metadata summary through the
            # restricted writer so review candidates carry a citable evidence
            # reference. Content bytes stay out of evidence; the summary carries
            # only policy-approved metadata fields and the trial outcome.
            reference = self.evidence_capture(self.connection, mapped,
                                              self._evidence_summary(mapped, trial), "present")
            mapped = mapped.model_copy(update={"evidence_ref": reference})
        items.append(mapped)

    @staticmethod
    def _evidence_summary(mapped: SourceInput, trial: Any) -> str:
        details = mapped.details.model_dump(mode="json", exclude_none=True) if mapped.details else {}
        summary: dict[str, Any] = {"name": details.get("name"),
                                   "media_type": details.get("media_type")}
        if details.get("checksum") is not None:
            summary["checksum"] = details["checksum"]
        if trial is not None:
            summary["content_trial"] = {"outcome": trial.outcome,
                                        "export_digest": trial.export_digest,
                                        "checksum_verified": trial.checksum_verified}
        return json.dumps(summary, sort_keys=True)

    def _read_with_retry(self, fn, file_id: str):
        """Bounded retry for timeout, quota, or 5xx; I01 owns larger retry policy."""
        for attempt in range(self.max_read_attempts):
            try:
                return fn(file_id)
            except RetryableError:
                if attempt == self.max_read_attempts - 1:
                    raise
        raise DriveProtocolError("retry_exhausted")  # unreachable

    def _capture_availability(self, file_id: str, outcome: str,
                              metadata: dict[str, Any] | None) -> None:
        """Persist a sanitized per-file availability outcome before moving past it.

        The restricted writer is fsynced before poll returns, so the outcome is
        durable before I01 commits the checkpoint for the page.
        """
        if self.evidence_capture is None:
            return
        if metadata is not None:
            name = metadata.get("name") if isinstance(metadata.get("name"), str) else file_id
            mime = metadata.get("mimeType") if isinstance(metadata.get("mimeType"), str) else "application/octet-stream"
            version = metadata.get("version")
            revision = str(version) if version is not None and str(version).isdigit() else None
            source = FileInput(intake_version=1, operation="upsert", source_kind="file",
                               origin=Origin(provider="google_drive", connection_id=self.connection.connection_id,
                                             object_kind="file", object_id=file_id, revision=revision),
                               captured_at=self.clock(),
                               details=FileDetails(name=name, media_type=mime))
        else:
            source = FileInput(intake_version=1, operation="upsert", source_kind="file",
                               origin=Origin(provider="google_drive", connection_id=self.connection.connection_id,
                                             object_kind="file", object_id=file_id),
                               captured_at=self.clock(),
                               details=FileDetails(name=file_id, media_type="application/octet-stream"))
        self.evidence_capture(self.connection, source, None, "unavailable")

    def _batch(self, items: list[SourceInput], cp: DriveCheckpoint, more: bool) -> PollBatch:
        return PollBatch(batch=AdapterBatch(connection_id=self.connection.connection_id, items=items),
                         proposed_checkpoint=_encode(cp), has_more=more)

    def normalize_webhook(self, connection: ConnectionConfig,
                          delivery: VerifiedWebhookDelivery) -> AdapterBatch:
        # Webhooks are not enabled for this pin; polling covers current state.
        raise DriveProtocolError("webhook_not_enabled")