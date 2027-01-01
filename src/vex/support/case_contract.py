"""CS02 typed request contract for manual case operations.

Requests are transport-neutral JSON validated by ``validate_case_operation``. Every mutation
carries the case's stable ID, the expected revision before the operation, and an operation ID;
an exact repeat of an operation ID is idempotent and reuse for a different intent is rejected.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, TypeAlias, Union

from pydantic import Field, TypeAdapter, field_validator, model_validator

from vex.operations.contract import NextAction
from vex.record_contract.models import ContractModel, StableId

SUPPORT_CONTRACT_VERSION = 1

ImpactExtent = Literal["single_user", "team", "department", "organization", "unknown"]
Workaround = Literal["available", "partial", "unavailable", "unknown"]
Urgency = Literal["critical", "high", "moderate", "low", "unknown"]
Classification = Literal["question", "service_request", "suspected_defect", "enhancement", "unclassified"]
Severity = Literal["critical", "high", "moderate", "low", "unknown"]
Priority = Literal["P1", "P2", "P3", "P4", "unassessed"]
ReporterAuthority = Literal["verified", "reviewed", "unknown"]
ReceivedProvenance = Literal[
    "verified_provider", "verified_message_header", "operator_reported", "unverified"
]
Disposition = Literal[
    "answered", "fulfilled", "workaround_accepted", "restored", "defect_fixed",
    "enhancement_referred", "duplicate", "withdrawn",
]
ExternalKind = Literal["incident", "defect", "enhancement", "external_helpdesk_case"]


def _offset_validator(field_name: str):
    """Case timestamps must carry an RFC 3339 offset so replay and milestones stay comparable."""

    def validate(value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError(f"{field_name} must include an RFC 3339 UTC offset")
        return value

    return field_validator(field_name)(validate)


class CaseOpenRequest(ContractModel):
    """Create a case from a call, meeting, or approved off-system summary in one batch."""

    contract_version: Literal[1]
    operation: Literal["open"]
    operation_id: StableId
    case_id: StableId | None = None  # stable operator reference; derived when omitted
    title: str = Field(min_length=1)
    queue_key: str = Field(min_length=1)
    account_id: StableId | None = None
    account_hint: str | None = None
    owner_id: StableId | None = None
    reporter_contact_id: StableId | None = None
    reporter_role: str | None = None
    reporter_authority: ReporterAuthority = "unknown"
    product_id: StableId | None = None
    engagement_id: StableId | None = None
    deployment_label: str | None = None
    impact_extent: ImpactExtent
    workaround_available: Workaround
    urgency: Urgency
    classification: Classification | None = None
    severity: Severity | None = None
    priority: Priority | None = None
    received_at: datetime
    received_at_provenance: ReceivedProvenance
    intake_channel: str | None = None
    # The reviewed intake path claims one source per case (CS04 matching and
    # replay protection read this field); the vault validates it as a source reference.
    primary_source_id: StableId | None = None
    evidence_ids: list[StableId] = Field(default_factory=list)
    incident_handoff_ref: str | None = None
    incident_responder_id: StableId | None = None
    body: str | None = None

    _received_offset = _offset_validator("received_at")

    @model_validator(mode="after")
    def require_account_source_and_outage_handoff(self) -> CaseOpenRequest:
        if not (self.account_id or self.account_hint):
            raise ValueError("open requires account_id or account_hint")
        outage = self.urgency == "critical" and (
            self.workaround_available == "unavailable" or self.impact_extent == "organization"
        )
        if outage and (not self.incident_handoff_ref or not self.incident_responder_id):
            raise ValueError(
                "critical outage requires the incident-channel handoff reference and named responder"
            )
        return self


class CaseMutationRequest(ContractModel):
    """Shared envelope for operations that mutate one existing case."""

    contract_version: Literal[1]
    operation_id: StableId
    case_id: StableId
    expected_revision: str = Field(min_length=1)
    account_scope: StableId | None = None  # operator Account context; mismatch is denied
    # Event-producing operations redeclare this as required; link/amend keep it optional.
    occurred_at: datetime | None = None


class CaseAssignRequest(CaseMutationRequest):
    operation: Literal["assign"]
    assignee_id: StableId
    occurred_at: datetime

    _occurred_offset = _offset_validator("occurred_at")


class CaseClassifyRequest(CaseMutationRequest):
    operation: Literal["classify"]
    occurred_at: datetime
    classification: Classification | None = None
    severity: Severity | None = None
    priority: Priority | None = None
    supervisor_id: StableId | None = None
    supervisor_reason: str | None = None

    _occurred_offset = _offset_validator("occurred_at")

    @model_validator(mode="after")
    def require_a_classification_change(self) -> CaseClassifyRequest:
        if not (self.classification or self.severity or self.priority):
            raise ValueError("classify requires at least one of classification, severity, priority")
        return self


class CaseContactRequest(CaseMutationRequest):
    operation: Literal["log_contact"]
    occurred_at: datetime
    direction: Literal["inbound", "outbound"]
    event_kind: Literal["acknowledged", "substantive_contact"] | None = None
    audience: Literal["internal", "customer"]
    summary_internal: str | None = None
    summary_customer: str | None = None
    recipient_role: str | None = None
    recipient_verified: bool = False
    evidence_ids: list[StableId] = Field(min_length=1)
    covers: Literal["impact", "next_step", "specific_request"] | None = None
    complete_task_ids: list[StableId] = Field(default_factory=list)
    next_actions: list[NextAction] = Field(default_factory=list)

    _occurred_offset = _offset_validator("occurred_at")

    @model_validator(mode="after")
    def require_audience_shape(self) -> CaseContactRequest:
        if self.direction == "inbound":
            if self.audience != "internal":
                raise ValueError("inbound interactions carry an internal audience-safe summary")
            if self.event_kind is not None:
                raise ValueError("inbound interactions do not append a customer-contact event")
            if not self.summary_internal:
                raise ValueError("inbound interactions require summary_internal")
        else:
            if self.audience != "customer":
                raise ValueError("outbound contacts carry a customer audience-safe summary")
            if self.event_kind is None:
                raise ValueError("outbound contacts require event_kind")
            if not self.summary_customer:
                raise ValueError("outbound contacts require summary_customer")
        return self


class CaseWaitRequest(CaseMutationRequest):
    operation: Literal["wait"]
    occurred_at: datetime
    waiting_state: Literal["waiting_customer", "waiting_internal"]
    waiting_reason: str = Field(min_length=1)
    next_review_at: datetime

    _occurred_offset = _offset_validator("occurred_at")
    _review_offset = _offset_validator("next_review_at")


class CaseResumeRequest(CaseMutationRequest):
    operation: Literal["resume"]
    occurred_at: datetime
    reason: str | None = None

    _occurred_offset = _offset_validator("occurred_at")


class CaseLinkExternalRequest(CaseMutationRequest):
    operation: Literal["link_external"]
    namespace: str = Field(min_length=1)
    kind: ExternalKind
    external_id: str = Field(min_length=1)
    disposition: Disposition | None = None
    customer_update_evidence: list[StableId] = Field(default_factory=list)
    approved_exception: str | None = None
    product_team_disposition: str | None = None
    delivery_commitment: str | None = None
    delivery_commitment_approved: bool = False


class CaseRestorationRequest(CaseMutationRequest):
    operation: Literal["record_restoration"]
    occurred_at: datetime
    reason: str | None = None

    _occurred_offset = _offset_validator("occurred_at")


class CaseResolveRequest(CaseMutationRequest):
    operation: Literal["resolve"]
    occurred_at: datetime
    resolution_reason_code: str = Field(min_length=1)
    outcome_summary: str = Field(min_length=1)
    customer_notified_event_id: StableId | None = None
    supervisor_id: StableId | None = None
    supervisor_exception: str | None = None
    duplicate_of_case_id: StableId | None = None

    _occurred_offset = _offset_validator("occurred_at")


class CaseCloseRequest(CaseMutationRequest):
    operation: Literal["close"]
    occurred_at: datetime
    confirmation_evidence: list[StableId] = Field(default_factory=list)
    close_reason: str | None = None
    supervisor_id: StableId | None = None

    _occurred_offset = _offset_validator("occurred_at")


class CaseReopenRequest(CaseMutationRequest):
    operation: Literal["reopen"]
    occurred_at: datetime
    basis: Literal["verified_reply", "authorized_decision"]
    reason: str = Field(min_length=1)
    evidence_ids: list[StableId] = Field(default_factory=list)

    _occurred_offset = _offset_validator("occurred_at")


class CaseAmendRequest(CaseMutationRequest):
    """Material amendments (Account correction, reporter authority) stage through I05."""

    operation: Literal["amend"]
    account_id: StableId | None = None
    reporter_authority: ReporterAuthority | None = None
    reason: str = Field(min_length=1)
    evidence_ids: list[StableId] = Field(min_length=1)

    @model_validator(mode="after")
    def require_an_amendment(self) -> CaseAmendRequest:
        if not (self.account_id or self.reporter_authority):
            raise ValueError("amend requires account_id or reporter_authority")
        return self


CaseOperationRequest: TypeAlias = Annotated[
    Union[
        CaseOpenRequest,
        CaseAssignRequest,
        CaseClassifyRequest,
        CaseContactRequest,
        CaseWaitRequest,
        CaseResumeRequest,
        CaseLinkExternalRequest,
        CaseRestorationRequest,
        CaseResolveRequest,
        CaseCloseRequest,
        CaseReopenRequest,
        CaseAmendRequest,
    ],
    Field(discriminator="operation"),
]

OPERATION_ADAPTER = TypeAdapter(CaseOperationRequest)


def validate_case_operation(data: dict) -> CaseOperationRequest:
    """Validate a versioned case-operation request and its operation-specific payload."""
    return OPERATION_ADAPTER.validate_python(data)