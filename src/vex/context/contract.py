"""Versioned K01 read contract: context requests, claims, citations, and view responses.

Fixtures for this contract are published under ``tests/fixtures/context/v1`` before any
CLI or web client is built against it. Retrieval and generation stay behind injected
interfaces; this module only defines the wire shapes and their invariants.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CONTEXT_CONTRACT_VERSION = 1

ViewName = Literal["relationship", "meeting", "daily", "answer"]
ResponseStatus = Literal["ok", "partial", "no_results", "insufficient_evidence", "stale_projection"]
ClaimClassification = Literal["observation", "inference", "suggested_action"]
RetrievalMode = Literal["keyword", "hybrid"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Limits(StrictModel):
    """Bounded budgets for link depth, candidate count, time windows, and passages."""

    date_window_days: int = Field(default=90, ge=1, le=365)
    max_results: int = Field(default=20, ge=1, le=100)
    max_link_depth: int = Field(default=2, ge=0, le=5)
    passage_budget_chars: int = Field(default=4000, ge=200, le=20000)


class ContextRequest(StrictModel):
    """One vault, one view, an explicit as-of instant, and bounded limits.

    The session supplies actor identity and policy outside this payload; the request
    never carries authority by itself.
    """

    contract_version: Literal[CONTEXT_CONTRACT_VERSION]
    view: ViewName
    vault_id: str = Field(min_length=1)
    subject_id: str | None = None
    occurrence_id: str | None = None
    question: str | None = None
    as_of: datetime
    time_zone: str = Field(default="Asia/Manila", min_length=1)
    limits: Limits = Field(default_factory=Limits)

    @field_validator("as_of")
    @classmethod
    def require_offset(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("as_of must include an RFC 3339 UTC offset")
        return value

    @model_validator(mode="after")
    def validate_view_requirements(self) -> ContextRequest:
        if self.view == "relationship" and not self.subject_id:
            raise ValueError("relationship view requires subject_id")
        if self.view == "meeting" and not self.occurrence_id:
            raise ValueError("meeting view requires occurrence_id")
        if self.view == "answer" and not (self.question and self.question.strip()):
            raise ValueError("answer view requires a non-empty question")
        if self.view == "daily" and (self.subject_id or self.question):
            raise ValueError("daily view takes no subject or question")
        if self.view == "relationship" and self.question:
            raise ValueError("relationship view takes no question")
        if self.view == "meeting" and self.question:
            raise ValueError("meeting view takes no question")
        if self.view == "answer" and self.subject_id:
            raise ValueError("answer view takes no subject_id")
        return self


class Citation(StrictModel):
    """A pinned reference to exact record bytes inside one snapshot."""

    id: str = Field(min_length=1)
    record_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    snapshot_identity: str = Field(min_length=1)
    relative_path: str = Field(min_length=1)
    heading_path: list[str] = Field(default_factory=list)
    line_span: tuple[int, int] | None = None
    source_date: str | None = None
    stale: bool = False


class Claim(StrictModel):
    id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    classification: ClaimClassification
    citation_ids: list[str] = Field(default_factory=list)


class AmbiguousSubject(StrictModel):
    record_id: str
    record_type: str
    title: str
    revision: str


class SnapshotRef(StrictModel):
    fingerprint: str = Field(min_length=1)
    git_commit: str | None = None


class ProjectionRef(StrictModel):
    mode: RetrievalMode
    generation: str | None = None
    refresh_state: str | None = None


class Coverage(StrictModel):
    retrieval_mode: RetrievalMode
    partial: bool = False
    notes: list[str] = Field(default_factory=list)


class Section(StrictModel):
    id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    title: str = Field(min_length=1)
    claim_ids: list[str] = Field(default_factory=list)
    advisory: str | None = None


class ContextResponse(StrictModel):
    contract_version: Literal[CONTEXT_CONTRACT_VERSION]
    status: ResponseStatus
    snapshot: SnapshotRef
    projection: ProjectionRef | None = None
    coverage: Coverage
    sections: list[Section] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    ambiguous_subjects: list[AmbiguousSubject] = Field(default_factory=list)
    degraded_reason: str | None = None

    @model_validator(mode="after")
    def validate_claim_citations(self) -> ContextResponse:
        citation_ids = {citation.id for citation in self.citations}
        seen_claims: set[str] = set()
        for claim in self.claims:
            if claim.id in seen_claims:
                raise ValueError(f"duplicate claim id {claim.id}")
            seen_claims.add(claim.id)
            unknown = [cid for cid in claim.citation_ids if cid not in citation_ids]
            if unknown:
                raise ValueError(f"claim {claim.id} cites unknown citations: {unknown}")
        section_claims = {cid for section in self.sections for cid in section.claim_ids}
        unknown_sections = sorted(section_claims - seen_claims)
        if unknown_sections:
            raise ValueError(f"sections reference unknown claims: {unknown_sections}")
        return self


def response_from_dict(data: dict) -> ContextResponse:
    return ContextResponse.model_validate(data)


def request_from_dict(data: dict) -> ContextRequest:
    return ContextRequest.model_validate(data)


__all__ = [
    "CONTEXT_CONTRACT_VERSION",
    "AmbiguousSubject",
    "Claim",
    "Citation",
    "ContextRequest",
    "ContextResponse",
    "Coverage",
    "Limits",
    "ProjectionRef",
    "Section",
    "SnapshotRef",
    "request_from_dict",
    "response_from_dict",
]