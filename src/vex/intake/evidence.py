"""Encrypted device-local evidence storage for explicit offline review."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class EvidenceError(ValueError):
    """Evidence is unavailable, out of scope, expired or invalid."""


class KeyProvider(Protocol):
    def get_key(self, vault_id: str) -> bytes: ...


class MacOSKeychain:
    """Per-vault random AES key stored in the logged-in user's Keychain."""

    def get_key(self, vault_id: str) -> bytes:
        service, account = "vex-local-evidence", vault_id
        found = subprocess.run(["security", "find-generic-password", "-s", service,
                                "-a", account, "-w"], capture_output=True, check=False)
        if found.returncode == 0:
            try:
                key = bytes.fromhex(found.stdout.decode().strip())
            except ValueError as exc:
                raise EvidenceError("keychain_key_invalid") from exc
            if len(key) == 32:
                return key
            raise EvidenceError("keychain_key_invalid")
        key = secrets.token_bytes(32)
        saved = subprocess.run(["security", "add-generic-password", "-U", "-s", service,
                                "-a", account, "-w", key.hex()], capture_output=True, check=False)
        if saved.returncode:
            raise EvidenceError("keychain_unavailable")
        return key


@dataclass(frozen=True)
class EvidenceCapture:
    vault_id: str
    connection_id: str
    source_id: str
    provider_revision: str | None
    content: str | None
    state: str = "present"
    retention_days: int = 30


class EvidenceStore:
    """AES-GCM file store outside repositories, scoped and revision pinned."""

    def __init__(self, root: str | Path, keys: KeyProvider, *, clock=None,
                 forbidden_roots: tuple[str | Path, ...] = ()):
        self.root = Path(root).expanduser().resolve()
        self.clock = clock or (lambda: datetime.now(UTC))
        if self.root.exists() and self.root.is_symlink():
            raise EvidenceError("evidence_root_symlink")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        for forbidden in forbidden_roots:
            resolved = Path(forbidden).expanduser().resolve()
            if self.root == resolved or resolved in self.root.parents:
                raise EvidenceError("evidence_root_forbidden")
        self.keys = keys

    @staticmethod
    def reference(vault_id: str, connection_id: str, source_id: str) -> str:
        return hashlib.sha256(f"{vault_id}\0{connection_id}\0{source_id}".encode()).hexdigest()

    def put(self, capture: EvidenceCapture) -> dict:
        if capture.state not in {"present", "empty", "unavailable", "failed", "truncated"}:
            raise EvidenceError("content_state_invalid")
        if capture.state == "present" and capture.content is None:
            raise EvidenceError("content_missing")
        if capture.content is not None and len(capture.content.encode("utf-8")) > 1_000_000:
            raise EvidenceError("content_too_large")
        now = self.clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise EvidenceError("capture_clock_invalid")
        ref = self.reference(capture.vault_id, capture.connection_id, capture.source_id)
        payload = {"vault_id": capture.vault_id, "connection_id": capture.connection_id,
                   "source_id": capture.source_id, "provider_revision": capture.provider_revision,
                   "state": capture.state, "content": capture.content,
                   "captured_at": now.isoformat(),
                   "expires_at": (now + timedelta(days=min(capture.retention_days, 30))).isoformat()}
        clear = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        revision = hashlib.sha256(clear).hexdigest()
        aad = f"{ref}:{revision}".encode()
        nonce = secrets.token_bytes(12)
        encrypted = AESGCM(self.keys.get_key(capture.vault_id)).encrypt(nonce, clear, aad)
        final = self.root / f"{ref}.{revision}.evx"
        temp = self.root / f".{ref}.{secrets.token_hex(8)}.stage"
        temp.write_bytes(b"VEXE1" + nonce + encrypted)
        temp.chmod(0o600)
        with temp.open("rb") as staged:
            os.fsync(staged.fileno())
        os.replace(temp, final)
        directory_fd = os.open(self.root, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        return {"reference": ref, "revision": revision, "state": capture.state,
                "captured_at": payload["captured_at"], "expires_at": payload["expires_at"]}

    def capture_callback(self, *, actor_id: str, audience: str):
        """Return the adapter handoff; the object is fsynced before poll returns."""
        def capture(connection, source, content: str | None, state: str) -> str:
            if not actor_id or not audience or connection.vault_id == "":
                raise EvidenceError("evidence_policy_missing")
            result = self.put(EvidenceCapture(
                vault_id=connection.vault_id,
                connection_id=connection.connection_id,
                source_id=source.origin.object_id,
                provider_revision=source.origin.revision,
                content=content,
                state=state,
                retention_days=7 if state in {"unavailable", "failed", "truncated"} else 30,
            ))
            return f"{result['reference']}@{result['revision']}"
        return capture

    def read(self, *, reference: str, revision: str, vault_id: str,
             connection_id: str, actor_id: str, allowed_actor_id: str) -> dict:
        if actor_id != allowed_actor_id:
            raise EvidenceError("actor_scope_denied")
        path = self.root / f"{reference}.{revision}.evx"
        try:
            data = path.read_bytes()
            key = self.keys.get_key(vault_id)
            payload = json.loads(AESGCM(key).decrypt(data[5:17], data[17:],
                                     f"{reference}:{revision}".encode()))
        except FileNotFoundError as exc:
            raise EvidenceError("evidence_unavailable") from exc
        except Exception as exc:
            raise EvidenceError("evidence_integrity_failed") from exc
        if payload["vault_id"] != vault_id or payload["connection_id"] != connection_id:
            raise EvidenceError("evidence_scope_denied")
        if datetime.fromisoformat(payload["expires_at"]) <= self.clock():
            self.purge(reference, revision)
            raise EvidenceError("evidence_expired")
        return payload

    def purge(self, reference: str, revision: str) -> None:
        (self.root / f"{reference}.{revision}.evx").unlink(missing_ok=True)

    def _scan(self, vault_id: str, *, connection_id: str | None,
              only_expired: bool) -> int:
        """Delete matching evidence files, decrypting with the vault's key."""
        if not self.root.exists():
            return 0
        key = self.keys.get_key(vault_id)
        now = self.clock()
        removed = 0
        for path in sorted(self.root.glob("*.evx")):
            parts = path.name.split(".")
            if len(parts) < 3:
                continue
            reference, revision = parts[0], parts[1]
            try:
                data = path.read_bytes()
                payload = json.loads(AESGCM(key).decrypt(data[5:17], data[17:],
                                                         f"{reference}:{revision}".encode()))
            except Exception:
                continue  # another vault's key, or corrupt; leave it alone
            if payload.get("vault_id") != vault_id:
                continue
            if connection_id is not None and payload.get("connection_id") != connection_id:
                continue
            if only_expired:
                try:
                    expired = datetime.fromisoformat(payload["expires_at"]) <= now
                except (KeyError, ValueError):
                    expired = True
                if not expired:
                    continue
            path.unlink(missing_ok=True)
            removed += 1
        return removed

    def purge_expired(self, vault_id: str, *, connection_id: str | None = None) -> int:
        """Proactively remove evidence whose retention window has elapsed."""
        return self._scan(vault_id, connection_id=connection_id, only_expired=True)

    def count_expiring(self, vault_id: str, *, connection_id: str | None = None,
                       within_days: int = 3) -> int:
        """Count retained evidence nearing expiry for a safe health view; never returns text."""
        if not self.root.exists():
            return 0
        key = self.keys.get_key(vault_id)
        now = self.clock()
        cutoff = now + timedelta(days=within_days)
        count = 0
        for path in sorted(self.root.glob("*.evx")):
            parts = path.name.split(".")
            if len(parts) < 3:
                continue
            reference, revision = parts[0], parts[1]
            try:
                data = path.read_bytes()
                payload = json.loads(AESGCM(key).decrypt(data[5:17], data[17:],
                                                         f"{reference}:{revision}".encode()))
            except Exception:
                continue
            if payload.get("vault_id") != vault_id:
                continue
            if connection_id is not None and payload.get("connection_id") != connection_id:
                continue
            try:
                expires_at = datetime.fromisoformat(payload["expires_at"])
            except (KeyError, ValueError):
                count += 1  # undated evidence is treated as needing attention
                continue
            if expires_at <= cutoff:
                count += 1
        return count

    def purge_connection(self, vault_id: str, connection_id: str) -> int:
        """Remove every evidence file belonging to one connection (revocation)."""
        return self._scan(vault_id, connection_id=connection_id, only_expired=False)
