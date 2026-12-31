"""Typed outcomes for local Git synchronization."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

SyncStatus = Literal[
    "up_to_date",
    "local_only",
    "synced",
    "dirty_worktree",
    "invalid_candidate",
    "conflict",
    "remote_unavailable",
    "remote_advanced",
    "receive_refused",
]


@dataclass(frozen=True)
class SyncDiagnostic:
    path: str
    message: str
    field: str | None = None


@dataclass(frozen=True)
class SyncResult:
    status: SyncStatus
    local_head: str | None
    remote_head: str | None
    candidate_head: str | None = None
    conflict_id: str | None = None
    diagnostics: tuple[SyncDiagnostic, ...] = ()


@dataclass(frozen=True)
class CandidateValidation:
    valid: bool
    accepted_commit: str | None
    candidate_commit: str
    diagnostics: tuple[SyncDiagnostic, ...] = ()


@dataclass(frozen=True)
class ConflictVersion:
    commit: str
    data: bytes | None
    revision: str | None = None


@dataclass(frozen=True)
class ConflictEntry:
    path: str
    record_id: str | None
    fields: tuple[str, ...]
    reason: str
    base: ConflictVersion
    local: ConflictVersion
    incoming: ConflictVersion


@dataclass(frozen=True)
class ConflictInspection:
    conflict_id: str
    base_commit: str
    local_commit: str
    incoming_commit: str
    remote: str
    branch: str
    entries: tuple[ConflictEntry, ...] = field(default_factory=tuple)


class SyncFailure(Exception):
    """An unsupported branch state or local infrastructure failure."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
