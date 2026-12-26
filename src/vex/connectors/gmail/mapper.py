"""Map Gmail message metadata into the provider-neutral F03 input."""

from __future__ import annotations

from datetime import UTC, datetime
from email.header import decode_header, make_header
from email.utils import getaddresses
from typing import Any, Callable
from urllib.parse import urlsplit

from vex.source_contract import validate_source_input


class MalformedMessage(ValueError):
    """A Gmail message lacks metadata required by the shared source contract."""


_SECRET_QUERY_PREFIXES = ("access_token", "token", "key", "sig", "signature")


def _thread_fallback(thread_id: str) -> str:
    """The thread view link opens the containing thread; document this in review."""
    return f"https://mail.google.com/mail/u/0/#all/{thread_id}"


def _validated_view_url(value: Any, thread_id: str) -> str:
    """Keep only a validated HTTPS mail.google.com link; reject userinfo, other hosts
    and secret-bearing queries, falling back to the containing-thread view."""
    if not isinstance(value, str) or not value:
        return _thread_fallback(thread_id)
    try:
        parts = urlsplit(value)
    except ValueError:
        return _thread_fallback(thread_id)
    if parts.scheme != "https" or (parts.hostname or "") != "mail.google.com":
        return _thread_fallback(thread_id)
    if parts.username or parts.password:
        return _thread_fallback(thread_id)
    candidates = [parts.query]
    if "?" in parts.fragment:
        candidates.append(parts.fragment.split("?", 1)[1])
    for candidate in candidates:
        keys = [pair.split("=", 1)[0].casefold() for pair in candidate.split("&") if pair]
        if any(key.startswith(_SECRET_QUERY_PREFIXES) for key in keys):
            return _thread_fallback(thread_id)
    return value


def _decoded(value: str) -> str:
    try:
        return str(make_header(decode_header(value))).strip()
    except (LookupError, UnicodeError, ValueError):
        return value.strip()


def _headers(message: dict[str, Any]) -> dict[str, str]:
    payload = message.get("payload")
    if not isinstance(payload, dict):
        raise MalformedMessage("payload_missing")
    headers = payload.get("headers", [])
    if not isinstance(headers, list):
        raise MalformedMessage("headers_malformed")
    result: dict[str, str] = {}
    for item in headers:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise MalformedMessage("header_malformed")
        name = item["name"].casefold()
        value = item.get("value", "")
        if not isinstance(value, str):
            raise MalformedMessage("header_malformed")
        result[name] = _decoded(value)
    return result


def _addresses(value: str) -> list[str]:
    return [address.casefold() for _, address in getaddresses([value]) if address]


def _attachment_ids(part: Any) -> list[str]:
    found: list[str] = []
    if isinstance(part, dict):
        body = part.get("body")
        if isinstance(body, dict) and isinstance(body.get("attachmentId"), str):
            found.append(body["attachmentId"])
        children = part.get("parts", [])
        if isinstance(children, list):
            for child in children:
                found.extend(_attachment_ids(child))
    return found


def map_message(
    message: dict[str, Any], *, connection_id: str, captured_at: datetime | None = None,
    clock: Callable[[], datetime] | None = None, action_strings: list[str] | None = None,
    commercial_signals: list[str] | None = None,
) -> Any:
    """Convert one current Gmail message; never copy body, snippet, or attachment bytes."""
    message_id = message.get("id")
    thread_id = message.get("threadId")
    history_id = message.get("historyId")
    internal_date = message.get("internalDate")
    labels = message.get("labelIds", [])
    if not all(isinstance(value, str) and value for value in (message_id, thread_id)):
        raise MalformedMessage("message_identity_missing")
    if history_id is not None and not (isinstance(history_id, str) and history_id):
        raise MalformedMessage("message_revision_malformed")
    if not isinstance(internal_date, (str, int)) or not str(internal_date).isdigit():
        raise MalformedMessage("internal_date_malformed")
    if not isinstance(labels, list) or not all(isinstance(value, str) for value in labels):
        raise MalformedMessage("labels_malformed")
    if {"DRAFT", "SPAM", "TRASH"}.intersection(labels):
        return None

    headers = _headers(message)
    sender_addresses = _addresses(headers.get("from", ""))
    recipients = _addresses(headers.get("to", ""))
    cc = _addresses(headers.get("cc", ""))
    if not sender_addresses:
        raise MalformedMessage("sender_missing")
    if not recipients:
        raise MalformedMessage("recipient_missing")
    try:
        sent_at = datetime.fromtimestamp(int(internal_date) / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError) as exc:
        raise MalformedMessage("internal_date_out_of_range") from exc
    if captured_at is None:
        captured_at = (clock or (lambda: datetime.now(UTC)))()
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise MalformedMessage("capture_clock_requires_timezone")
    payload = message["payload"]
    details = {
        "sent_at": sent_at.isoformat(),
        "direction": "sent" if "SENT" in labels else "received",
        "subject": headers.get("subject", ""),
        "sender": sender_addresses[0],
        "recipients": sorted(set(recipients)),
        "thread_ref": thread_id,
        "cc": sorted(set(cc)),
        "attachment_refs": sorted(set(_attachment_ids(payload))),
        "action_strings": action_strings or [],
        "commercial_signals": commercial_signals or [],
        "message_url": _validated_view_url(message.get("viewUrl"), thread_id),
    }
    return validate_source_input({
        "intake_version": 1,
        "operation": "upsert",
        "source_kind": "email_message",
        "origin": {
            "provider": "gmail",
            "connection_id": connection_id,
            "object_kind": "message",
            "object_id": message_id,
            "revision": history_id,
        },
        "captured_at": captured_at.isoformat(),
        "details": details,
    })
