"""CS07 typed contracts: reminder rules, destinations, activation, and engineering scope.

Every document is a versioned, validated record with extra fields forbidden, mirroring
the CS03 policy boundary and the intake configuration pattern. This slice owns internal
operator reminders and ONE read-only engineering observation. Paging stays with the
staffed incident process, customer-facing actions need their own scope, and live
enablement requires operator sign-off on top of an authorized activation.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, StrictInt, field_validator, model_validator

from vex.record_contract.models import ContractModel, StableId

AUTOMATION_CONTRACT_VERSION = 1

# The only action this slice may take. A disallowed action stops the rule or enters
# human review regardless of rule contents; it can never escalate privileges, weaken
# review, or turn private content into a public action.
ALLOWED_ACTIONS: frozenset[str] = frozenset({"operator_reminder"})
DISALLOWED_ACTIONS: frozenset[str] = frozenset({
    "page", "customer_contact", "notify_customer", "publish", "close_case",
    "resolve_case", "broadcast",
})

TRIGGER_MEASURES: tuple[str, ...] = (
    "first_response", "next_update", "restoration_resolution",
)
TRIGGER_STATES: tuple[str, ...] = ("warning", "breached")

CASE_STATUSES: tuple[str, ...] = (
    "new", "in_progress", "waiting_customer", "waiting_internal", "resolved", "closed",
)
SEVERITIES: tuple[str, ...] = ("critical", "high", "moderate", "low", "unknown")
PRIORITIES: tuple[str, ...] = ("P1", "P2", "P3", "P4", "unassessed")

# Awaiting reasons recorded while a rule is activated but not yet live.
AWAITING_LIVE_REASON = (
    "support-lead scope confirmation and destination qualification are pending; "
    "operator sign-off is required before a live rule"
)


class AutomationError(ValueError):
    """A rule, destination, or engineering document violates the CS07 contract."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


def _require_offset(field_name: str):
    def validate(value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError(f"{field_name} must include an RFC 3339 UTC offset")
        return value

    return field_validator(field_name)(validate)


class RuleTrigger(ContractModel):
    """Which CS03 clock state triggers the reminder.

    ``threshold_seconds`` narrows a warning trigger to cases whose remaining time is
    at or below the threshold; when omitted the policy's own warning band applies.
    A breached trigger fires whenever the clock reports the cycle breached.
    """

    measure: Literal["first_response", "next_update", "restoration_resolution"]
    state: Literal["warning", "breached"]
    threshold_seconds: StrictInt | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def require_threshold_on_warning(self) -> RuleTrigger:
        if self.state == "breached" and self.threshold_seconds is not None:
            raise ValueError("a breached trigger has no threshold; it fires on breach")
        return self


class RuleConditions(ContractModel):
    """Typed narrowing filters over the case record; an empty list imposes no constraint.

    Conditions may only narrow the eligible set. They cannot widen the action, grant
    privileges, or change review requirements.
    """

    statuses: list[Literal["new", "in_progress", "waiting_customer",
                          "waiting_internal", "resolved", "closed"]] = Field(default_factory=list)
    severities: list[Literal["critical", "high", "moderate", "low", "unknown"]] = Field(
        default_factory=list
    )
    priorities: list[Literal["P1", "P2", "P3", "P4", "unassessed"]] = Field(default_factory=list)
    queue_keys: list[str] = Field(default_factory=list)
    account_ids: list[str] = Field(default_factory=list)


class ReminderRule(ContractModel):
    """One immutable, versioned reminder rule.

    Precedence resolves overlapping rules: the highest precedence wins and equal
    precedence with overlapping scope is ambiguous, so activation is refused. A rule
    only schedules internal operator reminders to a qualified destination.
    """

    contract_version: Literal[1] = AUTOMATION_CONTRACT_VERSION
    rule_id: StableId
    version: StrictInt = Field(ge=1)
    name: str = Field(min_length=1)
    vault_id: StableId
    trigger: RuleTrigger
    conditions: RuleConditions = Field(default_factory=RuleConditions)
    action: Literal["operator_reminder"]
    destination_id: str = Field(min_length=1)
    eligible_actors: list[StableId] = Field(min_length=1)
    precedence: StrictInt = Field(default=0, ge=0)
    effective_from: datetime | None = None
    notes: str = ""

    _effective_offset = _require_offset("effective_from")

    @model_validator(mode="after")
    def require_distinct_actors(self) -> ReminderRule:
        if len(self.eligible_actors) != len(set(self.eligible_actors)):
            raise ValueError("eligible_actors must be distinct")
        return self


class DestinationSpec(ContractModel):
    """One internal delivery destination.

    ``dedup_support`` declares that the destination honors an idempotency key, so an
    uncertain delivery can be safely retried. Without dedup, an uncertain delivery is
    held for operator reconciliation before resending. Only approved destinations may
    receive; anything else is a prohibited destination.
    """

    destination_id: str = Field(min_length=1)
    kind: Literal["operator_queue", "support_channel", "internal_board"]
    dedup_support: bool = False
    approved: bool = False


class RuleActivationDecision(ContractModel):
    """An authorized reviewer's recorded decision on one exact rule version.

    Pending decisions stay bound to their rule version: saving a newer version does
    not activate it, and reactivation of a replaced version is an explicit rollback.
    """

    rule_id: StableId
    version: StrictInt = Field(ge=1)
    actor_id: StableId
    decided_at: datetime
    kind: Literal["activate", "rollback", "pause", "resume", "signoff", "reconcile"]
    note: str = ""
    live_enabled: bool = False

    _decided_offset = _require_offset("decided_at")


class LiveEnablement(ContractModel):
    """Operator sign-off that turns an activated rule live.

    Recorded as pending until the support lead confirms scope and the destination is
    qualified; sign-off is a separate authorized decision, never part of activation.
    """

    rule_id: StableId
    version: StrictInt = Field(ge=1)
    actor_id: StableId
    decided_at: datetime
    note: str = ""
    pending_reason: str = AWAITING_LIVE_REASON

    _decided_offset = _require_offset("decided_at")


class EngineeringSystem(ContractModel):
    """One approved engineering system for read-only status observation.

    ``read_only`` is pinned to ``True`` in this slice: later create or outbound
    actions require their own authorization, destination qualification, and explicit
    scope. ``credential_id`` names the injected credential; the transport is injected.
    """

    system_id: str = Field(min_length=1)
    namespace: str = Field(min_length=1)
    credential_id: str = Field(min_length=1)
    read_only: Literal["only"] = "only"
    approved: bool = False
    max_observation_age_seconds: StrictInt = Field(default=3600, ge=1)


ENGINEERING_STATUSES: tuple[str, ...] = (
    "open", "in_progress", "blocked", "resolved", "closed", "unknown",
)
# Engineering closure suggests an internal follow-up but can never close the Vex case,
# mark a customer informed, or broadcast to other Accounts.
ENGINEERING_CLOSING_STATUSES: frozenset[str] = frozenset({"resolved", "closed"})


class EngineeringStatus(ContractModel):
    """Normalized read-only observation of one external engineering item."""

    system_id: str = Field(min_length=1)
    external_id: str = Field(min_length=1)
    status: Literal["open", "in_progress", "blocked", "resolved", "closed", "unknown"]
    observed_at: datetime
    detail: str = ""
    updated_at: datetime | None = None

    _observed_offset = _require_offset("observed_at")
    _updated_offset = _require_offset("updated_at")


class OutboundScope(ContractModel):
    """Explicit authorization for a later engineering create/outbound action.

    Each outbound action carries its own scope; the observation slice never sends.
    """

    system_id: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    actor_id: StableId
    granted_at: datetime
    note: str = ""

    _granted_offset = _require_offset("granted_at")

