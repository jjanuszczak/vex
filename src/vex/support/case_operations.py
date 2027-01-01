"""CS02 manual case operations service.

One vault batch per operation: case state, the attributable case event, and any Activity or
Task effects commit together, or nothing does. Case, event, transition, and governed-field rules
are owned by CS01 (``vex.vault``); this service never re-derives them. Activity and Task effects
reuse the O01 wire shapes and ID conventions because ``WorkflowService`` commits immediately and
cannot be composed into this batch; the mirrored rules are minimal and documented here.

Idempotency: derived record IDs are deterministic from the operation ID, and each produced event
or inbound Activity body ends with an ``intent:`` digest line. An exact repeat of an operation ID
returns the canonical first result; reuse for a different intent raises ``operation_conflict``.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from vex.triage.service import ProposalService
from vex.vault import Document, Snapshot, Vault, VaultFailure, apply_batch, load_snapshot

from .case_contract import (
    CaseAmendRequest,
    CaseAssignRequest,
    CaseClassifyRequest,
    CaseCloseRequest,
    CaseContactRequest,
    CaseLinkExternalRequest,
    CaseOpenRequest,
    CaseResolveRequest,
    CaseResumeRequest,
    CaseReopenRequest,
    CaseRestorationRequest,
    CaseWaitRequest,
)

OUTCOME_DISPOSITIONS = {"answered", "fulfilled", "workaround_accepted", "restored", "defect_fixed"}
SEVERITY_RANK = {"critical": 5, "high": 4, "moderate": 3, "low": 2, "unknown": 1}
PERSON_TYPES = {"contact", "organization", "account"}
OPEN_TASK_STATES = {"todo", "waiting"}
_WAITING_STATES = {"waiting_customer", "waiting_internal"}
_INTENT_LINE = re.compile(r"^intent: ([0-9a-f]{64})$", re.MULTILINE)
EXTERNAL_WORK_HEADER = "## External work"


def _derived_id(prefix: str, seed: str) -> str:
    return prefix + "_" + hashlib.sha256(seed.encode()).hexdigest()[:20]


def _intent_digest(request: Any) -> str:
    data = request.model_dump(mode="json", exclude_none=True)
    data.pop("contract_version", None)
    data.pop("expected_revision", None)
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _stored_intent(body: str) -> str | None:
    match = _INTENT_LINE.search(body)
    return match.group(1) if match else None


def _affected(result: Any) -> list[dict[str, str]]:
    return [
        {"record_id": item.record_id, "revision": item.revision}
        if hasattr(item, "record_id")
        else {"record_id": item["record_id"], "revision": item["revision"]}
        for item in result.affected_records
    ]


class CaseOperationsService:
    """Typed manual case operations over one vault with injected review staging."""

    def __init__(self, vault: Vault, *, proposals: ProposalService | None = None):
        self.vault = vault
        self.proposals = proposals or ProposalService(vault)

    # ------------------------------------------------------------------ reads

    def get_case(self, case_id: str) -> dict[str, Any]:
        snapshot = self._snapshot()
        doc = snapshot.documents.get(case_id)
        if doc is None or doc.record.type != "case":
            raise VaultFailure("record_not_found", f"case not found: {case_id}")
        events = sorted(
            (d for d in snapshot.documents.values()
             if d.record.type == "case_event" and d.record.case_id == case_id),
            key=lambda d: d.record.sequence,
        )
        return {
            "vault_id": snapshot.vault_id,
            "case_id": case_id,
            "case": doc.record.model_dump(mode="json", exclude_none=True),
            "body": doc.body,
            "revision": doc.revision,
            "events": [
                {
                    "event_id": d.id,
                    "event_kind": d.record.event_kind,
                    "sequence": d.record.sequence,
                    "actor_id": d.record.actor_id,
                    "occurred_at": d.record.occurred_at.isoformat(),
                    "recorded_at": d.record.recorded_at.isoformat(),
                    "revision": d.revision,
                }
                for d in events
            ],
        }

    def list_cases(
        self,
        *,
        status: str | None = None,
        queue_key: str | None = None,
        assignee_id: str | None = None,
        account_id: str | None = None,
    ) -> dict[str, Any]:
        snapshot = self._snapshot()
        entries = []
        for doc in snapshot.documents.values():
            if doc.record.type != "case":
                continue
            record = doc.record
            if status and record.status != status:
                continue
            if queue_key and record.queue_key != queue_key:
                continue
            if assignee_id and record.assignee_id != assignee_id:
                continue
            if account_id and record.account_id != account_id:
                continue
            entries.append({
                "case_id": doc.id,
                "title": record.title,
                "status": record.status,
                "queue_key": record.queue_key,
                "assignee_id": record.assignee_id,
                "assignee_state": record.assignee_state,
                "account_id": record.account_id,
                "severity": record.severity,
                "priority": record.priority,
                "next_review_at": (
                    record.next_review_at.isoformat() if record.next_review_at else None
                ),
                "revision": doc.revision,
            })
        entries.sort(key=lambda entry: (entry["status"], entry["case_id"]))
        return {"vault_id": snapshot.vault_id, "cases": entries, "total": len(entries)}

    # -------------------------------------------------------------- dispatch

    def execute(self, request: Any, *, actor_id: str) -> dict[str, Any]:
        handlers = {
            "open": self.open_case,
            "assign": self.assign,
            "classify": self.classify,
            "log_contact": self.log_contact,
            "wait": self.wait,
            "resume": self.resume,
            "link_external": self.link_external,
            "record_restoration": self.record_restoration,
            "resolve": self.resolve,
            "close": self.close,
            "reopen": self.reopen,
            "amend": self.amend,
        }
        handler = handlers.get(request.operation)
        if handler is None:
            raise VaultFailure("unsupported_operation", f"unknown case operation: {request.operation}")
        return handler(request, actor_id=actor_id)

    # ----------------------------------------------------------------- open

    def open_case(self, request: CaseOpenRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot = self._snapshot()
        case_id = request.case_id or _derived_id("case", request.operation_id)
        intent = _intent_digest(request)
        opened_event_id = _derived_id("evt", request.operation_id)
        replay = self._replay_check(snapshot, request.operation_id, opened_event_id, intent, case_id)
        if replay is not None:
            return replay

        account_id = self._resolve_account(snapshot, request, actor_id)
        if isinstance(account_id, dict):  # unresolved or ambiguous: nothing is published
            return account_id

        self._check_reporter(snapshot, request)
        if request.incident_responder_id:
            responder = snapshot.documents.get(request.incident_responder_id)
            if responder is None or responder.record.type != "contact":
                raise VaultFailure(
                    "invalid_record",
                    f"incident responder must be a known contact: {request.incident_responder_id}",
                )

        if case_id in snapshot.documents:
            raise VaultFailure("operation_conflict", f"case already exists: {case_id}")

        owner_id = request.owner_id or actor_id
        case_fm: dict[str, Any] = {
            "schema_version": 1,
            "id": case_id,
            "type": "case",
            "title": request.title,
            "owner_id": owner_id,
            "account_id": account_id,
            "reporter_authority": request.reporter_authority,
            "impact_extent": request.impact_extent,
            "workaround_available": request.workaround_available,
            "urgency": request.urgency,
            "classification": request.classification or "unclassified",
            "severity": request.severity or "unknown",
            "priority": request.priority or "unassessed",
            "queue_key": request.queue_key,
            "assignee_state": "unassigned",
            "received_at": request.received_at.isoformat(),
            "received_at_provenance": request.received_at_provenance,
            "status": "new",
        }
        for field in ("reporter_contact_id", "reporter_role", "product_id", "engagement_id",
                      "deployment_label", "intake_channel", "primary_source_id"):
            value = getattr(request, field)
            if value is not None:
                case_fm[field] = value
        if request.evidence_ids:
            case_fm["evidence_ids"] = sorted(set(request.evidence_ids))

        body = request.body or "Opened from an operator summary."
        if request.incident_handoff_ref:
            body += (
                "\n\n## Incident handoff\n"
                f"- Channel handoff reference: {request.incident_handoff_ref}\n"
                f"- Named responder: {request.incident_responder_id}\n"
                "- Recorded, not sent: Vex records the handoff reference only.\n"
            )

        event_fm: dict[str, Any] = {
            "schema_version": 1,
            "id": opened_event_id,
            "type": "case_event",
            "title": "Case opened",
            "owner_id": owner_id,
            "case_id": case_id,
            "event_kind": "opened",
            "sequence": 1,
            "actor_id": actor_id,
            "occurred_at": request.received_at.isoformat(),
            "recorded_at": request.received_at.isoformat(),
        }
        event_body = (
            f"Case opened from {request.intake_channel or 'operator summary'}.\n\nintent: {intent}\n"
        )
        result = apply_batch(
            self.vault,
            [
                {"operation": "create", "frontmatter": case_fm, "body": body},
                {"operation": "create", "frontmatter": event_fm, "body": event_body},
            ],
            actor_id=actor_id,
            operation_id=request.operation_id,
            expected_snapshot=snapshot.fingerprint,
        )
        response = {
            "outcome": "accepted",
            "operation_id": request.operation_id,
            "case_id": case_id,
            "status": "new",
            "event_id": opened_event_id,
            "event_kind": "opened",
            "affected_records": _affected(result),
        }
        if request.incident_handoff_ref:
            response["incident_handoff"] = {
                "reference": request.incident_handoff_ref,
                "responder_id": request.incident_responder_id,
            }
        return response

    def _resolve_account(self, snapshot: Snapshot, request: CaseOpenRequest,
                         actor_id: str) -> str | dict[str, Any]:
        if request.account_id:
            doc = snapshot.documents.get(request.account_id)
            if doc is not None and doc.record.type == "account":
                return doc.id
            return self._stage_unresolved_account(snapshot, request, actor_id)
        hint = (request.account_hint or "").strip().casefold()
        matches = sorted(
            doc.id for doc in snapshot.documents.values()
            if doc.record.type == "account" and doc.record.title.strip().casefold() == hint
        )
        if len(matches) > 1:
            return {
                "outcome": "review_required",
                "operation_id": request.operation_id,
                "reason": "ambiguous_account_match",
                "candidates": matches,
            }
        if not matches:
            return self._stage_unresolved_account(snapshot, request, actor_id)
        return matches[0]

    def _stage_unresolved_account(self, snapshot: Snapshot, request: CaseOpenRequest,
                                  actor_id: str) -> dict[str, Any]:
        if not request.evidence_ids:
            raise VaultFailure(
                "invalid_record", "an unresolved Account match requires evidence for review"
            )
        self._verify_records(snapshot, request.evidence_ids, "evidence")
        case_id = request.case_id or _derived_id("case", request.operation_id)
        owner_id = request.owner_id or actor_id
        case_fm: dict[str, Any] = {
            "schema_version": 1,
            "id": case_id,
            "type": "case",
            "title": request.title,
            "owner_id": owner_id,
            "account_id": request.account_id or "unresolved",
            "reporter_authority": request.reporter_authority,
            "impact_extent": request.impact_extent,
            "workaround_available": request.workaround_available,
            "urgency": request.urgency,
            "classification": request.classification or "unclassified",
            "severity": request.severity or "unknown",
            "priority": request.priority or "unassessed",
            "queue_key": request.queue_key,
            "assignee_state": "unassigned",
            "received_at": request.received_at.isoformat(),
            "received_at_provenance": request.received_at_provenance,
            "status": "new",
        }
        if request.primary_source_id is not None:
            case_fm["primary_source_id"] = request.primary_source_id
        if request.evidence_ids:
            case_fm["evidence_ids"] = sorted(set(request.evidence_ids))
        event_fm: dict[str, Any] = {
            "schema_version": 1,
            "id": _derived_id("evt", request.operation_id),
            "type": "case_event",
            "title": "Case opened",
            "owner_id": owner_id,
            "case_id": case_id,
            "event_kind": "opened",
            "sequence": 1,
            "actor_id": actor_id,
            "occurred_at": request.received_at.isoformat(),
            "recorded_at": request.received_at.isoformat(),
        }
        return self._stage(
            snapshot, request.operation_id, "unresolved_account_match",
            {
                "rationale": "Unresolved Account match stays private until a reviewer resolves it.",
                "evidence_ids": sorted(set(request.evidence_ids)),
                "suggested_commands": [
                    {"operation": "create_record", "payload": {"record": case_fm, "body": ""}},
                    {"operation": "create_record", "payload": {"record": event_fm, "body": ""}},
                ],
            },
            actor_id,
        )

    def _check_reporter(self, snapshot: Snapshot, request: CaseOpenRequest) -> None:
        if not request.reporter_contact_id:
            return
        contact = snapshot.documents.get(request.reporter_contact_id)
        if contact is None or contact.record.type != "contact":
            raise VaultFailure("invalid_record",
                               f"reporter must be a known contact: {request.reporter_contact_id}")
        if request.reporter_authority != "unknown":
            return
        account = snapshot.documents.get(request.account_id or "")
        account_org = account.record.organization_id if account is not None else None
        related = bool(account_org) and account_org in contact.record.organization_ids
        if not related:
            raise VaultFailure(
                "invalid_record",
                "reporter requires a verified relationship or a reviewed authorization "
                "decision for the Account",
            )

    # ---------------------------------------------------------------- assign

    def assign(self, request: CaseAssignRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot, case_doc = self._mutation_context(request)
        replay = self._replay(snapshot, request)
        if replay is not None:
            return replay
        self._check_revision(case_doc, request)
        assignee = snapshot.documents.get(request.assignee_id)
        if assignee is None or assignee.record.type != "contact":
            raise VaultFailure("forbidden", f"assignee must be a known operator: {request.assignee_id}")
        field_changes: dict[str, Any] = {"assignee_state": "assigned", "assignee_id": request.assignee_id}
        status = case_doc.record.status
        if status == "new":
            field_changes["status"] = "in_progress"
        new_status = "in_progress" if status == "new" else status
        event_fm = self._event_fm(snapshot, case_doc, request, actor_id, "assigned",
                                  assignee_id=request.assignee_id)
        result = self._commit(snapshot, request, actor_id, [
            {"operation": "update", "record_id": case_doc.id,
             "expected_revision": case_doc.revision, "field_changes": field_changes},
            {"operation": "create", "frontmatter": event_fm,
             "body": f"Assigned to {request.assignee_id}.\n\nintent: {_intent_digest(request)}\n"},
        ])
        return self._accepted(request, case_doc.id, new_status, event_fm, result,
                              event_kind="assigned")

    # -------------------------------------------------------------- classify

    def classify(self, request: CaseClassifyRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot, case_doc = self._mutation_context(request)
        replay = self._replay(snapshot, request)
        if replay is not None:
            return replay
        self._check_revision(case_doc, request)
        downgrade = (
            request.severity is not None
            and case_doc.record.severity == "critical"
            and SEVERITY_RANK[request.severity] < SEVERITY_RANK["critical"]
        )
        supervisor_exception = None
        if downgrade:
            if not request.supervisor_id or not request.supervisor_reason:
                raise VaultFailure(
                    "forbidden", "critical downgrade requires an authorized supervisor and reason"
                )
            if snapshot.documents.get(request.supervisor_id) is None:
                raise VaultFailure("record_not_found", f"supervisor not found: {request.supervisor_id}")
            supervisor_exception = request.supervisor_reason
        field_changes: dict[str, Any] = {}
        event_extra: dict[str, Any] = {}
        for field in ("classification", "severity", "priority"):
            value = getattr(request, field)
            if value is not None:
                field_changes[field] = value
                event_extra[field] = value
        if supervisor_exception:
            event_extra["supervisor_exception"] = supervisor_exception
        event_fm = self._event_fm(snapshot, case_doc, request, actor_id,
                                  "classification_amended", **event_extra)
        result = self._commit(snapshot, request, actor_id, [
            {"operation": "update", "record_id": case_doc.id,
             "expected_revision": case_doc.revision, "field_changes": field_changes},
            {"operation": "create", "frontmatter": event_fm,
             "body": f"Classification amended.\n\nintent: {_intent_digest(request)}\n"},
        ])
        return self._accepted(request, case_doc.id, case_doc.record.status, event_fm, result,
                              event_kind="classification_amended")

    # ----------------------------------------------------------- log contact

    def log_contact(self, request: CaseContactRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot, case_doc = self._mutation_context(request)
        outbound = request.direction == "outbound"
        marker_id = _derived_id("evt" if outbound else "act", request.operation_id)
        intent = _intent_digest(request)
        replay = self._replay_check(snapshot, request.operation_id, marker_id, intent, case_doc.id)
        if replay is not None:
            return replay
        self._check_revision(case_doc, request)
        case = case_doc.record

        if outbound:
            if case.reporter_authority == "unknown":
                raise VaultFailure(
                    "forbidden",
                    "reporter authority is unknown; customer communication is blocked until review",
                )
            if not request.recipient_role or not request.recipient_verified:
                raise VaultFailure(
                    "invalid_record",
                    "verified recipient role and evidence are required before counting the contact",
                )
            prior_contacts = [
                d for d in snapshot.documents.values()
                if d.record.type == "case_event" and d.record.case_id == case_doc.id
                and d.record.event_kind in {"acknowledged", "substantive_contact"}
            ]
            if (request.event_kind == "substantive_contact" and not prior_contacts
                    and not request.covers):
                raise VaultFailure(
                    "invalid_record",
                    "the first substantive response must declare coverage of impact, a next step, "
                    "or a request for specific information",
                )
        self._verify_records(snapshot, request.evidence_ids, "evidence")

        changes, review = self._task_effects(snapshot, case_doc, request)
        if review is not None:
            return review
        event_fm = None
        if outbound:
            event_fm = self._event_fm(snapshot, case_doc, request, actor_id,
                                      request.event_kind or "substantive_contact")
            changes.append(
                {"operation": "update", "record_id": case_doc.id,
                 "expected_revision": case_doc.revision,
                 "field_changes": {"customer_notified_event_id": event_fm["id"]}}
            )
            changes.append({"operation": "create", "frontmatter": event_fm,
                           "body": f"{request.summary_customer}\n\nintent: {intent}\n"})
        else:
            new_evidence = sorted(set(request.evidence_ids) - set(case.evidence_ids))
            if new_evidence:
                changes.append(
                    {"operation": "update", "record_id": case_doc.id,
                     "expected_revision": case_doc.revision,
                     "field_changes": {"evidence_ids": sorted(
                         set(case.evidence_ids) | set(request.evidence_ids))}}
                )

        activity_fm: dict[str, Any] = {
            "schema_version": 1,
            "id": _derived_id("act", request.operation_id),
            "type": "activity",
            "title": (
                f"{'Outbound' if outbound else 'Inbound'} case contact "
                f"{request.occurred_at.date().isoformat()}"
            ),
            "owner_id": case.owner_id,
            "activity_kind": "outbound_case_contact" if outbound else "inbound_case_interaction",
            "status": "completed",
            "related_ids": [case_doc.id],
            "primary_parent_id": case_doc.id,
            "evidence_ids": sorted(set(request.evidence_ids)),
            "occurred_at": request.occurred_at.isoformat(),
        }
        summary = request.summary_customer if outbound else request.summary_internal or ""
        changes.append({"operation": "create", "frontmatter": activity_fm,
                        "body": f"{summary}\n\nintent: {intent}\n"})

        result = self._commit(snapshot, request, actor_id, changes)
        response = self._accepted(request, case_doc.id, case.status, event_fm, result,
                                  event_kind=request.event_kind if outbound else None)
        response["activity_id"] = activity_fm["id"]
        response["contact_counted"] = outbound
        return response

    def _task_effects(self, snapshot: Snapshot, case_doc: Document,
                      request: CaseContactRequest) -> tuple[list[dict[str, Any]], dict | None]:
        """Task completions and Case-linked commitments; ambiguous reuse returns review."""
        changes: list[dict[str, Any]] = []
        for task_id in sorted(set(request.complete_task_ids)):
            doc = snapshot.documents.get(task_id)
            if doc is None:
                raise VaultFailure("record_not_found", f"record not found: {task_id}")
            if doc.record.type != "task":
                raise VaultFailure("invalid_record", f"not a Task: {task_id}")
            if doc.record.status == "completed":
                continue  # replay of the same intent leaves the completed Task untouched
            changes.append(
                {"operation": "update", "record_id": task_id, "expected_revision": doc.revision,
                 "field_changes": {"status": "completed"}}
            )
        for index, action in enumerate(request.next_actions):
            owner_id = action.owner_id or case_doc.record.owner_id
            if action.owner_id:
                owner = snapshot.documents.get(action.owner_id)
                if owner is None or owner.record.type not in PERSON_TYPES:
                    raise VaultFailure(
                        "invalid_record", f"task owner must be a known person record: {action.owner_id}"
                    )
            matches = [
                doc for doc in snapshot.documents.values()
                if doc.record.type == "task" and doc.record.status in OPEN_TASK_STATES
                and self._linked_to_case(doc, case_doc.id, snapshot)
                and doc.record.title.strip().casefold() == action.title.strip().casefold()
            ]
            if len(matches) > 1:
                return changes, {
                    "outcome": "review_required",
                    "operation_id": request.operation_id,
                    "reason": "ambiguous_task_reuse",
                    "candidates": sorted(d.id for d in matches),
                }
            if matches:
                continue  # reuse the existing Case-linked Task for this commitment
            task_fm: dict[str, Any] = {
                "schema_version": 1,
                "id": _derived_id("task", f"{request.operation_id}:next:{index}"),
                "type": "task",
                "title": action.title,
                "owner_id": owner_id,
                "status": "waiting" if action.review_on and not action.due_on else "todo",
                "primary_parent_id": case_doc.id,
            }
            if action.due_on:
                task_fm["due_on"] = action.due_on.isoformat()
            if action.review_on:
                task_fm["review_on"] = action.review_on.isoformat()
            changes.append({"operation": "create", "frontmatter": task_fm, "body": ""})
        return changes, None

    @staticmethod
    def _linked_to_case(doc: Document, case_id: str, snapshot: Snapshot) -> bool:
        return (
            doc.record.primary_parent_id == case_id
            or case_id in doc.record.related_ids
            or doc.id in snapshot.reverse_references.get(case_id, set())
        )

    # ------------------------------------------------------------------ wait

    def wait(self, request: CaseWaitRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot, case_doc = self._mutation_context(request)
        replay = self._replay(snapshot, request)
        if replay is not None:
            return replay
        self._check_revision(case_doc, request)
        if case_doc.record.status not in _WAITING_STATES | {"in_progress"}:
            raise VaultFailure(
                "operation_conflict", f"case cannot wait from {case_doc.record.status!r}"
            )
        field_changes = {
            "status": request.waiting_state,
            "waiting_reason": request.waiting_reason,
            "next_review_at": request.next_review_at.isoformat(),
        }
        event_fm = self._event_fm(snapshot, case_doc, request, actor_id, "waiting",
                                  waiting_reason=request.waiting_reason,
                                  next_review_at=request.next_review_at.isoformat())
        result = self._commit(snapshot, request, actor_id, [
            {"operation": "update", "record_id": case_doc.id,
             "expected_revision": case_doc.revision, "field_changes": field_changes},
            {"operation": "create", "frontmatter": event_fm,
             "body": f"Waiting: {request.waiting_reason}\n\nintent: {_intent_digest(request)}\n"},
        ])
        return self._accepted(request, case_doc.id, request.waiting_state, event_fm, result,
                              event_kind="waiting")

    # ---------------------------------------------------------------- resume

    def resume(self, request: CaseResumeRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot, case_doc = self._mutation_context(request)
        replay = self._replay(snapshot, request)
        if replay is not None:
            return replay
        self._check_revision(case_doc, request)
        if case_doc.record.status not in _WAITING_STATES:
            raise VaultFailure("operation_conflict", f"case is not waiting: {case_doc.record.status!r}")
        event_fm = self._event_fm(snapshot, case_doc, request, actor_id, "resuming")
        result = self._commit(snapshot, request, actor_id, [
            {"operation": "update", "record_id": case_doc.id,
             "expected_revision": case_doc.revision, "field_changes": {"status": "in_progress"}},
            {"operation": "create", "frontmatter": event_fm,
             "body": f"{request.reason or 'Resumed work.'}\n\nintent: {_intent_digest(request)}\n"},
        ])
        return self._accepted(request, case_doc.id, "in_progress", event_fm, result,
                              event_kind="resuming")

    # ---------------------------------------------------------- restoration

    def record_restoration(self, request: CaseRestorationRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot, case_doc = self._mutation_context(request)
        replay = self._replay(snapshot, request)
        if replay is not None:
            return replay
        self._check_revision(case_doc, request)
        event_fm = self._event_fm(snapshot, case_doc, request, actor_id, "restoration")
        changes: list[dict[str, Any]] = []
        was_waiting = case_doc.record.status in _WAITING_STATES
        if was_waiting:
            changes.append(
                {"operation": "update", "record_id": case_doc.id,
                 "expected_revision": case_doc.revision, "field_changes": {"status": "in_progress"}}
            )
        changes.append({"operation": "create", "frontmatter": event_fm,
                        "body": f"{request.reason or 'Restoration recorded.'}\n\nintent: "
                                f"{_intent_digest(request)}\n"})
        result = self._commit(snapshot, request, actor_id, changes)
        new_status = "in_progress" if was_waiting else case_doc.record.status
        return self._accepted(request, case_doc.id, new_status, event_fm, result,
                              event_kind="restoration")

    # -------------------------------------------------------- link external

    def link_external(self, request: CaseLinkExternalRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot, case_doc = self._mutation_context(request)
        case = case_doc.record
        existing = [link.model_dump() for link in case.external_links]
        new_link = {"namespace": request.namespace, "kind": request.kind,
                    "external_id": request.external_id}
        if request.disposition in OUTCOME_DISPOSITIONS:
            if not request.customer_update_evidence and not request.approved_exception:
                raise VaultFailure(
                    "invalid_record",
                    "outcome dispositions require a customer update with evidence or the "
                    "approved exception",
                )
            self._verify_records(snapshot, request.customer_update_evidence,
                                 "customer update evidence")
        if request.disposition == "enhancement_referred" and not request.product_team_disposition:
            raise VaultFailure("invalid_record",
                               "enhancement referrals record the product team disposition")
        link_present = new_link in existing
        note_parts = []
        if request.customer_update_evidence:
            note_parts.append("customer update: " + ", ".join(sorted(request.customer_update_evidence)))
        if request.approved_exception:
            note_parts.append("exception: " + request.approved_exception)
        if request.product_team_disposition:
            note_parts.append("product team: " + request.product_team_disposition)
        if request.delivery_commitment:
            note_parts.append("commitment: " + request.delivery_commitment)
        note = " (" + "; ".join(note_parts) + ")" if note_parts else ""
        disposition_label = request.disposition or "linked"
        line = (f"- {new_link['kind']}:{new_link['namespace']}:{new_link['external_id']}"
                f" — {disposition_label}{note}")

        # Idempotent repeat: the link and its disposition line already exist.
        if link_present and line in case_doc.body:
            return {
                "outcome": "accepted",
                "operation_id": request.operation_id,
                "case_id": case_doc.id,
                "status": case.status,
                "replayed": True,
                "affected_records": [],
            }
        self._check_revision(case_doc, request)

        if request.delivery_commitment and not request.delivery_commitment_approved:
            if not request.customer_update_evidence:
                raise VaultFailure(
                    "invalid_record", "a staged delivery commitment requires evidence for review"
                )
            self._verify_records(snapshot, request.customer_update_evidence, "evidence")
            field_changes = {} if link_present else {"external_links": existing + [new_link]}
            return self._stage(
                snapshot, request.operation_id,
                "enhancement_delivery_commitment_requires_approval",
                {
                    "rationale": "Delivery commitment requires explicit approval before delivery.",
                    "evidence_ids": sorted(set(request.customer_update_evidence)),
                    "suggested_commands": [{
                        "operation": "update_record",
                        "payload": {
                            "record_id": case_doc.id,
                            "expected_revision": case_doc.revision,
                            "field_changes": field_changes,
                            "body_replacement": self._external_work_body(
                                case_doc, new_link, disposition_label, note),
                        },
                    }],
                },
                actor_id,
            )

        field_changes = {} if link_present else {"external_links": existing + [new_link]}
        result = self._commit(snapshot, request, actor_id, [
            {"operation": "update", "record_id": case_doc.id,
             "expected_revision": case_doc.revision,
             "field_changes": field_changes,
             "body_replacement": self._external_work_body(case_doc, new_link,
                                                          disposition_label, note)},
        ])
        return self._accepted(request, case_doc.id, case.status, None, result)

    @staticmethod
    def _external_work_body(doc: Document, link: dict[str, str],
                            disposition_label: str, note: str) -> str:
        """Maintain the managed External work section without touching the rest of the body."""
        line = f"- {link['kind']}:{link['namespace']}:{link['external_id']} — {disposition_label}{note}"
        prefix = f"- {link['kind']}:{link['namespace']}:{link['external_id']}"
        lines = doc.body.splitlines()
        start = next((i for i, text in enumerate(lines) if text.strip() == EXTERNAL_WORK_HEADER), None)
        if start is None:
            body = doc.body.rstrip("\n")
            section = f"{EXTERNAL_WORK_HEADER}\n{line}\n"
            return f"{body}\n\n{section}" if body else section
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
        for i in range(start + 1, end):
            if lines[i].startswith(prefix):
                lines[i] = line
                break
        else:
            lines.insert(end, line)
        return "\n".join(lines) + "\n"

    # --------------------------------------------------------------- resolve

    def resolve(self, request: CaseResolveRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot, case_doc = self._mutation_context(request)
        replay = self._replay(snapshot, request)
        if replay is not None:
            return replay
        self._check_revision(case_doc, request)
        if case_doc.record.status not in {"new", "in_progress", *_WAITING_STATES}:
            raise VaultFailure("operation_conflict", f"case is already {case_doc.record.status!r}")
        if request.customer_notified_event_id:
            notified = snapshot.documents.get(request.customer_notified_event_id)
            if (notified is None or notified.record.type != "case_event"
                    or notified.record.case_id != case_doc.id
                    or notified.record.event_kind not in {"acknowledged", "substantive_contact"}):
                raise VaultFailure(
                    "invalid_record",
                    "customer notification must cite an acknowledged or substantive-contact "
                    "event on this case",
                )
        else:
            if not request.supervisor_id or not request.supervisor_exception:
                raise VaultFailure(
                    "forbidden",
                    "resolution without customer notification requires an authorized "
                    "supervisor and reason",
                )
            if snapshot.documents.get(request.supervisor_id) is None:
                raise VaultFailure("record_not_found", f"supervisor not found: {request.supervisor_id}")
        if request.duplicate_of_case_id:
            duplicate = snapshot.documents.get(request.duplicate_of_case_id)
            if duplicate is None or duplicate.record.type != "case":
                raise VaultFailure("record_not_found",
                                   f"duplicate target not found: {request.duplicate_of_case_id}")
            if request.duplicate_of_case_id == case_doc.id:
                raise VaultFailure("invalid_record", "case cannot duplicate itself")
            if duplicate.record.account_id != case_doc.record.account_id:
                raise VaultFailure("invalid_record", "duplicate links stay within the same Account")
        field_changes: dict[str, Any] = {
            "status": "resolved",
            "resolution_reason_code": request.resolution_reason_code,
            "outcome_summary": request.outcome_summary,
        }
        if request.customer_notified_event_id:
            field_changes["customer_notified_event_id"] = request.customer_notified_event_id
        if request.supervisor_exception:
            field_changes["supervisor_exception"] = request.supervisor_exception
        if request.duplicate_of_case_id:
            field_changes["duplicate_of_case_id"] = request.duplicate_of_case_id
        event_extra: dict[str, Any] = {
            "resolution_reason_code": request.resolution_reason_code,
            "outcome_summary": request.outcome_summary,
        }
        if request.supervisor_exception:
            event_extra["supervisor_exception"] = request.supervisor_exception
        event_fm = self._event_fm(snapshot, case_doc, request, actor_id, "resolution", **event_extra)
        result = self._commit(snapshot, request, actor_id, [
            {"operation": "update", "record_id": case_doc.id,
             "expected_revision": case_doc.revision, "field_changes": field_changes},
            {"operation": "create", "frontmatter": event_fm,
             "body": f"{request.outcome_summary}\n\nintent: {_intent_digest(request)}\n"},
        ])
        return self._accepted(request, case_doc.id, "resolved", event_fm, result,
                              event_kind="resolution")

    # ----------------------------------------------------------------- close

    def close(self, request: CaseCloseRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot, case_doc = self._mutation_context(request)
        replay = self._replay(snapshot, request)
        if replay is not None:
            return replay
        self._check_revision(case_doc, request)
        if case_doc.record.status != "resolved":
            raise VaultFailure("operation_conflict", "resolve before closing")
        field_changes: dict[str, Any] = {"status": "closed"}
        if request.confirmation_evidence:
            self._verify_records(snapshot, request.confirmation_evidence, "confirmation evidence")
            note = "Closed after customer confirmation."
        elif request.close_reason and request.supervisor_id:
            if snapshot.documents.get(request.supervisor_id) is None:
                raise VaultFailure("record_not_found", f"supervisor not found: {request.supervisor_id}")
            field_changes["supervisor_exception"] = request.close_reason
            note = f"Closed with approved reason: {request.close_reason}"
        else:
            raise VaultFailure(
                "invalid_record",
                "closure requires customer confirmation or an approved close reason",
            )
        event_fm = self._event_fm(snapshot, case_doc, request, actor_id, "closure")
        result = self._commit(snapshot, request, actor_id, [
            {"operation": "update", "record_id": case_doc.id,
             "expected_revision": case_doc.revision, "field_changes": field_changes},
            {"operation": "create", "frontmatter": event_fm,
             "body": f"{note}\n\nintent: {_intent_digest(request)}\n"},
        ])
        return self._accepted(request, case_doc.id, "closed", event_fm, result, event_kind="closure")

    # ---------------------------------------------------------------- reopen

    def reopen(self, request: CaseReopenRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot, case_doc = self._mutation_context(request)
        replay = self._replay(snapshot, request)
        if replay is not None:
            return replay
        self._check_revision(case_doc, request)
        if case_doc.record.status not in {"resolved", "closed"}:
            raise VaultFailure(
                "operation_conflict", f"case is not resolved or closed: {case_doc.record.status!r}"
            )
        if request.basis == "verified_reply":
            if not request.evidence_ids:
                raise VaultFailure("invalid_record", "a verified reply requires evidence")
            self._verify_records(snapshot, request.evidence_ids, "reply evidence")
        # Reopening starts a new work cycle: the receipt time, prior events, and unresolved
        # Tasks are preserved; only the status moves.
        target = "in_progress" if case_doc.record.assignee_state == "assigned" else "new"
        event_fm = self._event_fm(snapshot, case_doc, request, actor_id, "reopening",
                                  reopening_reason=request.reason)
        result = self._commit(snapshot, request, actor_id, [
            {"operation": "update", "record_id": case_doc.id,
             "expected_revision": case_doc.revision, "field_changes": {"status": target}},
            {"operation": "create", "frontmatter": event_fm,
             "body": f"{request.reason}\n\nintent: {_intent_digest(request)}\n"},
        ])
        return self._accepted(request, case_doc.id, target, event_fm, result,
                              event_kind="reopening")

    # ----------------------------------------------------------------- amend

    def amend(self, request: CaseAmendRequest, *, actor_id: str) -> dict[str, Any]:
        snapshot, case_doc = self._mutation_context(request)
        self._verify_records(snapshot, request.evidence_ids, "evidence")
        field_changes: dict[str, Any] = {}
        if request.account_id:
            field_changes["account_id"] = request.account_id
        if request.reporter_authority:
            field_changes["reporter_authority"] = request.reporter_authority
        return self._stage(
            snapshot, request.operation_id, "staged_case_amendment",
            {
                "rationale": f"Staged case amendment: {request.reason}",
                "evidence_ids": sorted(set(request.evidence_ids)),
                "suggested_commands": [{
                    "operation": "update_record",
                    "payload": {
                        "record_id": case_doc.id,
                        "expected_revision": case_doc.revision,
                        "field_changes": field_changes,
                    },
                }],
            },
            actor_id,
        )

    # -------------------------------------------------------------- plumbing

    def _snapshot(self) -> Snapshot:
        snapshot = load_snapshot(self.vault)
        if not snapshot.valid:
            raise VaultFailure("invalid_record", "vault contains invalid records", snapshot.diagnostics)
        return snapshot

    def _mutation_context(self, request: Any) -> tuple[Snapshot, Document]:
        snapshot = self._snapshot()
        doc = snapshot.documents.get(request.case_id)
        if doc is None or doc.record.type != "case":
            raise VaultFailure("record_not_found", f"case not found: {request.case_id}")
        if request.account_scope and request.account_scope != doc.record.account_id:
            raise VaultFailure(
                "forbidden",
                f"case belongs to a different Account: {doc.record.account_id!r} "
                f"vs scope {request.account_scope!r}",
            )
        return snapshot, doc

    def _check_revision(self, case_doc: Document, request: Any) -> None:
        if case_doc.revision != request.expected_revision:
            raise VaultFailure("stale_revision", f"stale revision for {case_doc.id}")

    def _replay(self, snapshot: Snapshot, request: Any) -> dict[str, Any] | None:
        """Event-bearing mutations replay through their derived event marker."""
        return self._replay_check(snapshot, request.operation_id,
                                  _derived_id("evt", request.operation_id),
                                  _intent_digest(request), request.case_id)

    def _replay_check(self, snapshot: Snapshot, operation_id: str, marker_id: str,
                      intent: str, case_id: str | None) -> dict[str, Any] | None:
        doc = snapshot.documents.get(marker_id)
        if doc is None:
            return None
        if _stored_intent(doc.body) != intent:
            raise VaultFailure("operation_conflict",
                               "operation ID was already used for different intent")
        case = snapshot.documents.get(case_id) if case_id else None
        return {
            "outcome": "accepted",
            "operation_id": operation_id,
            "case_id": case_id,
            "status": case.record.status if case is not None else None,
            "replayed": True,
            "affected_records": self._receipt_records(operation_id),
        }

    def _receipt_records(self, operation_id: str) -> list[dict[str, str]]:
        receipt = self.vault.root / f".vex-audit/{hashlib.sha256(operation_id.encode()).hexdigest()}.json"
        try:
            data = json.loads(receipt.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return [{"record_id": item["record_id"], "revision": item["revision"]}
                for item in data.get("affected_records", [])]

    def _stage(self, snapshot: Snapshot, operation_id: str, reason: str,
               payload: dict[str, Any], actor_id: str) -> dict[str, Any]:
        proposal_id = _derived_id("proposal", operation_id)
        existing = snapshot.documents.get(proposal_id)
        if existing is not None and existing.record.type == "proposal":
            if self._proposal_intent_matches(existing, payload):
                return {
                    "outcome": "pending",
                    "operation_id": operation_id,
                    "proposal_id": proposal_id,
                    "status": "pending",
                    "reason": reason,
                    "replayed": True,
                }
            raise VaultFailure("operation_conflict",
                               "operation ID was already used for different intent")
        result = self.proposals.propose(payload, operation_id=operation_id, actor_id=actor_id,
                                         extractor="cs02-case-operations")
        return {
            "outcome": "pending",
            "operation_id": operation_id,
            "proposal_id": result["proposal_id"],
            "status": result["status"],
            "reason": reason,
        }

    @staticmethod
    def _proposal_intent_matches(proposal: Document, payload: dict[str, Any]) -> bool:
        record = proposal.record
        stored = {
            "rationale": record.rationale,
            "evidence_ids": sorted(record.evidence_ids),
            "suggested_commands": [
                command.model_dump(mode="json", exclude_none=True)
                for command in record.suggested_commands
            ],
        }
        proposed = {
            "rationale": payload["rationale"],
            "evidence_ids": sorted(payload["evidence_ids"]),
            "suggested_commands": payload["suggested_commands"],
        }
        return json.dumps(stored, sort_keys=True) == json.dumps(proposed, sort_keys=True)

    def _event_fm(self, snapshot: Snapshot, case_doc: Document, request: Any, actor_id: str,
                  kind: str, **extra: Any) -> dict[str, Any]:
        sequence = max(
            (d.record.sequence for d in snapshot.documents.values()
             if d.record.type == "case_event" and d.record.case_id == case_doc.id),
            default=0,
        ) + 1
        fm: dict[str, Any] = {
            "schema_version": 1,
            "id": _derived_id("evt", request.operation_id),
            "type": "case_event",
            "title": f"Case {kind.replace('_', ' ')}",
            "owner_id": case_doc.record.owner_id,
            "case_id": case_doc.id,
            "event_kind": kind,
            "sequence": sequence,
            "actor_id": actor_id,
            "occurred_at": request.occurred_at.isoformat(),
            "recorded_at": request.occurred_at.isoformat(),
        }
        fm.update({key: value for key, value in extra.items() if value is not None})
        return fm

    def _commit(self, snapshot: Snapshot, request: Any, actor_id: str,
                changes: list[dict[str, Any]]) -> Any:
        return apply_batch(
            self.vault, changes, actor_id=actor_id, operation_id=request.operation_id,
            expected_snapshot=snapshot.fingerprint,
        )

    def _verify_records(self, snapshot: Snapshot, record_ids: list[str], what: str) -> None:
        for record_id in sorted(set(record_ids)):
            if snapshot.documents.get(record_id) is None:
                raise VaultFailure("record_not_found", f"{what} not found: {record_id}")

    @staticmethod
    def _accepted(request: Any, case_id: str, status: str, event_fm: dict[str, Any] | None,
                  result: Any, *, event_kind: str | None = None) -> dict[str, Any]:
        response: dict[str, Any] = {
            "outcome": "accepted",
            "operation_id": request.operation_id,
            "case_id": case_id,
            "status": status,
            "affected_records": _affected(result),
        }
        if event_fm is not None:
            response["event_id"] = event_fm["id"]
        if event_kind:
            response["event_kind"] = event_kind
        return response