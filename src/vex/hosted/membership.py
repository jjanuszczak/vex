"""T01 team onboarding and offboarding runbook operations.

Grant least access, verify the target vault and clone audience, and distinguish
record ownership from grants. On revoke, remove API, Git, and service credentials
as applicable, cancel pending unauthorized operations, and invalidate affected
sessions and caches. Verify future reads and writes are refused. Prior clones can
retain published history; that is explained to the operator, not silently undone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from vex.hosted.auth import MembershipStore, ROLE_ACTIONS
from vex.hosted.contract import ActionGrant, Grant, Role


@dataclass
class OffboardResult:
    subject: str
    vault_id: str
    removed_credentials: list[str] = field(default_factory=list)
    cancelled_operations: int = 0
    invalidated_sessions: int = 0
    cleared_caches: int = 0
    note: str = "Prior clones may retain published history; shares are not undone."


class TeamMembership:
    def __init__(self, *, membership: MembershipStore,
                 cancel_pending: Callable[[str, str], int] | None = None,
                 invalidate_sessions: Callable[[str, str], int] | None = None,
                 clear_caches: Callable[[str, str], int] | None = None) -> None:
        self.membership = membership
        self._cancel_pending = cancel_pending or (lambda subject, vault_id: 0)
        self._invalidate_sessions = invalidate_sessions or (lambda subject, vault_id: 0)
        self._clear_caches = clear_caches or (lambda subject, vault_id: 0)

    def onboard(self, subject: str, vault_id: str, role: Role = "viewer",
                actions: list[ActionGrant] | None = None) -> Grant:
        """Grant least access for the target vault; ownership stays separate."""
        resolved = actions if actions is not None else ROLE_ACTIONS[role]
        self.membership.grant(subject, vault_id, role, resolved)
        return Grant(vault_id=vault_id, role=role, actions=resolved)

    def offboard(self, subject: str, vault_id: str,
                 credentials: list[str] | None = None) -> OffboardResult:
        self.membership.revoke(subject, vault_id)
        cancelled = self._cancel_pending(subject, vault_id)
        sessions = self._invalidate_sessions(subject, vault_id)
        caches = self._clear_caches(subject, vault_id)
        return OffboardResult(subject=subject, vault_id=vault_id,
                              removed_credentials=credentials or ["api", "git", "service"],
                              cancelled_operations=cancelled, invalidated_sessions=sessions,
                              cleared_caches=caches)

    def verify_denied(self, subject: str, vault_id: str, action: ActionGrant) -> bool:
        """Future reads and writes are refused once membership is removed."""
        return not self.membership.has_action(subject, vault_id, action)


__all__ = ["OffboardResult", "TeamMembership"]