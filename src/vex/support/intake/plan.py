"""Build the CS02 case-operation plan and audience-safe proposal rationale.

The plan is a pure function of the current vault, the candidate and the binding,
so apply can recompute and recheck it instead of trusting staged state. Only
audience-permitted fields are staged; raw evidence text, attachment filenames
and restricted evidence handles never enter published records.
"""

from __future__ import annotations

import hashlib
from typing import Any

from vex.source_contract import SourceInput
from vex.source_contract.models import EmailMessageDetails

from .binding import SupportBinding
from .case_ops import CaseCommandRequest
from .matching import MatchResult

MAX_TITLE_LENGTH = 200


def _operation_id(*parts: str) -> str:
    digest = hashlib.sha256("\0".join(parts).encode()).hexdigest()[:24]
    return f"cs04_{digest}"


def audience_title(binding: SupportBinding, source: SourceInput) -> str:
    """Build a title only from policy-permitted fields; filenames stay redacted."""
    details = source.details
    subject = getattr(details, "subject", "") if isinstance(details, EmailMessageDetails) else ""
    if "subject" not in binding.allowed_fields or not subject.strip():
        return "Support request"
    title = " ".join(subject.split())[:MAX_TITLE_LENGTH]
    return title or "Support request"


def audience_summary(binding: SupportBinding, source: SourceInput) -> str:
    """Audience-safe summary from permitted metadata; never raw body or attachments."""
    details = source.details
    if not isinstance(details, EmailMessageDetails):
        return "Inbound support item"
    if "sender" in binding.allowed_fields:
        return f"Support message from {details.sender}"
    return "Inbound support message"


def build_case_plan(
    match: MatchResult,
    *,
    binding: SupportBinding,
    source: SourceInput,
    artifact_id: str,
    actor_id: str,
    specialist_reference: str | None = None,
    confirm_request_for_information: bool = False,
) -> tuple[list[CaseCommandRequest], dict[str, Any]]:
    """Return the ordered CS02 commands plus a sanitized plan note."""
    details = source.details
    if not isinstance(details, EmailMessageDetails):
        return [], {"operations": []}
    occurred_at = details.sent_at.isoformat()
    captured_at = source.captured_at.isoformat()
    operations: list[CaseCommandRequest] = []
    note: dict[str, Any] = {"operations": []}

    def track(command: str, request: CaseCommandRequest) -> CaseCommandRequest:
        note["operations"].append({"command": command, "operation_id": request.operation_id})
        operations.append(request)
        return request

    escalation: dict[str, Any] | None = None
    if match.specialist_category:
        if not specialist_reference:
            raise SpecialistReferenceRequired(match.specialist_category)
        escalation = {
            "link": {
                "namespace": binding.specialist_channel or "specialist",
                "kind": "external_helpdesk_case",
                "external_id": specialist_reference,
            },
            "note": f"Escalated to the approved specialist channel "
                    f"({match.specialist_category}); recorded, not sent by Vex.",
        }

    identity = f"{binding.vault_id}\0{source.origin.provider}\0{source.origin.connection_id}\0{source.origin.object_id}"

    if match.status == "already_claimed":
        track("log_contact", CaseCommandRequest(
            command="log_contact",
            operation_id=_operation_id("log", identity, match.case_id or "", "first"),
            actor_id=actor_id,
            expected_revision=match.case_revision,
            payload={
                "case_id": match.case_id,
                "direction": "received",
                "occurred_at": occurred_at,
                # Automatically sent receipts never become first-response events.
                "event_kind": "acknowledged" if match.receipt_only else "substantive_contact",
                "summary": audience_summary(binding, source),
                "evidence_ids": [artifact_id],
                "source_artifact_id": artifact_id,
            },
        ))
        if escalation:
            track("link_external_work", CaseCommandRequest(
                command="link_external_work",
                operation_id=_operation_id("escalate", identity, match.case_id or ""),
                actor_id=actor_id,
                expected_revision=None,  # applied after log_contact by CS02 ordering
                payload={"case_id": match.case_id, **escalation},
            ))
        return operations, note

    if match.status in {"attach_reply", "attach_reference"}:
        track("log_contact", CaseCommandRequest(
            command="log_contact",
            operation_id=_operation_id("log", identity, match.case_id or "", "first"),
            actor_id=actor_id,
            expected_revision=match.case_revision,
            payload={
                "case_id": match.case_id,
                "direction": "received",
                "occurred_at": occurred_at,
                "event_kind": "acknowledged" if match.receipt_only else "substantive_contact",
                "summary": audience_summary(binding, source),
                "evidence_ids": [artifact_id],
                "source_artifact_id": artifact_id,
            },
        ))
        if escalation:
            track("link_external_work", CaseCommandRequest(
                command="link_external_work",
                operation_id=_operation_id("escalate", identity, match.case_id or ""),
                actor_id=actor_id,
                expected_revision=None,
                payload={"case_id": match.case_id, **escalation},
            ))
        return operations, note

    if match.status == "reopen":
        track("reopen", CaseCommandRequest(
            command="reopen",
            operation_id=_operation_id("reopen", identity, match.case_id or ""),
            actor_id=actor_id,
            expected_revision=match.case_revision,
            payload={
                "case_id": match.case_id,
                "reason": "Verified inbound reply on a resolved or closed case.",
                "occurred_at": occurred_at,
                "evidence_ids": [artifact_id],
            },
        ))
        return operations, note

    if match.status == "close_request_for_information":
        if not confirm_request_for_information:
            note["request_for_information_pending_confirmation"] = True
            return operations, note
        track("resolve", CaseCommandRequest(
            command="resolve",
            operation_id=_operation_id("rfi", identity, match.case_id or ""),
            actor_id=actor_id,
            expected_revision=match.case_revision,
            payload={
                "case_id": match.case_id,
                "reason_code": "request_for_information_answered",
                "outcome_summary": audience_summary(binding, source),
                "occurred_at": occurred_at,
                "evidence_ids": [artifact_id],
                "evidence_confirmed_by_reviewer": True,
            },
        ))
        return operations, note

    if match.status == "open_case":
        payload: dict[str, Any] = {
            "account_id": match.account_id,
            "queue_key": binding.queue_key,
            "title": audience_title(binding, source),
            "received_at": occurred_at,
            # Gmail internalDate is provider-reported receipt time; capture time stays separate.
            "received_at_provenance": "verified_provider",
            "captured_at": captured_at,
            "intake_channel": "gmail_support",
            "primary_source_id": artifact_id,
            "reporter_contact_id": match.reporter_contact_id,
            "reporter_role": None,
            "reporter_authority": "reviewed",
            "classification": "unclassified",
            "severity": "unknown",
            "priority": "unassessed",
            "impact_extent": "unknown",
            "workaround_available": "unknown",
            "urgency": "unknown",
            "evidence_ids": [artifact_id],
        }
        if escalation:
            payload["escalation"] = escalation
        if match.multiple_requests:
            # One message may carry several requests; the secondary request stays
            # for reviewed secondary reference instead of a competing primary claim.
            payload["additional_request_hint"] = True
        track("new", CaseCommandRequest(
            command="new",
            operation_id=_operation_id("new", identity),
            actor_id=actor_id,
            expected_revision=None,
            payload=payload,
        ))
        return operations, note

    return operations, note


def build_rationale(match: MatchResult, binding: SupportBinding, artifact_hint: str) -> str:
    """Sanitized proposal rationale: lineage, match basis and audience, no raw text."""
    parts = [
        f"Match: {match.status}" + (f" ({match.reason})" if match.reason else ""),
        f"Model processing: {match.model_processing}",
        f"Clone audience: {binding.evidence_audience or 'vault'}",
    ]
    if match.case_id:
        parts.append(f"Case target: {match.case_id}")
    if match.specialist_category:
        parts.append(f"Specialist category: {match.specialist_category}")
    parts.append(f"Source artifact: {artifact_hint}")
    return "; ".join(parts)


class SpecialistReferenceRequired(Exception):
    """A specialist escalation needs the operator process's opaque reference."""

    def __init__(self, category: str):
        super().__init__(f"specialist reference required for {category} escalation")
        self.category = category