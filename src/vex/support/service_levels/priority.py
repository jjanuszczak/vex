"""CS03 deterministic priority mapping and supervisor override.

The mapping is a versioned, deterministic function of the case's typed impact
inputs. Policies carry ``priority_mapping_version``; this module implements the
versions it supports and rejects unknown ones. Priority is a governed case field:
an override must travel as an attributable classification amendment event, and
the supervisor's reason rides the existing audit trail.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PRIORITY_MAPPING_VERSION = 1
SUPPORTED_MAPPING_VERSIONS = {PRIORITY_MAPPING_VERSION}

ASSESSMENT_FLAG = "priority_assessment_required"
PRIORITY_LEVELS = ("P1", "P2", "P3", "P4")

ImpactExtent = Literal["single_user", "team", "department", "organization", "unknown"]
Workaround = Literal["available", "partial", "unavailable", "unknown"]
Urgency = Literal["critical", "high", "moderate", "low", "unknown"]
Classification = Literal["question", "service_request", "suspected_defect", "enhancement", "unclassified"]
Priority = Literal["P1", "P2", "P3", "P4", "unassessed"]


class PriorityMappingError(ValueError):
    """The mapping inputs or override do not satisfy the version-1 contract."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


def check_mapping_version(version: int) -> None:
    if version not in SUPPORTED_MAPPING_VERSIONS:
        raise PriorityMappingError(
            "unsupported_mapping", f"priority mapping version {version} is not supported"
        )


def map_priority(
    *,
    impact_extent: str,
    workaround_available: str,
    urgency: str,
    classification: str,
    mapping_version: int = PRIORITY_MAPPING_VERSION,
) -> tuple[Priority, list[str]]:
    """Deterministic ordered rules; the first matching rule decides.

    P1  critical production loss or imminent transaction-integrity risk;
    P2  major degradation or no practical workaround;
    P3  limited impact or routine service;
    P4  planned guidance or enhancements unless urgency raises priority.
    Unknown impact stays in assessment and flags the queue.
    """
    check_mapping_version(mapping_version)
    flags: list[str] = []
    # Rule 1: unknown impact stays in assessment; the queue must flag it.
    if impact_extent == "unknown":
        flags.append(ASSESSMENT_FLAG)
        return "unassessed", flags
    # Rule 2: critical production loss or imminent transaction-integrity risk.
    if urgency == "critical" and impact_extent in {"department", "organization"}:
        return "P1", flags
    if urgency == "critical" and workaround_available == "unavailable":
        return "P1", flags
    # Rule 3: major degradation across the organization or department.
    if impact_extent in {"department", "organization"}:
        return "P2", flags
    # Rule 4: no practical workaround anywhere.
    if workaround_available == "unavailable":
        return "P2", flags
    # Rule 5: planned guidance or enhancements unless urgency raises priority.
    if classification == "enhancement" and urgency not in {"critical", "high"}:
        return "P4", flags
    # Rule 6: limited impact or routine service.
    return "P3", flags


class PriorityOverride(BaseModel):
    """A supervisor override with reason; the audit trail carries the decision."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    priority: Literal["P1", "P2", "P3", "P4"]
    reason: str = Field(min_length=1)
    actor_id: str = Field(min_length=1)
    mapping_version: int = Field(default=PRIORITY_MAPPING_VERSION, ge=1)


def supervisor_priority_override(override: PriorityOverride) -> dict:
    """Return the attributable classification-amendment event fields for the override.

    The caller applies this through the vault batch; priority is governed, so the
    amendment event is what makes the override valid. The reason and actor ride
    the existing audit trail via the event's actor and the batch receipt.
    """
    check_mapping_version(override.mapping_version)
    if override.priority == "unassessed":
        raise PriorityMappingError("invalid_override", "override must choose P1..P4")
    return {
        "event_kind": "classification_amended",
        "priority": override.priority,
        "reason": override.reason,
        "actor_id": override.actor_id,
        "case_id": override.case_id,
        "mapping_version": override.mapping_version,
    }