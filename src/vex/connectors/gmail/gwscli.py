"""Bounded, read-only transport for Google's Workspace CLI Gmail commands."""

from __future__ import annotations

import json
import os
import re
import selectors
import shutil
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .client import AuthorizationError, GmailClientError, RetryableError

DEFAULT_CLI_VERSION = "1.0.6.1026726559"
MAX_THREADS_PER_PAGE = 10
MAX_PAGE_TOKEN_LENGTH = 8192
DEFAULT_MAX_OUTPUT_BYTES = 1_000_000
DEFAULT_TIMEOUT_SECONDS = 30.0
_WINDOW_QUERY = re.compile(r"after:(\d+) before:(\d+) -in:drafts\Z")
_LOCAL_PAGE_PREFIX = "gwscli-page-v1:"
_READ_SCOPES = {
    "https://www.googleapis.com/auth/gmail.messages.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
}


class GwsCliGmailClient:
    """Adapt `gwscli` read-only search and metadata reads to GmailClient.

    `get_thread` is restricted to METADATA_ONLY and requires explicit opt-in
    because the CLI may otherwise pause for human approval on every thread.
    """

    def __init__(
        self,
        binary_path: str | Path | None = None,
        *,
        expected_version: str = DEFAULT_CLI_VERSION,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
        allow_thread_metadata_reads: bool = False,
        content_mode: bool = False,
    ) -> None:
        resolved = str(binary_path) if binary_path is not None else shutil.which("gwscli")
        if not resolved or not Path(resolved).is_absolute():
            raise ValueError("gwscli binary_path must be an absolute path")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if max_output_bytes < 1024:
            raise ValueError("max_output_bytes must be at least 1024")
        self.binary_path = resolved
        self.expected_version = expected_version
        self.timeout_seconds = timeout_seconds
        self.max_output_bytes = max_output_bytes
        self.allow_thread_metadata_reads = allow_thread_metadata_reads
        self.content_mode = content_mode
        self._preflight_checked = False
        self._message_cache: dict[str, dict[str, Any]] = {}

    def list_messages(
        self, *, query: str, page_token: str | None, page_size: int
    ) -> dict[str, Any]:
        bounds = _WINDOW_QUERY.fullmatch(query)
        if bounds is None:
            raise GmailClientError("query_not_allowlisted")
        if not 1 <= page_size <= 50:
            raise GmailClientError("page_size_invalid")
        if page_token is not None and (
            not isinstance(page_token, str) or not page_token or len(page_token) > MAX_PAGE_TOKEN_LENGTH
        ):
            raise GmailClientError("page_token_malformed")
        after, before = int(bounds.group(1)), int(bounds.group(2))
        if before <= after:
            raise GmailClientError("query_window_invalid")

        cli_query = _cli_date_query(after, before)
        provider_token, offset = _decode_page_token(page_token)
        self._message_cache.clear()
        result = self._search_threads(
            cli_query,
            provider_token,
            MAX_THREADS_PER_PAGE,
        )
        thread_refs, next_token = self._thread_refs(result)
        message_ids = self._enumerate_messages(thread_refs, after=after, before=before)
        fingerprint = _page_fingerprint(message_ids, self._message_cache)
        if offset and _decode_fingerprint(page_token) != fingerprint:
            raise GmailClientError("continuation_page_drift")
        if offset > len(message_ids):
            raise GmailClientError("page_token_malformed")
        end = min(offset + page_size, len(message_ids))
        selected = message_ids[offset:end]
        self._message_cache = {message_id: self._message_cache[message_id] for message_id in selected}
        if end < len(message_ids):
            next_token = _encode_page_token(provider_token, end, fingerprint)
        elif next_token is not None:
            next_token = _encode_page_token(next_token, 0, None)
        return {
            "messages": [{"id": message_id} for message_id in selected],
            **({"nextPageToken": next_token} if next_token else {}),
        }

    def get_message(self, message_id: str) -> dict[str, Any]:
        metadata = self._message_cache.pop(message_id, None)
        if metadata is None:
            raise GmailClientError("message_not_in_current_search_page")
        if not self.content_mode:
            return metadata
        self._ensure_preflight()
        result = self._run_json([self.binary_path, "gmail", "get_message", "--messageId", message_id,
                                 "--messageFormat", "PLAIN_TEXT"])
        if result.get("id") != message_id:
            raise GmailClientError("message_identity_mismatch")
        normalized = self._normalize_message(metadata["threadId"], result, content_mode=True)
        return normalized

    def _ensure_preflight(self) -> None:
        if self._preflight_checked:
            return
        _, scopes = self.session_status()
        if not _READ_SCOPES.intersection(scopes):
            raise AuthorizationError("gmail_read_scope_missing")
        self._preflight_checked = True

    def session_status(self) -> tuple[str | None, set[str]]:
        """Return the pinned CLI's active user and explicit grants."""
        stdout = self._invoke([self.binary_path, "version"])
        if stdout.decode("utf-8", errors="replace").strip() != f"gwscli version {self.expected_version}":
            raise GmailClientError("cli_version_mismatch")
        status = self._invoke([self.binary_path, "auth", "status"]).decode("utf-8", errors="replace")
        _, _, grants = status.partition("Granted the following scopes:\n")
        scope_list = re.match(r"(?:[ \t]+- \S+\n?)+", grants)
        scopes = {line.strip()[2:] for line in scope_list[0].splitlines()} if scope_list else set()
        _, _, user_text = status.partition("Logged in as the following user:\n")
        try:
            user, _ = json.JSONDecoder().raw_decode(user_text.lstrip())
        except ValueError:
            user = None
        email = user.get("emailAddress") if isinstance(user, dict) else None
        return (email.casefold() if isinstance(email, str) and "@" in email else None), scopes

    def _search_threads(
        self, query: str, page_token: str | None, page_size: int
    ) -> dict[str, Any]:
        self._ensure_preflight()
        args = [
            self.binary_path,
            "gmail",
            "search_threads",
            "--query",
            query,
            "--pageSize",
            str(page_size),
            "--view",
            "THREAD_VIEW_IDS_ONLY",
        ]
        if page_token is not None:
            args.extend(["--pageToken", page_token])
        result = self._run_json(args)
        if "omittedContent" in result:
            raise GmailClientError("search_results_omitted")
        return result

    def _get_thread_metadata(self, thread_id: str) -> dict[str, Any]:
        if not self.allow_thread_metadata_reads:
            raise GmailClientError("metadata_thread_reads_require_explicit_cli_approval")
        args = [
            self.binary_path,
            "gmail",
            "get_thread",
            "--threadId",
            thread_id,
            "--messageFormat",
            "METADATA_ONLY",
        ]
        result = self._run_json(args)
        if "omittedContent" in result:
            raise GmailClientError("thread_messages_omitted")
        return result

    def _thread_refs(
        self, result: dict[str, Any]
    ) -> tuple[list[str], str | None]:
        threads = result.get("threads", [])
        if not isinstance(threads, list):
            raise GmailClientError("threads_not_list")
        refs: list[str] = []
        for thread in threads:
            if not isinstance(thread, dict):
                raise GmailClientError("thread_reference_malformed")
            thread_id = thread.get("id")
            if not isinstance(thread_id, str) or not thread_id:
                raise GmailClientError("thread_id_missing")
            refs.append(thread_id)
        token = result.get("nextPageToken")
        if token is not None and (not isinstance(token, str) or not token):
            raise GmailClientError("page_token_malformed")
        return refs, token

    def _enumerate_messages(
        self,
        thread_ids: list[str],
        *,
        after: int,
        before: int,
    ) -> list[str]:
        selected: list[str] = []
        for thread_id in thread_ids:
            thread = self._get_thread_metadata(thread_id)
            if thread.get("id") != thread_id:
                raise GmailClientError("thread_identity_mismatch")
            messages = thread.get("messages")
            if not isinstance(messages, list):
                raise GmailClientError("thread_messages_malformed")
            for metadata in messages:
                if not isinstance(metadata, dict):
                    raise GmailClientError("thread_message_malformed")
                normalized = self._normalize_message(thread_id, metadata)
                timestamp = _message_timestamp(normalized)
                if timestamp < after or timestamp >= before:
                    continue
                labels = normalized["labelIds"]
                if {"DRAFT", "SPAM", "TRASH"}.intersection(labels):
                    continue
                message_id = normalized["id"]
                self._message_cache[message_id] = normalized
                selected.append(message_id)
        return list(dict.fromkeys(selected))

    @staticmethod
    def _normalize_message(thread_id: str, metadata: dict[str, Any], *, content_mode: bool = False) -> dict[str, Any]:
        message_id = metadata.get("id")
        date_value = metadata.get("date")
        internal_date = metadata.get("internalDate")
        history_id = metadata.get("historyId")
        sender = metadata.get("sender")
        recipients = metadata.get("toRecipients", [])
        cc = metadata.get("ccRecipients", [])
        labels = metadata.get("labelIds", [])
        if not isinstance(message_id, str) or not message_id:
            raise GmailClientError("message_id_missing")
        if not isinstance(sender, str):
            raise GmailClientError("message_metadata_missing")
        if not isinstance(recipients, list) or not all(isinstance(x, str) for x in recipients):
            raise GmailClientError("message_recipients_malformed")
        if not isinstance(cc, list) or not all(isinstance(x, str) for x in cc):
            raise GmailClientError("message_cc_malformed")
        if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
            raise GmailClientError("message_labels_malformed")
        if isinstance(internal_date, (str, int)) and str(internal_date).isdigit():
            normalized_internal_date = str(internal_date)
        else:
            if not isinstance(date_value, str):
                raise GmailClientError("message_metadata_missing")
            try:
                parsed_date = datetime.fromisoformat(date_value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise GmailClientError("message_date_malformed") from exc
            if parsed_date.tzinfo is None or parsed_date.utcoffset() is None:
                raise GmailClientError("message_date_timezone_missing")
            normalized_internal_date = str(int(parsed_date.astimezone(UTC).timestamp() * 1000))
        if history_id is not None and not (isinstance(history_id, str) and history_id):
            raise GmailClientError("message_history_id_malformed")

        header_values = [("From", sender)]
        if recipients:
            header_values.append(("To", ", ".join(recipients)))
        if cc:
            header_values.append(("Cc", ", ".join(cc)))
        # METADATA_ONLY omits subject, body, snippet and attachment metadata.
        subject = metadata.get("subject", "")
        if not isinstance(subject, str):
            raise GmailClientError("message_subject_malformed")
        header_values.append(("Subject", subject))
        message = {
            "id": message_id,
            "threadId": thread_id,
            "internalDate": normalized_internal_date,
            "labelIds": labels,
            "payload": {
                "headers": [{"name": name, "value": value} for name, value in header_values],
                "parts": [],
            },
        }
        if history_id is not None:
            message["historyId"] = history_id
        if content_mode:
            body = metadata.get("plaintextBody", "")
            if not isinstance(body, str) or len(body.encode("utf-8")) > 512_000:
                raise GmailClientError("message_body_invalid_or_too_large")
            message["plaintextBody"] = body
            if isinstance(metadata.get("viewUrl"), str):
                message["viewUrl"] = metadata["viewUrl"]
        return message

    def _run_json(self, args: list[str]) -> dict[str, Any]:
        stdout = self._invoke(args)
        try:
            value = json.loads(stdout)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise GmailClientError("response_json_invalid") from exc
        if not isinstance(value, dict):
            raise GmailClientError("response_not_object")
        if "omittedContent" in value:
            raise GmailClientError("provider_content_omitted")
        if "error" in value or "errors" in value:
            raise GmailClientError("provider_error_or_omission")
        return value

    def _invoke(self, args: list[str]) -> bytes:
        try:
            process = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                close_fds=True,
            )
        except OSError as exc:
            raise GmailClientError("cli_unavailable") from exc

        assert process.stdout is not None and process.stderr is not None
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ, "stdout")
        selector.register(process.stderr, selectors.EVENT_READ, "stderr")
        buffers = {"stdout": bytearray(), "stderr": bytearray()}
        total = 0
        deadline = time.monotonic() + self.timeout_seconds
        try:
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    process.kill()
                    process.wait()
                    raise RetryableError("cli_timeout")
                events = selector.select(remaining)
                if not events:
                    process.kill()
                    process.wait()
                    raise RetryableError("cli_timeout")
                for key, _ in events:
                    chunk = os.read(
                        key.fileobj.fileno(), min(65536, self.max_output_bytes + 1 - total)
                    )
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    total += len(chunk)
                    if total > self.max_output_bytes:
                        process.kill()
                        process.wait()
                        raise GmailClientError("cli_output_limit_exceeded")
                    buffers[key.data].extend(chunk)
            return_code = process.wait(timeout=max(0.01, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.wait()
            raise RetryableError("cli_timeout") from exc
        finally:
            selector.close()
            process.stdout.close()
            process.stderr.close()

        if return_code != 0:
            diagnostic = (bytes(buffers["stderr"]) + bytes(buffers["stdout"])).decode(
                "utf-8", errors="replace"
            ).casefold()
            if "confirmation required" in diagnostic or "approval_choice" in diagnostic:
                raise GmailClientError("interactive_confirmation_required")
            if any(term in diagnostic for term in ("429", "rate limit", "quota", "temporarily unavailable")):
                raise RetryableError("cli_retryable_failure")
            if any(
                term in diagnostic
                for term in (
                    "401", "403", "unauthorized", "forbidden", "insufficient scope",
                    "failed to obtain authorization token", "run gwscli auth login",
                )
            ):
                raise AuthorizationError("cli_authorization_failure")
            raise GmailClientError("cli_command_failed")
        return bytes(buffers["stdout"])


def _message_timestamp(message: dict[str, Any]) -> int:
    try:
        return int(message["internalDate"]) // 1000
    except (KeyError, TypeError, ValueError) as exc:
        raise GmailClientError("message_timestamp_missing") from exc


def _cli_date_query(after: int, before: int) -> str:
    """Broaden seconds to Gmail's documented date syntax, then filter locally."""
    after_day = datetime.fromtimestamp(after, UTC).date() - timedelta(days=1)
    before_day = datetime.fromtimestamp(before, UTC).date() + timedelta(days=1)
    return f"after:{after_day:%Y/%m/%d} before:{before_day:%Y/%m/%d} -in:drafts"


def _encode_page_token(provider_token: str | None, offset: int, fingerprint: str | None = None) -> str:
    import base64

    payload = json.dumps({"provider_token": provider_token, "offset": offset, "fingerprint": fingerprint}, separators=(",", ":"))
    return _LOCAL_PAGE_PREFIX + base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def _decode_page_token(token: str | None) -> tuple[str | None, int]:
    if token is None:
        return None, 0
    if not token.startswith(_LOCAL_PAGE_PREFIX):
        # Checkpoints created by the earlier transport version may contain a raw CLI token.
        return token, 0
    import base64

    try:
        encoded = token[len(_LOCAL_PAGE_PREFIX):]
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        payload = json.loads(raw)
    except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise GmailClientError("page_token_malformed") from exc
    if (
        not isinstance(payload, dict)
        or payload.keys() not in ({"provider_token", "offset"}, {"provider_token", "offset", "fingerprint"})
        or (payload["provider_token"] is not None and not isinstance(payload["provider_token"], str))
        or not isinstance(payload["offset"], int)
        or isinstance(payload["offset"], bool)
        or payload["offset"] < 0
    ):
        raise GmailClientError("page_token_malformed")
    return payload["provider_token"], payload["offset"]


def _decode_fingerprint(token: str | None) -> str | None:
    if token is None or not token.startswith(_LOCAL_PAGE_PREFIX):
        return None
    import base64
    try:
        raw = base64.urlsafe_b64decode(token[len(_LOCAL_PAGE_PREFIX):] + "=" * (-len(token[len(_LOCAL_PAGE_PREFIX):]) % 4))
        return json.loads(raw).get("fingerprint")
    except (ValueError, UnicodeError, json.JSONDecodeError, AttributeError):
        return None


def _page_fingerprint(ids: list[str], metadata: dict[str, dict[str, Any]]) -> str:
    import hashlib
    raw = json.dumps([(key, metadata[key].get("threadId")) for key in ids], separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()
