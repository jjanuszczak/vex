"""Fixed read-only transport for the installed Google Workspace CLI surface."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from typing import Any, Callable

from .client import AuthorizationError, CalendarClientError, RetryableError

MAX_OUTPUT_BYTES = 8 * 1024 * 1024
CONSOLE_STATUS = re.compile(r"\b(?:http(?: status)?|status(?: code)?|code)\s*[:=]?\s*(\d{3})\b")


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
        if response.get("accessRole") in ("none", "freeBusyReader"):
            raise CalendarClientError("calendar_event_access_unavailable")
        events = response.get("events")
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
        if not isinstance(response.get("id"), str) or not response["id"]:
            raise CalendarClientError("event_shape_malformed")
        if response["id"] != event_id:
            raise CalendarClientError("event_identity_mismatch")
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
        if response.get("isError") is True or "error" in response:
            self._raise_envelope_error(response, result.stderr)
        if "isError" in response and response["isError"] is not False:
            raise CalendarClientError("error_envelope_malformed")
        if result.returncode:
            self._raise_process_error(result.stderr)
        return response

    @staticmethod
    def _raise_envelope_error(response: dict[str, Any], stderr: str) -> None:
        # Inspect provider details only to select a stable diagnostic code.
        details = [stderr]
        content = response.get("content")
        if isinstance(content, list):
            details.extend(block["text"] for block in content
                           if isinstance(block, dict) and isinstance(block.get("text"), str))
        error = response.get("error")
        status = None
        if isinstance(error, dict):
            details.extend(error[key] for key in ("message", "status")
                           if isinstance(error.get(key), str))
            code = error.get("code")
            if type(code) is int:
                status = code
        GwsCliCalendarClient._raise_process_error(
            " ".join(details), status=status, fallback="provider_policy_or_tool_error",
        )

    @staticmethod
    def _raise_process_error(stderr: str, *, status: int | None = None,
                             fallback: str = "command_failed") -> None:
        text = stderr.casefold()
        match = CONSOLE_STATUS.search(text)
        if status is None and match:
            status = int(match[1])
        if any(word in text for word in ("confirmation required", "approval_choice")):
            raise CalendarClientError("interactive_confirmation_required")
        if any(word in text for word in ("dlp", "grounding", "restricted by policy", "policy restriction")):
            raise CalendarClientError("provider_policy_blocked")
        if status == 429 or (status is not None and 500 <= status < 600) or any(
            word in text for word in ("rate limit", "quota", "temporarily unavailable", "timeout")
        ):
            raise RetryableError("provider_temporarily_unavailable")
        if status == 401 or any(word in text for word in (
            "unauthorized", "unauthenticated", "insufficient scope",
            "failed to obtain token", "run gwscli auth login",
        )):
            raise AuthorizationError("authorization_denied")
        if status == 404 or "event not found" in text:
            raise CalendarClientError("resource_not_found")
        if status == 403 or "permission denied" in text:
            raise CalendarClientError("provider_permission_denied")
        raise CalendarClientError(fallback)
