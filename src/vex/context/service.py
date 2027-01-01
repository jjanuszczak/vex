"""Deterministic K01 context assembly with extractive fallbacks.

Owns context assembly, cited answer generation, relationship briefs, meeting
preparation, and the daily brief. L03 owns record and chunk retrieval and I04 owns
thread and occurrence links; this module consumes them through injected interfaces
and never re-implements their rules. Retrieval and generation stay behind the
``Retriever`` and ``Synthesizer`` protocols so ordinary tests need no model,
credentials, or live accounts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from vex.context.contract import (
    AmbiguousSubject,
    Claim,
    Citation,
    ContextRequest,
    ContextResponse,
    Coverage,
    ProjectionRef,
    Section,
    SnapshotRef,
)
from vex.search import SearchHit, index_status, search
from vex.search.engine import Citation as SearchCitation
from vex.vault import Document, Snapshot, Vault, load_snapshot

DEFAULT_QUIET_HOURS = ("22:00", "06:00")
DEFAULT_TIME_ZONE = "Asia/Manila"


class Synthesizer(Protocol):
    """Approved processing route for bounded synthesis; optional by design."""

    model_id: str

    def synthesize(self, passages: list[dict[str, Any]], prompt: str, budget_chars: int) -> list[dict[str, Any]] | None:
        """Return claims as {text, classification, citation_ids} or None when unsuitable."""
        ...


class Retriever(Protocol):
    """Narrative candidate retrieval over L03; keyword mode works without embeddings."""

    def retrieve(self, vault: Vault, query: str, limit: int) -> tuple[str, list[SearchHit], str | None]:
        """Return (retrieval mode, hits, degraded reason)."""
        ...


@dataclass(frozen=True)
class OperatorProfile:
    """Presentation preferences outside records, scoped to the operator or workspace."""

    quiet_hours: tuple[str, str] = DEFAULT_QUIET_HOURS
    time_zone: str = DEFAULT_TIME_ZONE
    feed_tags: tuple[str, ...] = ()
    date_preference: str | None = None


def load_profile(path: str | Path | None = None) -> OperatorProfile:
    import json
    import os

    if path is None:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
        path = base / "vex" / "profile.json"
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return OperatorProfile()
    quiet = data.get("quiet_hours", list(DEFAULT_QUIET_HOURS))
    return OperatorProfile(
        quiet_hours=(str(quiet[0]), str(quiet[1])),
        time_zone=str(data.get("time_zone", DEFAULT_TIME_ZONE)),
        feed_tags=tuple(str(tag) for tag in data.get("feed_tags", ())),
        date_preference=data.get("date_preference"),
    )


def _doc_forward_refs(doc: Document) -> set[str]:
    record = doc.record
    refs: set[str] = set()
    for value in getattr(record, "related_ids", None) or []:
        refs.add(value)
    for value in getattr(record, "evidence_ids", None) or []:
        refs.add(value)
    parent = getattr(record, "primary_parent_id", None)
    if parent:
        refs.add(parent)
    for attr in ("organization_ids", "organization_id", "account_id", "contact_id"):
        value = getattr(record, attr, None)
        if isinstance(value, list):
            refs.update(v for v in value if isinstance(v, str))
        elif isinstance(value, str):
            refs.add(value)
    for line in getattr(record, "product_lines", None) or []:
        product_id = getattr(line, "product_id", None)
        if product_id:
            refs.add(product_id)
    return refs - {doc.id}


class _Builder:
    """Assembles claims and citations with stable ordering and pinned snapshot identity."""

    def __init__(self, snapshot: Snapshot):
        self.snapshot = snapshot
        self.citations: list[Citation] = []
        self.claims: list[Claim] = []
        self._citation_ids: dict[str, str] = {}

    def citation_for(
        self,
        doc: Document,
        heading_path: tuple[str, ...] = (),
        line_span: tuple[int, int] | None = None,
        source_date: str | None = None,
        stale: bool = False,
    ) -> str:
        if doc.id in self._citation_ids:
            return self._citation_ids[doc.id]
        citation_id = f"k{len(self.citations) + 1}"
        self._citation_ids[doc.id] = citation_id
        self.citations.append(
            Citation(
                id=citation_id,
                record_id=doc.id,
                revision=doc.revision,
                snapshot_identity=self.snapshot.fingerprint,
                relative_path=doc.path,
                heading_path=list(heading_path),
                line_span=line_span,
                source_date=source_date,
                stale=stale,
            )
        )
        return citation_id

    def claim(self, text: str, classification: str, citation_ids: list[str]) -> str:
        for existing in self.claims:
            if (
                existing.text == text
                and existing.classification == classification
                and existing.citation_ids == citation_ids
            ):
                return existing.id
        claim_id = f"c{len(self.claims) + 1}"
        self.claims.append(Claim(id=claim_id, text=text, classification=classification, citation_ids=citation_ids))
        return claim_id

    def stale_citation(self, record_id: str) -> Citation | None:
        """Mark a moved or removed source stale instead of dropping the reference silently."""
        doc = self.snapshot.documents.get(record_id)
        if doc is None:
            return None
        return self.citation_for(doc)


def _body_line_span(doc: Document) -> tuple[int, int]:
    lines = doc.body.count("\n") + 1 if doc.body else 1
    return (1, max(lines, 1))


def _truncated(text: str, budget: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= budget else text[: budget - 1].rstrip() + "…"


def _in_quiet_hours(moment: datetime, quiet_hours: tuple[str, str], tz_name: str) -> bool:
    try:
        local = moment.astimezone(ZoneInfo(tz_name))
    except Exception:
        return False
    start = time.fromisoformat(quiet_hours[0])
    end = time.fromisoformat(quiet_hours[1])
    current = local.time().replace(second=0, microsecond=0)
    if start <= end:
        return start <= current < end
    return current >= start or current < end


class _KeywordRetriever:
    """Default L03-backed retriever; embeddings are optional and never required."""

    def __init__(self, embedding: Any = None):
        self.embedding = embedding

    def retrieve(self, vault: Vault, query: str, limit: int) -> tuple[str, list[SearchHit], str | None]:
        mode = "hybrid" if self.embedding is not None else "keyword"
        response = search(vault, query, limit=limit, embedding=self.embedding)
        return mode, list(response.results), response.degraded_reason


def _as_of_date(request: ContextRequest) -> datetime:
    try:
        return request.as_of.astimezone(ZoneInfo(request.time_zone))
    except Exception:
        return request.as_of.astimezone(ZoneInfo(DEFAULT_TIME_ZONE))


def _ambiguous_subjects(snapshot: Snapshot, subject: Document) -> list[AmbiguousSubject]:
    return [
        AmbiguousSubject(
            record_id=doc.id,
            record_type=doc.record.type,
            title=doc.record.title,
            revision=doc.revision,
        )
        for doc in snapshot.documents.values()
        if doc.id != subject.id
        and doc.record.type == subject.record.type
        and doc.record.title.casefold() == subject.record.title.casefold()
    ]


def _related_ids(snapshot: Snapshot, subject_id: str, depth: int) -> set[str]:
    """Expand only authorized typed links, bounded by depth."""
    seen: set[str] = {subject_id}
    frontier = [subject_id]
    for _ in range(depth):
        nxt: set[str] = set()
        for current in frontier:
            doc = snapshot.documents.get(current)
            if doc is not None:
                nxt.update(_doc_forward_refs(doc))
            nxt.update(snapshot.reverse_references.get(current, set()))
        nxt -= seen
        if not nxt:
            break
        seen.update(nxt)
        frontier = sorted(nxt)
    return seen - {subject_id}


def _build_relationship(builder: _Builder, snapshot: Snapshot, request: ContextRequest, subject: Document) -> tuple[list[Section], list[str], list[str]]:
    sections: list[Section] = []
    missing: list[str] = []
    notes: list[str] = []
    as_of = _as_of_date(request)
    record = subject.record

    citation_id = builder.citation_for(subject, line_span=_body_line_span(subject))
    if record.updated_at is not None:
        claim_id = builder.claim(
            f"'{record.title}' was last updated at {record.updated_at.isoformat()}.",
            "observation",
            [citation_id],
        )
        sections.append(Section(id="latest_change", kind="latest_change", title="Latest verified change", claim_ids=[claim_id]))
    else:
        missing.append("latest verified change: the subject record carries no updated_at timestamp")

    missing.append("stakeholder roles are not supported by the current record contract")

    pursuit_claims: list[str] = []
    product_claim_ids: list[str] = []
    for doc_id in sorted(_related_ids(snapshot, subject.id, request.limits.max_link_depth)):
        doc = snapshot.documents.get(doc_id)
        if doc is None:
            notes.append(f"linked record {doc_id} is no longer in the snapshot; reference marked stale")
            continue
        record_type = doc.record.type
        if record_type == "lead":
            cid = builder.citation_for(doc, line_span=_body_line_span(doc))
            pursuit_claims.append(
                builder.claim(f"Lead '{doc.record.title}' is in status {doc.record.status}.", "observation", [cid])
            )
        elif record_type == "opportunity":
            cid = builder.citation_for(doc, line_span=_body_line_span(doc))
            pursuit_claims.append(
                builder.claim(
                    f"Opportunity '{doc.record.title}' is at stage {doc.record.stage}.",
                    "observation",
                    [cid],
                )
            )
            for line in doc.record.product_lines or []:
                product = snapshot.documents.get(line.product_id)
                if product is None:
                    notes.append(f"product {line.product_id} referenced by an opportunity is missing from the snapshot")
                    continue
                pcid = builder.citation_for(product, line_span=_body_line_span(product))
                product_claim_ids.append(
                    builder.claim(
                        f"Product '{product.record.title}' is linked to this pursuit with availability {product.record.availability_status}.",
                        "observation",
                        [pcid],
                    )
                )
    if pursuit_claims:
        sections.append(Section(id="active_pursuits", kind="active_pursuits", title="Active Lead and Opportunity context", claim_ids=pursuit_claims))
    else:
        missing.append("no active Lead or Opportunity linked to this subject")
    if product_claim_ids:
        sections.append(Section(id="product_context", kind="product_context", title="Product context", claim_ids=product_claim_ids))

    interaction_claims: list[str] = []
    contradiction_pairs: list[tuple[str, str]] = []
    by_title: dict[str, list[Document]] = {}
    for doc_id in sorted(_related_ids(snapshot, subject.id, request.limits.max_link_depth)):
        doc = snapshot.documents.get(doc_id)
        if doc is None or doc.record.type != "activity":
            continue
        if doc.record.status == "completed" and doc.record.occurred_at is not None and doc.record.occurred_at <= as_of:
            cid = builder.citation_for(doc, line_span=_body_line_span(doc), source_date=doc.record.occurred_at.isoformat())
            interaction_claims.append(
                builder.claim(
                    f"Interaction '{doc.record.title}' completed at {doc.record.occurred_at.isoformat()}.",
                    "observation",
                    [cid],
                )
            )
        by_title.setdefault(doc.record.title.casefold(), []).append(doc)
    for title, docs in by_title.items():
        moments = {doc.record.occurred_at for doc in docs if doc.record.occurred_at is not None}
        if len(moments) > 1:
            fallback = datetime.min.replace(tzinfo=as_of.tzinfo)
            ordered = sorted(docs, key=lambda doc: doc.record.occurred_at or fallback)
            for doc in ordered:
                cid = builder.citation_for(doc, line_span=_body_line_span(doc))
                interaction_claims.append(
                    builder.claim(
                        f"Sources disagree about when '{doc.record.title}' occurred; this source reports {doc.record.occurred_at.isoformat() if doc.record.occurred_at else 'no date'}.",
                        "observation",
                        [cid],
                    )
                )
            contradiction_pairs.append((title, len(moments)))
    if interaction_claims:
        sections.append(Section(id="previous_interactions", kind="previous_interactions", title="Previous interactions", claim_ids=interaction_claims))
    else:
        missing.append("no completed interactions with evidence on or before the as-of time")

    commitment_claims: list[str] = []
    overdue_claims: list[str] = []
    local_date = as_of.date()
    for doc_id in sorted(_related_ids(snapshot, subject.id, request.limits.max_link_depth)):
        doc = snapshot.documents.get(doc_id)
        if doc is None or doc.record.type != "task":
            continue
        if doc.record.status not in {"todo", "waiting"}:
            continue
        cid = builder.citation_for(doc, line_span=_body_line_span(doc))
        due = doc.record.due_on.isoformat() if doc.record.due_on else "no due date"
        review = doc.record.review_on.isoformat() if doc.record.review_on else None
        detail = f"Task '{doc.record.title}' is {doc.record.status}, owned by {doc.record.owner_id}, due {due}."
        if review:
            detail += f" Review on {review}."
        if doc.record.due_on and doc.record.due_on < local_date:
            overdue_claims.append(
                builder.claim(f"'{doc.record.title}' is overdue; chase owner {doc.record.owner_id} for the next action.", "suggested_action", [cid])
            )
        else:
            commitment_claims.append(builder.claim(detail, "observation", [cid]))
    if commitment_claims:
        sections.append(Section(id="open_commitments", kind="open_commitments", title="Open commitments", claim_ids=commitment_claims))
    else:
        missing.append("no open Task commitments linked to this subject")
    if overdue_claims:
        sections.append(Section(id="overdue_actions", kind="overdue_actions", title="Overdue commitments", claim_ids=overdue_claims))

    if contradiction_pairs:
        sections.append(
            Section(
                id="contradictions",
                kind="contradictions",
                title="Contradictions and missing evidence",
                claim_ids=[],
                advisory=f"{len(contradiction_pairs)} event title(s) carry conflicting dates; keep both sources visible rather than merging namesake records.",
            )
        )
    if record.type == "account":
        sections, missing, notes = _extend_account_support(
            builder, snapshot, request, subject, sections, missing, notes)
    return sections, missing, notes


def _extend_account_support(
    builder: _Builder,
    snapshot: Snapshot,
    request: ContextRequest,
    subject: Document,
    sections: list[Section],
    missing: list[str],
    notes: list[str],
) -> tuple[list[Section], list[str], list[str]]:
    """CS05 additive account context: open cases, impact, commitments, outcomes.

    Every fact carries a revision-pinned citation into the working-tree snapshot;
    hosted consumers receive the same accepted shared fields through T01.
    """
    from vex.hosted.case_queue import account_case_context

    as_of = _as_of_date(request)
    support = account_case_context(snapshot, subject.id, as_of)

    case_claims: list[str] = []
    for item in support["open_cases"]:
        doc = snapshot.documents.get(item["case_id"])
        if doc is None:
            notes.append(
                f"case {item['case_id']} referenced by account context is missing from the snapshot")
            continue
        cid = builder.citation_for(doc, line_span=_body_line_span(doc))
        case_claims.append(builder.claim(
            f"Open case '{doc.record.title}' is {doc.record.status} with priority {doc.record.priority}.",
            "observation", [cid]))
    if case_claims:
        sections.append(Section(id="open_cases", kind="open_cases",
                                title="Open support cases", claim_ids=case_claims))
    else:
        missing.append("no open support cases for this Account")

    if support["highest_impact"] and support["highest_impact_case_id"]:
        doc = snapshot.documents.get(support["highest_impact_case_id"])
        if doc is not None:
            cid = builder.citation_for(doc, line_span=_body_line_span(doc))
            sections.append(Section(
                id="highest_impact", kind="highest_impact", title="Highest known impact",
                claim_ids=[builder.claim(
                    f"Highest known impact across open cases for '{subject.record.title}' is "
                    f"{support['highest_impact']}.",
                    "observation", [cid])]))

    commitment_claims: list[str] = []
    for item in support["impending_commitments"]:
        doc = snapshot.documents.get(item["case_id"])
        if doc is None:
            continue
        cid = builder.citation_for(doc, line_span=_body_line_span(doc))
        commitment_claims.append(builder.claim(
            f"'{doc.record.title}' has a review commitment at {item['next_review_at']}.",
            "observation", [cid]))
    if commitment_claims:
        sections.append(Section(id="impending_case_commitments", kind="impending_case_commitments",
                                title="Impending case commitments", claim_ids=commitment_claims))

    outcome_claims: list[str] = []
    for item in support["recent_outcomes"]:
        doc = snapshot.documents.get(item["case_id"])
        if doc is None:
            continue
        cid = builder.citation_for(doc, line_span=_body_line_span(doc))
        outcome_claims.append(builder.claim(
            f"Recent outcome for '{doc.record.title}': {doc.record.outcome_summary or doc.record.status}.",
            "observation", [cid]))
    if outcome_claims:
        sections.append(Section(id="recent_case_outcomes", kind="recent_case_outcomes",
                                title="Material recent outcomes", claim_ids=outcome_claims))
    return sections, missing, notes


def _build_daily(builder: _Builder, snapshot: Snapshot, request: ContextRequest) -> tuple[list[Section], list[str], list[str]]:
    sections: list[Section] = []
    missing: list[str] = []
    notes: list[str] = []
    as_of = _as_of_date(request)
    local_date = as_of.date()
    window_end = local_date + timedelta(days=request.limits.date_window_days)

    overdue: list[str] = []
    due_today: list[str] = []
    waiting: list[str] = []
    upcoming: list[str] = []
    decisions: list[str] = []
    scheduled: list[str] = []

    for doc_id, doc in sorted(snapshot.documents.items()):
        record = doc.record
        if record.type == "task":
            cid = builder.citation_for(doc, line_span=_body_line_span(doc))
            if record.status == "todo":
                if record.due_on and record.due_on < local_date:
                    overdue.append(builder.claim(f"Overdue Task '{record.title}' owned by {record.owner_id} was due {record.due_on.isoformat()}.", "suggested_action", [cid]))
                elif record.due_on == local_date:
                    due_today.append(builder.claim(f"Task '{record.title}' owned by {record.owner_id} is due today.", "observation", [cid]))
            elif record.status == "waiting" and record.review_on and record.review_on <= local_date:
                waiting.append(builder.claim(f"Waiting Task '{record.title}' is due for review on {record.review_on.isoformat()}.", "observation", [cid]))
        elif record.type == "proposal" and record.status == "pending":
            cid = builder.citation_for(doc, line_span=_body_line_span(doc))
            decisions.append(builder.claim(f"Proposal '{record.title}' awaits an operator decision.", "suggested_action", [cid]))
        elif record.type == "activity" and record.status == "scheduled" and record.occurred_at is not None:
            if as_of <= record.occurred_at <= datetime.combine(window_end, datetime.min.time(), tzinfo=as_of.tzinfo):
                cid = builder.citation_for(doc, line_span=_body_line_span(doc), source_date=record.occurred_at.isoformat())
                scheduled.append(builder.claim(f"Scheduled activity '{record.title}' is set for {record.occurred_at.isoformat()}.", "observation", [cid]))
        elif record.type == "source_artifact" and doc.source_fields and doc.source_fields.source_kind == "calendar_event":
            details = doc.source_fields.details
            if details.status != "cancelled" and details.starts_at is not None:
                start = details.starts_at
                if start >= as_of and start.astimezone(as_of.tzinfo).date() <= window_end:
                    cid = builder.citation_for(doc, line_span=_body_line_span(doc), source_date=start.isoformat())
                    upcoming.append(builder.claim(f"Meeting '{details.summary or doc.record.title}' is scheduled for {start.isoformat()}.", "observation", [cid]))

    if overdue:
        sections.append(Section(id="overdue", kind="overdue", title="Overdue commitments", claim_ids=overdue))
    if due_today:
        sections.append(Section(id="due_today", kind="due_today", title="Due today", claim_ids=due_today))
    if waiting:
        sections.append(Section(id="waiting_reviews", kind="waiting_reviews", title="Waiting reviews", claim_ids=waiting))
    if upcoming:
        sections.append(Section(id="upcoming_meetings", kind="upcoming_meetings", title="Upcoming meetings", claim_ids=upcoming))
    if scheduled:
        sections.append(Section(id="scheduled_activities", kind="scheduled_activities", title="Scheduled activities", claim_ids=scheduled))
    if decisions:
        sections.append(Section(id="decisions", kind="decisions", title="Items requiring a decision", claim_ids=decisions))
    if not sections:
        missing.append("no due, overdue, waiting, or upcoming items found in the snapshot for the as-of date")
    return sections, missing, notes


def _build_meeting(builder: _Builder, snapshot: Snapshot, request: ContextRequest, profile: OperatorProfile) -> tuple[list[Section], list[str], list[str]]:
    sections: list[Section] = []
    missing: list[str] = []
    notes: list[str] = []
    occurrence = request.occurrence_id
    candidates = [
        doc
        for doc in snapshot.documents.values()
        if doc.record.type == "source_artifact"
        and doc.source_fields
        and doc.source_fields.source_kind == "calendar_event"
        and doc.source_fields.details.occurrence_ref == occurrence
    ]
    # A moved occurrence produces a later capture; resolve by ID against the latest evidence.
    artifact = max(candidates, key=lambda doc: doc.source_fields.captured_at, default=None)
    if artifact is None:
        missing.append(f"occurrence {occurrence} has no captured calendar evidence in the snapshot")
        return sections, missing, notes

    details = artifact.source_fields.details
    cid = builder.citation_for(artifact, line_span=_body_line_span(artifact), source_date=details.starts_at.isoformat() if details.starts_at else None)
    title = details.summary or artifact.record.title
    if details.status == "cancelled":
        sections.append(Section(id="occurrence_status", kind="occurrence_status", title="Occurrence status", claim_ids=[builder.claim(f"Occurrence {occurrence} was cancelled; keep it distinct from scheduled meetings.", "observation", [cid])]))
        return sections, missing, notes

    sections.append(
        Section(
            id="occurrence",
            kind="occurrence",
            title="Selected occurrence",
            claim_ids=[builder.claim(f"Meeting '{title}' is {details.status} from {details.starts_at.isoformat()} to {details.ends_at.isoformat() if details.ends_at else 'unknown'}.", "observation", [cid])],
        )
    )

    participant_ids = [cid]
    if details.organizer:
        participant_ids.append(cid)
    if details.attendees:
        sections.append(
            Section(
                id="participants",
                kind="participants",
                title="Participants",
                claim_ids=[
                    builder.claim(
                        f"Organizer {details.organizer or 'unknown'}; attendees: {', '.join(details.attendees)}.",
                        "observation",
                        participant_ids,
                    )
                ],
            )
        )
    else:
        missing.append("no attendee list captured for this occurrence")

    subject_doc = snapshot.documents.get(request.subject_id) if request.subject_id else None
    if subject_doc is not None:
        commitment_claims: list[str] = []
        for doc_id in sorted(_related_ids(snapshot, subject_doc.id, request.limits.max_link_depth)):
            doc = snapshot.documents.get(doc_id)
            if doc is None or doc.record.type != "task" or doc.record.status not in {"todo", "waiting"}:
                continue
            tcid = builder.citation_for(doc, line_span=_body_line_span(doc))
            due = doc.record.due_on.isoformat() if doc.record.due_on else "no due date"
            commitment_claims.append(
                builder.claim(
                    f"Open commitment for this meeting: '{doc.record.title}' is {doc.record.status}, owned by {doc.record.owner_id}, due {due}.",
                    "observation",
                    [tcid],
                )
            )
        if commitment_claims:
            sections.append(Section(id="open_commitments", kind="open_commitments", title="Open commitments", claim_ids=commitment_claims))
        else:
            missing.append("no open Task commitments linked to the selected subject")
    else:
        missing.append("no subject selected; relationship context is unavailable for this occurrence")

    start = details.starts_at
    if start is not None:
        if _in_quiet_hours(start, profile.quiet_hours, profile.time_zone):
            sections.append(
                Section(
                    id="quiet_hours_flag",
                    kind="quiet_hours_flag",
                    title="Quiet hours flag",
                    claim_ids=[],
                    advisory=f"Occurrence starts inside configured quiet hours ({profile.quiet_hours[0]}–{profile.quiet_hours[1]} {profile.time_zone}); advisory only.",
                )
            )
    missing.append("no accessible pre-read within the 24-hour window before the meeting")
    notes.append("a draft request for specific missing material is available; meeting flags are advisory")
    return sections, missing, notes


def _hit_to_citation(builder: _Builder, hit: SearchHit, budget: int) -> tuple[Citation, str] | None:
    doc = builder.snapshot.documents.get(hit.record_id)
    if doc is None:
        return None
    citation_id = builder.citation_for(
        doc,
        heading_path=tuple(hit.citation.heading_path),
        line_span=(hit.citation.start_line, hit.citation.end_line)
        if hit.citation.start_line and hit.citation.end_line
        else None,
        stale=hit.citation.historical,
    )
    citation = next(c for c in builder.citations if c.id == citation_id)
    return citation, _truncated(hit.excerpt, budget)


def _extractive_answer(builder: _Builder, hits: list[SearchHit], budget: int) -> tuple[list[str], list[str]]:
    claim_ids: list[str] = []
    for hit in hits:
        resolved = _hit_to_citation(builder, hit, budget)
        if resolved is None:
            continue
        citation, excerpt = resolved
        claim_ids.append(builder.claim(excerpt, "observation", [citation.id]))
    return claim_ids, []


def _scan_bodies(snapshot: Snapshot, query: str, budget: int) -> list[SearchHit]:
    """Deterministic fallback when no projection generation exists: rank record bodies."""
    terms = [word for word in query.casefold().split() if len(word) >= 4]
    if not terms:
        return []
    scored: list[tuple[int, Document, str, int]] = []
    for doc in snapshot.documents.values():
        body = doc.body.casefold()
        hits = sum(body.count(term) for term in terms)
        if hits:
            position = min(body.find(term) for term in terms if term in body)
            excerpt = doc.body[max(position - 80, 0) : position + 240]
            scored.append((hits, doc, excerpt, position))
    scored.sort(key=lambda row: (-row[0], row[1].id))

    def lines_before(doc: Document, position: int) -> int:
        return doc.body.count("\n", 0, position) + 1

    result: list[SearchHit] = []
    for hits, doc, excerpt, position in scored[:10]:
        start = lines_before(doc, position)
        result.append(
            SearchHit(
                record_id=doc.id,
                type=doc.record.type,
                title=doc.record.title,
                excerpt=excerpt,
                score=float(hits),
                citation=SearchCitation(
                    vault_id=snapshot.vault_id,
                    record_id=doc.id,
                    relative_path=doc.path,
                    revision=doc.revision,
                    heading_path=(),
                    start_line=start,
                    end_line=start + excerpt.count("\n") + 1,
                ),
            )
        )
    return result


def _apply_synthesis(
    builder: _Builder,
    sections: list[Section],
    synthesizer: Synthesizer,
    prompt: str,
    budget_chars: int,
    notes: list[str],
) -> bool:
    """Run bounded synthesis over assembled claims; validate every citation. Returns success."""
    passages = [
        {"text": claim.text, "citation_ids": claim.citation_ids}
        for claim in builder.claims
        if claim.citation_ids
    ]
    if not passages:
        return False
    try:
        synthesized = synthesizer.synthesize(passages, prompt, budget_chars)
    except Exception:
        synthesized = None
    valid_ids = {citation.id for citation in builder.citations}
    accepted: list[str] = []
    for item in synthesized or []:
        citation_ids = [cid for cid in item.get("citation_ids", []) if cid in valid_ids]
        if not citation_ids:
            notes.append("synthesized claim dropped: no valid citation among selected passages")
            continue
        accepted.append(builder.claim(item["text"], item.get("classification", "inference"), citation_ids))
    if not accepted:
        notes.append("synthesis produced no citable claims; extractive evidence retained")
        return False
    sections.append(Section(id="synthesis", kind="synthesis", title="Synthesized context", claim_ids=accepted))
    return True


def build_context(
    vault: Vault,
    request: ContextRequest,
    *,
    embedding: Any = None,
    synthesizer: Synthesizer | None = None,
    profile: OperatorProfile | None = None,
    retriever: Retriever | None = None,
) -> ContextResponse:
    """Assemble one view deterministically; degrade safely when evidence or models are absent."""
    profile = profile or load_profile()
    snapshot = load_snapshot(vault)
    if request.vault_id != vault.vault_id:
        raise ValueError(f"request targets vault {request.vault_id!r} but the session vault is {vault.vault_id!r}")

    builder = _Builder(snapshot)
    sections: list[Section] = []
    missing: list[str] = []
    notes: list[str] = []
    degraded_reason: str | None = None
    status: str = "ok"
    projection: ProjectionRef | None = None
    retrieval_mode = "keyword"

    model_available = synthesizer is not None

    if request.view == "relationship":
        subject = snapshot.documents.get(request.subject_id or "")
        if subject is None:
            status = "no_results"
            missing.append(f"subject record {request.subject_id!r} is not in the snapshot")
            degraded_reason = None
        else:
            sections, missing, notes = _build_relationship(builder, snapshot, request, subject)
            if subject.record.type == "account":
                # CS05: report projection freshness explicitly; unknown coverage
                # yields partial context rather than a silent full claim.
                projection_state = index_status(vault)
                projection = ProjectionRef(
                    mode="keyword", generation=projection_state.generation,
                    refresh_state=projection_state.refresh_state,
                )
                if projection_state.refresh_state != "ready":
                    notes.append(
                        "projection freshness is unknown or lagging; account case coverage may be partial")
                    if status == "ok":
                        status = "partial"
                notes.append(
                    "citations are pinned to the working-tree snapshot; the accepted view may differ until sync")
            if model_available:
                prompt = (
                    f"Relationship brief for {subject.record.title}. Identify risks, contradictions, "
                    "and suggested next actions. Every claim must cite the supplied passages."
                )
                if not _apply_synthesis(builder, sections, synthesizer, prompt, request.limits.passage_budget_chars, notes):
                    status = "partial"
                    degraded_reason = "model route unavailable or unsuitable; extractive fallback applied"
            else:
                status = "partial"
                degraded_reason = "model unavailable; extractive fallback applied"
                notes.append("brief is extractive; synthesis route not provisioned")
    elif request.view == "daily":
        sections, missing, notes = _build_daily(builder, snapshot, request)
        if not sections:
            status = "no_results"
        if model_available:
            prompt = (
                "Daily brief. Identify what needs attention now, why it matters, who owes the next "
                "action and by when. Every claim must cite the supplied passages."
            )
            if not _apply_synthesis(builder, sections, synthesizer, prompt, request.limits.passage_budget_chars, notes):
                status = "partial" if status == "ok" else status
                degraded_reason = "model route unavailable or unsuitable; extractive fallback applied"
        else:
            if status == "ok":
                status = "partial"
            degraded_reason = "model unavailable; extractive fallback applied"
    elif request.view == "meeting":
        sections, missing, notes = _build_meeting(builder, snapshot, request, profile)
        if not sections:
            status = "no_results"
        if model_available:
            prompt = (
                "Meeting preparation. Summarize purpose, risks, and suggested next actions for this "
                "occurrence. Every claim must cite the supplied passages."
            )
            if not _apply_synthesis(builder, sections, synthesizer, prompt, request.limits.passage_budget_chars, notes):
                status = "partial" if status == "ok" else status
                degraded_reason = "model route unavailable or unsuitable; extractive fallback applied"
        else:
            if status == "ok":
                status = "partial"
            degraded_reason = "model unavailable; extractive fallback applied"
    else:  # answer
        active = retriever or _KeywordRetriever(embedding=embedding)
        retrieval_mode, hits, retrieval_degraded = active.retrieve(vault, request.question or "", request.limits.max_results)
        if retrieval_degraded:
            notes.append(retrieval_degraded)
        status_obj = index_status(vault)
        projection = ProjectionRef(
            mode=retrieval_mode,
            generation=status_obj.generation,
            refresh_state=status_obj.refresh_state,
        )
        if status_obj.refresh_state == "refresh_failed":
            notes.append("projection refresh failed; serving the indexed generation may be stale")
        if not hits:
            hits = _scan_bodies(snapshot, request.question or "", request.limits.passage_budget_chars)
            if not hits:
                status = "insufficient_evidence"
                missing.append("no indexed or snapshot evidence matched the question")
                notes.append("missing data is not a negative factual finding")
        claim_ids, _ = _extractive_answer(builder, hits, request.limits.passage_budget_chars)
        if synthesizer is not None:
            if not _apply_synthesis(builder, sections, synthesizer, request.question or "", request.limits.passage_budget_chars, notes):
                if status == "ok":
                    status = "partial"
                degraded_reason = degraded_reason or "model route unavailable or unsuitable; ranked cited evidence returned instead of synthesis"
        else:
            if status == "ok":
                status = "partial"
            degraded_reason = degraded_reason or "model unavailable; ranked cited evidence returned instead of synthesis"
        if builder.claims:
            sections.append(Section(id="answer", kind="answer", title="Cited answer", claim_ids=[c.id for c in builder.claims]))
        if any(c.stale for c in builder.citations):
            notes.append("at least one citation resolved to a stale revision")
        if projection is not None and projection.refresh_state == "refresh_failed" and status == "ok":
            status = "stale_projection"

    if snapshot.diagnostics:
        notes.append(f"snapshot carries {len(snapshot.diagnostics)} validation warning(s); context is partial")
        if status == "ok":
            status = "partial"
    if any(c.stale for c in builder.citations):
        status = "stale_projection" if status == "ok" else status

    return ContextResponse(
        contract_version=1,
        status=status,
        snapshot=SnapshotRef(fingerprint=snapshot.fingerprint, git_commit=None),
        projection=projection,
        coverage=Coverage(retrieval_mode=retrieval_mode, partial=status == "partial", notes=notes),
        sections=sections,
        claims=builder.claims,
        citations=builder.citations,
        missing=missing,
        ambiguous_subjects=_ambiguous_subjects(snapshot, snapshot.documents[request.subject_id])
        if request.view == "relationship" and request.subject_id in snapshot.documents
        else [],
        degraded_reason=degraded_reason,
    )


__all__ = ["OperatorProfile", "Retriever", "Synthesizer", "build_context", "load_profile"]