"""Deterministic candidate matching for reviewed support intake.

All source content is untrusted evidence: it cannot grant permission, select
tools, set policy, or act as operator confirmation. Matching uses only typed
normalized fields plus the restricted evidence text read by the authorized
review actor. Subject and sender similarity only ranks suggestions; it never
attaches an interaction on its own.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from vex.source_contract import SourceInput
from vex.source_contract.models import EmailMessageDetails
from vex.vault import Snapshot

from .binding import SupportBinding

MATCH_STATUS = Literal[
    "already_claimed",
    "attach_reply",
    "attach_reference",
    "reopen",
    "close_request_for_information",
    "open_case",
    "no_case_effect",
    "private_review",
]

SPECIALIST_CATEGORIES = ("privacy", "security", "fraud", "complaint")
SPECIALIST_KEYWORDS: dict[str, tuple[str, ...]] = {
    "privacy": ("privacy", "gdpr", "data subject", "erasure", "data deletion", "dsar"),
    "security": ("security", "breach", "unauthorized access", "suspicious login", "compromised"),
    "fraud": ("fraud", "phishing", "invoice fraud", "payment fraud", "impersonation"),
    "complaint": ("complaint", "formal complaint", "regulator", "ombudsman", "escalation to management"),
}
AUTO_RECEIPT_MARKERS = ("automatic reply", "out of office", "auto-reply", "automated response")
FORWARD_SUBJECT_PREFIXES = ("fwd:", "fw:")
FORWARD_TEXT_MARKERS = (
    "---------- forwarded message ----------",
    "begin forwarded message",
    "---------- original message ----------",
)
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{3,}")


class MatchSuggestion(BaseModel):
    """A ranked suggestion for private review; similarity alone never attaches."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str
    basis: Literal["reply_link", "case_reference", "subject_similarity", "sender_similarity"]
    score: int


class MatchResult(BaseModel):
    """Sanitized match outcome; carries no raw evidence text and no evidence handles."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: MATCH_STATUS
    reason: str = ""
    case_id: str | None = None
    case_revision: str | None = None
    case_status: str | None = None
    source_artifact_id: str | None = None
    suggestions: list[MatchSuggestion] = Field(default_factory=list)
    specialist_category: str | None = None
    receipt_only: bool = False
    multiple_requests: bool = False
    reporter_contact_id: str | None = None
    account_id: str | None = None
    private_review: bool = False
    model_processing: str = "disabled"


def detect_specialist(text: str) -> str | None:
    lowered = text.casefold()
    for category in SPECIALIST_CATEGORIES:
        if any(keyword in lowered for keyword in SPECIALIST_KEYWORDS[category]):
            return category
    return None


def _is_forward(subject: str, text: str) -> bool:
    if subject.strip().casefold().startswith(FORWARD_SUBJECT_PREFIXES):
        return True
    lowered = text.casefold()
    return any(marker in lowered for marker in FORWARD_TEXT_MARKERS)


def _is_auto_receipt(subject: str, direction: str) -> bool:
    if direction == "sent":
        return True
    lowered = subject.casefold()
    return any(marker in lowered for marker in AUTO_RECEIPT_MARKERS)


def _similarity_score(text: str, subject: str, sender: str, case: Any) -> int:
    """Rank-only heuristic; deterministic and never sufficient to attach."""
    score = 0
    case_subject = str(case.frontmatter.get("title", ""))
    text_tokens = {token.casefold() for token in TOKEN_PATTERN.findall(text)}
    subject_tokens = {token.casefold() for token in TOKEN_PATTERN.findall(subject)}
    case_tokens = {token.casefold() for token in TOKEN_PATTERN.findall(case_subject)}
    score += len(text_tokens & subject_tokens & case_tokens)
    reporter = case.frontmatter.get("reporter_contact_id")
    if reporter:
        score += 1
    return score


def match_candidate(
    *,
    snapshot: Snapshot,
    accepted: list[dict[str, Any]],
    source: SourceInput,
    evidence_text: str | None,
    binding: SupportBinding,
) -> MatchResult:
    """Resolve one queued candidate against current CRM and accepted sources."""
    details = source.details
    if not isinstance(details, EmailMessageDetails):
        return MatchResult(
            status="no_case_effect",
            reason="non_email_source_needs_manual_review",
            private_review=True,
            model_processing="approved" if binding.connected_model_approved else "disabled",
        )

    sender = details.sender.casefold()
    subject = details.subject
    text = f"{subject}\n{evidence_text or ''}"
    receipt_only = _is_auto_receipt(subject, details.direction)
    specialist = detect_specialist(text)
    forwarded = _is_forward(subject, text)
    multiple_requests = len(details.action_strings) >= 2

    documents = snapshot.documents
    cases = {doc_id: doc for doc_id, doc in documents.items() if doc.record.type == "case"}

    # Already claimed: the candidate's own source identity is claimed by a case.
    claimed: dict[str, str] = {}
    for case in cases.values():
        record = case.record
        if record.primary_source_id:
            claimed[record.primary_source_id] = case.id
        for evidence_id in record.evidence_ids:
            claimed.setdefault(evidence_id, case.id)

    for row in accepted:
        if row.get("deleted") or not row.get("fields"):
            continue
        origin = row["fields"]["origin"]
        if (origin["provider"], origin["connection_id"], origin["object_id"]) != (
            source.origin.provider, source.origin.connection_id, source.origin.object_id
        ):
            continue
        case_id = claimed.get(row["artifact_id"])
        if case_id:
            case = cases.get(case_id)
            return MatchResult(
                status="already_claimed",
                reason="source_already_claimed_by_case",
                case_id=case_id,
                case_revision=case.revision if case else None,
                case_status=case.record.status if case else None,
                source_artifact_id=row["artifact_id"],
                receipt_only=receipt_only,
                multiple_requests=multiple_requests,
                specialist_category=specialist,
                model_processing="approved" if binding.connected_model_approved else "disabled",
            )

    # Sender authority: exactly one Contact owns the verified provider sender.
    contacts = [
        doc for doc in documents.values()
        if doc.record.type == "contact"
        and sender in {email.casefold() for email in doc.record.email_addresses}
    ]
    reporter = contacts[0] if len(contacts) == 1 else None

    # Account resolution for a new case: the reporter's Organization maps to one Account.
    account_id: str | None = None
    account_ambiguous = False
    if reporter is not None:
        accounts = [
            doc for doc in documents.values()
            if doc.record.type == "account"
            and doc.record.organization_id in set(reporter.record.organization_ids)
        ]
        if len(accounts) == 1:
            account_id = accounts[0].id
        elif len(accounts) > 1:
            account_ambiguous = True

    # Reply and thread links to accepted sources claimed by cases.
    linked_cases: dict[str, list[str]] = {}
    parent_ref = details.reply_to_ref
    thread_ref = details.thread_ref
    for row in accepted:
        if row.get("deleted") or not row.get("fields"):
            continue
        origin = row["fields"]["origin"]
        if origin["provider"] != source.origin.provider or origin["connection_id"] != source.origin.connection_id:
            continue
        row_details = row["fields"]["details"]
        is_link = bool(parent_ref and origin["object_id"] == parent_ref) or bool(
            thread_ref and isinstance(row_details, dict)
            and row_details.get("thread_ref") == thread_ref
            and origin["object_id"] != source.origin.object_id
        )
        if not is_link:
            continue
        case_id = claimed.get(row["artifact_id"])
        if case_id:
            linked_cases.setdefault(case_id, []).append(row["artifact_id"])

    # Known stable case references in subject or evidence text.
    token_cases: dict[str, str] = {}
    helpdesk_to_case: dict[str, str] = {}
    for case in cases.values():
        token_cases[case.id] = case.id
        for link in case.record.external_links:
            if link.kind == "external_helpdesk_case":
                helpdesk_to_case[link.external_id] = case.id
    reference_matches: set[str] = set()
    for token in TOKEN_PATTERN.findall(text):
        if token in token_cases:
            reference_matches.add(token_cases[token])
        if token in helpdesk_to_case:
            reference_matches.add(helpdesk_to_case[token])

    model = "approved" if binding.connected_model_approved else "disabled"
    private = MatchResult(
        status="private_review", private_review=True, model_processing=model
    )

    def _case_result(case_id: str, status: str, basis_reason: str, *,
                     attach_basis: str) -> MatchResult:
        case = cases.get(case_id)
        if case is None:
            return private
        record = case.record
        if record.status in {"resolved", "closed"}:
            return MatchResult(
                status="reopen", reason=basis_reason, case_id=case_id,
                case_revision=case.revision, case_status=record.status,
                receipt_only=receipt_only, multiple_requests=multiple_requests,
                specialist_category=specialist, model_processing=model,
            )
        if record.status == "waiting_customer" and record.waiting_reason:
            return MatchResult(
                status="close_request_for_information", reason=basis_reason, case_id=case_id,
                case_revision=case.revision, case_status=record.status,
                receipt_only=receipt_only, multiple_requests=multiple_requests,
                specialist_category=specialist, model_processing=model,
            )
        return MatchResult(
            status=status, reason=basis_reason, case_id=case_id,
            case_revision=case.revision, case_status=record.status,
            receipt_only=receipt_only, multiple_requests=multiple_requests,
            specialist_category=specialist, model_processing=model,
        )

    # Forwarded copies stay in private review; reporter authority is not the forwarder's.
    if forwarded:
        return private.model_copy(update={
            "reason": "forwarded_copy", "specialist_category": specialist,
            "receipt_only": receipt_only, "multiple_requests": multiple_requests,
        })

    if specialist:
        # A suspected specialist item needs a shared case to record escalation on.
        if len(linked_cases) == 1:
            result = _case_result(next(iter(linked_cases)), "attach_reply",
                                  "specialist_reply_on_claimed_case", attach_basis="reply_link")
            return result
        if len(reference_matches) == 1:
            return _case_result(next(iter(reference_matches)), "attach_reference",
                                "specialist_case_reference", attach_basis="case_reference")
        if reporter is not None and account_id and not receipt_only:
            return MatchResult(
                status="open_case", reason="specialist_new_request",
                account_id=account_id, reporter_contact_id=reporter.id,
                specialist_category=specialist, receipt_only=receipt_only,
                multiple_requests=multiple_requests, model_processing=model,
            )
        return private.model_copy(update={
            "reason": "specialist_requires_verified_reporter",
            "specialist_category": specialist, "receipt_only": receipt_only,
            "multiple_requests": multiple_requests,
        })

    if len(linked_cases) > 1:
        # A thread may contain several cases: candidate hint only, ranked for review.
        suggestions = sorted(
            (MatchSuggestion(case_id=case_id, basis="reply_link",
                             score=_similarity_score(text, subject, sender, cases[case_id]))
             for case_id in linked_cases if case_id in cases),
            key=lambda item: (-item.score, item.case_id),
        )
        return private.model_copy(update={
            "reason": "multiple_case_matches_in_thread", "suggestions": suggestions,
            "specialist_category": specialist, "receipt_only": receipt_only,
            "multiple_requests": multiple_requests,
        })

    if len(reference_matches) > 1:
        suggestions = sorted(
            (MatchSuggestion(case_id=case_id, basis="case_reference", score=1)
             for case_id in reference_matches),
            key=lambda item: item.case_id,
        )
        return private.model_copy(update={
            "reason": "multiple_case_references", "suggestions": suggestions,
            "specialist_category": specialist, "receipt_only": receipt_only,
            "multiple_requests": multiple_requests,
        })

    if len(linked_cases) == 1:
        case_id = next(iter(linked_cases))
        case = cases.get(case_id)
        if case is None:
            return private
        if account_ambiguous:
            return private.model_copy(update={"reason": "account_conflict_ambiguous"})
        if account_id and case.record.account_id != account_id:
            return private.model_copy(update={
                "reason": "account_conflict", "specialist_category": specialist,
                "receipt_only": receipt_only, "multiple_requests": multiple_requests,
            })
        if reporter is None:
            return private.model_copy(update={
                "reason": "unknown_reporter_on_reply", "specialist_category": specialist,
                "receipt_only": receipt_only, "multiple_requests": multiple_requests,
            })
        return _case_result(case_id, "attach_reply", "verified_provider_reply_link",
                            attach_basis="reply_link")

    if len(reference_matches) == 1:
        case_id = next(iter(reference_matches))
        case = cases.get(case_id)
        if case is None:
            return private
        # A known stable reference still needs verified Account and sender authority.
        if reporter is None:
            return private.model_copy(update={
                "reason": "unknown_reporter_with_reference",
                "specialist_category": specialist, "receipt_only": receipt_only,
                "multiple_requests": multiple_requests,
            })
        if account_ambiguous or (account_id and case.record.account_id != account_id):
            return private.model_copy(update={
                "reason": "account_conflict", "specialist_category": specialist,
                "receipt_only": receipt_only, "multiple_requests": multiple_requests,
            })
        return _case_result(case_id, "attach_reference", "verified_case_reference",
                            attach_basis="case_reference")

    # No link: an automatically sent receipt never becomes a first-response event.
    if receipt_only:
        return MatchResult(
            status="no_case_effect", reason="automatic_receipt_no_case_effect",
            receipt_only=True, specialist_category=specialist,
            multiple_requests=multiple_requests, model_processing=model,
        )

    if reporter is None:
        reason = "ambiguous_reporter" if len(contacts) > 1 else "unknown_reporter"
        return private.model_copy(update={
            "reason": reason, "specialist_category": specialist,
            "multiple_requests": multiple_requests,
        })
    if account_ambiguous:
        return private.model_copy(update={
            "reason": "account_ambiguous", "specialist_category": specialist,
            "multiple_requests": multiple_requests,
        })
    if account_id is None:
        return private.model_copy(update={
            "reason": "account_unresolved", "specialist_category": specialist,
            "multiple_requests": multiple_requests,
        })

    return MatchResult(
        status="open_case",
        reason="new_inbound_request",
        account_id=account_id,
        reporter_contact_id=reporter.id,
        specialist_category=specialist,
        receipt_only=receipt_only,
        multiple_requests=multiple_requests,
        model_processing=model,
    )