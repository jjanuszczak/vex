"""T01 hosted API contract: versioned, transport-neutral HTTP shapes.

Preserves the F02 command envelope, expected revisions, stable operation IDs and
safe errors. Adds membership discovery, projection status, proposal review and
operation polling shapes, plus a consistent non-enumerating denial for
inaccessible vaults and resources. Request-supplied actor IDs carry no authority;
the principal is resolved from verified runtime identity.
"""

from __future__ import annotations

from typing import Literal, Union

from pydantic import Field, TypeAdapter

from vex.record_contract.commands import (
    AffectedRecord,
    CommandError,
    CommandRequest,
)
from vex.record_contract.models import ContractModel, StableId

HOSTED_CONTRACT_VERSION = 1

# "case_supervise" is the CS05 supervisor capability (critical downgrade, cross-Account
# correction, resolution without notification); additive to the T01 grant set.
ActionGrant = Literal[
    "read_search", "propose", "apply_edit", "membership_admin", "capture", "case_supervise"
]
Role = Literal["viewer", "contributor", "reviewer", "admin", "service", "revoked"]

ErrorCode = Literal[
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
    "access_denied",
    "vault_not_found",
    "membership_revoked",
    "projection_unavailable",
]


class StrictModel(ContractModel):
    pass


class Principal(StrictModel):
    """Verified runtime identity; never taken from the request body."""

    subject: str = Field(min_length=1)
    display_name: str | None = None
    roles: dict[str, Role] = Field(default_factory=dict)


class Grant(StrictModel):
    vault_id: StableId
    actions: list[ActionGrant] = Field(default_factory=list)
    role: Role = "viewer"


class MemberDiscoveryResponse(StrictModel):
    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    principal: Principal
    vaults: list[Grant] = Field(default_factory=list)


class RecordSummary(StrictModel):
    record_id: StableId
    record_type: str
    title: str
    revision: str


class RecordListResponse(StrictModel):
    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    vault_id: StableId
    records: list[RecordSummary] = Field(default_factory=list)
    next_cursor: str | None = None


class RecordReadResponse(StrictModel):
    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    vault_id: StableId
    record_id: StableId
    revision: str
    record: dict
    body: str


class SearchSourceMetadata(StrictModel):
    """Approved source provenance and file metadata; never a raw provider payload."""

    source_kind: str
    provider: str
    connection_id: str
    object_kind: str
    object_id: str
    name: str | None = None
    media_type: str | None = None


class SearchHit(StrictModel):
    record_id: StableId
    score: float
    record_type: str | None = None
    title: str | None = None
    excerpt_path: str | None = None
    revision: str | None = None
    source: SearchSourceMetadata | None = None


class SearchResponse(StrictModel):
    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    vault_id: StableId
    mode: Literal["keyword", "hybrid"]
    hits: list[SearchHit] = Field(default_factory=list)
    degraded_reason: str | None = None


class ProjectionStatusResponse(StrictModel):
    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    vault_id: StableId
    accepted_commit: str
    indexed_commit: str | None = None
    age_seconds: float | None = None
    degraded: bool = False
    serving_last_good: bool = False
    reason: str | None = None


class ProposalSummary(StrictModel):
    proposal_id: StableId
    status: Literal["pending", "applied", "dismissed"]
    rationale: str


class ProposalDetailResponse(StrictModel):
    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    vault_id: StableId
    proposal_id: StableId
    status: str
    revision: str
    suggested_commands: list[dict] = Field(default_factory=list)
    evidence_ids: list[StableId] = Field(default_factory=list)


class ProposalPreviewResponse(StrictModel):
    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    vault_id: StableId
    proposal_id: StableId
    diff: list[dict] = Field(default_factory=list)
    unaffected_preserved: bool = True


class ProposalDecisionRequest(StrictModel):
    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    vault_id: StableId
    operation_id: StableId
    proposal_id: StableId
    expected_revision: str = Field(min_length=1)
    decision: Literal["apply", "dismiss"]
    reason: str | None = None


class PendingOperation(StrictModel):
    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    operation_id: StableId
    vault_id: StableId
    status: Literal["pending"] = "pending"
    payload_fingerprint: str


class OperationPollResponse(StrictModel):
    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    operation_id: StableId
    vault_id: StableId
    status: Literal["pending", "accepted", "rejected"]
    accepted_commit: str | None = None
    affected_records: list[AffectedRecord] = Field(default_factory=list)
    error: CommandError | None = None
    reload_hint: str | None = None


class CommandSubmissionResponse(StrictModel):
    """Queued mutations return pending + an operation reference; terminal
    accepted responses carry the authoritative commit and affected revisions."""

    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    operation_id: StableId
    vault_id: StableId
    outcome: Literal["pending", "accepted", "rejected"]
    accepted_commit: str | None = None
    affected_records: list[AffectedRecord] = Field(default_factory=list)
    error: CommandError | None = None
    reload_hint: str | None = None


class AccessDeniedResponse(StrictModel):
    """Consistent non-enumerating denial for inaccessible vaults and resources."""

    contract_version: Literal[HOSTED_CONTRACT_VERSION] = HOSTED_CONTRACT_VERSION
    code: Literal["access_denied"] = "access_denied"
    message: str = "Access denied."


SUBMISSION_ADAPTER: TypeAdapter = TypeAdapter(Union[CommandRequest, ProposalDecisionRequest])


def parse_submission(data: dict) -> Union[CommandRequest, ProposalDecisionRequest]:
    return SUBMISSION_ADAPTER.validate_python(data)


__all__ = [
    "HOSTED_CONTRACT_VERSION",
    "AccessDeniedResponse",
    "ActionGrant",
    "CommandSubmissionResponse",
    "ErrorCode",
    "Grant",
    "MemberDiscoveryResponse",
    "OperationPollResponse",
    "PendingOperation",
    "Principal",
    "ProjectionStatusResponse",
    "ProposalDecisionRequest",
    "ProposalDetailResponse",
    "ProposalPreviewResponse",
    "ProposalSummary",
    "RecordListResponse",
    "RecordReadResponse",
    "RecordSummary",
    "Role",
    "SearchHit",
    "SearchSourceMetadata",
    "SearchResponse",
    "parse_submission",
]