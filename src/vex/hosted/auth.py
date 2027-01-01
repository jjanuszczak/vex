"""T01 authentication and authorization: verified principals, membership, grants.

The principal is resolved from verified runtime identity, never from the request
body. Git author fields, displayed record owners, and request-supplied actor IDs
carry no authority. Vault membership and grants are resolved before any record,
search, proposal, receipt, or event store is opened. Inaccessible vaults and
resources get a consistent non-enumerating denial.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Protocol

from vex.hosted.contract import (
    AccessDeniedResponse,
    ActionGrant,
    Grant,
    Principal,
    Role,
)

# Least-access defaults per role. Connectors receive separate bounded capture
# grants; remote agents default to the minimum needed.
ROLE_ACTIONS: dict[Role, list[ActionGrant]] = {
    "viewer": ["read_search"],
    "contributor": ["read_search", "propose", "apply_edit", "capture"],
    "reviewer": ["read_search", "propose", "apply_edit"],
    "admin": [
        "read_search", "propose", "apply_edit", "membership_admin", "capture",
        "case_supervise",
    ],
    "service": ["read_search", "propose", "apply_edit", "capture"],
    "revoked": [],
}


class TokenVerifier(Protocol):
    """Resolve a runtime credential to a verified principal, or None."""

    def verify(self, token: str) -> Principal | None: ...


class GitHubOAuthVerifier:
    """Resolve a GitHub OAuth token to a verified principal via the GitHub API.

    The numeric GitHub id and login are the verified subject; display name and
    roles come from Vex membership state, never from the request or Git author.
    """

    def __init__(self, *, transport: Any, base_url: str = "https://api.github.com") -> None:
        self._transport = transport
        self._base_url = base_url.rstrip("/")

    def verify(self, token: str) -> Principal | None:
        try:
            status, body = self._transport("GET", f"{self._base_url}/user", token=token)
        except Exception:  # noqa: BLE001 - a broken verifier denies, never guesses
            return None
        if status != 200 or not isinstance(body, dict):
            return None
        login = body.get("login")
        numeric_id = body.get("id")
        if not login or numeric_id is None:
            return None
        return Principal(subject=f"github:{numeric_id}", display_name=str(login))


class MembershipStore:
    """Per-vault membership and grants in separately backed-up scoped state."""

    def __init__(self, state_path: str | Path) -> None:
        self._path = Path(state_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS memberships(
                       subject TEXT NOT NULL, vault_id TEXT NOT NULL,
                       role TEXT NOT NULL, actions TEXT NOT NULL,
                       PRIMARY KEY(subject, vault_id))""")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path)

    def grant(self, subject: str, vault_id: str, role: Role,
              actions: list[ActionGrant] | None = None) -> None:
        resolved = actions if actions is not None else ROLE_ACTIONS[role]
        with self._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO memberships(subject, vault_id, role, actions) VALUES(?,?,?,?)",
                (subject, vault_id, role, json.dumps(resolved)))

    def revoke(self, subject: str, vault_id: str) -> bool:
        with self._connect() as db:
            cur = db.execute("DELETE FROM memberships WHERE subject=? AND vault_id=?",
                             (subject, vault_id))
            return cur.rowcount > 0

    def role(self, subject: str, vault_id: str) -> Role | None:
        with self._connect() as db:
            row = db.execute("SELECT role FROM memberships WHERE subject=? AND vault_id=?",
                             (subject, vault_id)).fetchone()
        return row[0] if row else None

    def grants_for(self, subject: str) -> list[Grant]:
        with self._connect() as db:
            rows = db.execute("SELECT vault_id, role, actions FROM memberships WHERE subject=?",
                              (subject,)).fetchall()
        return [Grant(vault_id=r[0], role=r[1], actions=json.loads(r[2])) for r in rows]

    def has_action(self, subject: str, vault_id: str, action: ActionGrant) -> bool:
        with self._connect() as db:
            row = db.execute("SELECT role, actions FROM memberships WHERE subject=? AND vault_id=?",
                             (subject, vault_id)).fetchone()
        if row is None:
            return False
        if row[0] == "revoked":
            return False
        return action in json.loads(row[1])


class AuthorizationError(Exception):
    """Non-enumerating denial; identical shape for unknown and inaccessible vaults."""

    def __init__(self, response: AccessDeniedResponse | None = None) -> None:
        self.response = response or AccessDeniedResponse()
        super().__init__(self.response.message)


def resolve_principal(verifier: TokenVerifier, token: str | None) -> Principal:
    if not token:
        raise AuthorizationError()
    principal = verifier.verify(token)
    if principal is None:
        raise AuthorizationError()
    return principal


def authorize(membership: MembershipStore, principal: Principal,
              vault_id: str, action: ActionGrant) -> Grant:
    """Resolve membership and the exact action grant before opening any store."""
    if not membership.has_action(principal.subject, vault_id, action):
        raise AuthorizationError()
    role = membership.role(principal.subject, vault_id) or "viewer"
    with membership._connect() as db:
        row = db.execute("SELECT actions FROM memberships WHERE subject=? AND vault_id=?",
                         (principal.subject, vault_id)).fetchone()
    return Grant(vault_id=vault_id, role=role, actions=json.loads(row[0]))


def access_matrix() -> dict[Role, list[ActionGrant]]:
    return {role: list(actions) for role, actions in ROLE_ACTIONS.items()}


__all__ = [
    "ROLE_ACTIONS",
    "AuthorizationError",
    "GitHubOAuthVerifier",
    "MembershipStore",
    "TokenVerifier",
    "access_matrix",
    "authorize",
    "resolve_principal",
]