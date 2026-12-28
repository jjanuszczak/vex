"""O01 daily CRM workflow services: Tasks, Activity closeout, conversion, and pipeline review.

Reads are served from one validated L01 snapshot; writes go through the L01 transactional
batch with expected revisions and one operation ID per intent. Material commercial changes
are staged through the I05 proposal service so a human reviewer decides. This module never
re-implements vault, sync, or contract rules it depends on.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from vex.record_contract import validate_record
from vex.triage.service import ProposalService
from vex.vault import Document, Snapshot, Vault, VaultFailure, apply_batch, load_snapshot

from .contract import PipelineExceptionView, TaskListView

DEFAULT_TIME_ZONE = "Asia/Manila"
PERSON_TYPES = {"contact", "organization", "account"}
OPEN_OPPORTUNITY_STAGES = {"discovery", "qualified", "proposal", "negotiation", "paused"}
# Paused pursuits carry their own waiting review Task, so weekly exceptions skip them.
PIPELINE_STAGES = {"discovery", "qualified", "proposal", "negotiation"}


def _derived_id(prefix: str, seed: str) -> str:
    return prefix + "_" + hashlib.sha256(seed.encode()).hexdigest()[:20]


def _task_is_open(doc: Document) -> bool:
    return doc.record.type == "task" and doc.record.status in {"todo", "waiting"}


class WorkflowService:
    """Deterministic daily operations over one vault with an injectable clock."""

    def __init__(
        self,
        vault: Vault,
        *,
        proposals: ProposalService | None = None,
        time_zone: str = DEFAULT_TIME_ZONE,
        now: datetime | None = None,
    ):
        self.vault = vault
        self.proposals = proposals or ProposalService(vault)
        self.time_zone = time_zone
        self._now = now

    # -- clock -----------------------------------------------------------------

    def today(self) -> date:
        moment = self._now or datetime.now(ZoneInfo(self.time_zone))
        return moment.astimezone(ZoneInfo(self.time_zone)).date()

    def _snapshot(self) -> Snapshot:
        snapshot = load_snapshot(self.vault)
        if not snapshot.valid:
            raise VaultFailure(
                "invalid_record", "vault contains invalid records", snapshot.diagnostics
            )
        return snapshot

    def _require(self, snapshot: Snapshot, record_id: str) -> Document:
        doc = snapshot.documents.get(record_id)
        if doc is None:
            raise VaultFailure("record_not_found", f"record not found: {record_id}")
        return doc

    def _require_person(self, snapshot: Snapshot, record_id: str) -> Document:
        doc = snapshot.documents.get(record_id)
        if doc is None or doc.record.type not in PERSON_TYPES:
            # A denied reassignment or transfer target is forbidden, not merely missing.
            raise VaultFailure("forbidden", f"owner must be a known person record: {record_id}")
        return doc

    # -- task views -------------------------------------------------------------

    def task_list(
        self,
        *,
        today: date | None = None,
        owner_id: str | None = None,
        status: str | None = None,
        related_to: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> dict[str, Any]:
        """Group open Tasks by due or review position; counts and IDs come from one snapshot."""
        snapshot = self._snapshot()
        reference = today or self.today()
        groups: dict[str, list[dict[str, Any]]] = {name: [] for name in (
            "overdue", "due_today", "upcoming", "missing_date", "review_due", "review_future"
        )}
        for doc in snapshot.documents.values():
            if not _task_is_open(doc):
                continue
            record = doc.record
            if owner_id and record.owner_id != owner_id:
                continue
            if status and record.status != status:
                continue
            if related_to and not (
                record.primary_parent_id == related_to
                or related_to in record.related_ids
                or doc.id in snapshot.reverse_references.get(related_to, set())
            ):
                continue
            effective = record.due_on if record.status == "todo" else record.review_on
            if date_from and (effective is None or effective < date_from):
                continue
            if date_to and (effective is None or effective > date_to):
                continue
            entry = {
                "record_id": doc.id,
                "title": record.title,
                "owner_id": record.owner_id,
                "status": record.status,
                "due_on": record.due_on,
                "review_on": record.review_on,
                "revision": doc.revision,
            }
            if record.status == "todo":
                if record.due_on is None:
                    group = "missing_date"
                elif record.due_on < reference:
                    group = "overdue"
                elif record.due_on == reference:
                    group = "due_today"
                else:
                    group = "upcoming"
            else:
                group = "review_due" if record.review_on <= reference else "review_future"
            groups[group].append(entry)
        for entries in groups.values():
            # Order by date then stable ID; entries inside a group share the group's date rule.
            entries.sort(key=lambda item: (item["due_on"] or item["review_on"] or date.max, item["record_id"]))
        counts = {name: len(entries) for name, entries in groups.items()}
        return TaskListView.model_validate(
            {
                "contract_version": 1,
                "vault_id": snapshot.vault_id,
                "as_of": reference,
                "time_zone": self.time_zone,
                "groups": groups,
                "counts": counts,
                "total": sum(counts.values()),
            }
        )

    # -- task lifecycle -----------------------------------------------------------

    def _task_update(
        self,
        task_id: str,
        expected_revision: str,
        field_changes: dict[str, Any],
        *,
        operation_id: str,
        actor_id: str,
    ) -> dict[str, Any]:
        snapshot = self._snapshot()
        doc = self._require(snapshot, task_id)
        if doc.record.type != "task":
            raise VaultFailure("invalid_record", f"not a Task: {task_id}")
        current = doc.record.model_dump(mode="json", exclude_none=True)
        if all(current.get(key) == value for key, value in field_changes.items()):
            # Replay of the same intent leaves one canonical result without touching bytes.
            return {"outcome": "already_applied", "record_id": task_id, "revision": doc.revision}
        if doc.record.status == "completed":
            raise VaultFailure("operation_conflict", f"Task is already completed: {task_id}")
        candidate = doc.record.model_dump(mode="json", exclude_none=True)
        candidate.update(field_changes)
        validate_record(candidate)
        result = apply_batch(
            self.vault,
            [
                {
                    "operation": "update",
                    "record_id": task_id,
                    "expected_revision": expected_revision,
                    "field_changes": field_changes,
                }
            ],
            actor_id=actor_id,
            operation_id=operation_id,
            expected_snapshot=snapshot.fingerprint,
        )
        return {"outcome": "succeeded", "affected_records": _affected(result)}

    def complete_task(self, task_id: str, expected_revision: str, *, operation_id: str, actor_id: str) -> dict[str, Any]:
        """An evidenced completion, direct request, or approved decision completes a Task."""
        return self._task_update(
            task_id, expected_revision, {"status": "completed"},
            operation_id=operation_id, actor_id=actor_id,
        )

    def wait_task(self, task_id: str, expected_revision: str, review_on: date, *, operation_id: str, actor_id: str) -> dict[str, Any]:
        """Move a Task to waiting with a review date; prior evidence and links are preserved."""
        return self._task_update(
            task_id, expected_revision, {"status": "waiting", "review_on": review_on.isoformat()},
            operation_id=operation_id, actor_id=actor_id,
        )

    def reschedule_task(self, task_id: str, expected_revision: str, *, due_on: date | None = None,
                        review_on: date | None = None, operation_id: str, actor_id: str) -> dict[str, Any]:
        if due_on is None and review_on is None:
            raise VaultFailure("invalid_record", "reschedule requires due_on or review_on")
        changes: dict[str, Any] = {}
        if due_on is not None:
            changes["due_on"] = due_on.isoformat()
        if review_on is not None:
            changes["review_on"] = review_on.isoformat()
        return self._task_update(task_id, expected_revision, changes, operation_id=operation_id, actor_id=actor_id)

    def reassign_task(self, task_id: str, expected_revision: str, owner_id: str, *, operation_id: str, actor_id: str) -> dict[str, Any]:
        """Hand a Task to another owner. An owner change carries no permission grant."""
        snapshot = self._snapshot()
        self._require_person(snapshot, owner_id)
        return self._task_update(
            task_id, expected_revision, {"owner_id": owner_id},
            operation_id=operation_id, actor_id=actor_id,
        )

    def reuse_or_create_task(self, request: Any, *, actor_id: str) -> dict[str, Any]:
        """Create or reuse one Task for a concrete commitment; ambiguous matches go to review."""
        snapshot = self._snapshot()
        action_key = request.action.strip().casefold()
        candidates = []
        for doc in snapshot.documents.values():
            if not _task_is_open(doc):
                continue
            record = doc.record
            if request.owner_id and record.owner_id != request.owner_id:
                continue
            if request.related_id and not (
                record.primary_parent_id == request.related_id
                or request.related_id in record.related_ids
                or doc.id in snapshot.reverse_references.get(request.related_id, set())
            ):
                continue
            if record.title.strip().casefold() != action_key:
                continue
            candidates.append(doc)
        if len(candidates) > 1:
            return {
                "outcome": "review_required",
                "reason": "ambiguous_reuse",
                "candidates": sorted(doc.id for doc in candidates),
            }
        if candidates:
            doc = candidates[0]
            return {"outcome": "reused", "task_id": doc.id, "revision": doc.revision}
        if request.owner_id:
            owner_id = request.owner_id
        elif request.related_id:
            related = snapshot.documents.get(request.related_id)
            if related is None:
                raise VaultFailure("record_not_found", f"related record not found: {request.related_id}")
            owner_id = related.record.owner_id
        else:
            return {"outcome": "review_required", "reason": "ambiguous_assignment", "candidates": []}
        frontmatter = {
            "schema_version": 1,
            "id": _derived_id("task", request.operation_id),
            "type": "task",
            "title": request.action.strip(),
            "owner_id": owner_id,
            "status": "waiting" if request.review_on and not request.due_on else "todo",
        }
        if request.due_on:
            frontmatter["due_on"] = request.due_on.isoformat()
        if request.review_on:
            frontmatter["review_on"] = request.review_on.isoformat()
        if request.related_id:
            frontmatter["primary_parent_id"] = request.related_id
        if request.evidence_ids:
            frontmatter["evidence_ids"] = sorted(set(request.evidence_ids))
        validate_record(frontmatter)
        result = apply_batch(
            self.vault,
            [{"operation": "create", "frontmatter": frontmatter, "body": ""}],
            actor_id=actor_id,
            operation_id=request.operation_id,
            expected_snapshot=snapshot.fingerprint,
        )
        return {"outcome": "created", "task_id": frontmatter["id"], "affected_records": _affected(result)}

    # -- owner transfer ------------------------------------------------------------

    def preview_transfer(self, owner_from: str, owner_to: str) -> dict[str, Any]:
        """Preview the records and open Tasks included in an owner handover."""
        snapshot = self._snapshot()
        self._require_person(snapshot, owner_to)
        owned = [
            {"record_id": doc.id, "record_type": doc.record.type, "title": doc.record.title, "revision": doc.revision}
            for doc in snapshot.documents.values()
            if doc.record.owner_id == owner_from and doc.record.type != "task"
        ]
        open_tasks = [
            {"record_id": doc.id, "record_type": "task", "title": doc.record.title, "revision": doc.revision}
            for doc in snapshot.documents.values()
            if _task_is_open(doc) and doc.record.owner_id == owner_from
        ]
        owned.sort(key=lambda row: (row["record_type"], row["record_id"]))
        open_tasks.sort(key=lambda row: row["record_id"])
        return {
            "owner_from": owner_from,
            "owner_to": owner_to,
            "records": owned,
            "open_tasks": open_tasks,
            "expected_snapshot": snapshot.fingerprint,
        }

    def apply_transfer(self, request: Any, *, actor_id: str) -> dict[str, Any]:
        """Apply selected owner changes atomically; a record owner change carries no permission grant."""
        snapshot = self._snapshot()
        self._require_person(snapshot, request.owner_to)
        changes = []
        for record_id in sorted(set(request.record_ids)):
            doc = self._require(snapshot, record_id)
            if doc.record.owner_id != request.owner_from:
                raise VaultFailure("forbidden", f"record is not owned by {request.owner_from}: {record_id}")
            changes.append(
                {
                    "operation": "update",
                    "record_id": record_id,
                    "expected_revision": doc.revision,
                    "field_changes": {"owner_id": request.owner_to},
                }
            )
        result = apply_batch(
            self.vault, changes, actor_id=actor_id, operation_id=request.operation_id,
            expected_snapshot=request.expected_snapshot,
        )
        return {"outcome": "succeeded", "affected_records": _affected(result)}

    # -- activity and meeting closeout ----------------------------------------------

    def log_activity(self, request: Any, *, actor_id: str) -> dict[str, Any]:
        """Capture one authorized interaction summary with bundled Task effects."""
        snapshot = self._snapshot()
        for participant_id in request.participant_ids:
            doc = self._require(snapshot, participant_id)
            if doc.record.type != "contact":
                raise VaultFailure("invalid_record", f"participant must be a Contact: {participant_id}")
        for evidence_id in request.evidence_ids:
            self._require(snapshot, evidence_id)
        for related_id in request.related_ids:
            self._require(snapshot, related_id)

        lineage_matches = []
        if request.source_ref:
            lineage_matches = [
                doc for doc in snapshot.documents.values()
                if doc.record.type == "activity" and request.source_ref in doc.record.evidence_ids
            ]
        if len(lineage_matches) > 1:
            return self._stage_uncertain_activity(request, lineage_matches, actor_id=actor_id)
        if lineage_matches:
            doc = lineage_matches[0]
            return {"outcome": "duplicate", "activity_id": doc.id, "revision": doc.revision}

        activity_id = _derived_id("act", request.operation_id)
        if activity_id in snapshot.documents:
            return {"outcome": "duplicate", "activity_id": activity_id}

        frontmatter = self._activity_frontmatter(snapshot, request, activity_id)

        changes: list[dict[str, Any]] = [{"operation": "create", "frontmatter": frontmatter, "body": request.summary}]
        for task_id in sorted(set(request.complete_task_ids)):
            doc = self._require(snapshot, task_id)
            if doc.record.type != "task":
                raise VaultFailure("invalid_record", f"not a Task: {task_id}")
            if doc.record.status == "completed":
                continue  # replay of the same intent leaves the completed Task untouched
            changes.append(
                {
                    "operation": "update",
                    "record_id": task_id,
                    "expected_revision": doc.revision,
                    "field_changes": {"status": "completed"},
                }
            )
        for index, action in enumerate(request.next_actions):
            owner_id = action.owner_id or frontmatter["owner_id"]
            self._require_person(snapshot, owner_id)
            task_frontmatter: dict[str, Any] = {
                "schema_version": 1,
                "id": _derived_id("task", f"{request.operation_id}:{index}"),
                "type": "task",
                "title": action.title,
                "owner_id": owner_id,
                "status": "waiting" if action.review_on and not action.due_on else "todo",
            }
            if action.due_on:
                task_frontmatter["due_on"] = action.due_on.isoformat()
            if action.review_on:
                task_frontmatter["review_on"] = action.review_on.isoformat()
            if frontmatter.get("primary_parent_id"):
                task_frontmatter["primary_parent_id"] = frontmatter["primary_parent_id"]
            validate_record(task_frontmatter)
            changes.append({"operation": "create", "frontmatter": task_frontmatter, "body": ""})

        result = apply_batch(
            self.vault, changes, actor_id=actor_id, operation_id=request.operation_id,
            expected_snapshot=snapshot.fingerprint,
        )
        return {"outcome": "logged", "activity_id": activity_id, "affected_records": _affected(result)}

    def _activity_frontmatter(self, snapshot: Snapshot, request: Any, activity_id: str) -> dict[str, Any]:
        primary_parent = request.related_ids[0] if request.related_ids else None
        frontmatter: dict[str, Any] = {
            "schema_version": 1,
            "id": activity_id,
            "type": "activity",
            "title": _activity_title(request),
            "owner_id": _activity_owner(snapshot, request),
            "activity_kind": request.activity_kind,
            "status": request.status,
            "related_ids": sorted(set(request.related_ids)),
            "evidence_ids": sorted(set(request.evidence_ids)),
        }
        if primary_parent:
            frontmatter["primary_parent_id"] = primary_parent
        if request.occurred_at is not None:
            frontmatter["occurred_at"] = request.occurred_at.isoformat()
        if request.occurred_on is not None:
            frontmatter["occurred_on"] = request.occurred_on.isoformat()
        validate_record(frontmatter)
        return frontmatter

    def _stage_uncertain_activity(self, request: Any, matches: list[Document], *, actor_id: str) -> dict[str, Any]:
        """Uncertain lineage or identity matches are routed to review instead of guessed."""
        snapshot = self._snapshot()
        rationale = (
            f"Uncertain match for source {request.source_ref}: existing Activity candidates "
            + ", ".join(sorted(doc.id for doc in matches))
            + ". The reviewer decides whether this is a distinct occurrence or a duplicate."
        )
        evidence = sorted(set(request.evidence_ids)) or [matches[0].id]
        frontmatter = self._activity_frontmatter(snapshot, request, _derived_id("act", request.operation_id))
        frontmatter["evidence_ids"] = sorted(set(evidence))
        return self.proposals.propose(
            {
                "rationale": rationale,
                "evidence_ids": evidence,
                "suggested_commands": [
                    {"operation": "create_record", "payload": {"record": frontmatter, "body": request.summary}}
                ],
            },
            operation_id=request.operation_id,
            actor_id=actor_id,
            extractor="o01-activity",
        )

    # -- conversion ------------------------------------------------------------------

    def convert_lead(self, request: Any, *, actor_id: str) -> dict[str, Any]:
        """Convert a Lead in one approved operation; replay reuses the linked records."""
        snapshot = self._snapshot()
        lead_doc = self._require(snapshot, request.lead_id)
        if lead_doc.record.type != "lead":
            raise VaultFailure("invalid_record", f"not a Lead: {request.lead_id}")
        lead = lead_doc.record
        if lead.status == "converted":
            return {
                "outcome": "reused",
                "lead_id": lead.id,
                "linked_records": sorted(
                    rid for rid in (lead.contact_id, lead.organization_id) if rid
                ),
            }
        if request.contact_id and lead.contact_id and request.contact_id != lead.contact_id:
            raise VaultFailure("forbidden", "conflicting Contact identity on the Lead")
        if request.organization_id and lead.organization_id and request.organization_id != lead.organization_id:
            raise VaultFailure("forbidden", "conflicting Organization identity on the Lead")
        for evidence_id in request.evidence_ids:
            self._require(snapshot, evidence_id)

        changes: list[dict[str, Any]] = []
        lead_fields: dict[str, Any] = {"status": "converted"}
        contact_id = request.contact_id or lead.contact_id
        organization_id = request.organization_id or lead.organization_id
        if contact_id:
            self._require(snapshot, contact_id)
            lead_fields["contact_id"] = contact_id
        if organization_id:
            self._require(snapshot, organization_id)
            lead_fields["organization_id"] = organization_id
        if request.evidence_ids:
            lead_fields["evidence_ids"] = sorted(set(lead.evidence_ids) | set(request.evidence_ids))
        changes.append(
            {
                "operation": "update",
                "record_id": lead.id,
                "expected_revision": lead_doc.revision,
                "field_changes": lead_fields,
            }
        )

        if request.mode == "relationship":
            result = apply_batch(
                self.vault, changes, actor_id=actor_id, operation_id=request.operation_id,
                expected_snapshot=snapshot.fingerprint,
            )
            return {"outcome": "converted", "mode": "relationship", "lead_id": lead.id,
                    "affected_records": _affected(result)}

        account_id: str | None = None
        if organization_id:
            accounts = [
                doc for doc in snapshot.documents.values()
                if doc.record.type == "account" and doc.record.organization_id == organization_id
            ]
            if len(accounts) > 1:
                raise VaultFailure("invalid_record", "conflicting Accounts for the Organization")
            if accounts:
                account_id = accounts[0].id
            else:
                account_id = _derived_id("acct", request.operation_id)
                changes.append(
                    {
                        "operation": "create",
                        "frontmatter": {
                            "schema_version": 1,
                            "id": account_id,
                            "type": "account",
                            "title": request.account_title,
                            "owner_id": lead.owner_id,
                            "organization_id": organization_id,
                        },
                        "body": "",
                    }
                )
        opportunity_id = _derived_id("opp", request.operation_id)
        opportunity_fields: dict[str, Any] = {
            "schema_version": 1,
            "id": opportunity_id,
            "type": "opportunity",
            "title": lead.title,
            "owner_id": lead.owner_id,
            "stage": "discovery",
            "related_ids": [lead.id],
            "evidence_ids": sorted(set(request.evidence_ids)),
        }
        if organization_id:
            opportunity_fields["organization_id"] = organization_id
        if account_id:
            opportunity_fields["account_id"] = account_id
        if contact_id:
            opportunity_fields["contact_id"] = contact_id
        validate_record(opportunity_fields)
        changes.append({"operation": "create", "frontmatter": opportunity_fields, "body": ""})

        # Link relevant open Tasks to the new pursuit.
        for doc in snapshot.documents.values():
            if not _task_is_open(doc):
                continue
            record = doc.record
            if record.primary_parent_id == lead.id or lead.id in record.related_ids:
                if opportunity_id not in record.related_ids:
                    changes.append(
                        {
                            "operation": "update",
                            "record_id": doc.id,
                            "expected_revision": doc.revision,
                            "field_changes": {"related_ids": sorted(set(record.related_ids) | {opportunity_id})},
                        }
                    )

        result = apply_batch(
            self.vault, changes, actor_id=actor_id, operation_id=request.operation_id,
            expected_snapshot=snapshot.fingerprint,
        )
        return {
            "outcome": "converted",
            "mode": "commercial",
            "lead_id": lead.id,
            "opportunity_id": opportunity_id,
            "account_id": account_id,
            "affected_records": _affected(result),
        }

    # -- opportunity lifecycle (material changes stage through I05) --------------------

    def _open_opportunity(self, snapshot: Snapshot, opportunity_id: str) -> Document:
        doc = self._require(snapshot, opportunity_id)
        if doc.record.type != "opportunity":
            raise VaultFailure("invalid_record", f"not an Opportunity: {opportunity_id}")
        if doc.record.stage in {"closed-won", "closed-lost"}:
            raise VaultFailure("operation_conflict", f"Opportunity is closed: {opportunity_id}")
        return doc

    def _verify_evidence(self, snapshot: Snapshot, evidence_ids: list[str]) -> list[str]:
        unique = sorted(set(evidence_ids))
        if not unique:
            raise VaultFailure("invalid_record", "a staged change requires evidence")
        for evidence_id in unique:
            self._require(snapshot, evidence_id)
        return unique

    def stage_opportunity(self, opportunity_id: str, target_stage: str, reason: str,
                          evidence_ids: list[str], *, operation_id: str, actor_id: str) -> dict[str, Any]:
        snapshot = self._snapshot()
        doc = self._open_opportunity(snapshot, opportunity_id)
        if target_stage == doc.record.stage:
            raise VaultFailure("operation_conflict", "Opportunity is already at that stage")
        evidence = self._verify_evidence(snapshot, evidence_ids)
        return self.proposals.propose(
            {
                "rationale": f"Stage transition to {target_stage}: {reason}",
                "evidence_ids": evidence,
                "suggested_commands": [
                    {
                        "operation": "update_record",
                        "payload": {
                            "record_id": opportunity_id,
                            "expected_revision": doc.revision,
                            "field_changes": {"stage": target_stage},
                        },
                    }
                ],
            },
            operation_id=operation_id,
            actor_id=actor_id,
            extractor="o01-opportunity",
        )

    def pause_opportunity(self, opportunity_id: str, review_on: date, reason: str,
                          evidence_ids: list[str], *, operation_id: str, actor_id: str) -> dict[str, Any]:
        """Pausing needs a named owner and a waiting Task with a review date where follow-up remains."""
        snapshot = self._snapshot()
        doc = self._open_opportunity(snapshot, opportunity_id)
        owner_id = doc.record.owner_id
        self._require_person(snapshot, owner_id)
        evidence = self._verify_evidence(snapshot, evidence_ids)
        task_id = _derived_id("task", operation_id)
        return self.proposals.propose(
            {
                "rationale": f"Pause with follow-up review on {review_on.isoformat()}: {reason}",
                "evidence_ids": evidence,
                "suggested_commands": [
                    {
                        "operation": "update_record",
                        "payload": {
                            "record_id": opportunity_id,
                            "expected_revision": doc.revision,
                            "field_changes": {"stage": "paused"},
                        },
                    },
                    {
                        "operation": "create_record",
                        "payload": {
                            "record": {
                                "schema_version": 1,
                                "id": task_id,
                                "type": "task",
                                "title": f"Review paused pursuit: {doc.record.title}",
                                "owner_id": owner_id,
                                "status": "waiting",
                                "review_on": review_on.isoformat(),
                                "primary_parent_id": opportunity_id,
                                "evidence_ids": evidence,
                            },
                            "body": "",
                        },
                    },
                ],
            },
            operation_id=operation_id,
            actor_id=actor_id,
            extractor="o01-opportunity",
        )

    def close_opportunity(self, request: Any, *, actor_id: str) -> dict[str, Any]:
        """Record the close decision, known rationale, and remaining obligations."""
        snapshot = self._snapshot()
        doc = self._open_opportunity(snapshot, request.opportunity_id)
        evidence = self._verify_evidence(snapshot, request.evidence_ids)
        target = "closed-won" if request.outcome == "won" else "closed-lost"
        commands: list[dict[str, Any]] = [
            {
                "operation": "update_record",
                "payload": {
                    "record_id": request.opportunity_id,
                    "expected_revision": doc.revision,
                    "field_changes": {"stage": target, "related_ids": sorted(set(doc.record.related_ids) | set(request.evidence_ids))},
                },
            }
        ]
        for index, obligation in enumerate(request.obligations):
            owner_id = obligation.owner_id or doc.record.owner_id
            self._require_person(snapshot, owner_id)
            task_fields: dict[str, Any] = {
                "schema_version": 1,
                "id": _derived_id("task", f"{request.operation_id}:obligation:{index}"),
                "type": "task",
                "title": obligation.title,
                "owner_id": owner_id,
                "status": "waiting" if obligation.review_on and not obligation.due_on else "todo",
                "primary_parent_id": request.opportunity_id,
                "evidence_ids": evidence,
            }
            if obligation.due_on:
                task_fields["due_on"] = obligation.due_on.isoformat()
            if obligation.review_on:
                task_fields["review_on"] = obligation.review_on.isoformat()
            validate_record(task_fields)
            commands.append({"operation": "create_record", "payload": {"record": task_fields, "body": ""}})
        reason = request.reason
        if request.outcome == "lost" and request.revisit_on:
            reason = f"{reason} (revisit {request.revisit_on.isoformat()})"
        return self.proposals.propose(
            {"rationale": f"Close {request.outcome}: {reason}", "evidence_ids": evidence,
             "suggested_commands": commands},
            operation_id=request.operation_id,
            actor_id=actor_id,
            extractor="o01-opportunity",
        )

    def reopen_opportunity(self, opportunity_id: str, reason: str, evidence_ids: list[str],
                           target_stage: str = "discovery", *, operation_id: str, actor_id: str) -> dict[str, Any]:
        """Reopening a closed record requires a reason and a fresh review."""
        snapshot = self._snapshot()
        doc = self._require(snapshot, opportunity_id)
        if doc.record.type != "opportunity":
            raise VaultFailure("invalid_record", f"not an Opportunity: {opportunity_id}")
        if doc.record.stage not in {"closed-won", "closed-lost"}:
            raise VaultFailure("operation_conflict", "Opportunity is not closed")
        evidence = self._verify_evidence(snapshot, evidence_ids)
        return self.proposals.propose(
            {"rationale": f"Reopen with reason: {reason}", "evidence_ids": evidence,
             "suggested_commands": [
                 {"operation": "update_record",
                  "payload": {"record_id": opportunity_id, "expected_revision": doc.revision,
                              "field_changes": {"stage": target_stage}}}
             ]},
            operation_id=operation_id,
            actor_id=actor_id,
            extractor="o01-opportunity",
        )

    # -- pipeline exceptions -----------------------------------------------------------

    def pipeline_exceptions(self, *, today: date | None = None, stale_after_days: int = 30,
                            owner_id: str | None = None) -> dict[str, Any]:
        """Derive current-state exceptions from typed fields; recurring metrics belong to X07."""
        snapshot = self._snapshot()
        reference = today or self.today()
        by_owner: dict[str, list[dict[str, Any]]] = {}
        unknown: list[dict[str, Any]] = []

        def add(entry: dict[str, Any]) -> None:
            if owner_id and entry["owner_id"] != owner_id:
                return
            by_owner.setdefault(entry["owner_id"], []).append(entry)

        for doc in snapshot.documents.values():
            record = doc.record
            if _task_is_open(doc) and record.status == "todo" and record.due_on and record.due_on < reference:
                add({"record_id": doc.id, "record_type": "task", "title": record.title,
                     "owner_id": record.owner_id, "kind": "overdue_commitment",
                     "detail": f"overdue since {record.due_on.isoformat()}",
                     "citations": sorted(set(record.evidence_ids))})
        for doc in snapshot.documents.values():
            record = doc.record
            if record.type in {"lead", "opportunity"} and record.owner_id not in snapshot.documents:
                add({"record_id": doc.id, "record_type": record.type, "title": record.title,
                     "owner_id": record.owner_id, "kind": "missing_owner",
                     "detail": f"owner {record.owner_id} does not resolve to a record",
                     "citations": sorted(set(record.evidence_ids))})
        for doc in snapshot.documents.values():
            record = doc.record
            if record.type != "opportunity" or record.stage not in PIPELINE_STAGES:
                continue
            linked_tasks = [
                other for other in snapshot.documents.values()
                if _task_is_open(other)
                and (other.record.primary_parent_id == doc.id or doc.id in other.record.related_ids)
            ]
            if not linked_tasks:
                add({"record_id": doc.id, "record_type": "opportunity", "title": record.title,
                     "owner_id": record.owner_id, "kind": "missing_next_action",
                     "detail": "no open Task is linked to this pursuit",
                     "citations": sorted(set(record.evidence_ids))})
            activities = [
                other for other in snapshot.documents.values()
                if other.record.type == "activity" and other.record.status == "completed"
                and (other.record.primary_parent_id == doc.id or doc.id in other.record.related_ids
                     or doc.id in other.record.evidence_ids)
            ]
            if not activities:
                unknown.append({"record_id": doc.id, "record_type": "opportunity", "title": record.title,
                                "owner_id": record.owner_id,
                                "detail": "no verified interaction coverage; freshness unknown"})
                continue
            latest = max(
                (a.record.occurred_on or (a.record.occurred_at.date() if a.record.occurred_at else None)
                 for a in activities),
                default=None,
            )
            if latest is None:
                unknown.append({"record_id": doc.id, "record_type": "opportunity", "title": record.title,
                                "owner_id": record.owner_id,
                                "detail": "interaction dates are missing; freshness unknown"})
            elif (reference - latest).days > stale_after_days:
                add({"record_id": doc.id, "record_type": "opportunity", "title": record.title,
                     "owner_id": record.owner_id, "kind": "stale_interaction",
                     "detail": f"last verified interaction {latest.isoformat()} exceeds the {stale_after_days}-day cutoff",
                     "citations": sorted(set(record.evidence_ids))})

        for entries in by_owner.values():
            entries.sort(key=lambda item: (item["kind"], item["record_id"]))
        return PipelineExceptionView.model_validate(
            {
                "contract_version": 1,
                "vault_id": snapshot.vault_id,
                "as_of": reference,
                "stale_after_days": stale_after_days,
                "by_owner": by_owner,
                "unknown_coverage": unknown,
                "total": sum(len(entries) for entries in by_owner.values()),
            }
        )


def _affected(result: Any) -> list[dict[str, str]]:
    return [
        {"record_id": item.record_id, "revision": item.revision}
        if hasattr(item, "record_id")
        else {"record_id": item["record_id"], "revision": item["revision"]}
        for item in result.affected_records
    ]


def _activity_title(request: Any) -> str:
    kind = request.activity_kind.replace("_", " ").strip().capitalize()
    return f"{kind} {request.occurred_on.isoformat() if request.occurred_on else 'recorded'}"


def _activity_owner(snapshot: Snapshot, request: Any) -> str:
    for participant_id in request.participant_ids:
        doc = snapshot.documents.get(participant_id)
        if doc is not None:
            return doc.record.owner_id
    for related_id in request.related_ids:
        doc = snapshot.documents.get(related_id)
        if doc is not None:
            return doc.record.owner_id
    raise VaultFailure("invalid_record", "Activity needs a participant or related record to resolve its owner")