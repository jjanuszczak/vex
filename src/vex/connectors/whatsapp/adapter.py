"""WhatsApp bootstrap and incremental polling over the F03 adapter contract.

Bootstrap runs a health check, one bounded sync, records the archive journal
anchor, then scans the explicitly allowlisted chat histories inside a frozen
window. Incremental polling drains the content-free journal from the anchor,
discards denied JIDs in memory, and resolves each allowed upsert to its current
state by chat and message id. The checkpoint is scoped to vault, connection,
store, adapter version, and selection version; cursor expiry, store replacement,
or a selection change returns ``CursorExpired`` so a fresh bounded scan restarts.
"""

from __future__ import annotations

import base64
import hashlib
import json
import dataclasses
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Callable

from vex.source_contract import (
    AdapterBatch, AdapterCapabilities, AdapterDescriptor, AuthorizationAdapterError,
    ConnectionConfig, CursorExpired, PollBatch, PollRequest, RetryableAdapterError,
    SourceInput, VerifiedWebhookDelivery,
)

from .client import (
    AuthorizationError, CursorExpiredError, MessageNotFound, RetryableError,
    WacliClient, WacliClientError,
)
from .identity import IdentityMapper
from .mapper import MalformedMessage, map_message
from .sync import SyncSupervisor

ADAPTER_VERSION = 1
MAX_PAGE_SIZE = 100
MAX_BOOTSTRAP_WINDOW_DAYS = 30
DEFAULT_BOOTSTRAP_WINDOW_DAYS = 30
DEFAULT_PAGE_SIZE = 25


class WhatsAppProtocolError(ValueError):
    """Unknown provider shape or invalid checkpoint; no progress is committed."""


class _SelectionChanged(Exception):
    """Internal signal: the chat allowlist changed under an existing checkpoint."""


@dataclass(frozen=True)
class WhatsAppCheckpoint:
    version: int
    scope: str
    store_id: str
    selection_version: str
    mode: str  # bootstrap | incremental
    anchor: str | None
    window_start: str | None
    chat_index: int
    list_cursor: str | None
    journal_token: str | None


def _encode(cp: WhatsAppCheckpoint) -> str:
    raw = json.dumps(dataclasses.asdict(cp), sort_keys=True, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode(token: str) -> dict[str, Any]:
    try:
        value = json.loads(base64.urlsafe_b64decode((token + "=" * (-len(token) % 4)).encode()))
    except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise WhatsAppProtocolError("checkpoint_malformed") from exc
    if not isinstance(value, dict):
        raise WhatsAppProtocolError("checkpoint_malformed")
    return value


class WhatsAppAdapter:
    """Poll one bound WhatsApp store over an explicitly allowlisted chat set."""

    def __init__(self, client: WacliClient, *, sync_supervisor: SyncSupervisor,
                 identity: IdentityMapper, connection: ConnectionConfig,
                 chat_ids: frozenset[str], policy_version: str,
                 window_days: int = DEFAULT_BOOTSTRAP_WINDOW_DAYS,
                 page_size: int = DEFAULT_PAGE_SIZE,
                 clock: Callable[[], datetime] | None = None,
                 evidence_capture: Callable[[ConnectionConfig, SourceInput, str | None, str], str] | None = None):
        if connection.provider != "whatsapp":
            raise ValueError("WhatsApp adapter requires a whatsapp connection")
        if not chat_ids:
            raise ValueError("an explicit chat allowlist is required")
        if not policy_version:
            raise ValueError("policy version is required")
        if not 1 <= window_days <= MAX_BOOTSTRAP_WINDOW_DAYS:
            raise ValueError("bootstrap window must be between 1 and 30 days")
        if not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError("invalid page size")
        self.client = client
        self.sync_supervisor = sync_supervisor
        self.identity = identity
        self.connection = connection
        self.chat_ids = frozenset(chat_ids)
        self.policy_version = policy_version
        self.window_days = window_days
        self.page_size = page_size
        self.clock = clock or (lambda: datetime.now(UTC))
        self.evidence_capture = evidence_capture
        self._ordered_chats = tuple(sorted(self.chat_ids))

    @property
    def descriptor(self) -> AdapterDescriptor:
        return AdapterDescriptor(
            provider="whatsapp", source_kinds=["chat_message"],
            capabilities=AdapterCapabilities(polling=True, backfill=True, edits=False,
                                             deletions=False, attachments=False,
                                             webhook_intake=False),
        )

    def _scope(self) -> str:
        data = {"vault_id": self.connection.vault_id, "provider": self.connection.provider,
                "connection_id": self.connection.connection_id,
                "policy_version": self.policy_version, "adapter_version": ADAPTER_VERSION}
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @property
    def _selection_version(self) -> str:
        data = {"chat_ids": sorted(self.chat_ids)}
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _checkpoint(self, token: str | None) -> WhatsAppCheckpoint:
        if token is None:
            return None
        obj = _decode(token)
        fields = set(WhatsAppCheckpoint.__dataclass_fields__)
        if set(obj) != fields or obj.get("version") != ADAPTER_VERSION:
            raise WhatsAppProtocolError("checkpoint_malformed")
        if obj.get("scope") != self._scope():
            raise WhatsAppProtocolError("checkpoint_scope_mismatch")
        if obj.get("selection_version") != self._selection_version:
            raise _SelectionChanged
        if obj.get("mode") not in {"bootstrap", "incremental"} or not isinstance(obj.get("chat_index"), int):
            raise WhatsAppProtocolError("checkpoint_malformed")
        try:
            return WhatsAppCheckpoint(**obj)
        except (TypeError, ValueError) as exc:
            raise WhatsAppProtocolError("checkpoint_malformed") from exc

    def poll(self, request: PollRequest) -> PollBatch | CursorExpired:
        if request.connection != self.connection:
            raise WhatsAppProtocolError("connection_scope_mismatch")
        page_size = min(request.limit or self.page_size, MAX_PAGE_SIZE)
        try:
            cp = self._checkpoint(request.checkpoint)
        except _SelectionChanged:
            return CursorExpired(connection_id=self.connection.connection_id,
                                 expired_checkpoint=request.checkpoint, reason="selection_changed")
        if cp is None:
            cp = self._initialize()
        if cp.mode == "bootstrap":
            return self._bootstrap_scan(cp, page_size)
        return self._incremental(cp, page_size)

    # -- bootstrap ------------------------------------------------------------
    def _initialize(self) -> WhatsAppCheckpoint:
        try:
            health = self.client.doctor()
        except AuthorizationError as exc:
            raise AuthorizationAdapterError("WhatsApp session is unavailable") from exc
        except RetryableError as exc:
            raise RetryableAdapterError("WhatsApp health read can be retried") from exc
        except WacliClientError as exc:
            raise WhatsAppProtocolError(f"health_{exc.code}") from exc
        if health.get("session_revoked") is True or health.get("authenticated") is not True:
            raise AuthorizationAdapterError("WhatsApp session is revoked or unauthenticated")
        sync = self.sync_supervisor.run()
        if not sync.usable:
            if sync.status == "unauthorized":
                raise AuthorizationAdapterError("WhatsApp authorization is unavailable")
            raise RetryableAdapterError(f"bounded sync is incomplete: {sync.status}")
        try:
            anchor = self.client.changes_checkpoint()
        except CursorExpiredError:
            raise RetryableAdapterError("journal anchor expired before scan") from None
        except WacliClientError as exc:
            raise WhatsAppProtocolError(f"anchor_{exc.code}") from exc
        store_id = anchor.get("store_id")
        token = anchor.get("next_checkpoint")
        if not isinstance(store_id, str) or not store_id:
            raise WhatsAppProtocolError("store_identity_missing")
        if not isinstance(token, str) or not token:
            raise WhatsAppProtocolError("journal_anchor_missing")
        window_start = (self.clock() - timedelta(days=self.window_days)).astimezone(UTC)
        return WhatsAppCheckpoint(ADAPTER_VERSION, self._scope(), store_id,
                                  self._selection_version, "bootstrap", token,
                                  window_start.isoformat(), 0, None, None)

    def _bootstrap_scan(self, cp: WhatsAppCheckpoint, page_size: int) -> PollBatch | CursorExpired:
        if cp.chat_index >= len(self._ordered_chats):
            return self._incremental(self._to_incremental(cp), page_size)
        chat = self._ordered_chats[cp.chat_index]
        try:
            page = self.client.list_messages(chat, limit=page_size,
                                             cursor=cp.list_cursor, after=cp.window_start)
        except CursorExpiredError:
            return CursorExpired(connection_id=self.connection.connection_id, expired_checkpoint=cp.list_cursor,
                                 reason="history_cursor_expired")
        except AuthorizationError as exc:
            raise AuthorizationAdapterError("WhatsApp authorization is unavailable") from exc
        except RetryableError as exc:
            raise RetryableAdapterError("history read can be retried") from exc
        except WacliClientError as exc:
            raise WhatsAppProtocolError(f"history_{exc.code}") from exc
        messages, next_cursor, has_more = self._history_page(page)
        items = self._map_messages(messages, chat)
        if has_more:
            if not next_cursor or next_cursor == cp.list_cursor:
                raise WhatsAppProtocolError("history_cursor_stalled")
            return self._batch(items, dataclasses.replace(cp, list_cursor=next_cursor), True)
        next_index = cp.chat_index + 1
        if next_index >= len(self._ordered_chats):
            # Bootstrap complete: return this page's items and switch the checkpoint
            # to incremental so the next poll drains the journal from the anchor.
            return self._batch(items, self._to_incremental(dataclasses.replace(cp, chat_index=next_index)),
                               False)
        return self._batch(items, dataclasses.replace(cp, chat_index=next_index, list_cursor=None), True)

    def _to_incremental(self, cp: WhatsAppCheckpoint) -> WhatsAppCheckpoint:
        return dataclasses.replace(cp, mode="incremental", journal_token=cp.anchor,
                                   list_cursor=None)

    # -- incremental ----------------------------------------------------------
    def _incremental(self, cp: WhatsAppCheckpoint, page_size: int) -> PollBatch | CursorExpired:
        token = cp.journal_token or cp.anchor
        if not token:
            raise WhatsAppProtocolError("journal_token_missing")
        try:
            page = self.client.changes_since(token, limit=page_size)
        except CursorExpiredError:
            return CursorExpired(connection_id=self.connection.connection_id, expired_checkpoint=token,
                                 reason="journal_cursor_expired")
        except AuthorizationError as exc:
            raise AuthorizationAdapterError("WhatsApp authorization is unavailable") from exc
        except RetryableError as exc:
            raise RetryableAdapterError("journal read can be retried") from exc
        except WacliClientError as exc:
            raise WhatsAppProtocolError(f"journal_{exc.code}") from exc
        store_id = page.get("store_id")
        if store_id != cp.store_id:
            return CursorExpired(connection_id=self.connection.connection_id, expired_checkpoint=token,
                                 reason="store_replaced")
        changes = page.get("changes")
        if not isinstance(changes, list) or any(not isinstance(c, dict) for c in changes):
            raise WhatsAppProtocolError("journal_changes_malformed")
        next_token = page.get("next_checkpoint")
        if not isinstance(next_token, str) or not next_token:
            raise WhatsAppProtocolError("journal_checkpoint_missing")
        if page.get("has_more") and next_token == token:
            raise WhatsAppProtocolError("journal_cursor_stalled")

        items: list[SourceInput] = []
        resolved: set[tuple[str, str]] = set()
        for change in changes:
            chat_jid = change.get("chat_jid")
            msg_id = change.get("msg_id")
            if not isinstance(chat_jid, str) or not isinstance(msg_id, str):
                raise WhatsAppProtocolError("journal_entry_malformed")
            if chat_jid not in self.chat_ids:
                continue  # discard denied JIDs in memory before any lookup
            operation = change.get("operation")
            if operation == "delete":
                # Local pruning and remote revocation are distinct; deletions stay disabled.
                continue
            if operation != "upsert":
                raise WhatsAppProtocolError("journal_operation_unknown")
            key = (chat_jid, msg_id)
            if key in resolved:
                continue  # several entries for one message resolve current state once
            resolved.add(key)
            try:
                row = self.client.show_message(chat_jid, msg_id)
            except MessageNotFound:
                continue  # vanished row reconciles by absence; the message is gone
            except WacliClientError as exc:
                raise WhatsAppProtocolError(f"current_read_{exc.code}") from exc
            mapped = map_message(row, identity=self.identity,
                                 connection_id=self.connection.connection_id,
                                 chat_ids=self.chat_ids, clock=self.clock)
            if mapped is not None:
                items.append(self._with_evidence(mapped, row))
        return self._batch(items, dataclasses.replace(cp, journal_token=next_token),
                           bool(page.get("has_more")))

    # -- helpers --------------------------------------------------------------
    def _history_page(self, page: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None, bool]:
        messages = page.get("messages")
        if not isinstance(messages, list) or any(not isinstance(m, dict) for m in messages):
            raise WhatsAppProtocolError("history_messages_malformed")
        pagination = page.get("page")
        if not isinstance(pagination, dict):
            raise WhatsAppProtocolError("history_pagination_malformed")
        has_more = pagination.get("has_more")
        if not isinstance(has_more, bool):
            raise WhatsAppProtocolError("history_has_more_malformed")
        next_cursor = pagination.get("next_cursor")
        if has_more and (not isinstance(next_cursor, str) or not next_cursor):
            raise WhatsAppProtocolError("history_cursor_missing")
        return messages, next_cursor if isinstance(next_cursor, str) else None, has_more

    def _map_messages(self, messages: list[dict[str, Any]], chat: str) -> list[SourceInput]:
        items: list[SourceInput] = []
        for message in messages:
            try:
                mapped = map_message(message, identity=self.identity,
                                     connection_id=self.connection.connection_id,
                                     chat_ids=self.chat_ids, clock=self.clock)
            except (MalformedMessage, ValueError) as exc:
                raise WhatsAppProtocolError("message_metadata_invalid") from exc
            if mapped is not None:
                items.append(self._with_evidence(mapped, message))
        return items

    def _batch(self, items: list[SourceInput], cp: WhatsAppCheckpoint, more: bool) -> PollBatch:
        return PollBatch(batch=AdapterBatch(connection_id=self.connection.connection_id, items=items),
                         proposed_checkpoint=_encode(cp), has_more=more)

    def _with_evidence(self, mapped: SourceInput, row: dict[str, Any]) -> SourceInput:
        """Capture the message text as restricted evidence and attach its reference.

        The text never enters the queue; only the opaque reference travels with the
        source input. Mirrors the Gmail/Calendar evidence-capture handoff.
        """
        if self.evidence_capture is None:
            return mapped
        text = row.get("Text")
        content = text if isinstance(text, str) else None
        state = "present" if content else "empty" if content == "" else "unavailable"
        reference = self.evidence_capture(self.connection, mapped, content, state)
        return mapped.model_copy(update={"evidence_ref": reference})

    def normalize_webhook(self, connection: ConnectionConfig,
                          delivery: VerifiedWebhookDelivery) -> AdapterBatch:
        # Webhooks are not enabled for this pin; media download and webhooks stay off.
        raise WhatsAppProtocolError("webhook_not_enabled")