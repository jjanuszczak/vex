"""Normalize one current wacli message row into an F03 ``chat_message`` input.

Only metadata is captured: send time, pseudonymous conversation and sender refs,
and the reply link. Message text, quoted bodies, sender display names, media
bytes, and snippets stay in the local archive and never enter F03 inputs,
diagnostics, Markdown, or the search index. The allowlist is re-checked against
each returned message so a page can never carry a denied chat.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Callable

from vex.source_contract import validate_source_input

from .identity import IdentityMapper


class MalformedMessage(ValueError):
    """A message row lacks an unambiguous supported shape."""


def _instant(value: object) -> datetime:
    if not isinstance(value, str) or not value:
        raise MalformedMessage("message_time_missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MalformedMessage("message_time_malformed") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise MalformedMessage("message_time_offset_missing")
    return parsed.astimezone(UTC)


def _is_status_broadcast(chat_jid: str) -> bool:
    return chat_jid.endswith("@status") or chat_jid.endswith("@broadcast") or chat_jid == "status@broadcast"


def map_message(
    row: object,
    *,
    identity: IdentityMapper,
    connection_id: str,
    chat_ids: frozenset[str],
    captured_at: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
) -> object | None:
    """Return one eligible message input, or ``None`` when intentionally skipped.

    Skipped: status broadcasts, revoked messages, messages deleted locally, and
    rows whose chat is outside the allowlist. Malformed identity or time raises.
    """
    if not isinstance(row, dict):
        raise MalformedMessage("message_not_object")
    chat_jid = row.get("ChatJID")
    if not isinstance(chat_jid, str) or not chat_jid:
        raise MalformedMessage("chat_identity_missing")
    if _is_status_broadcast(chat_jid):
        return None
    if chat_jid not in chat_ids:
        return None
    if row.get("Revoked") is True:
        return None
    if row.get("DeletedForMe") is True:
        return None
    msg_id = row.get("MsgID")
    if not isinstance(msg_id, str) or not msg_id:
        raise MalformedMessage("message_identity_missing")

    sent_at = _instant(row.get("Timestamp"))

    sender_jid = row.get("SenderJID")
    if isinstance(sender_jid, str) and sender_jid:
        sender = identity.sender_ref(sender_jid)
    elif row.get("FromMe") is True:
        self_ref = identity.self_sender_ref()
        if self_ref is None:
            raise MalformedMessage("self_identity_unavailable")
        sender = self_ref
    else:
        raise MalformedMessage("sender_missing")

    conversation_ref = identity.conversation_ref(chat_jid)
    reply_to_ref = None
    quoted = row.get("quoted_msg_id")
    if isinstance(quoted, str) and quoted:
        # Keep the parent's id so I04 can link it later even if the parent row is absent.
        reply_to_ref = f"{conversation_ref}/{quoted}"

    if captured_at is None:
        captured_at = (clock or (lambda: datetime.now(UTC)))()
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise MalformedMessage("capture_clock_requires_timezone")

    return validate_source_input({
        "intake_version": 1,
        "operation": "upsert",
        "source_kind": "chat_message",
        "origin": {
            "provider": "whatsapp",
            "connection_id": connection_id,
            "object_kind": "message",
            "object_id": f"{conversation_ref}/{msg_id}",
        },
        "captured_at": captured_at.isoformat(),
        "details": {
            "sent_at": sent_at.isoformat(),
            "conversation_ref": conversation_ref,
            "sender": sender,
            "reply_to_ref": reply_to_ref,
            "attachment_refs": [],
        },
    })