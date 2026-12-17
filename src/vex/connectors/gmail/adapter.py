"""Timestamp-window Gmail polling over an injected read-only client."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Callable

from pydantic import ValidationError

from vex.source_contract import (
    AdapterBatch,
    AdapterCapabilities,
    AdapterDescriptor,
    AuthorizationAdapterError,
    ConnectionConfig,
    PollBatch,
    PollRequest,
    RetryableAdapterError,
    SourceInput,
)

from .client import AuthorizationError, GmailClient, GmailClientError, RetryableError
from .extractor import LocalGmailActionExtractor
from .mapper import MalformedMessage, map_message

MAX_PAGE_SIZE = 50
MAX_BOOTSTRAP_DAYS = 180
DEFAULT_OVERLAP_SECONDS = 300


class GmailProtocolError(ValueError):
    """Gmail CLI/client returned an unknown shape; cursor remains unchanged."""


@dataclass(frozen=True)
class GmailCheckpoint:
    version: int
    scope: str
    state: str
    watermark: int
    window_after: int | None = None
    window_before: int | None = None
    page_token: str | None = None


def _b64encode(value: dict[str, Any]) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(token: str) -> dict[str, Any]:
    try:
        padded = token + "=" * (-len(token) % 4)
        value = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise GmailProtocolError("checkpoint_malformed") from exc
    if not isinstance(value, dict):
        raise GmailProtocolError("checkpoint_malformed")
    return value


class GmailAdapter:
    """Poll one configured mailbox using bounded Gmail `after:` timestamp queries.

    The query window discovers newly received messages. It does not report arbitrary
    later label changes or permanent deletions for older messages.
    """

    def __init__(
        self,
        client: GmailClient,
        connection: ConnectionConfig,
        *,
        policy_version: str,
        lookback_days: int = 30,
        overlap_seconds: int = DEFAULT_OVERLAP_SECONDS,
        clock: Callable[[], datetime] | None = None,
        page_size: int = MAX_PAGE_SIZE,
        action_extractor: Callable[[str], list[str]] | None = None,
        evidence_capture: Callable[[ConnectionConfig, SourceInput, str | None, str], str] | None = None,
    ) -> None:
        if connection.provider != "gmail":
            raise ValueError("Gmail adapter requires a gmail connection")
        if not connection.account_ref:
            raise ValueError("Gmail adapter requires the explicitly authorized mailbox account_ref")
        if not 1 <= lookback_days <= MAX_BOOTSTRAP_DAYS:
            raise ValueError(f"lookback_days must be between 1 and {MAX_BOOTSTRAP_DAYS}")
        if overlap_seconds < 0:
            raise ValueError("overlap_seconds must be non-negative")
        if not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError(f"page_size must be between 1 and {MAX_PAGE_SIZE}")
        self.client = client
        self.connection = connection
        self.policy_version = policy_version
        self.lookback_days = lookback_days
        self.overlap_seconds = overlap_seconds
        self.clock = clock or (lambda: datetime.now(UTC))
        self.page_size = page_size
        self.action_extractor = action_extractor or LocalGmailActionExtractor()
        self.evidence_capture = evidence_capture

    @property
    def descriptor(self) -> AdapterDescriptor:
        return AdapterDescriptor(
            provider="gmail",
            source_kinds=["email_message"],
            capabilities=AdapterCapabilities(
                polling=True, backfill=True, edits=False, deletions=False
            ),
        )

    def _scope(self, connection: ConnectionConfig) -> str:
        data = {
            "vault_id": connection.vault_id,
            "provider": connection.provider,
            "connection_id": connection.connection_id,
            "account_ref": connection.account_ref,
            "collection_ref": connection.collection_ref,
            "policy_version": self.policy_version,
            "lookback_days": self.lookback_days,
            "overlap_seconds": self.overlap_seconds,
        }
        raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(raw).hexdigest()

    def _checkpoint(self, value: str | None, connection: ConnectionConfig) -> GmailCheckpoint | None:
        if value is None:
            return None
        obj = _b64decode(value)
        required = {
            "version", "scope", "state", "watermark", "window_after",
            "window_before", "page_token",
        }
        if obj.keys() != required or obj.get("version") != 2:
            raise GmailProtocolError("checkpoint_malformed")
        if obj.get("scope") != self._scope(connection):
            raise GmailProtocolError("checkpoint_scope_mismatch")
        if obj.get("state") not in {"ready", "window"}:
            raise GmailProtocolError("checkpoint_malformed")
        if not isinstance(obj.get("watermark"), int) or isinstance(obj.get("watermark"), bool):
            raise GmailProtocolError("checkpoint_malformed")
        if obj["page_token"] is not None and not isinstance(obj["page_token"], str):
            raise GmailProtocolError("checkpoint_malformed")
        if obj["state"] == "window":
            if not all(isinstance(obj.get(key), int) for key in ("window_after", "window_before")):
                raise GmailProtocolError("checkpoint_malformed")
            if obj["window_before"] <= obj["window_after"]:
                raise GmailProtocolError("checkpoint_malformed")
        elif any(obj.get(key) is not None for key in ("window_after", "window_before", "page_token")):
            raise GmailProtocolError("checkpoint_malformed")
        return GmailCheckpoint(**obj)

    @staticmethod
    def _encode(checkpoint: GmailCheckpoint) -> str:
        return _b64encode(asdict(checkpoint))

    def poll(self, request: PollRequest) -> PollBatch:
        if request.connection != self.connection:
            raise GmailProtocolError("connection_scope_mismatch")
        checkpoint = self._checkpoint(request.checkpoint, request.connection)
        page_size = min(request.limit or self.page_size, self.page_size)
        if checkpoint is None:
            now = self._now_seconds()
            after = max(0, now - int(timedelta(days=self.lookback_days).total_seconds()))
            checkpoint = GmailCheckpoint(
                2, self._scope(request.connection), "window", after, after, now
            )
        elif checkpoint.state == "ready":
            now = self._now_seconds()
            if now <= checkpoint.watermark:
                return PollBatch(
                    batch=AdapterBatch(connection_id=request.connection.connection_id, items=[]),
                    proposed_checkpoint=request.checkpoint,
                    has_more=False,
                )
            after = max(0, checkpoint.watermark - self.overlap_seconds)
            checkpoint = GmailCheckpoint(
                2, checkpoint.scope, "window", checkpoint.watermark, after, now
            )
        return self._poll_window(request.connection, checkpoint, page_size)

    def _now_seconds(self) -> int:
        now = self.clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise GmailProtocolError("capture_clock_requires_timezone")
        return int(now.timestamp())

    def _call(self, method: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            value = method(*args, **kwargs)
        except AuthorizationError as exc:
            raise AuthorizationAdapterError("Gmail authorization is unavailable") from exc
        except RetryableError as exc:
            raise RetryableAdapterError("Gmail read can be retried") from exc
        except GmailClientError as exc:
            raise GmailProtocolError(f"gmail_{exc.code}") from exc
        if not isinstance(value, dict):
            raise GmailProtocolError("response_not_object")
        return value

    def _poll_window(
        self, connection: ConnectionConfig, checkpoint: GmailCheckpoint, page_size: int
    ) -> PollBatch:
        assert checkpoint.window_after is not None and checkpoint.window_before is not None
        query = (
            f"after:{checkpoint.window_after} before:{checkpoint.window_before} "
            "-in:drafts"
        )
        page = self._call(
            self.client.list_messages,
            query=query,
            page_token=checkpoint.page_token,
            page_size=page_size,
        )
        message_ids, next_token = self._message_page(page)
        items = self._load_current_messages(message_ids, connection)
        if next_token is not None and next_token == checkpoint.page_token:
            raise GmailProtocolError("page_token_stalled")
        if next_token is None:
            next_checkpoint = GmailCheckpoint(
                2, checkpoint.scope, "ready", checkpoint.window_before
            )
        else:
            next_checkpoint = GmailCheckpoint(
                2, checkpoint.scope, "window", checkpoint.watermark,
                checkpoint.window_after, checkpoint.window_before, next_token,
            )
        return PollBatch(
            batch=AdapterBatch(connection_id=connection.connection_id, items=items),
            proposed_checkpoint=self._encode(next_checkpoint),
            has_more=next_token is not None,
        )

    @staticmethod
    def _message_page(page: dict[str, Any]) -> tuple[list[str], str | None]:
        messages = page.get("messages", [])
        if not isinstance(messages, list):
            raise GmailProtocolError("messages_not_list")
        ids: list[str] = []
        for message in messages:
            if not isinstance(message, dict) or not isinstance(message.get("id"), str) or not message["id"]:
                raise GmailProtocolError("message_reference_malformed")
            ids.append(message["id"])
        token = page.get("nextPageToken")
        if token is not None and (not isinstance(token, str) or not token):
            raise GmailProtocolError("next_page_token_malformed")
        return list(dict.fromkeys(ids)), token

    def _load_current_messages(
        self, message_ids: list[str], connection: ConnectionConfig
    ) -> list[SourceInput]:
        result: list[SourceInput] = []
        for message_id in dict.fromkeys(message_ids):
            message = self._call(self.client.get_message, message_id)
            content = message.pop("plaintextBody", None)
            if content is not None and self.action_extractor is None:
                raise GmailProtocolError("body_read_without_local_action_extractor")
            actions: list[str] = []
            signals: list[str] = []
            if content is not None:
                actions = self.action_extractor(content)
                signals = LocalGmailActionExtractor.commercial_signals(
                    f"{message.get('payload', {}).get('headers', [])} {content}"
                )
                if not isinstance(actions, list) or not all(isinstance(item, str) for item in actions):
                    raise GmailProtocolError("action_extractor_output_invalid")
            try:
                source = map_message(
                    message, connection_id=connection.connection_id, clock=self.clock,
                    action_strings=actions, commercial_signals=signals,
                )
            except (MalformedMessage, ValidationError) as exc:
                raise GmailProtocolError("message_metadata_invalid") from exc
            if source is not None:
                if self.evidence_capture is not None:
                    state = "present" if content else "empty" if content == "" else "unavailable"
                    reference = self.evidence_capture(connection, source, content, state)
                    source = source.model_copy(update={"evidence_ref": reference})
                content = None
                result.append(source)
        return result
