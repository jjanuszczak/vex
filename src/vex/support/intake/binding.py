"""CS04 support mailbox binding and pre-live verification.

One configured Gmail support mailbox (or a bounded, explicitly approved
collection) binds through I02's read-only transport boundary and I01's durable
capture policy. Every qualification item is fixture-verified here; live mailbox
access happens only in CS06 after the operator confirms the same checklist.
"""

from __future__ import annotations

from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from vex.intake import IntakeService, PolicyRule
from vex.source_contract import ConnectionConfig
from vex.vault import Vault

# I02's fixed read-only action allowlist. Discovered tools never expand it.
SUPPORT_READ_ACTIONS = frozenset({"search_threads", "get_thread", "get_message"})
GMAIL_PREFERRED_SCOPE = "https://www.googleapis.com/auth/gmail.messages.readonly"
GMAIL_FALLBACK_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
MIN_LOOKBACK_DAYS = 1
MAX_LOOKBACK_DAYS = 180


class SupportBindingError(Exception):
    """Sanitized binding failure with a stable machine readable code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class SupportBinding(BaseModel):
    """Explicit, non-secret support mailbox binding for one vault.

    Credentials never belong here; the qualified ``gwscli`` session carries them.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    vault_id: str = Field(min_length=1)
    connection_id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    account_ref: str = Field(min_length=1)  # the one explicitly authorized mailbox
    record_owner_id: str = Field(min_length=1)
    queue_key: str = Field(min_length=1)
    policy_version: str = Field(min_length=1)
    # Qualification records collected before any live read (I02 section 2).
    pinned_cli_version: str = ""
    verified_actions: frozenset[str] = frozenset()
    granted_scopes: frozenset[str] = frozenset()
    # Optional bounded collection inside the mailbox; None polls the whole mailbox.
    collection_ref: str | None = None
    lookback_days: int = 7
    overlap_seconds: int = 300
    # I01 review-capture policy: durable encrypted evidence for authorized review.
    capture_actor_id: str = ""
    evidence_audience: str = ""
    allowed_fields: frozenset[str] = frozenset()
    clone_audience_confirmed: bool = False
    # Connected model processing stays off unless separately approved for this flow.
    connected_model_approved: bool = False
    # Approved specialist channel reference (privacy/security/fraud/complaint); Vex
    # records escalation, it never sends anything itself.
    specialist_channel: str = ""

    @model_validator(mode="after")
    def validate_window(self) -> SupportBinding:
        if not MIN_LOOKBACK_DAYS <= self.lookback_days <= MAX_LOOKBACK_DAYS:
            raise ValueError(
                f"lookback_days must be between {MIN_LOOKBACK_DAYS} and {MAX_LOOKBACK_DAYS}"
            )
        if self.overlap_seconds < 0:
            raise ValueError("overlap_seconds must be non-negative")
        return self


def verify_preflight(binding: SupportBinding) -> dict[str, Any]:
    """Return the sanitized pre-live checklist; fail closed before any provider read."""
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})

    check("pinned_executable", bool(binding.pinned_cli_version.strip()),
          "pinned_gwscli_version_recorded" if binding.pinned_cli_version else "no_pinned_version")
    check("command_schemas", binding.verified_actions == SUPPORT_READ_ACTIONS,
          "read_action_schemas_verified" if binding.verified_actions == SUPPORT_READ_ACTIONS
          else "verified_actions_do_not_match_read_allowlist")
    scopes = set(binding.granted_scopes)
    check("read_grant", bool(scopes & {GMAIL_PREFERRED_SCOPE, GMAIL_FALLBACK_SCOPE}),
          "gmail_read_grant_present" if scopes & {GMAIL_PREFERRED_SCOPE, GMAIL_FALLBACK_SCOPE}
          else "no_gmail_read_grant")
    check("account_binding", bool(binding.account_ref.strip()), "mailbox_account_ref_bound")
    check("collection", True,
          "bounded_collection" if binding.collection_ref else "whole_mailbox_scope")
    check("window", True, f"lookback_{binding.lookback_days}_days")
    capture_ok = bool(binding.capture_actor_id and binding.evidence_audience and binding.allowed_fields)
    check("capture_policy", capture_ok,
          "review_capture_policy_complete" if capture_ok else "capture_actor_audience_or_fields_missing")
    check("clone_audience", binding.clone_audience_confirmed,
          "clone_audience_confirmed" if binding.clone_audience_confirmed else "clone_audience_unconfirmed")
    return {
        "ok": all(item["ok"] for item in checks),
        "checks": checks,
        "model_processing": "approved" if binding.connected_model_approved else "disabled",
        "specialist_channel": binding.specialist_channel or None,
    }


def _connection_config(binding: SupportBinding) -> ConnectionConfig:
    return ConnectionConfig(
        vault_id=binding.vault_id,
        provider="gmail",
        connection_id=binding.connection_id,
        account_ref=binding.account_ref,
        collection_ref=binding.collection_ref,
    )


def activate_support_connection(
    vault: Vault, binding: SupportBinding, *, state_path: str | None = None
) -> IntakeService:
    """Verify the binding, then bind I01's durable capture policy for one vault."""
    if binding.vault_id != vault.vault_id:
        raise SupportBindingError("vault_scope", "binding belongs to a different vault")
    preflight = verify_preflight(binding)
    if not preflight["ok"]:
        failed = [item["check"] for item in preflight["checks"] if not item["ok"]]
        raise SupportBindingError("preflight_failed", "binding preflight incomplete: " + ", ".join(failed))
    service = IntakeService(vault, state_path=state_path)
    policy = PolicyRule(
        vault_id=binding.vault_id,
        provider="gmail",
        connection_id=binding.connection_id,
        source_kinds=frozenset({"email_message"}),
        owner_id=binding.record_owner_id,
        version=binding.policy_version,
        confirm_audience=True,
        allowed_fields=binding.allowed_fields,
        actor_id=binding.capture_actor_id,
        capture_review_evidence=True,
        evidence_audience=binding.evidence_audience,
    )
    service.configure(_connection_config(binding), policy)
    return service


def build_support_adapter(
    binding: SupportBinding, client: Any, *, clock: Callable[[], Any] | None = None
) -> Any:
    """Build I02's GmailAdapter against the injected read-only client boundary."""
    from vex.connectors.gmail import GmailAdapter

    if binding.lookback_days < MIN_LOOKBACK_DAYS or binding.lookback_days > MAX_LOOKBACK_DAYS:
        raise SupportBindingError("invalid_window", "support window is outside the bounded range")
    return GmailAdapter(
        client,
        _connection_config(binding),
        policy_version=binding.policy_version,
        lookback_days=binding.lookback_days,
        overlap_seconds=binding.overlap_seconds,
        clock=clock,
    )