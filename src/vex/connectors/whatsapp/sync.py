"""Bounded sync supervisor for one bound wacli store.

The supervisor owns the single archive-writing operation: one bounded
``wacli sync --once`` run with a fixed deadline, serialized per store so sync
and extraction never interleave. The lock is released on deadline or failure.
Incomplete or stale sync is reported separately from the latest message time,
and a deferred or failed sync never blocks an unrelated connection.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable

from .client import (
    AuthorizationError,
    RetryableError,
    StoreUnavailableError,
    WacliClient,
    WacliClientError,
)


@dataclass(frozen=True)
class SyncResult:
    """Sanitized sync outcome; never carries message text or store internals."""

    status: str  # complete | idle | timeout | unauthorized | unavailable | incomplete
    detail_code: str | None = None
    last_sync_at: str | None = None
    message_count: int | None = None
    incomplete: bool = False

    @property
    def usable(self) -> bool:
        """True when a readable archive exists after this sync attempt."""
        return self.status in {"complete", "idle"}


class SyncSupervisor:
    """Serialize and bound one store's sync operation around an injected client."""

    def __init__(self, client: WacliClient, *, lock: Callable[[], object] | None = None,
                 clock: Callable[[], float] | None = None):
        self.client = client
        self._lock = lock() if lock is not None else threading.Lock()
        self.clock = clock

    def run(self) -> SyncResult:
        acquired = self._lock.acquire(timeout=0)
        if not acquired:
            # Another sync or extraction owns the store; coalesce without blocking.
            return SyncResult(status="incomplete", detail_code="store_lock_busy", incomplete=True)
        try:
            try:
                self.client.sync_once()
            except Exception as exc:  # noqa: BLE001 - classify, never leak provider text
                return self._classify_failure(exc)
            return self._describe_archive()
        finally:
            self._lock.release()

    def _classify_failure(self, exc: BaseException) -> SyncResult:
        if isinstance(exc, RetryableError) and exc.code == "timeout":
            return SyncResult(status="timeout", detail_code="sync_deadline", incomplete=True)
        if isinstance(exc, AuthorizationError):
            return SyncResult(status="unauthorized", detail_code=exc.code)
        if isinstance(exc, StoreUnavailableError):
            return SyncResult(status="unavailable", detail_code=exc.code)
        if isinstance(exc, WacliClientError):
            return SyncResult(status="incomplete", detail_code=exc.code, incomplete=True)
        return SyncResult(status="incomplete", detail_code="sync_failed", incomplete=True)

    def _describe_archive(self) -> SyncResult:
        try:
            health = self.client.doctor()
        except WacliClientError as exc:
            return SyncResult(status="incomplete", detail_code=exc.code, incomplete=True)
        if health.get("session_revoked") is True:
            return SyncResult(status="unauthorized", detail_code="session_revoked")
        if health.get("authenticated") is not True:
            return SyncResult(status="unauthorized", detail_code="unauthenticated")
        store = health.get("store") if isinstance(health.get("store"), dict) else {}
        count = store.get("messages")
        return SyncResult(
            status="complete",
            last_sync_at=health.get("last_sync_at") if isinstance(health.get("last_sync_at"), str)
            else store.get("last_sync_at"),
            message_count=count if isinstance(count, int) else None,
            incomplete=False,
        )