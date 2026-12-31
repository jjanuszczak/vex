"""U07 team intake ownership: roster and recovery handoff contracts.

The roster coordinates team intake work across devices. Each entry records a
vault ID, provider, sanitized scope label, responsible operator, designated
runner, primary reviewer, escalation contact when different, schedule mode,
last verification date, and status. Raw account and collection IDs,
credentials, config files, archives, queue state, and checkpoints stay on the
authorized device; roster entries forbid extra fields so secrets cannot ride
along. A roster entry coordinates work only: technical authority is checked
separately through the provider connection, Vex grants, and hosted membership.

Shared schedulers, routing engines, and monitored cross-device leases are
separate platform changes. This module only describes team assignment and the
recovery handoff inputs consumed by U08 (daily intake and failure recovery)
and U10 (teammate offboarding and device replacement).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ROSTER_CONTRACT_VERSION = 1

ScheduleMode = Literal["none", "manual", "scheduled", "paused"]
EntryStatus = Literal["active", "verifying", "gap", "retired"]
PendingWorkDisposition = Literal["none", "drained", "quarantined", "escalated", "unknown"]
CoverageState = Literal["verified", "unknown"]
CursorConsequence = Literal["preserved", "reset"]
SmokeTestOutcome = Literal["passed", "failed", "not_run"]


class RosterError(ValueError):
    """A roster violates the team ownership contract."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


class RosterEntry(BaseModel):
    """One authorized scope assignment. Sanitized labels only; extra fields forbidden."""

    model_config = ConfigDict(extra="forbid")

    vault_id: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    scope_label: str = Field(min_length=1)  # sanitized label; never raw account/collection IDs
    responsible_operator: str = Field(min_length=1)
    designated_runner: str = Field(min_length=1)  # exactly one runner coordinates the scope
    primary_reviewer: str = Field(min_length=1)
    escalation_contact: str | None = None  # defaults to primary_reviewer when unset
    schedule_mode: ScheduleMode = "none"
    last_verification_date: str | None = None  # ISO date; null until access is verified
    status: EntryStatus = "verifying"


class RecoveryHandoff(BaseModel):
    """Recovery handoff input for U08 and U10. Sanitized; no secrets or evidence paths."""

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal[1] = ROSTER_CONTRACT_VERSION
    vault_id: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    scope_label: str = Field(min_length=1)
    previous_owner: str = Field(min_length=1)
    new_designated_runner: str = Field(min_length=1)
    pending_work_disposition: PendingWorkDisposition
    coverage: CoverageState  # "unknown" whenever the capture window cannot be established
    cursor_consequence: CursorConsequence  # "reset" only when takeover was approved and run
    quarantined_expired: int = Field(default=0, ge=0)
    smoke_test: SmokeTestOutcome = "not_run"
    escalation_contact: str | None = None
    notes: str = ""  # sanitized free text; no credentials, raw IDs, or evidence paths


def resolve_escalation_contact(entry: RosterEntry) -> str:
    """Escalation defaults to the primary reviewer when no different contact is recorded."""
    return entry.escalation_contact or entry.primary_reviewer


def validate_roster(entries: list[RosterEntry]) -> None:
    """Enforce the acceptance invariants across the roster.

    - At most one designated runner per active scope: every active entry for a
      (vault, provider, scope) must name the same designated runner.
    - At most one active schedule per scope: schedule_mode "scheduled" appears
      on at most one active entry per scope, coordinated before enabling.
    - An active scheduled entry must carry a last verification date; a schedule
      is enabled only once responsibilities and coverage are clear.
    """
    scopes: dict[tuple[str, str, str], list[RosterEntry]] = {}
    for entry in entries:
        if entry.status == "retired":
            continue
        scopes.setdefault((entry.vault_id, entry.provider, entry.scope_label), []).append(entry)
    for key, active in scopes.items():
        runners = {entry.designated_runner for entry in active}
        if len(runners) > 1:
            raise RosterError(
                "multiple_designated_runners",
                f"scope {key[1]}:{key[2]} has more than one designated runner: "
                f"{', '.join(sorted(runners))}",
            )
        scheduled = [entry for entry in active if entry.schedule_mode == "scheduled"]
        if len(scheduled) > 1:
            raise RosterError("multiple_schedules", f"scope {key[1]}:{key[2]} has multiple active schedules")
        for entry in scheduled:
            if not entry.last_verification_date:
                raise RosterError(
                    "unverified_schedule",
                    f"scope {key[1]}:{key[2]} schedules without a last verification date; "
                    "verify replacement access before enabling",
                )


def validate_handoff(handoff: RecoveryHandoff) -> None:
    """Enforce handoff invariants: unknown coverage requires an explicit disposition path."""
    if handoff.smoke_test == "not_run" and handoff.coverage == "verified":
        raise RosterError("unverified_coverage", "coverage cannot be verified without a bounded smoke test")
    if handoff.pending_work_disposition == "drained" and handoff.coverage == "unknown":
        raise RosterError("undrained_gap", "pending work cannot be drained while coverage is unknown")