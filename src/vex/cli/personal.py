"""Provision the default Google connections for a personal pilot vault."""

from __future__ import annotations

import getpass
import os
import subprocess
import uuid
from pathlib import Path

from vex.connectors.gmail import GwsCliGmailClient
from vex.connectors.gmail.client import GmailClientError
from vex.intake import IntakeFailure, IntakeService, PolicyRule
from vex.intake.evidence import EvidenceError, EvidenceStore, MacOSKeychain
from vex.source_contract import ConnectionConfig
from vex.vault import initialize_vault, open_vault
from vex.vault.engine import MARKER

DEFAULT_GOOGLE_PROVIDERS = ("gmail", "google_calendar")
_READ_GRANTS = {
    "gmail": {"gmail.messages.readonly", "gmail.readonly"},
    "google_calendar": {"calendar.events.readonly", "calendar.readonly"},
    "google_drive": {"drive.file"},
}
_FIELDS = {
    "gmail": {"sent_at", "direction", "subject", "sender", "recipients"},
    "google_calendar": {"summary", "status", "starts_at", "ends_at", "all_day", "series_ref", "occurrence_ref"},
}


def google_connection_id(provider: str) -> str:
    return f"{provider}_default"


def active_google_account(client: GwsCliGmailClient, providers: tuple[str, ...]) -> str:
    try:
        email, grants = client.session_status()
    except GmailClientError as exc:
        raise IntakeFailure(exc.code, "gwscli session preflight failed") from exc
    if not email:
        raise IntakeFailure("google_account_unknown", "gwscli did not identify its active user")
    for provider in providers:
        if not any(f"https://www.googleapis.com/auth/{grant}" in grants for grant in _READ_GRANTS[provider]):
            raise IntakeFailure("google_read_scope_missing", f"gwscli lacks an explicit {provider} read grant")
    return email


def _assert_private_location(path: Path) -> None:
    result = subprocess.run(
        ["git", "-C", str(next(p for p in (path, *path.parents) if p.is_dir())),
         "rev-parse", "--is-inside-work-tree"],
        capture_output=True, check=False,
    )
    if result.returncode == 0 and result.stdout.strip() == b"true":
        raise IntakeFailure("private_state_in_git", "private intake state and evidence must be outside Git")


def setup_personal(path: str) -> dict:
    try:
        client = GwsCliGmailClient()
    except ValueError as exc:
        raise IntakeFailure("gwscli_unavailable", "install the pinned gwscli executable") from exc
    account = active_google_account(client, DEFAULT_GOOGLE_PROVIDERS)
    root = Path(path).expanduser().resolve()
    state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")).expanduser().resolve()
    evidence = Path(os.environ.get("VEX_EVIDENCE_DIR", Path.home() / ".local" / "share" / "vex" / "evidence"))
    evidence = evidence.expanduser().resolve()
    for location in (state, evidence):
        if location.is_relative_to(root):
            raise IntakeFailure("private_state_in_vault", "private intake state and evidence must be outside the vault")
        _assert_private_location(location)
    vault = open_vault(root) if (root / MARKER).exists() else initialize_vault(root, f"vault_{uuid.uuid4().hex}")
    keys = MacOSKeychain()
    try:
        EvidenceStore(evidence, keys, forbidden_roots=(vault.root,))
        keys.get_key(vault.vault_id)
    except (OSError, EvidenceError) as exc:
        raise IntakeFailure("evidence_store_unavailable", "macOS Keychain or private evidence storage is unavailable") from exc

    service = IntakeService(vault)
    for provider, kind in (("gmail", "email_message"), ("google_calendar", "calendar_event")):
        connection = ConnectionConfig(
            vault_id=vault.vault_id, provider=provider, connection_id=google_connection_id(provider),
            account_ref=account, collection_ref="primary" if provider == "google_calendar" else None,
        )
        policy = PolicyRule(
            vault_id=vault.vault_id, provider=provider, connection_id=connection.connection_id,
            source_kinds={kind}, owner_id="owner_local", version="personal-google-review-v1",
            confirm_audience=True, allowed_fields=_FIELDS[provider], capture_review_evidence=True,
            actor_id=f"local:{getpass.getuser()}", evidence_audience="private-vault",
        )
        service.configure_default(connection, policy)
    return {"vault_id": vault.vault_id, "root": str(vault.root),
            "providers": list(DEFAULT_GOOGLE_PROVIDERS)}
