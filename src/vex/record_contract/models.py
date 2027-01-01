"""Typed, versioned frontmatter contracts for canonical Vex CRM records."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal, TypeAlias, Union

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    TypeAdapter,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError


def _validate_stable_id(value: str) -> str:
    """Reject IDs that cannot safely act as opaque, case-sensitive references."""
    if not value or value != value.strip() or any(char.isspace() for char in value):
        raise ValueError("IDs must be nonempty and contain no whitespace")
    if value in {".", ".."} or "/" in value or "\\" in value:
        raise ValueError("IDs must not contain path components or separators")
    return value


StableId: TypeAlias = Annotated[str, AfterValidator(_validate_stable_id)]


class ContractModel(BaseModel):
    """Shared strict settings prevent misspelled canonical fields being accepted silently."""

    model_config = ConfigDict(extra="forbid")


class Money(ContractModel):
    """Currency-tagged decimal amount; decimal strings avoid binary float rounding."""

    amount: Decimal
    currency: str = Field(pattern=r"^[A-Z]{3}$")

    @field_validator("amount", mode="before")
    @classmethod
    def parse_finite_nonnegative_amount(cls, value: Any) -> Decimal:
        try:
            if isinstance(value, (float, int)) and not isinstance(value, bool):
                raise ValueError("amount must be a decimal string, not a binary number")
            amount = Decimal(str(value))
        except (InvalidOperation, ValueError) as error:
            raise ValueError("amount must be a decimal value") from error
        if not amount.is_finite() or amount < 0:
            raise ValueError("amount must be finite and nonnegative")
        return amount


class ExternalReference(ContractModel):
    """Stable identifier supplied by an external system."""

    system: str = Field(min_length=1)
    external_id: str = Field(min_length=1)


class ProductLine(ContractModel):
    """Buyer-specific terms belong to an Opportunity, not the shared Product."""

    product_id: StableId
    quantity: Decimal | None = None
    unit_price: Money | None = None
    terms: str | None = None

    @field_validator("quantity", mode="before")
    @classmethod
    def require_finite_nonnegative_quantity(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        try:
            quantity = Decimal(str(value))
        except (InvalidOperation, ValueError) as error:
            raise ValueError("quantity must be a decimal value") from error
        if not quantity.is_finite() or quantity < 0:
            raise ValueError("quantity must be finite and nonnegative")
        return quantity


class RecordBase(ContractModel):
    """Common frontmatter envelope; Markdown parsing and body preservation live in L01."""

    schema_version: StrictInt
    id: StableId
    type: str
    title: str = Field(min_length=1)
    owner_id: StableId
    created_at: datetime | None = None
    updated_at: datetime | None = None
    primary_parent_id: StableId | None = None
    related_ids: list[StableId] = Field(default_factory=list)
    evidence_ids: list[StableId] = Field(default_factory=list)
    legacy: dict[str, Any] | None = None

    @field_validator("title")
    @classmethod
    def reject_blank_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("title must contain display text")
        return value

    @field_validator("schema_version", mode="before")
    @classmethod
    def require_supported_schema_version(cls, value: Any) -> int:
        if isinstance(value, bool) or value != 1:
            raise PydanticCustomError(
                "unsupported_schema_version",
                "unsupported schema version {version}; supported version is 1",
                {"version": value},
            )
        return value

    @field_validator("created_at", "updated_at")
    @classmethod
    def require_timestamp_offset(cls, value: datetime | None) -> datetime | None:
        # Naive local times cannot be compared or replayed consistently across machines.
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("timestamps must include an RFC 3339 UTC offset")
        return value


class OrganizationRecord(RecordBase):
    type: Literal["organization"]
    domain: str | None = None
    external_references: list[ExternalReference] = Field(default_factory=list)


class AccountRecord(RecordBase):
    type: Literal["account"]
    organization_id: StableId


class ContactRecord(RecordBase):
    type: Literal["contact"]
    email_addresses: list[str] = Field(default_factory=list)
    phone_identifiers: list[str] = Field(default_factory=list)
    organization_ids: list[StableId] = Field(default_factory=list)


class LeadRecord(RecordBase):
    type: Literal["lead"]
    status: Literal[
        "new", "prospect", "engaged", "qualified", "deferred", "converted", "disqualified"
    ]
    contact_id: StableId | None = None
    organization_id: StableId | None = None
    lead_score: Annotated[StrictInt, Field(ge=0, le=100)] | None = None
    lead_score_method: StableId | None = None

    @model_validator(mode="after")
    def require_person_or_organization(self) -> LeadRecord:
        if self.contact_id is None and self.organization_id is None:
            raise ValueError("lead requires contact_id or organization_id")
        if (self.lead_score is None) != (self.lead_score_method is None):
            raise ValueError("lead_score and lead_score_method must be set together")
        return self


class OpportunityRecord(RecordBase):
    type: Literal["opportunity"]
    stage: Literal[
        "discovery", "qualified", "proposal", "negotiation", "paused", "closed-won", "closed-lost"
    ]
    organization_id: StableId | None = None
    account_id: StableId | None = None
    contact_id: StableId | None = None
    commercial_value: Money | None = None
    product_lines: list[ProductLine] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_buyer(self) -> OpportunityRecord:
        if not any((self.organization_id, self.account_id, self.contact_id)):
            raise ValueError("opportunity requires organization_id, account_id, or contact_id")
        return self


class InvestmentOfferingAttributes(ContractModel):
    """Typed carry-forward fields for legacy Deal-Flow investment inventory."""

    sector: str | None = None
    fundraising_stage: str | None = None
    target_raise: Money | None = None
    valuation_cap: Money | None = None
    traction_metrics: str | None = None
    location: str | None = None
    pitch_deck_url: str | None = None
    data_room_url: str | None = None
    founder_contact_ids: list[StableId] = Field(default_factory=list)
    related_account_ids: list[StableId] = Field(default_factory=list)
    related_opportunity_ids: list[StableId] = Field(default_factory=list)


class ProductRecord(RecordBase):
    type: Literal["product"]
    category: str = Field(min_length=1)
    availability_status: Literal["available", "unavailable", "archived"]
    sku: str | None = None
    issuer_or_seller_id: StableId | None = None
    listed_price: Money | None = None
    attributes: InvestmentOfferingAttributes | None = None


class ActivityRecord(RecordBase):
    type: Literal["activity"]
    activity_kind: str = Field(min_length=1)
    status: Literal["scheduled", "completed", "cancelled"]
    occurred_at: datetime | None = None
    occurred_on: date | None = None

    @field_validator("occurred_at")
    @classmethod
    def require_observed_time_offset(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("occurred_at must include an RFC 3339 UTC offset")
        return value


class TaskRecord(RecordBase):
    type: Literal["task"]
    status: Literal["todo", "waiting", "completed"]
    due_on: date | None = None
    review_on: date | None = None

    @model_validator(mode="after")
    def waiting_tasks_need_review_date(self) -> TaskRecord:
        if self.status == "waiting" and self.review_on is None:
            raise ValueError("waiting task requires review_on")
        return self


class NoteRecord(RecordBase):
    type: Literal["note"]
    note_kind: str | None = None


class InboxItemRecord(RecordBase):
    type: Literal["inbox_item"]
    status: Literal["new", "processing", "processed", "ignored"]
    captured_at: datetime | None = None

    @field_validator("captured_at")
    @classmethod
    def require_capture_offset(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("captured_at must include an RFC 3339 UTC offset")
        return value


class SourceArtifactRecord(RecordBase):
    """Common source artifact fields; F03 owns provider-specific payload validation."""

    type: Literal["source_artifact"]
    source_system: str | None = None
    source_type: str | None = None
    source_ref: str | None = None
    url: str | None = None
    external_id: str | None = None
    revision: str | None = None


class EngagementRecord(RecordBase):
    type: Literal["engagement"]
    opportunity_id: StableId | None = None
    status: Literal["active", "paused", "completed", "cancelled"]
    contracted_value: Money | None = None
    start_date: date | None = None
    end_date: date | None = None


class WorkstreamRecord(RecordBase):
    type: Literal["workstream"]
    engagement_id: StableId
    status: Literal["planned", "active", "waiting", "paused", "completed", "cancelled"]


class RetainerRecord(RecordBase):
    type: Literal["retainer"]
    engagement_id: StableId
    amount: Money
    cadence: Literal["weekly", "monthly", "quarterly", "custom"]
    period_start: date | None = None
    period_end: date | None = None
    status: Literal["planned", "active", "completed", "cancelled"]


class InvoiceRecord(RecordBase):
    type: Literal["invoice"]
    engagement_id: StableId
    amount: Money
    issue_date: date
    due_date: date
    status: Literal["draft", "issued", "partially-paid", "paid", "void", "overdue"]


class PaymentRecord(RecordBase):
    type: Literal["payment"]
    invoice_ids: list[StableId] = Field(min_length=1)
    amount: Money
    received_date: date | None = None
    payment_method: Literal["bank-transfer", "wire", "cash", "check", "other"]
    status: Literal["expected", "received", "reconciled", "failed"]


class ExternalCaseLink(ContractModel):
    """Typed provider link for an external incident, defect, enhancement, or help-desk case.

    The namespace is the provider scope, the kind constrains what the opaque ID names,
    and the ID is never re-used as a visible Vex case number.
    """

    namespace: str = Field(min_length=1)
    kind: Literal["incident", "defect", "enhancement", "external_helpdesk_case"]
    external_id: str = Field(min_length=1)


class CaseRecord(RecordBase):
    """Customer-service Case; the record ID is the stable operator reference."""

    type: Literal["case"]
    account_id: StableId
    reporter_contact_id: StableId | None = None
    reporter_role: str | None = None
    reporter_authority: Literal["verified", "reviewed", "unknown"] = "unknown"
    product_id: StableId | None = None
    engagement_id: StableId | None = None
    deployment_label: str | None = None
    impact_extent: Literal["single_user", "team", "department", "organization", "unknown"]
    workaround_available: Literal["available", "partial", "unavailable", "unknown"]
    urgency: Literal["critical", "high", "moderate", "low", "unknown"]
    classification: Literal[
        "question", "service_request", "suspected_defect", "enhancement", "unclassified"
    ]
    severity: Literal["critical", "high", "moderate", "low", "unknown"]
    priority: Literal["P1", "P2", "P3", "P4", "unassessed"]
    queue_key: str = Field(min_length=1)
    assignee_state: Literal["unassigned", "assigned"]
    assignee_id: StableId | None = None
    received_at: datetime
    received_at_provenance: Literal[
        "verified_provider", "verified_message_header", "operator_reported", "unverified"
    ]
    captured_at: datetime | None = None
    accepted_at: datetime | None = None
    intake_channel: str | None = None
    primary_source_id: StableId | None = None
    duplicate_of_case_id: StableId | None = None
    external_links: list[ExternalCaseLink] = Field(default_factory=list)
    status: Literal[
        "new", "in_progress", "waiting_customer", "waiting_internal", "resolved", "closed"
    ]
    waiting_reason: str | None = None
    next_review_at: datetime | None = None
    resolution_reason_code: str | None = None
    outcome_summary: str | None = None
    customer_notified_event_id: StableId | None = None
    supervisor_exception: str | None = None

    @field_validator("received_at", "next_review_at", "captured_at", "accepted_at")
    @classmethod
    def require_case_time_offset(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("case timestamps must include an RFC 3339 UTC offset")
        return value

    @model_validator(mode="after")
    def require_case_invariants(self) -> CaseRecord:
        if (self.assignee_state == "assigned") != (self.assignee_id is not None):
            raise ValueError("assigned cases require assignee_id; unassigned cases must not name one")
        if self.status in {"in_progress", "waiting_customer", "waiting_internal"}:
            if self.assignee_state != "assigned":
                raise ValueError(f"{self.status} cases require a named assignee")
        if self.status in {"waiting_customer", "waiting_internal"}:
            if not self.waiting_reason or self.next_review_at is None:
                raise ValueError("waiting cases require waiting_reason and next_review_at")
        if self.status in {"resolved", "closed"}:
            if not self.resolution_reason_code or not self.outcome_summary:
                raise ValueError("resolved and closed cases require a resolution reason and outcome")
            if self.customer_notified_event_id is None and self.supervisor_exception is None:
                raise ValueError(
                    "resolution requires a customer notification event or a supervisor exception"
                )
        return self


class CaseEventRecord(RecordBase):
    """Immutable event referencing exactly one Case; the recorded sequence defines accepted state."""

    type: Literal["case_event"]
    case_id: StableId
    event_kind: Literal[
        "opened",
        "assigned",
        "classification_amended",
        "waiting",
        "resuming",
        "acknowledged",
        "substantive_contact",
        "restoration",
        "resolution",
        "closure",
        "reopening",
        "correction",
    ]
    sequence: Annotated[StrictInt, Field(ge=1)]
    actor_id: StableId
    occurred_at: datetime
    recorded_at: datetime
    corrects_event_id: StableId | None = None
    assignee_id: StableId | None = None
    waiting_reason: str | None = None
    next_review_at: datetime | None = None
    resolution_reason_code: str | None = None
    outcome_summary: str | None = None
    reopening_reason: str | None = None
    supervisor_exception: str | None = None
    classification: Literal[
        "question", "service_request", "suspected_defect", "enhancement", "unclassified"
    ] | None = None
    severity: Literal["critical", "high", "moderate", "low", "unknown"] | None = None
    priority: Literal["P1", "P2", "P3", "P4", "unassessed"] | None = None

    @field_validator("occurred_at", "recorded_at", "next_review_at")
    @classmethod
    def require_event_time_offset(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("event timestamps must include an RFC 3339 UTC offset")
        return value

    @model_validator(mode="after")
    def require_event_invariants(self) -> CaseEventRecord:
        if self.event_kind == "assigned" and self.assignee_id is None:
            raise ValueError("assignment events require assignee_id")
        if self.event_kind == "waiting":
            if not self.waiting_reason or self.next_review_at is None:
                raise ValueError("waiting events require waiting_reason and next_review_at")
        if self.event_kind == "resolution":
            if not self.resolution_reason_code or not self.outcome_summary:
                raise ValueError("resolution events require a reason code and outcome summary")
        if self.event_kind == "reopening" and not self.reopening_reason:
            raise ValueError("reopening events require a reason")
        if self.event_kind == "correction" and self.corrects_event_id is None:
            raise ValueError("correction events require corrects_event_id")
        if self.event_kind == "classification_amended" and not any(
            (self.classification, self.severity, self.priority)
        ):
            raise ValueError("classification amendment events require at least one amended field")
        return self


class SuggestedCommand(ContractModel):
    """Proposal command wrapper; only create and update are safe proposal suggestions."""

    operation: Literal["create_record", "update_record"]
    payload: dict[str, Any]

    @model_validator(mode="after")
    def validate_operation_payload(self) -> SuggestedCommand:
        if self.operation == "create_record":
            if not {"record", "body"}.issubset(self.payload):
                raise ValueError("create_record suggestion requires record and body")
            validate_record(self.payload["record"])
        else:
            if not {"record_id", "expected_revision"}.issubset(self.payload):
                raise ValueError("update_record suggestion requires record_id and expected_revision")
            _validate_stable_id(self.payload["record_id"])
            if not self.payload["expected_revision"]:
                raise ValueError("update_record suggestion requires expected_revision")
            if not self.payload.get("field_changes") and "body_replacement" not in self.payload:
                raise ValueError("update_record suggestion requires changes")
        return self


class ProposalRecord(RecordBase):
    type: Literal["proposal"]
    status: Literal["pending", "applied", "dismissed", "superseded"]
    suggested_commands: list[SuggestedCommand] = Field(min_length=1)
    rationale: str = Field(min_length=1)
    evidence_ids: list[StableId] = Field(min_length=1)


Record: TypeAlias = Annotated[
    Union[
        OrganizationRecord,
        AccountRecord,
        ContactRecord,
        LeadRecord,
        OpportunityRecord,
        ProductRecord,
        ActivityRecord,
        TaskRecord,
        NoteRecord,
        InboxItemRecord,
        SourceArtifactRecord,
        ProposalRecord,
        EngagementRecord,
        WorkstreamRecord,
        RetainerRecord,
        InvoiceRecord,
        PaymentRecord,
        CaseRecord,
        CaseEventRecord,
    ],
    Field(discriminator="type"),
]

RECORD_ADAPTER = TypeAdapter(Record)


def validate_record(data: dict[str, Any]) -> Record:
    """Validate parsed YAML/JSON frontmatter without parsing or rewriting Markdown."""
    return RECORD_ADAPTER.validate_python(data)


def record_json_schema() -> dict[str, Any]:
    """Return the published JSON Schema representation of the record union."""
    return RECORD_ADAPTER.json_schema()
