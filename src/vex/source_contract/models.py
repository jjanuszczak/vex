"""Normalized source inputs and persisted source fields for provider adapters."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from typing import Annotated, Any, Literal, TypeAlias, Union

from pydantic import (
    AfterValidator,
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
    model_validator,
)

from vex.record_contract.models import SourceArtifactRecord


SourceKind: TypeAlias = Literal[
    "email_message", "chat_message", "calendar_event", "meeting_note", "file", "app_entry"
]
SourceOperation: TypeAlias = Literal["upsert", "delete"]


def _opaque_text(value: str) -> str:
    """Ensure references are present while preserving provider-native punctuation and case."""
    if not value or not value.strip():
        raise ValueError("value must be a nonempty opaque string")
    if value != value.strip():
        raise ValueError("value must not have leading or trailing whitespace")
    return value


OpaqueText: TypeAlias = Annotated[str, AfterValidator(_opaque_text)]


def _connection_id(value: str) -> str:
    """Connection IDs are pseudonymous local keys, never provider account identifiers."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("connection_id must be a pseudonymous alphanumeric key")
    return value


ConnectionId: TypeAlias = Annotated[str, AfterValidator(_connection_id)]


def _aware_timestamp(value: datetime) -> datetime:
    """Reject local wall times because replay ordering needs an explicit offset."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must include an RFC 3339 UTC offset")
    return value


OffsetDateTime: TypeAlias = Annotated[datetime, AfterValidator(_aware_timestamp)]


class SourceModel(BaseModel):
    """Forbid undeclared provider data from leaking into the normalized contract."""

    model_config = ConfigDict(extra="forbid")


class Origin(SourceModel):
    """Provider identity for one native object, scoped to a pseudonymous connection."""

    provider: OpaqueText
    connection_id: ConnectionId
    object_kind: OpaqueText
    object_id: OpaqueText
    revision: OpaqueText | None = None
    source_updated_at: OffsetDateTime | None = None
    url: AnyHttpUrl | None = None


class EmailMessageDetails(SourceModel):
    sent_at: OffsetDateTime
    direction: Literal["sent", "received"]
    subject: str
    sender: OpaqueText
    recipients: list[OpaqueText] = Field(min_length=1)
    thread_ref: OpaqueText | None = None
    reply_to_ref: OpaqueText | None = None
    cc: list[OpaqueText] = Field(default_factory=list)
    attachment_refs: list[OpaqueText] = Field(default_factory=list)
    action_strings: list[str] = Field(default_factory=list, max_length=20)
    commercial_signals: list[str] = Field(default_factory=list, max_length=10)
    message_url: AnyHttpUrl | None = None

    @field_validator("action_strings")
    @classmethod
    def validate_action_strings(cls, values: list[str]) -> list[str]:
        if any(not value.strip() or len(value) > 500 or "\n" in value for value in values):
            raise ValueError("action strings must be single-line text of at most 500 characters")
        return [value.strip() for value in values]


class ChatMessageDetails(SourceModel):
    sent_at: OffsetDateTime
    conversation_ref: OpaqueText
    sender: OpaqueText
    thread_ref: OpaqueText | None = None
    reply_to_ref: OpaqueText | None = None
    attachment_refs: list[OpaqueText] = Field(default_factory=list)


CalendarPoint: TypeAlias = date | datetime


class CalendarEventDetails(SourceModel):
    """Timed and all-day events share one typed model with distinct date rules."""

    starts_at: CalendarPoint | None = None
    ends_at: CalendarPoint | None = None
    all_day: bool | None = None
    status: Literal["confirmed", "tentative", "cancelled"]
    summary: OpaqueText | None = None
    organizer: OpaqueText | None = None
    attendees: list[OpaqueText] = Field(default_factory=list)
    meeting_ref: OpaqueText | None = None
    series_ref: OpaqueText | None = None
    occurrence_ref: OpaqueText | None = None

    @field_validator("starts_at", "ends_at")
    @classmethod
    def validate_datetime_offsets(cls, value: CalendarPoint | None) -> CalendarPoint | None:
        if isinstance(value, datetime):
            _aware_timestamp(value)
        return value

    @model_validator(mode="after")
    def validate_event_interval(self) -> CalendarEventDetails:
        # Sparse cancellation keeps the occurrence identity but leaves prior dates to I01's projection.
        if self.status == "cancelled" and self.starts_at is None and self.ends_at is None:
            if self.occurrence_ref is None:
                raise ValueError("sparse cancellation requires occurrence_ref")
            return self
        if self.starts_at is None or self.ends_at is None or self.all_day is None:
            raise ValueError("calendar event requires starts_at, ends_at, and all_day")
        if self.all_day:
            if isinstance(self.starts_at, datetime) or isinstance(self.ends_at, datetime):
                raise ValueError("all-day events use calendar dates, not timestamps")
            if not isinstance(self.starts_at, date) or not isinstance(self.ends_at, date):
                raise ValueError("all-day events require start and exclusive end dates")
            if self.ends_at <= self.starts_at:
                raise ValueError("all-day end date is exclusive and must follow the start date")
        else:
            if not isinstance(self.starts_at, datetime) or not isinstance(self.ends_at, datetime):
                raise ValueError("timed events require offset timestamps")
            if self.ends_at <= self.starts_at:
                raise ValueError("event end must follow event start")
        return self


class MeetingNoteDetails(SourceModel):
    note_kind: Literal["notes", "summary", "transcript"]
    meeting_ref: OpaqueText | None = None
    participants: list[OpaqueText] = Field(default_factory=list)
    observed_at: OffsetDateTime | None = None
    backing_file_ref: OpaqueText | None = None


class FileDetails(SourceModel):
    name: str = Field(min_length=1)
    media_type: str = Field(pattern=r"^[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+$")
    container_ref: OpaqueText | None = None
    checksum: OpaqueText | None = None


class ProductInterestFields(SourceModel):
    """Allowlisted fields for the first structured product-interest form."""

    product_code: OpaqueText
    quantity: int = Field(gt=0)


class ContactIntakeFields(SourceModel):
    """Allowlisted fields for a structured contact request."""

    full_name: str = Field(min_length=1)
    email: str | None = None
    organization_name: str | None = None


class ProductInterestEntry(SourceModel):
    entry_kind: Literal["product_interest"]
    collection_ref: OpaqueText | None = None
    submitter: OpaqueText | None = None
    fields: ProductInterestFields


class ContactIntakeEntry(SourceModel):
    entry_kind: Literal["contact_intake"]
    collection_ref: OpaqueText | None = None
    submitter: OpaqueText | None = None
    fields: ContactIntakeFields


AppEntryDetails: TypeAlias = Annotated[
    Union[ProductInterestEntry, ContactIntakeEntry], Field(discriminator="entry_kind")
]


class SourceInputBase(SourceModel):
    intake_version: Literal[1]
    operation: SourceOperation
    origin: Origin
    captured_at: OffsetDateTime
    evidence_ref: OpaqueText | None = None

    @model_validator(mode="after")
    def require_details_for_upsert(self) -> SourceInputBase:
        details = getattr(self, "details", None)
        if self.operation == "upsert" and details is None:
            raise ValueError("upsert requires typed details")
        if details is not None:
            _validate_kind_details(self.source_kind, details)
        return self


class EmailMessageInput(SourceInputBase):
    source_kind: Literal["email_message"]
    details: EmailMessageDetails | None = None


class ChatMessageInput(SourceInputBase):
    source_kind: Literal["chat_message"]
    details: ChatMessageDetails | None = None


class CalendarEventInput(SourceInputBase):
    source_kind: Literal["calendar_event"]
    details: CalendarEventDetails | None = None


class MeetingNoteInput(SourceInputBase):
    source_kind: Literal["meeting_note"]
    details: MeetingNoteDetails | None = None


class FileInput(SourceInputBase):
    source_kind: Literal["file"]
    details: FileDetails | None = None


class AppEntryInput(SourceInputBase):
    source_kind: Literal["app_entry"]
    details: AppEntryDetails | None = None


SourceInput: TypeAlias = Annotated[
    Union[
        EmailMessageInput,
        ChatMessageInput,
        CalendarEventInput,
        MeetingNoteInput,
        FileInput,
        AppEntryInput,
    ],
    Field(discriminator="source_kind"),
]

SOURCE_INPUT_ADAPTER = TypeAdapter(SourceInput)


def _validate_kind_details(source_kind: str, details: Any) -> None:
    expected = {
        "email_message": EmailMessageDetails,
        "chat_message": ChatMessageDetails,
        "calendar_event": CalendarEventDetails,
        "meeting_note": MeetingNoteDetails,
        "file": FileDetails,
        "app_entry": (ProductInterestEntry, ContactIntakeEntry),
    }[source_kind]
    if not isinstance(details, expected):
        raise ValueError(f"details do not match source_kind {source_kind}")


class SourceArtifactFields(SourceModel):
    """F03 fields persisted beside, but separately from, F02's common record envelope."""

    source_kind: SourceKind
    origin: Origin
    captured_at: OffsetDateTime
    visibility: Literal["vault"]
    details: Union[
        EmailMessageDetails,
        ChatMessageDetails,
        CalendarEventDetails,
        MeetingNoteDetails,
        FileDetails,
        ProductInterestEntry,
        ContactIntakeEntry,
    ]

    @model_validator(mode="after")
    def match_details_to_kind(self) -> SourceArtifactFields:
        _validate_kind_details(self.source_kind, self.details)
        return self


class ValidatedSourceArtifact(SourceModel):
    """Validated common Markdown wrapper and typed F03 source fields as one view."""

    record: SourceArtifactRecord
    source_fields: SourceArtifactFields

    @model_validator(mode="after")
    def keep_wrapper_and_source_identity_aligned(self) -> ValidatedSourceArtifact:
        if self.record.type != "source_artifact":
            raise ValueError("source artifact wrapper must have type source_artifact")
        return self


def validate_source_input(data: dict[str, Any]) -> SourceInput:
    """Validate one normalized input while keeping provider delivery state out of it."""
    return SOURCE_INPUT_ADAPTER.validate_python(data)


def source_input_json_schema() -> dict[str, Any]:
    """Return the generated schema for the provider-neutral source input union."""
    return SOURCE_INPUT_ADAPTER.json_schema()


def validate_source_artifact(frontmatter: dict[str, Any]) -> ValidatedSourceArtifact:
    """Validate full Markdown frontmatter against F02's wrapper and F03's typed fields."""
    wrapper_names = SourceArtifactRecord.model_fields.keys()
    source_names = SourceArtifactFields.model_fields.keys()
    unknown_fields = frontmatter.keys() - (wrapper_names | source_names)
    if unknown_fields:
        names = ", ".join(sorted(unknown_fields))
        raise ValueError(f"unsupported Source Artifact fields: {names}")
    wrapper = SourceArtifactRecord.model_validate(
        {key: value for key, value in frontmatter.items() if key in wrapper_names}
    )
    source_fields = SourceArtifactFields.model_validate(
        {key: value for key, value in frontmatter.items() if key in source_names}
    )
    return ValidatedSourceArtifact(record=wrapper, source_fields=source_fields)


def persisted_source_fields(source: SourceInput) -> SourceArtifactFields:
    """Project an upsert into the durable allowlisted fields; omit operations and evidence refs."""
    if source.operation != "upsert" or source.details is None:
        raise ValueError("only an upsert with details can become a Source Artifact")
    return SourceArtifactFields(
        source_kind=source.source_kind,
        origin=source.origin,
        captured_at=source.captured_at,
        visibility="vault",
        details=source.details,
    )


def source_identity(vault_id: str, source: Any) -> tuple[str, str, str, str, str]:
    """Build the stable deduplication key; revisions and deliveries are not identity."""
    return (
        vault_id,
        source.origin.provider,
        source.origin.connection_id,
        source.origin.object_kind,
        source.origin.object_id,
    )


def source_revision(source: Any) -> str:
    """Use an opaque provider revision or a stable digest excluding capture/delivery metadata."""
    if source.origin.revision is not None:
        return source.origin.revision
    details = source.details.model_dump(mode="json", exclude_none=True) if source.details else None
    normalized = json.dumps(
        {"source_kind": source.source_kind, "operation": getattr(source, "operation", "upsert"), "details": details},
        sort_keys=True,
        separators=(",", ":"),
    )
    return f"sha256:{hashlib.sha256(normalized.encode('utf-8')).hexdigest()}"


def compare_source_freshness(incoming: SourceInput, existing: SourceInput) -> Literal["newer", "older", "same", "unknown"]:
    """Compare revisions only with content identity or explicit provider timestamps, never lexical tokens."""
    if source_identity("", incoming) != source_identity("", existing):
        raise ValueError("freshness comparison requires matching source identity")
    if source_revision(incoming) == source_revision(existing):
        return "same"
    incoming_time = incoming.origin.source_updated_at
    existing_time = existing.origin.source_updated_at
    if incoming_time is None or existing_time is None or incoming_time == existing_time:
        return "unknown"
    return "newer" if incoming_time > existing_time else "older"


def thread_context_key(vault_id: str, source: SourceInput) -> tuple[str, ...] | None:
    """Scope native thread grouping and explicit reply chains to one provider connection."""
    details = source.details
    if isinstance(details, EmailMessageDetails):
        scope = "mailbox"
    elif isinstance(details, ChatMessageDetails):
        scope = details.conversation_ref
    else:
        return None
    thread_ref = details.thread_ref
    if thread_ref is not None:
        return (vault_id, source.origin.provider, source.origin.connection_id, scope, "thread", thread_ref)
    if details.reply_to_ref is not None:
        return (vault_id, source.origin.provider, source.origin.connection_id, scope, "reply", details.reply_to_ref)
    return None


def meeting_lineage_key(source: SourceInput | SourceArtifactFields) -> str | None:
    """Return an explicit shared meeting reference for I04's cross-provider correlation."""
    details = source.details
    if isinstance(details, (CalendarEventDetails, MeetingNoteDetails)):
        return details.meeting_ref
    return None


def google_drive_file_key(source: SourceInput | SourceArtifactFields) -> str | None:
    """Use exact Drive file IDs to join a Meet note to the duplicate Drive artifact."""
    if source.origin.provider == "google_drive" and source.source_kind == "file":
        return source.origin.object_id
    if isinstance(source.details, MeetingNoteDetails):
        return source.details.backing_file_ref
    return None
