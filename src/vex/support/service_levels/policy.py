"""CS03 service-level policy documents, the versioned policy store, and binding.

Policy definitions are versioned, validated documents stored in a configured
policy location outside the Git-managed record tree (the default is the vault's
`.vex-local/service-levels/` directory, which the vault engine already ignores).
The Pydantic models below are the validated configuration boundary, mirroring the
intake scheduling pattern: extra fields are forbidden, every stored document is
re-validated on load, and an authorized policy owner activates an immutable
version whose decision is recorded immutably. Policy editing UI and scheduled
actions are out of scope for CS03.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

POLICY_CONTRACT_VERSION = 1

_WEEKDAY_PATTERN = re.compile(r"^(mon|tue|wed|thu|fri|sat|sun)$")
_TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")

QUALIFYING_UPDATE_KINDS = (
    "acknowledged",
    "substantive_contact",
    "restoration",
    "resolution",
    "reopening",
)
COMPLETION_KINDS = ("restoration", "resolution")


class ServicePolicyError(ValueError):
    """A policy document violates the CS03 policy contract."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


class WeeklyWindow(BaseModel):
    """One weekly service window on one weekday, in the calendar's local time."""

    model_config = ConfigDict(extra="forbid")

    weekday: str = Field(min_length=3, max_length=3)
    start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", min_length=5, max_length=5)
    end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", min_length=5, max_length=5)

    @field_validator("weekday")
    @classmethod
    def require_weekday(cls, value: str) -> str:
        if not _WEEKDAY_PATTERN.match(value):
            raise ValueError("weekday must be mon..sun")
        return value

    @field_validator("start", "end")
    @classmethod
    def require_clock_time(cls, value: str) -> str:
        if not _TIME_PATTERN.match(value):
            raise ValueError("window times must be HH:MM in 24-hour form")
        return value

    @model_validator(mode="after")
    def require_window_order(self) -> WeeklyWindow:
        # Windows never cross midnight; a window ending at 00:00 is invalid.
        if self.end <= self.start:
            raise ValueError("window end must be after window start on the same day")
        return self


class ServiceCalendar(BaseModel):
    """Explicit weekly windows, an IANA timezone, and date-specific closures.

    ``continuous: true`` marks a 24/7 calendar where the entitlement calls for
    continuous coverage; weekly windows and holidays are then ignored.
    """

    model_config = ConfigDict(extra="forbid")

    calendar_id: str = Field(min_length=1)
    version: StrictInt = Field(ge=1)
    timezone: str = Field(min_length=1)
    continuous: bool = False
    weekly_windows: list[WeeklyWindow] = Field(default_factory=list)
    holidays: list[str] = Field(default_factory=list)

    @field_validator("timezone")
    @classmethod
    def require_iana_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown IANA timezone: {value}") from exc
        return value

    @field_validator("holidays")
    @classmethod
    def require_iso_holidays(cls, values: list[str]) -> list[str]:
        for value in values:
            if not _DATE_PATTERN.match(value):
                raise ValueError(f"holiday must be an ISO date: {value}")
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError(f"holiday must be a real date: {value}") from exc
        return values

    @model_validator(mode="after")
    def require_windows_when_not_continuous(self) -> ServiceCalendar:
        if not self.continuous and not self.weekly_windows:
            raise ValueError("a non-continuous calendar requires at least one weekly window")
        return self


class ClockTarget(BaseModel):
    """One contractual clock: target duration, pause permission, and warning band.

    ``customer_wait_reasons`` names the documented customer-wait reasons that may
    pause this clock when ``pause_allowed`` is true. Internal or engineering wait
    never pauses the update clock.
    """

    model_config = ConfigDict(extra="forbid")

    target_seconds: StrictInt = Field(ge=1)
    pause_allowed: bool = False
    customer_wait_reasons: list[str] = Field(default_factory=list)
    warning_fraction: float = Field(default=0.75, gt=0.0, le=1.0)


class EnhancementGoal(BaseModel):
    """Pilot enhancement disposition goal; contractual only when the policy says so."""

    model_config = ConfigDict(extra="forbid")

    contractual: bool = False
    target_seconds: StrictInt | None = Field(default=None, ge=1)


class PolicyClocks(BaseModel):
    """Clock definitions owned by one policy version."""

    model_config = ConfigDict(extra="forbid")

    first_response: ClockTarget
    next_update: ClockTarget
    resolution: ClockTarget
    # Kinds that count as a qualifying customer update for the update clock.
    qualifying_update_kinds: list[str] = Field(default_factory=lambda: ["substantive_contact", "restoration"])
    # Kinds that stop the restoration/resolution clock per this policy.
    completion_kinds: list[str] = Field(default_factory=lambda: list(COMPLETION_KINDS))
    enhancement_goal: EnhancementGoal = Field(default_factory=EnhancementGoal)

    @field_validator("qualifying_update_kinds", "completion_kinds")
    @classmethod
    def require_known_kinds(cls, values: list[str]) -> list[str]:
        for value in values:
            if value not in QUALIFYING_UPDATE_KINDS:
                raise ValueError(f"unknown event kind in policy clocks: {value}")
        if not values:
            raise ValueError("clock kind lists cannot be empty")
        return values


class ExternalClockOwner(BaseModel):
    """Linked help-desk mode: the external system owns the clock."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["external"] = "external"
    system: str = Field(min_length=1)


class PolicyTarget(BaseModel):
    """Entitlement scope. ``account_id`` is required; ``"*"`` matches every Account
    and is the form used by the approved internal default policy."""

    model_config = ConfigDict(extra="forbid")

    account_id: str = Field(min_length=1)
    product_id: str | None = None
    engagement_id: str | None = None
    tier: str | None = None
    clock_owner: ExternalClockOwner | None = None


class ServicePolicy(BaseModel):
    """One immutable, versioned service-level policy definition."""

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal[1] = POLICY_CONTRACT_VERSION
    policy_id: str = Field(min_length=1)
    version: StrictInt = Field(ge=1)
    name: str = Field(min_length=1)
    applies_as: Literal["contract", "internal_default"]
    target: PolicyTarget
    calendar: ServiceCalendar
    clocks: PolicyClocks
    priority_mapping_version: StrictInt = Field(default=1, ge=1)


class ActivationDecision(BaseModel):
    """The authorized policy owner's recorded decision to activate one version."""

    model_config = ConfigDict(extra="forbid")

    policy_id: str = Field(min_length=1)
    version: StrictInt = Field(ge=1)
    actor_id: str = Field(min_length=1)
    decided_at: datetime
    evidence_ids: list[str] = Field(default_factory=list)
    note: str = ""

    @field_validator("decided_at")
    @classmethod
    def require_offset(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("decided_at must include a UTC offset")
        return value


class ExternalObservation(BaseModel):
    """A verified deadline observed in the external help-desk, with observation time."""

    model_config = ConfigDict(extra="forbid")

    system: str = Field(min_length=1)
    deadline_at: datetime
    observed_at: datetime

    @field_validator("deadline_at", "observed_at")
    @classmethod
    def require_offset(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("external observation times must include a UTC offset")
        return value


class SupervisorDecision(BaseModel):
    """Audited supervisor decision attached to a binding change."""

    model_config = ConfigDict(extra="forbid")

    actor_id: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    decided_at: datetime
    evidence_ids: list[str] = Field(default_factory=list)

    @field_validator("decided_at")
    @classmethod
    def require_offset(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("decided_at must include a UTC offset")
        return value


class PolicyBinding(BaseModel):
    """Frozen policy and calendar versions bound to one case.

    The original receipt timestamp is preserved even when the entitlement is
    confirmed later, and completed cycle outcomes plus prior due times survive a
    rebinding through the ``history`` entries.
    """

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    account_id: str = Field(min_length=1)
    policy_id: str | None = None
    policy_version: StrictInt | None = None
    calendar_version: StrictInt | None = None
    source: Literal["contract", "internal_default", "pending", "external"]
    state: Literal["bound", "default_applied", "pending_entitlement", "ambiguous"]
    specificity: StrictInt | None = None
    bound_at: datetime | None = None
    receipt_at: datetime
    external: ExternalObservation | None = None
    supervisor_decision: SupervisorDecision | None = None
    history: list[dict] = Field(default_factory=list)

    @field_validator("receipt_at", "bound_at")
    @classmethod
    def require_offset(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("binding timestamps must include a UTC offset")
        return value

    @model_validator(mode="after")
    def require_bound_consistency(self) -> PolicyBinding:
        if self.state in {"bound", "default_applied"}:
            if self.policy_id is None or self.policy_version is None:
                raise ValueError("a bound binding must name its frozen policy version")
            if self.bound_at is None:
                raise ValueError("a bound binding must record when it was bound")
        if self.source == "external" and self.external is None:
            raise ValueError("external clock ownership requires a verified observation")
        return self


def policy_store_path(vault: object) -> Path:
    """Default configured policy location: vault-local state outside the Git tree."""
    return Path(vault.root) / ".vex-local" / "service-levels"


class PolicyStore:
    """Versioned, validated policy documents and immutable activation decisions.

    Storage layout under the configured root:

        policies/<policy_id>/v<N>.json       immutable policy version
        activations/<policy_id>/v<N>.json    immutable activation decision

    Every document is validated on write and re-validated on load. A version's
    content cannot change once written; a different activation of the same
    version by a different actor is a conflict.
    """

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _policy_path(self, policy_id: str, version: int) -> Path:
        return self.root / "policies" / policy_id / f"v{version}.json"

    def _activation_path(self, policy_id: str, version: int) -> Path:
        return self.root / "activations" / policy_id / f"v{version}.json"

    def save_policy(self, policy: ServicePolicy) -> None:
        path = self._policy_path(policy.policy_id, policy.version)
        data = policy.model_dump_json(indent=2).encode("utf-8") + b"\n"
        if path.exists():
            if path.read_bytes() != data:
                raise ServicePolicyError(
                    "immutable_version",
                    f"policy {policy.policy_id} v{policy.version} already exists with different content",
                )
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get_policy(self, policy_id: str, version: int) -> ServicePolicy:
        path = self._policy_path(policy_id, version)
        if not path.exists():
            raise ServicePolicyError("policy_not_found", f"policy {policy_id} v{version} not found")
        return self._load(path, ServicePolicy)

    def activate(
        self,
        policy_id: str,
        version: int,
        *,
        actor_id: str,
        decided_at: datetime,
        evidence_ids: list[str] | None = None,
        note: str = "",
    ) -> ActivationDecision:
        self.get_policy(policy_id, version)  # activation requires a stored version
        decision = ActivationDecision(
            policy_id=policy_id,
            version=version,
            actor_id=actor_id,
            decided_at=decided_at,
            evidence_ids=evidence_ids or [],
            note=note,
        )
        path = self._activation_path(policy_id, version)
        data = decision.model_dump_json(indent=2).encode("utf-8") + b"\n"
        if path.exists():
            prior = self._load(path, ActivationDecision)
            if prior != decision:
                raise ServicePolicyError(
                    "operation_conflict",
                    f"activation of {policy_id} v{version} was already recorded by {prior.actor_id}",
                )
            return prior
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return decision

    def activation(self, policy_id: str, version: int) -> ActivationDecision | None:
        path = self._activation_path(policy_id, version)
        if not path.exists():
            return None
        return self._load(path, ActivationDecision)

    def list_policy_ids(self) -> list[str]:
        base = self.root / "policies"
        if not base.exists():
            return []
        return sorted(p.name for p in base.iterdir() if p.is_dir())

    def versions(self, policy_id: str) -> list[int]:
        base = self.root / "policies" / policy_id
        if not base.exists():
            return []
        found = []
        for path in sorted(base.glob("v*.json")):
            try:
                found.append(int(path.stem[1:]))
            except ValueError:
                continue
        return sorted(found)

    def activated_policies(self) -> list[ServicePolicy]:
        """Every stored version with a recorded activation decision, oldest first."""
        results: list[ServicePolicy] = []
        for policy_id in self.list_policy_ids():
            for version in self.versions(policy_id):
                if self.activation(policy_id, version) is not None:
                    results.append(self.get_policy(policy_id, version))
        return results

    def _load(self, path: Path, model: type[BaseModel]) -> BaseModel:
        try:
            return model.model_validate_json(path.read_bytes())
        except Exception as exc:
            raise ServicePolicyError("invalid_policy", f"cannot load {path}: {exc}") from exc


# Binding resolution ------------------------------------------------------------

def _specificity(target: PolicyTarget, case_account_id: str, case_product_id: str | None,
                  case_engagement_id: str | None) -> int | None:
    """Explicit precedence: engagement terms beat product terms beat account-wide terms.

    Returns None when the target does not match the case at all.
    """
    if target.account_id != case_account_id:
        return None
    if target.engagement_id is not None and target.engagement_id != case_engagement_id:
        return None
    if target.product_id is not None and target.product_id != case_product_id:
        return None
    score = 0
    if target.engagement_id is not None:
        score += 4
    if target.product_id is not None:
        score += 2
    if target.tier is not None:
        score += 1
    return score


def resolve_binding(
    case: object,
    store: PolicyStore,
    *,
    bound_at: datetime,
    external: ExternalObservation | None = None,
) -> PolicyBinding:
    """Resolve a case to a policy with explicit precedence and visible pending states.

    A missing, ambiguous, or unsupported entitlement yields a visible pending
    state for contract timing. An approved internal default applies under its own
    label when no contract policy matches.
    """
    receipt_at = case.received_at  # original receipt preserved at binding time
    # One candidate per policy: the highest activated version of each policy wins.
    latest: dict[str, ServicePolicy] = {}
    for policy in store.activated_policies():
        current = latest.get(policy.policy_id)
        if current is None or policy.version > current.version:
            latest[policy.policy_id] = policy
    candidates: list[tuple[int, ServicePolicy]] = []
    for policy in latest.values():
        if policy.applies_as != "contract":
            continue
        score = _specificity(policy.target, case.account_id, case.product_id, case.engagement_id)
        if score is not None:
            candidates.append((score, policy))
    if candidates:
        top = max(score for score, _ in candidates)
        leaders = [policy for score, policy in candidates if score == top]
        if len(leaders) == 1:
            policy = leaders[0]
            source = "external" if (policy.target.clock_owner and external) else "contract"
            return PolicyBinding(
                case_id=case.id,
                account_id=case.account_id,
                policy_id=policy.policy_id,
                policy_version=policy.version,
                calendar_version=policy.calendar.version,
                source=source,
                state="bound",
                specificity=top,
                bound_at=bound_at,
                receipt_at=receipt_at,
                external=external,
            )
        return PolicyBinding(
            case_id=case.id,
            account_id=case.account_id,
            source="pending",
            state="ambiguous",
            bound_at=None,
            receipt_at=receipt_at,
        )
    # No contract policy: the approved internal default may still apply under its own label.
    defaults = [
        policy for policy in latest.values()
        if policy.applies_as == "internal_default"
        and policy.target.account_id in {"*", case.account_id}
    ]
    if len(defaults) == 1:
        policy = defaults[0]
        return PolicyBinding(
            case_id=case.id,
            account_id=case.account_id,
            policy_id=policy.policy_id,
            policy_version=policy.version,
            calendar_version=policy.calendar.version,
            source="internal_default",
            state="default_applied",
            bound_at=bound_at,
            receipt_at=receipt_at,
        )
    return PolicyBinding(
        case_id=case.id,
        account_id=case.account_id,
        source="pending",
        state="pending_entitlement",
        bound_at=None,
        receipt_at=receipt_at,
    )


def rebind_with_supervisor_decision(
    binding: PolicyBinding,
    policy: ServicePolicy,
    *,
    supervisor_id: str,
    reason: str,
    decided_at: datetime,
    evidence_ids: list[str] | None = None,
    completed_outcomes: list[dict] | None = None,
    prior_due_times: list[str] | None = None,
    external: ExternalObservation | None = None,
) -> PolicyBinding:
    """Change an existing binding only through an audited supervisor decision.

    Completed cycle outcomes and prior due times are preserved in the binding
    history so the new version never erases what already happened.
    """
    decision = SupervisorDecision(
        actor_id=supervisor_id, reason=reason, decided_at=decided_at,
        evidence_ids=evidence_ids or [],
    )
    history_entry = {
        "policy_id": binding.policy_id,
        "policy_version": binding.policy_version,
        "calendar_version": binding.calendar_version,
        "source": binding.source,
        "state": binding.state,
        "completed_outcomes": completed_outcomes or [],
        "prior_due_times": prior_due_times or [],
    }
    history = [*binding.history, history_entry]
    source = "external" if (policy.target.clock_owner and external) else "contract"
    return PolicyBinding(
        case_id=binding.case_id,
        account_id=binding.account_id,
        policy_id=policy.policy_id,
        policy_version=policy.version,
        calendar_version=policy.calendar.version,
        source=source,
        state="bound",
        specificity=_specificity(policy.target, binding.account_id, None, None) or 0,
        bound_at=decided_at,
        receipt_at=binding.receipt_at,  # original receipt preserved across rebinding
        external=external,
        supervisor_decision=decision,
        history=history,
    )