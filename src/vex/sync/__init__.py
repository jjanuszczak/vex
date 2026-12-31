"""Offline Git synchronization for Vex vaults."""

from .engine import (
    install_bare_repo_gate,
    inspect_conflict,
    receive_sync,
    resolve_conflict,
    sync,
    validate_candidate,
)
from .types import (
    CandidateValidation,
    ConflictEntry,
    ConflictInspection,
    ConflictVersion,
    SyncDiagnostic,
    SyncFailure,
    SyncResult,
)

__all__ = [
    "CandidateValidation",
    "ConflictEntry",
    "ConflictInspection",
    "ConflictVersion",
    "SyncDiagnostic",
    "SyncFailure",
    "SyncResult",
    "install_bare_repo_gate",
    "inspect_conflict",
    "receive_sync",
    "resolve_conflict",
    "sync",
    "validate_candidate",
]
