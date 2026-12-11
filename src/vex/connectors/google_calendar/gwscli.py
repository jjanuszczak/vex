"""Fixed read-only transport for the installed Google Workspace CLI surface."""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any, Callable

from .client import AuthorizationError, CalendarClientError, RetryableError

MAX_OUTPUT_BYTES = 8 * 1024 * 1024


class GwsCliCalendarClient:
    """Read Calendar through gwscli's list_events/get_event actions only.

    The CLI has no syncToken, updatedMin, showDeleted, singleEvents, or
    instances action. This client therefore exposes bounded snapshots, not
    token-based incremental sync. Provider output and error bodies stay in
    memory and are never included in raised diagnostics.
    """

    def __init__(self, binary: str | None = None, *, timeout: float = 30.0,
                 runner: Callable[..., subprocess.CompletedProcess[str]] | None = None):
        resolved = binary or shutil.which("gwscli")
        if not resolved:
            raise ValueError("gwscli executable was not found")
        self.binary = resolved
        self.timeout = timeout
        self.runner = runner or subprocess.run

    def list_events_snapshot(self, calendar_id: str, *, start_time: str, end_time: str,
                             time_zone: str, page_token: str | None,
                             page_size: int) -> dict[str, Any]:
        args = [self.binary, "calendar", "list_events", "--calendarId", calendar_id,
                "--startTime", start_time, "--endTime", end_time,
                "--timeZone", time_zone, "--pageSize", str(page_size)]
        if page_token:
            args.extend(["--pageToken", page_token])
        response = self._run(args)
        events = response.get("events", [])
        if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
            raise CalendarClientError("events_malformed")
        next_token = response.get("nextPageToken")
        if next_token is not None and (not isinstance(next_token, str) or not next_token):
            raise CalendarClientError("page_token_malformed")
        return {"events": events, "nextPageToken": next_token}

    def get_event(self, calendar_id: str, event_id: str) -> dict[str, Any]:
        try:
            response = self._run([self.binary, "calendar", "get_event", "--calendarId", calendar_id,
                                  "--eventId", event_id])
        except CalendarClientError as exc:
            if exc.code == "resource_not_found":
                raise CalendarClientError("event_not_found") from exc
            raise
        if not isinstance(response.get("id"), str):
            raise CalendarClientError("event_shape_malformed")
        return response

    def _run(self, args: list[str]) -> dict[str, Any]:
        try:
            result = self.runner(args, stdin=subprocess.DEVNULL, capture_output=True,
                                 text=True, timeout=self.timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RetryableError("timeout") from exc
        except OSError as exc:
            raise CalendarClientError("process_unavailable") from exc
        if len(result.stdout.encode("utf-8")) > MAX_OUTPUT_BYTES:
            raise CalendarClientError("response_too_large")
        try:
            response = json.loads(result.stdout)
        except (json.JSONDecodeError, TypeError) as exc:
            if result.returncode:
                self._raise_process_error(result.stderr)
            raise CalendarClientError("response_not_json") from exc
        if not isinstance(response, dict):
            raise CalendarClientError("response_not_object")
        if response.get("isError") is True:
            self._raise_envelope_error(response)
        if result.returncode:
            self._raise_process_error(result.stderr)
        return response

    @staticmethod
    def _raise_envelope_error(response: dict[str, Any]) -> None:
        # The CLI may return policy failures in a JSON envelope, sometimes with
        # a nonzero exit. Inspect text only to choose a stable code; never echo it.
        message = " ".join(block.get("text", "") for block in response.get("content", [])
                           if isinstance(block, dict))
        lower = message.casefold()
        if "authoriz" in lower or "permission" in lower:
            raise AuthorizationError("authorization_denied")
        if "not found" in lower or "404" in lower:
            raise CalendarClientError("resource_not_found")
        if "dlp" in lower or "grounding" in lower or "restricted" in lower:
            raise CalendarClientError("provider_policy_blocked")
        raise CalendarClientError("provider_policy_or_tool_error")

    @staticmethod
    def _raise_process_error(stderr: str) -> None:
        text = stderr.casefold()
        if any(word in text for word in ("dlp", "grounding", "restricted by policy")):
            raise CalendarClientError("provider_policy_blocked")
        if any(word in text for word in ("unauthorized", "permission denied", "insufficient scope")):
            raise AuthorizationError("authorization_denied")
        if "404" in text or "not found" in text:
            raise CalendarClientError("resource_not_found")
        if any(word in text for word in ("rate limit", "quota", "temporarily unavailable", "timeout")):
            raise RetryableError("provider_temporarily_unavailable")
        raise CalendarClientError("command_failed")
