"""Fixed read-only transport for the pinned local ``wacli`` executable.

Arguments are built directly from the C04-verified command shapes; the binary,
store directory, and every flag are fixed here so the worker cannot reach a
provider mutation, pairing, account-management, follow-mode, media-download, or
general-shell action. stdout is parsed as the wacli JSON envelope; the cursor
hint wacli prints to stderr is ignored. Output is bounded and provider error
bodies stay in memory.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any, Callable

from .client import (
    AuthorizationError,
    CursorExpiredError,
    MessageNotFound,
    RetryableError,
    StoreUnavailableError,
    WacliClientError,
)

PINNED_WACLI_VERSION = "0.25.1"
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
# One bounded backlog sync can exceed two minutes on a large archive (the live
# pilot store measured ~150s); the deadline bounds it and leaves headroom for a
# slower device or larger archive. Raise only when a store needs more time.
SYNC_DEADLINE_SECONDS = 300.0

# The single bounded sync operation the supervisor owns (C04 command shape).
SYNC_FLAGS = ("--once", "--idle-exit", "20s", "--presence-mode", "quiet",
              "--max-messages", "10000", "--max-db-size", "250MB")


class WacliCliClient:
    """Read one bound local store through fixed read-only wacli actions.

    The store directory is absolute and private (outside Git); the authenticated
    self identity and store binding are verified by the caller via ``doctor``
    and the changes anchor before any content read.
    """

    def __init__(self, binary: str | None = None, *, store_dir: str,
                 timeout: float = 30.0, sync_timeout: float = SYNC_DEADLINE_SECONDS,
                 runner: Callable[..., subprocess.CompletedProcess[str]] | None = None):
        resolved = binary or shutil.which("wacli")
        if not resolved:
            raise ValueError("wacli executable was not found")
        if not store_dir or not store_dir.startswith("/"):
            raise ValueError("wacli store must be an absolute private directory")
        self.binary = resolved
        self.store_dir = store_dir
        self.timeout = timeout
        self.sync_timeout = sync_timeout
        self.runner = runner or subprocess.run

    # -- health ---------------------------------------------------------------
    def doctor(self) -> dict[str, Any]:
        return self._run(["--store", self.store_dir, "--read-only", "--json", "doctor"],
                         self.timeout)

    # -- bootstrap anchor and incremental journal -----------------------------
    def changes_checkpoint(self) -> dict[str, Any]:
        return self._run(["--store", self.store_dir, "--read-only", "--json",
                          "messages", "changes", "--checkpoint"], self.timeout)

    def changes_since(self, token: str, *, limit: int) -> dict[str, Any]:
        if not token or limit < 1:
            raise WacliClientError("invalid_journal_request")
        return self._run(["--store", self.store_dir, "--read-only", "--json",
                          "messages", "changes", "--since", token, "--limit", str(limit)],
                         self.timeout)

    # -- scoped history and current reads -------------------------------------
    def list_messages(self, chat_jid: str, *, limit: int,
                      cursor: str | None, after: str | None) -> dict[str, Any]:
        if not chat_jid or limit < 1:
            raise WacliClientError("invalid_list_request")
        args = ["--store", self.store_dir, "--read-only", "--json",
                "messages", "list", "--chat", chat_jid, "--asc", "--limit", str(limit)]
        if cursor:
            args.extend(["--cursor", cursor])
        if after:
            args.extend(["--after", after])
        return self._run(args, self.timeout)

    def show_message(self, chat_jid: str, msg_id: str) -> dict[str, Any]:
        if not chat_jid or not msg_id:
            raise WacliClientError("invalid_show_request")
        data = self._run(["--store", self.store_dir, "--read-only", "--json",
                          "messages", "show", "--chat", chat_jid, "--id", msg_id],
                         self.timeout)
        if not isinstance(data, dict):
            raise WacliClientError("message_shape_malformed")
        return data

    # -- the single bounded sync the supervisor owns --------------------------
    def sync_once(self) -> dict[str, Any]:
        return self._run(["--store", self.store_dir, "sync", *SYNC_FLAGS, "--json"],
                         self.sync_timeout)

    # -- envelope parsing -----------------------------------------------------
    def _run(self, args: list[str], timeout: float) -> dict[str, Any]:
        argv = [self.binary, *args]
        try:
            result = self.runner(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                 text=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RetryableError("timeout") from exc
        except OSError as exc:
            raise WacliClientError("process_unavailable") from exc
        if len(result.stdout.encode("utf-8")) > MAX_OUTPUT_BYTES:
            raise WacliClientError("response_too_large")
        try:
            envelope = json.loads(result.stdout)
        except (json.JSONDecodeError, TypeError) as exc:
            if result.returncode:
                self._raise_process_error(result.stderr)
            raise WacliClientError("response_not_json") from exc
        if not isinstance(envelope, dict):
            raise WacliClientError("response_not_object")
        if envelope.get("success") is not True:
            error = envelope.get("error")
            text = error if isinstance(error, str) else json.dumps(error, default=str)
            self._raise_envelope_error(text, result.returncode)
        data = envelope.get("data")
        if not isinstance(data, dict):
            raise WacliClientError("data_not_object")
        return data

    @staticmethod
    def _raise_process_error(stderr: str) -> None:
        text = (stderr or "").lower()
        if "revoked" in text or "unauthoriz" in text or "session" in text:
            raise AuthorizationError("unauthorized")
        if "lock" in text or "busy" in text or "deadline" in text:
            raise RetryableError("store_lock_busy")
        raise WacliClientError("process_failed")

    @staticmethod
    def _raise_envelope_error(text: str, returncode: int) -> None:
        lowered = text.lower()
        if "no rows in result set" in lowered:
            raise MessageNotFound("not_found")
        if "no such file" in lowered or "not an archive" in lowered or "store_error" in lowered:
            raise StoreUnavailableError("store_unavailable")
        if "revoked" in lowered or "unauthoriz" in lowered or "not authenticated" in lowered:
            raise AuthorizationError("unauthorized")
        if "expired" in lowered or "invalid checkpoint" in lowered or "stale cursor" in lowered:
            raise CursorExpiredError("cursor_expired")
        if "lock" in lowered or "busy" in lowered or "deadline" in lowered:
            raise RetryableError("store_lock_busy")
        if returncode:
            raise RetryableError("process_failed")
        raise WacliClientError("wacli_error")