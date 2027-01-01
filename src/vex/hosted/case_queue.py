"""CS05 shared case queue and account context over the T01 hosted boundary.

Reads serve the same accepted snapshot view as T01 record access: membership and
action grants are resolved before any case detail, count, search hit, citation, or
external reference resolution. Case mutations are delegated to CS02's operations
service through T01's versioned authorization and operation-status path; clock
evaluation is delegated to CS03's evaluator. Neither service is implemented here.

Expected injected shapes (documented for CS02/CS03 owners):

- ``CaseOperations.submit(submission, actor_id=...)`` returns a dict with
  ``outcome`` in {pending, accepted, rejected}, optional ``affected_records``
  (record_id/revision pairs), ``error_code``, ``error_message``, ``reload_hint``.
- ``ServiceClockEvaluator.evaluate(case_id, evaluation_instant)`` returns a
  ``CaseClockEvaluation`` or None when the case has no bound policy. The
  evaluation carries policy source, clock kind, due instant, breach state,
  evaluated instant, and evidence IDs.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Protocol

from pydantic import Field

from vex.hosted.contract import StrictModel
from vex.record_contract.models import StableId

CASE_QUEUE_CONTRACT_VERSION = 1

QueueView = Literal[
    "active", "unassigned", "my_cases", "waiting", "approaching_deadline", "breached"
]

QUEUE_VIEWS: tuple[str, ...] = (
    "active", "unassigned", "my_cases", "waiting", "approaching_deadline", "breached",
)

OPEN_STATUSES = ("new", "in_progress", "waiting_customer", "waiting_internal")
WAITING_STATUSES = ("waiting_customer", "waiting_internal")

PRIORITY_ORDER = {"P1": 0, "P2": 1, "P3": 2, "P4": 3, "unassessed": 4}

# Operations that require the supervisor capability beyond a routine operator
# grant (CS02: critical downgrade, cross-Account correction, resolution without
# customer notification, closure with supervisor exception).
SUPERVISOR_CASE_OPERATIONS = frozenset({
    "case_resolve_without_notification",
    "case_priority_override",
    "case_cross_account_correction",
    "case_close_with_exception",
})

# Impact extents ranked for "highest known impact" reporting.
IMPACT_ORDER = {
    "single_user": 0, "team": 1, "department": 2, "organization": 3, "unknown": 4,
}

CUSTOMER_CONTACT_EVENT_KINDS = frozenset({
    "acknowledged", "substantive_contact", "resolution",
})


class CaseClockEvaluation(StrictModel):
    """CS03 clock evaluation result consumed read-only by the queue and detail."""

    policy_source: str = Field(min_length=1)
    clock: Literal["first_response", "next_update", "restoration", "resolution", "external"]
    due_at: datetime | None = None
    remaining_seconds: float | None = None
    state: Literal["on_track", "warning", "breached", "paused", "unknown"] = "unknown"
    evaluated_at: datetime
    evidence_ids: list[StableId] = Field(default_factory=list)
    coverage: Literal["known", "partial", "unknown"] = "unknown"


class CaseOperations(Protocol):
    """CS02 case mutation boundary, injected; not implemented here."""

    def submit(self, submission: dict[str, Any], *, actor_id: str) -> dict[str, Any]: ...


class ServiceClockEvaluator(Protocol):
    """CS03 clock boundary, injected; not implemented here."""

    def evaluate(self, case_id: str, evaluation_instant: datetime) -> CaseClockEvaluation | None: ...


class CaseFilters(StrictModel):
    account_id: StableId | None = None
    owner_id: StableId | None = None
    queue_key: str | None = None
    priority: Literal["P1", "P2", "P3", "P4", "unassessed"] | None = None
    statuses: list[str] = Field(default_factory=list)
    product_id: StableId | None = None


class CaseSummary(StrictModel):
    case_id: StableId
    title: str
    account_id: StableId
    status: str
    priority: str
    queue_key: str
    assignee_state: str
    assignee_id: StableId | None = None
    owner_id: StableId
    next_review_at: datetime | None = None
    revision: str


class CaseCounts(StrictModel):
    active: int = 0
    unassigned: int = 0
    my_cases: int = 0
    waiting: int = 0
    approaching_deadline: int = 0
    breached: int = 0


class CaseListResponse(StrictModel):
    contract_version: Literal[CASE_QUEUE_CONTRACT_VERSION] = CASE_QUEUE_CONTRACT_VERSION
    vault_id: StableId
    view: QueueView
    cases: list[CaseSummary] = Field(default_factory=list)
    counts: CaseCounts
    next_cursor: str | None = None
    evaluation_instant: datetime
    snapshot_fingerprint: str
    restarted: bool = False
    coverage: Literal["accepted", "degraded"] = "accepted"
    degraded_reason: str | None = None
    indexed_generation: str | None = None


class CaseResponsibility(StrictModel):
    owner_id: StableId
    assignee_state: str
    assignee_id: StableId | None = None


class CaseOutcome(StrictModel):
    resolution_reason_code: str | None = None
    outcome_summary: str | None = None
    customer_notified_event_id: StableId | None = None
    supervisor_exception: str | None = None


class TimelineEvent(StrictModel):
    event_id: StableId
    sequence: int
    event_kind: str
    actor_id: StableId
    occurred_at: datetime


class ExternalReferenceView(StrictModel):
    """Verified external link: approved system namespace and opaque safe ID only."""

    namespace: str
    kind: str
    external_id: str


class CustomerCommunication(StrictModel):
    """Recorded customer-facing communication, distinct from internal summaries."""

    event_id: StableId
    kind: str
    occurred_at: datetime | None = None
    actor_id: StableId | None = None


class InternalSummary(StrictModel):
    note_id: StableId
    title: str
    revision: str


class OpenTask(StrictModel):
    task_id: StableId
    title: str
    status: str
    due_on: str | None = None


class RelevantActivity(StrictModel):
    activity_id: StableId
    title: str
    activity_kind: str
    status: str
    occurred_at: datetime | None = None


class CaseDetailResponse(StrictModel):
    contract_version: Literal[CASE_QUEUE_CONTRACT_VERSION] = CASE_QUEUE_CONTRACT_VERSION
    vault_id: StableId
    case_id: StableId
    revision: str
    title: str
    status: str
    priority: str
    queue_key: str
    account_id: StableId
    responsibility: CaseResponsibility
    clock: CaseClockEvaluation | None = None
    internal_summaries: list[InternalSummary] = Field(default_factory=list)
    customer_communications: list[CustomerCommunication] = Field(default_factory=list)
    open_tasks: list[OpenTask] = Field(default_factory=list)
    relevant_activities: list[RelevantActivity] = Field(default_factory=list)
    timeline: list[TimelineEvent] = Field(default_factory=list)
    outcome: CaseOutcome | None = None
    external_references: list[ExternalReferenceView] = Field(default_factory=list)
    withheld_external_links: int = 0


def case_capability(action: str) -> Literal["read", "operator", "supervisor"]:
    """Map a T01 action grant to the CS05 case capability it carries."""
    if action == "case_supervise":
        return "supervisor"
    if action in {"apply_edit", "propose"}:
        return "operator"
    return "read"


def _view_predicate(view: str, subject: str):
    def matches(record: Any) -> bool:
        if view == "active":
            return record.status in OPEN_STATUSES
        if view == "unassigned":
            return record.status in OPEN_STATUSES and record.assignee_state == "unassigned"
        if view == "my_cases":
            return record.status in OPEN_STATUSES and record.assignee_id == subject
        if view == "waiting":
            return record.status in WAITING_STATUSES
        return False  # deadline views are evaluated with the clock below
    return matches


def _deadline(record: Any, evaluation: CaseClockEvaluation | None) -> datetime | None:
    if evaluation is not None and evaluation.due_at is not None:
        return evaluation.due_at
    return record.next_review_at


def _in_view(record: Any, view: str, subject: str, evaluation: CaseClockEvaluation | None,
             instant: datetime, window: timedelta) -> bool:
    if view in ("active", "unassigned", "my_cases", "waiting"):
        return _view_predicate(view, subject)(record)
    due = _deadline(record, evaluation)
    if record.status not in OPEN_STATUSES or due is None:
        return False
    if view == "approaching_deadline":
        return instant <= due <= instant + window
    return due < instant  # breached


def _sort_key(item: tuple[Any, CaseClockEvaluation | None, datetime]) -> tuple:
    doc, evaluation, _ = item
    record = doc.record
    due = _deadline(record, evaluation)
    return (
        PRIORITY_ORDER.get(record.priority, 5),
        due is None,  # cases without a deadline sort last
        due or datetime.max.replace(tzinfo=timezone.utc),
        record.id,  # case ID tie-breaker
    )


def _summary(doc: Any) -> CaseSummary:
    record = doc.record
    return CaseSummary(
        case_id=record.id, title=record.title, account_id=record.account_id,
        status=record.status, priority=record.priority, queue_key=record.queue_key,
        assignee_state=record.assignee_state, assignee_id=record.assignee_id,
        owner_id=record.owner_id, next_review_at=record.next_review_at,
        revision=doc.revision,
    )


def build_case_list(
    snapshot: Any,
    *,
    vault_id: str,
    view: QueueView,
    subject: str,
    filters: CaseFilters | None = None,
    evaluations: dict[str, CaseClockEvaluation | None] | None = None,
    instant: datetime | None = None,
    cursor: str | None = None,
    limit: int = 50,
    deadline_window: timedelta = timedelta(hours=24),
    projection: dict[str, Any] | None = None,
) -> CaseListResponse:
    """Order, filter, count, and page cases from one accepted snapshot view.

    The cursor carries the snapshot fingerprint; when the snapshot changed the
    pagination restarts instead of serving mixed revisions. Counts describe the
    same filtered set as the returned page.
    """
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    instant = instant or datetime.now(timezone.utc)
    evaluations = evaluations or {}
    filters = filters or CaseFilters()

    candidates = []
    for doc in snapshot.documents.values():
        record = doc.record
        if record.type != "case":
            continue
        if filters.account_id and record.account_id != filters.account_id:
            continue
        if filters.owner_id and record.owner_id != filters.owner_id:
            continue
        if filters.queue_key and record.queue_key != filters.queue_key:
            continue
        if filters.priority and record.priority != filters.priority:
            continue
        if filters.statuses and record.status not in filters.statuses:
            continue
        if filters.product_id and record.product_id != filters.product_id:
            continue
        candidates.append((doc, evaluations.get(record.id), instant))

    counts = CaseCounts()
    for name in QUEUE_VIEWS:
        counts = counts.model_copy(update={
            name: sum(
                1 for doc, evaluation, moment in candidates
                if _in_view(doc.record, name, subject, evaluation, moment, deadline_window)
            )
        })

    matched = [
        (doc, evaluation, moment) for doc, evaluation, moment in candidates
        if _in_view(doc.record, view, subject, evaluation, moment, deadline_window)
    ]
    matched.sort(key=lambda item: _sort_key(item))

    fingerprint = snapshot.fingerprint
    offset = 0
    if cursor:
        cursor_fingerprint, _, cursor_offset = cursor.partition("|")
        if cursor_fingerprint != fingerprint:
            # The snapshot changed between pages: restart from the beginning.
            page = [_summary(doc) for doc, _, _ in matched[:limit]]
            return CaseListResponse(
                vault_id=vault_id, view=view, cases=page, counts=counts,
                next_cursor=f"{fingerprint}|{limit}" if limit < len(matched) else None,
                evaluation_instant=instant, snapshot_fingerprint=fingerprint,
                restarted=True, coverage=_coverage(projection),
                degraded_reason=_degraded_reason(projection),
                indexed_generation=(projection or {}).get("generation"),
            )
        offset = int(cursor_offset)

    page = [_summary(doc) for doc, _, _ in matched[offset:offset + limit]]
    next_offset = offset + limit
    next_cursor = f"{fingerprint}|{next_offset}" if next_offset < len(matched) else None
    return CaseListResponse(
        vault_id=vault_id, view=view, cases=page, counts=counts, next_cursor=next_cursor,
        evaluation_instant=instant, snapshot_fingerprint=fingerprint,
        coverage=_coverage(projection), degraded_reason=_degraded_reason(projection),
        indexed_generation=(projection or {}).get("generation"),
    )


def _coverage(projection: dict[str, Any] | None) -> str:
    if projection is None or projection.get("refresh_state") == "ready":
        return "accepted"
    return "degraded"


def _degraded_reason(projection: dict[str, Any] | None) -> str | None:
    if projection is None or projection.get("refresh_state") == "ready":
        return None
    return f"projection state {projection.get('refresh_state')}; serving the accepted snapshot"


def build_case_detail(
    snapshot: Any,
    *,
    vault_id: str,
    case_id: str,
    evaluation: CaseClockEvaluation | None = None,
    approved_link_systems: frozenset[str] = frozenset(),
) -> CaseDetailResponse:
    """Assemble one case detail from the accepted snapshot; gate before reading."""
    doc = snapshot.documents.get(case_id)
    if doc is None or doc.record.type != "case":
        from vex.hosted.service import RecordNotFound
        raise RecordNotFound(case_id)
    record = doc.record

    timeline = sorted(
        (event for event in snapshot.documents.values()
         if event.record.type == "case_event" and event.record.case_id == case_id),
        key=lambda event: event.record.sequence,
    )
    customer_communications = [
        CustomerCommunication(
            event_id=event.id, kind=event.record.event_kind,
            occurred_at=event.record.occurred_at, actor_id=event.record.actor_id,
        )
        for event in timeline if event.record.event_kind in CUSTOMER_CONTACT_EVENT_KINDS
    ]

    internal_summaries: list[InternalSummary] = []
    open_tasks: list[OpenTask] = []
    relevant_activities: list[RelevantActivity] = []
    for other in snapshot.documents.values():
        links = set(other.record.related_ids or []) | set(other.record.evidence_ids or [])
        if case_id not in links:
            continue
        if other.record.type == "note":
            internal_summaries.append(
                InternalSummary(note_id=other.id, title=other.record.title,
                                revision=other.revision))
        elif other.record.type == "task" and other.record.status in {"todo", "waiting"}:
            open_tasks.append(
                OpenTask(task_id=other.id, title=other.record.title,
                         status=other.record.status,
                         due_on=other.record.due_on.isoformat() if other.record.due_on else None))
        elif other.record.type == "activity":
            relevant_activities.append(
                RelevantActivity(activity_id=other.id, title=other.record.title,
                                 activity_kind=other.record.activity_kind,
                                 status=other.record.status,
                                 occurred_at=other.record.occurred_at))

    external_references = [
        ExternalReferenceView(namespace=link.namespace, kind=link.kind,
                              external_id=link.external_id)
        for link in record.external_links
        if link.namespace in approved_link_systems
    ]

    outcome = None
    if record.status in {"resolved", "closed"}:
        outcome = CaseOutcome(
            resolution_reason_code=record.resolution_reason_code,
            outcome_summary=record.outcome_summary,
            customer_notified_event_id=record.customer_notified_event_id,
            supervisor_exception=record.supervisor_exception,
        )

    return CaseDetailResponse(
        vault_id=vault_id, case_id=record.id, revision=doc.revision, title=record.title,
        status=record.status, priority=record.priority, queue_key=record.queue_key,
        account_id=record.account_id,
        responsibility=CaseResponsibility(owner_id=record.owner_id,
                                          assignee_state=record.assignee_state,
                                          assignee_id=record.assignee_id),
        clock=evaluation,
        internal_summaries=internal_summaries,
        customer_communications=customer_communications,
        open_tasks=open_tasks, relevant_activities=relevant_activities,
        timeline=[
            TimelineEvent(event_id=event.id, sequence=event.record.sequence,
                          event_kind=event.record.event_kind, actor_id=event.record.actor_id,
                          occurred_at=event.record.occurred_at)
            for event in timeline
        ],
        outcome=outcome, external_references=external_references,
        withheld_external_links=len(record.external_links) - len(external_references),
    )


def account_case_context(snapshot: Any, account_id: str, instant: datetime,
                         window: timedelta = timedelta(days=7)) -> dict[str, Any]:
    """Shared account-context facts for K01 and hosted context consumers.

    Returns open cases, highest known impact, impending commitments, and material
    recent outcomes with record IDs and revisions so callers pin citations.
    """
    open_cases, recent_outcomes, impending = [], [], []
    highest_impact = None
    highest_case_id = None
    highest_rank = -1
    for doc in snapshot.documents.values():
        record = doc.record
        if record.type != "case" or record.account_id != account_id:
            continue
        if record.status in OPEN_STATUSES:
            open_cases.append({"case_id": record.id, "title": record.title,
                               "status": record.status, "priority": record.priority,
                               "revision": doc.revision})
            rank = IMPACT_ORDER.get(record.impact_extent, 4)
            if rank > highest_rank and record.impact_extent != "unknown":
                highest_rank = rank
                highest_impact = record.impact_extent
                highest_case_id = record.id
            if record.next_review_at and instant <= record.next_review_at <= instant + window:
                impending.append({"case_id": record.id, "title": record.title,
                                  "next_review_at": record.next_review_at.isoformat(),
                                  "revision": doc.revision})
        elif record.status in {"resolved", "closed"} and record.updated_at \
                and record.updated_at >= instant - window:
            recent_outcomes.append({"case_id": record.id, "title": record.title,
                                    "status": record.status,
                                    "outcome_summary": record.outcome_summary,
                                    "revision": doc.revision})
    return {"open_cases": open_cases, "highest_impact": highest_impact,
            "highest_impact_case_id": highest_case_id,
            "impending_commitments": impending, "recent_outcomes": recent_outcomes}


__all__ = [
    "CASE_QUEUE_CONTRACT_VERSION",
    "CaseClockEvaluation",
    "CaseCounts",
    "CaseDetailResponse",
    "CaseFilters",
    "CaseListResponse",
    "CaseOperations",
    "CaseSummary",
    "QUEUE_VIEWS",
    "ServiceClockEvaluator",
    "SUPERVISOR_CASE_OPERATIONS",
    "account_case_context",
    "build_case_detail",
    "build_case_list",
    "case_capability",
]
