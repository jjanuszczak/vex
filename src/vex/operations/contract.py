"""Versioned O01 read views and command payloads for daily CRM operations.

Fixtures for this contract are published under ``tests/fixtures/operations/v1`` before any
CLI or web client is built against it. Reads are served from a validated L01 snapshot;
material writes are staged through the I05 proposal service and applied through the
L01 transactional batch. This module only defines wire shapes and their invariants.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from vex.record_contract.models import ContractModel, StableId

OPERATIONS_CONTRACT_VERSION = 1

TaskGroup = Literal[
    "overdue", "due_today", "upcoming", "missing_date", "review_due", "review_future"
]
TaskGroups: tuple[TaskGroup, ...] = (
    "overdue",
    "due_today",
    "upcoming",
    "missing_date",
    "review_due",
    "review_future",
)


class TaskEntry(ContractModel):
    """One open Task as shown in a grouped view; counts and IDs come from one snapshot."""

    record_id: StableId
    title: str = Field(min_length=1)
    owner_id: StableId
    status: Literal["todo", "waiting"]
    due_on: date | None = None
    review_on: date | None = None
    revision: str = Field(min_length=1)


class TaskListView(ContractModel):
    contract_version: Literal[OPERATIONS_CONTRACT_VERSION]
    vault_id: StableId
    as_of: date
    time_zone: str = Field(min_length=1)
    groups: dict[TaskGroup, list[TaskEntry]]
    counts: dict[TaskGroup, int]
    total: int = Field(ge=0)

    @model_validator(mode="after")
    def counts_match_groups(self) -> TaskListView:
        if set(self.groups) != set(TaskGroups) or set(self.counts) != set(TaskGroups):
            raise ValueError("task view must carry every group exactly once")
        for group in TaskGroups:
            if self.counts[group] != len(self.groups[group]):
                raise ValueError(f"count for {group} must match its entries")
        if self.total != sum(self.counts.values()):
            raise ValueError("total must equal the sum of group counts")
        return self


class TaskReuseRequest(ContractModel):
    """Create or reuse a Task for one concrete commitment."""

    contract_version: Literal[OPERATIONS_CONTRACT_VERSION]
    operation_id: StableId
    action: str = Field(min_length=1)
    owner_id: StableId | None = None
    related_id: StableId | None = None
    due_on: date | None = None
    review_on: date | None = None
    evidence_ids: list[StableId] = Field(default_factory=list)

    @model_validator(mode="after")
    def waiting_requires_review_date(self) -> TaskReuseRequest:
        if self.review_on is not None and self.due_on is None:
            raise ValueError("review_on without due_on creates a waiting Task")
        return self


class NextAction(ContractModel):
    """A dated follow-up Task bundled with an Activity."""

    title: str = Field(min_length=1)
    owner_id: StableId | None = None
    due_on: date | None = None
    review_on: date | None = None

    @model_validator(mode="after")
    def require_a_date(self) -> NextAction:
        if self.due_on is None and self.review_on is None:
            raise ValueError("a bundled next action needs due_on or review_on")
        return self


class ActivityLogRequest(ContractModel):
    """One authorized summary of an actual call, email, meeting, or off-system interaction."""

    contract_version: Literal[OPERATIONS_CONTRACT_VERSION]
    operation_id: StableId
    activity_kind: str = Field(min_length=1)
    status: Literal["scheduled", "completed", "cancelled"]
    summary: str = Field(min_length=1)
    occurred_at: datetime | None = None
    occurred_on: date | None = None
    participant_ids: list[StableId] = Field(default_factory=list)
    related_ids: list[StableId] = Field(default_factory=list)
    evidence_ids: list[StableId] = Field(default_factory=list)
    source_ref: StableId | None = None
    complete_task_ids: list[StableId] = Field(default_factory=list)
    next_actions: list[NextAction] = Field(default_factory=list)

    @field_validator("occurred_at")
    @classmethod
    def require_offset(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("occurred_at must include an RFC 3339 UTC offset")
        return value

    @model_validator(mode="after")
    def observed_states_need_evidence(self) -> ActivityLogRequest:
        if self.status in {"completed", "cancelled"} and not self.evidence_ids:
            raise ValueError("completed or cancelled Activity requires evidence")
        if self.occurred_at is None and self.occurred_on is None:
            raise ValueError("Activity records an occurrence time or a known date")
        return self


class TransferApplyRequest(ContractModel):
    """Selected owner changes from a reviewed transfer preview, applied atomically."""

    contract_version: Literal[OPERATIONS_CONTRACT_VERSION]
    operation_id: StableId
    owner_from: StableId
    owner_to: StableId
    record_ids: list[StableId] = Field(min_length=1)
    expected_snapshot: str = Field(min_length=1)


class LeadConversionRequest(ContractModel):
    """Relationship-only or commercial conversion of one Lead."""

    contract_version: Literal[OPERATIONS_CONTRACT_VERSION]
    operation_id: StableId
    lead_id: StableId
    mode: Literal["relationship", "commercial"]
    contact_id: StableId | None = None
    organization_id: StableId | None = None
    account_title: str | None = None
    evidence_ids: list[StableId] = Field(default_factory=list)

    @model_validator(mode="after")
    def commercial_needs_a_buyer(self) -> LeadConversionRequest:
        if self.mode == "commercial" and not (self.contact_id or self.organization_id):
            raise ValueError("commercial conversion requires contact_id or organization_id")
        if self.mode == "commercial" and self.organization_id and not self.account_title:
            raise ValueError("commercial conversion with a new Account requires account_title")
        return self


class OpportunityCloseRequest(ContractModel):
    contract_version: Literal[OPERATIONS_CONTRACT_VERSION]
    operation_id: StableId
    opportunity_id: StableId
    outcome: Literal["won", "lost"]
    reason: str = Field(min_length=1)
    evidence_ids: list[StableId] = Field(default_factory=list)
    obligations: list[NextAction] = Field(default_factory=list)
    revisit_on: date | None = None


class PipelineException(ContractModel):
    record_id: StableId
    record_type: Literal["lead", "opportunity", "task"]
    title: str = Field(min_length=1)
    owner_id: StableId
    kind: Literal["overdue_commitment", "missing_owner", "missing_next_action", "stale_interaction"]
    detail: str = Field(min_length=1)
    citations: list[StableId] = Field(default_factory=list)


class UnknownCoverage(ContractModel):
    record_id: StableId
    record_type: Literal["opportunity"]
    title: str = Field(min_length=1)
    owner_id: StableId
    detail: str = Field(min_length=1)


class PipelineExceptionView(ContractModel):
    """Current-state exceptions derived from typed fields; recurring metrics belong to X07."""

    contract_version: Literal[OPERATIONS_CONTRACT_VERSION]
    vault_id: StableId
    as_of: date
    stale_after_days: int = Field(ge=1, le=365)
    by_owner: dict[str, list[PipelineException]]
    unknown_coverage: list[UnknownCoverage] = Field(default_factory=list)
    total: int = Field(ge=0)