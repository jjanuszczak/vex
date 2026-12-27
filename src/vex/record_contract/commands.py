"""Transport-neutral JSON command and result contracts shared by CLI and API."""

from __future__ import annotations

from typing import Annotated, Any, Literal, TypeAlias, Union

from pydantic import Field, TypeAdapter, model_validator

from .models import ContractModel, Record, StableId, validate_record


class CreateRecordPayload(ContractModel):
    record: Record
    body: str


class UpdateRecordPayload(ContractModel):
    record_id: StableId
    expected_revision: str = Field(min_length=1)
    field_changes: dict[str, Any] = Field(default_factory=dict)
    body_replacement: str | None = None

    @model_validator(mode="after")
    def require_a_change(self) -> UpdateRecordPayload:
        if not self.field_changes and self.body_replacement is None:
            raise ValueError("update must include field_changes or body_replacement")
        return self


class ReadRecordPayload(ContractModel):
    record_id: StableId


class SuggestedChange(ContractModel):
    operation: Literal["create_record", "update_record"]
    payload: CreateRecordPayload | UpdateRecordPayload

    @model_validator(mode="after")
    def match_payload_to_operation(self) -> SuggestedChange:
        expected = CreateRecordPayload if self.operation == "create_record" else UpdateRecordPayload
        if not isinstance(self.payload, expected):
            raise ValueError(f"{self.operation} requires its matching payload shape")
        return self


class ProposeChangesPayload(ContractModel):
    rationale: str = Field(min_length=1)
    evidence_ids: list[StableId] = Field(min_length=1)
    suggested_commands: list[SuggestedChange] = Field(min_length=1)


class ApplyProposalPayload(ContractModel):
    proposal_id: StableId
    expected_revision: str = Field(min_length=1)


class CommandBase(ContractModel):
    command_version: Literal[1]
    vault_id: StableId
    operation_id: StableId

class CreateRecordCommand(CommandBase):
    operation: Literal["create_record"]
    payload: CreateRecordPayload


class UpdateRecordCommand(CommandBase):
    operation: Literal["update_record"]
    payload: UpdateRecordPayload


class ReadRecordCommand(CommandBase):
    operation: Literal["read_record"]
    payload: ReadRecordPayload


class ProposeChangesCommand(CommandBase):
    operation: Literal["propose_changes"]
    payload: ProposeChangesPayload


class ApplyProposalCommand(CommandBase):
    operation: Literal["apply_proposal"]
    payload: ApplyProposalPayload


CommandRequest: TypeAlias = Annotated[
    Union[
        CreateRecordCommand,
        UpdateRecordCommand,
        ReadRecordCommand,
        ProposeChangesCommand,
        ApplyProposalCommand,
    ],
    Field(discriminator="operation"),
]

COMMAND_ADAPTER = TypeAdapter(CommandRequest)


def validate_command(data: dict[str, Any]) -> CommandRequest:
    """Validate a versioned command and its operation-specific payload."""
    return COMMAND_ADAPTER.validate_python(data)


class AffectedRecord(ContractModel):
    record_id: StableId
    revision: str = Field(min_length=1)


class CommandSuccess(ContractModel):
    command_version: Literal[1] = 1
    operation_id: StableId
    outcome: Literal["succeeded", "pending"]
    affected_records: list[AffectedRecord] = Field(default_factory=list)
    record: Record | None = None
    body: str | None = None


class ValidationIssue(ContractModel):
    path: list[str | int] = Field(default_factory=list)
    message: str
    source_file: str | None = None


class CommandError(ContractModel):
    command_version: Literal[1] = 1
    operation_id: StableId | None = None
    code: Literal[
        "invalid_record",
        "unsupported_schema_version",
        "record_not_found",
        "stale_revision",
        "operation_conflict",
        "forbidden",
        "unsupported_operation",
        "invalid_vault",
        "recovery_required",
        "stale_snapshot",
        "membership_revoked",
    ]
    message: str = Field(min_length=1)
    issues: list[ValidationIssue] | None = None
    current_revision: str | None = None


def validate_suggested_record(data: dict[str, Any]) -> Record:
    """Expose shared validation to proposal consumers without duplicating record rules."""
    return validate_record(data)
