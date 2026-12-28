"""Stable opaque conversation and sender references for WhatsApp ingestion.

Conversation and sender identity is derived from the verified canonical JID with
a connection-local secret so the raw JID and phone number never enter F03 inputs,
diagnostics, Markdown, or the search index. The secret is persisted in OS-backed
storage (macOS Keychain) so state recovery preserves identity. Tests inject a
fixed secret; production loads or creates the per-connection secret once.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import subprocess

MIN_SECRET_BYTES = 32


class IdentityError(ValueError):
    """The connection identity secret is unavailable or invalid."""


class IdentityMapper:
    """Deterministic pseudonymous refs; the same (secret, JID) always maps alike."""

    def __init__(self, secret: bytes, *, self_jid: str | None = None):
        if not isinstance(secret, (bytes, bytearray)) or len(secret) < MIN_SECRET_BYTES:
            raise IdentityError("identity_secret_invalid")
        self._secret = bytes(secret)
        self.self_jid = self_jid

    def conversation_ref(self, chat_jid: str) -> str:
        return "wa_conv_" + self._ref("conversation", chat_jid)

    def sender_ref(self, sender_jid: str) -> str:
        return "wa_sender_" + self._ref("sender", sender_jid)

    def self_sender_ref(self) -> str | None:
        """Sender ref for outgoing messages when the row carries no sender JID."""
        if not self.self_jid:
            return None
        return self.sender_ref(self.self_jid)

    def _ref(self, kind: str, jid: str) -> str:
        if not jid or not isinstance(jid, str):
            raise IdentityError("identity_jid_invalid")
        canonical = jid.strip().casefold()
        digest = hmac.new(self._secret, f"{kind}:{canonical}".encode("utf-8"),
                          hashlib.sha256).hexdigest()
        return digest[:24]


class MacOSKeychainSecret:
    """Per-connection random secret stored in the logged-in user's Keychain."""

    SERVICE = "vex-whatsapp-identity"

    def get_secret(self, vault_id: str, connection_id: str) -> bytes:
        account = f"{vault_id}:{connection_id}"
        found = subprocess.run(["security", "find-generic-password", "-s", self.SERVICE,
                                "-a", account, "-w"], capture_output=True, check=False)
        if found.returncode == 0:
            try:
                secret = bytes.fromhex(found.stdout.decode().strip())
            except ValueError as exc:
                raise IdentityError("identity_secret_invalid") from exc
            if len(secret) >= MIN_SECRET_BYTES:
                return secret
            raise IdentityError("identity_secret_invalid")
        secret = secrets.token_bytes(MIN_SECRET_BYTES)
        saved = subprocess.run(["security", "add-generic-password", "-U", "-s", self.SERVICE,
                                "-a", account, "-w", secret.hex()], capture_output=True, check=False)
        if saved.returncode:
            raise IdentityError("identity_keychain_unavailable")
        return secret