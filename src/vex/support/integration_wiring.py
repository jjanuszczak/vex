"""Thin wiring adapters: connect the CS04/CS05 injected protocols to the real CS02/CS03 services.

CS04 and CS05 were built against injected protocols while CS02/CS03 were in parallel
worktrees. These adapters translate shapes and delegate every rule to the owning
service; they add no new case, clock, or authorization rules.

Documented mapping decisions (no governed contract field changes):

- Hosted case operation names (``case_assign`` ...) map to CS02 operations
  (``assign`` ...). Hosted payload aliases follow the documented shapes:
  ``reason`` feeds ``resolution_reason_code``/``close_reason``/``supervisor_reason``
  per operation family.
- CS04 direction ``received`` maps to CS02 ``inbound``: inbound interactions carry an
  internal-audience summary and no customer-contact event (CS02 rule), so receipt-only
  auto-replies never become first-response events. Outbound contacts keep their
  customer-audience summary and event kind.
- CS04 reopen is driven by a verified inbound reply, so it uses basis ``verified_reply``.
- Payload-only intake fields with no CS02 request field are dropped: ``captured_at``
  (CS02 stores receipt time on the case), ``primary_source_id`` (rides in ``evidence_ids``
  and the new :class:`CaseOpenRequest` field), ``evidence_confirmed_by_reviewer``
  (tracked by CS04 review state), and the escalation ``note`` (CS02 renders its own
  External work body).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import ValidationError

from vex.hosted.case_queue import CaseClockEvaluation
from vex.support.case_contract import validate_case_operation
from vex.support.case_operations import CaseOperationsService
from vex.support.intake.case_ops import CaseCommandRequest, CaseCommandResult
from vex.support.service_levels import (
    PolicyStore,
    evaluate_case,
    policy_store_path,
    resolve_binding,
)
from vex.vault import VaultFailure, load_snapshot

# CS03 clock state -> CS05 queue state vocabulary.
_CLOCK_STATE_MAP = {
    "completed": "on_track",
    "on_track": "on_track",
    "warning": "warning",
    "breached": "breached",
    "paused": "paused",
    "pending": "unknown",
    "unknown_coverage": "unknown",
}


class HostedCaseOperations:
    """CS05 ``CaseOperations.submit`` boundary over the real CS02 operations service.

    Returns the documented hosted shape: ``outcome`` in {pending, accepted, rejected}
    with optional ``affected_records``, ``error_code``, ``error_message`` and
    ``reload_hint``. CS02 failures surface as safe rejections; prior state stays intact.
    """

    # Hosted operation name -> CS02 operation name.
    _OPERATIONS = {
        "case_open": "open",
        "case_assign": "assign",
        "case_classify": "classify",
        "case_contact": "log_contact",
        "case_wait": "wait",
        "case_resume": "resume",
        "case_link_external": "link_external",
        "case_restoration": "record_restoration",
        "case_resolve": "resolve",
        "case_resolve_without_notification": "resolve",
        "case_close": "close",
        "case_close_with_exception": "close",
        "case_reopen": "reopen",
        "case_amend": "amend",
        "case_priority_override": "classify",
        "case_cross_account_correction": "amend",
    }

    def __init__(self, service: CaseOperationsService) -> None:
        self._service = service

    def submit(self, submission: dict[str, Any], *, actor_id: str) -> dict[str, Any]:
        operation = submission.get("operation")
        target = self._OPERATIONS.get(operation or "")
        payload = dict(submission.get("payload") or {})
        if target is None:
            return {"outcome": "rejected", "error_code": "unsupported_operation",
                    "error_message": f"unknown hosted case operation: {operation}"}
        self._shape_payload(target, payload)
        data = {
            "contract_version": 1,
            "operation": target,
            "operation_id": submission.get("operation_id"),
            **payload,
        }
        if target == "open":
            # The hosted transport gate requires expected_revision on every payload;
            # opening has no prior revision to check.
            data.pop("expected_revision", None)
        try:
            request = validate_case_operation(data)
        except ValidationError as exc:
            return {"outcome": "rejected", "error_code": "invalid_record",
                    "error_message": str(exc),
                    "reload_hint": "reload the vault and resubmit a valid payload"}
        try:
            result = self._service.execute(request, actor_id=actor_id)
        except VaultFailure as exc:
            return {"outcome": "rejected", "error_code": exc.code,
                    "error_message": str(exc),
                    "reload_hint": "reload the vault and resubmit"}
        return self._hosted_result(result)

    def _shape_payload(self, target: str, payload: dict[str, Any]) -> None:
        """Apply the documented per-family payload aliases; drop transport-only keys."""
        payload.pop("supervisor_required", None)
        reason = payload.get("reason")
        if reason is None or target == "amend":
            # "reason" is a native amend field; other families alias it below.
            return
        if target == "resolve":
            payload.pop("reason")
            payload.setdefault("resolution_reason_code", reason)
            payload.setdefault("outcome_summary", reason)
        elif target == "close":
            payload.pop("reason")
            payload.setdefault("close_reason", reason)
        elif target == "classify":
            payload.pop("reason")
            payload.setdefault("supervisor_reason", reason)

    @staticmethod
    def _hosted_result(result: dict[str, Any]) -> dict[str, Any]:
        outcome = result.get("outcome")
        if outcome == "accepted":
            return {"outcome": "accepted",
                    "affected_records": result.get("affected_records", [])}
        if outcome in {"pending", "review_required"}:
            return {"outcome": "pending",
                    "error_message": result.get("reason") or "staged for review"}
        return {"outcome": "rejected",
                "error_code": result.get("code", "forbidden"),
                "error_message": result.get("message", "case operation denied"),
                "reload_hint": "reload the vault and resubmit"}


class IntakeCaseOperations:
    """CS04 ``CaseOperations`` protocol over the real CS02 operations service.

    CS04 calls ``getattr(case_operations, command)`` with a :class:`CaseCommandRequest`;
    each method translates the documented payload shape into a CS02 typed request and
    maps the CS02 outcome back onto the CS04 outcome vocabulary. Unexpected failures
    propagate as :class:`VaultFailure` so CS04's existing mapping applies.
    """

    _STALE_CODES = {"stale_revision", "stale_snapshot", "recovery_required"}

    def __init__(self, service: CaseOperationsService) -> None:
        self._service = service

    # -- commands CS04 consumes ---------------------------------------------

    def new(self, request: CaseCommandRequest) -> CaseCommandResult:
        payload = request.payload
        evidence = sorted(set(payload.get("evidence_ids", [])))
        primary = payload.get("primary_source_id")
        if primary and primary not in evidence:
            evidence.append(primary)
        data = {
            "contract_version": 1, "operation": "open",
            "operation_id": request.operation_id,
            "account_id": payload.get("account_id"),
            "queue_key": payload.get("queue_key"),
            "title": payload.get("title"),
            "received_at": payload.get("received_at"),
            "received_at_provenance": payload.get("received_at_provenance"),
            "intake_channel": payload.get("intake_channel"),
            "reporter_contact_id": payload.get("reporter_contact_id"),
            "reporter_role": payload.get("reporter_role"),
            "reporter_authority": payload.get("reporter_authority", "unknown"),
            "classification": payload.get("classification"),
            "severity": payload.get("severity"),
            "priority": payload.get("priority"),
            "impact_extent": payload.get("impact_extent", "unknown"),
            "workaround_available": payload.get("workaround_available", "unknown"),
            "urgency": payload.get("urgency", "unknown"),
            "evidence_ids": evidence,
            "incident_handoff_ref": payload.get("incident_handoff_ref"),
            "incident_responder_id": payload.get("incident_responder_id"),
        }
        if primary:
            data["primary_source_id"] = primary
        result = self._execute(data, request.actor_id)
        if result.get("outcome") != "accepted":
            return self._mapped(result, request)
        escalation = payload.get("escalation")
        if escalation:
            # The escalation link rides the same apply: CS02 renders its own body.
            link = escalation.get("link") or {}
            revisions = [item.get("revision") for item in result.get("affected_records", [])
                         if item.get("record_id") == result.get("case_id")]
            escalation_result = self._service.execute(
                _validated({
                    "contract_version": 1, "operation": "link_external",
                    "operation_id": f"{request.operation_id}-escalation",
                    "case_id": result.get("case_id"),
                    "expected_revision": revisions[-1] if revisions else None,
                    "namespace": link.get("namespace"),
                    "kind": link.get("kind"),
                    "external_id": link.get("external_id"),
                }),
                actor_id=request.actor_id,
            )
            result["escalation_outcome"] = escalation_result.get("outcome")
        return self._mapped(result, request)

    def log_contact(self, request: CaseCommandRequest) -> CaseCommandResult:
        payload = request.payload
        direction = "inbound" if payload.get("direction") == "received" else payload.get("direction")
        evidence = sorted(set(payload.get("evidence_ids", [])))
        artifact = payload.get("source_artifact_id")
        if artifact and artifact not in evidence:
            evidence.append(artifact)
        summary = payload.get("summary", "")
        data: dict[str, Any] = {
            "contract_version": 1, "operation": "log_contact",
            "operation_id": request.operation_id,
            "case_id": payload.get("case_id"),
            "expected_revision": request.expected_revision,
            "occurred_at": payload.get("occurred_at"),
            "direction": direction,
            "evidence_ids": evidence,
        }
        if direction == "inbound":
            # CS02 rule: inbound carries an internal-audience summary and no
            # customer-contact event; receipt-only kinds never count as first response.
            data["audience"] = "internal"
            data["summary_internal"] = summary
        else:
            data["audience"] = "customer"
            data["event_kind"] = payload.get("event_kind")
            data["summary_customer"] = summary
            data["recipient_role"] = payload.get("recipient_role")
            data["recipient_verified"] = bool(payload.get("recipient_verified"))
            if payload.get("covers"):
                data["covers"] = payload["covers"]
        return self._mapped(self._execute(data, request.actor_id), request)

    def link_external_work(self, request: CaseCommandRequest) -> CaseCommandResult:
        payload = request.payload
        link = payload.get("link") or {}
        expected = request.expected_revision
        if expected is None:
            # CS02 ordering applies this after an earlier command in the same apply.
            snapshot = load_snapshot(self._service.vault)
            case = snapshot.documents.get(payload.get("case_id") or "")
            expected = case.revision if case is not None else None
        data = {
            "contract_version": 1, "operation": "link_external",
            "operation_id": request.operation_id,
            "case_id": payload.get("case_id"),
            "expected_revision": expected,
            "namespace": link.get("namespace"),
            "kind": link.get("kind"),
            "external_id": link.get("external_id"),
            "disposition": payload.get("disposition"),
            "customer_update_evidence": payload.get("customer_update_evidence", []),
            "approved_exception": payload.get("approved_exception"),
            "product_team_disposition": payload.get("product_team_disposition"),
            "delivery_commitment": payload.get("delivery_commitment"),
            "delivery_commitment_approved": bool(payload.get("delivery_commitment_approved")),
        }
        return self._mapped(self._execute(data, request.actor_id), request)

    def reopen(self, request: CaseCommandRequest) -> CaseCommandResult:
        payload = request.payload
        data = {
            "contract_version": 1, "operation": "reopen",
            "operation_id": request.operation_id,
            "case_id": payload.get("case_id"),
            "expected_revision": request.expected_revision,
            "occurred_at": payload.get("occurred_at"),
            # Intake reopen is driven by a verified inbound reply on a resolved case.
            "basis": "verified_reply",
            "reason": payload.get("reason", "Verified inbound reply."),
            "evidence_ids": payload.get("evidence_ids", []),
        }
        return self._mapped(self._execute(data, request.actor_id), request)

    def resolve(self, request: CaseCommandRequest) -> CaseCommandResult:
        payload = request.payload
        data = {
            "contract_version": 1, "operation": "resolve",
            "operation_id": request.operation_id,
            "case_id": payload.get("case_id"),
            "expected_revision": request.expected_revision,
            "occurred_at": payload.get("occurred_at"),
            "resolution_reason_code": payload.get("reason_code"),
            "outcome_summary": payload.get("outcome_summary"),
            "customer_notified_event_id": payload.get("customer_notified_event_id"),
            "supervisor_exception": payload.get("supervisor_exception"),
            "duplicate_of_case_id": payload.get("duplicate_of_case_id"),
        }
        return self._mapped(self._execute(data, request.actor_id), request)

    # -- remaining protocol surface (CS04 does not consume these today) ------

    def get(self, request: CaseCommandRequest) -> CaseCommandResult:
        result = self._service.get_case(request.payload["case_id"])
        return CaseCommandResult(outcome="accepted", receipt=result)

    def list_cases(self, request: CaseCommandRequest) -> CaseCommandResult:
        result = self._service.list_cases(**{
            key: request.payload.get(key)
            for key in ("status", "queue_key", "assignee_id", "account_id")
        })
        return CaseCommandResult(outcome="accepted", receipt=result)

    def assign(self, request: CaseCommandRequest) -> CaseCommandResult:
        return self._mapped(self._execute({
            "contract_version": 1, "operation": "assign",
            "operation_id": request.operation_id,
            "case_id": request.payload.get("case_id"),
            "expected_revision": request.expected_revision,
            "occurred_at": request.payload.get("occurred_at"),
            "assignee_id": request.payload.get("assignee_id"),
        }, request.actor_id), request)

    def classify(self, request: CaseCommandRequest) -> CaseCommandResult:
        return self._mapped(self._execute({
            "contract_version": 1, "operation": "classify",
            "operation_id": request.operation_id,
            "case_id": request.payload.get("case_id"),
            "expected_revision": request.expected_revision,
            "occurred_at": request.payload.get("occurred_at"),
            "classification": request.payload.get("classification"),
            "severity": request.payload.get("severity"),
            "priority": request.payload.get("priority"),
            "supervisor_id": request.payload.get("supervisor_id"),
            "supervisor_reason": request.payload.get("supervisor_reason"),
        }, request.actor_id), request)

    def wait(self, request: CaseCommandRequest) -> CaseCommandResult:
        return self._mapped(self._execute({
            "contract_version": 1, "operation": "wait",
            "operation_id": request.operation_id,
            "case_id": request.payload.get("case_id"),
            "expected_revision": request.expected_revision,
            "occurred_at": request.payload.get("occurred_at"),
            "waiting_state": request.payload.get("waiting_state"),
            "waiting_reason": request.payload.get("waiting_reason"),
            "next_review_at": request.payload.get("next_review_at"),
        }, request.actor_id), request)

    def resume(self, request: CaseCommandRequest) -> CaseCommandResult:
        return self._mapped(self._execute({
            "contract_version": 1, "operation": "resume",
            "operation_id": request.operation_id,
            "case_id": request.payload.get("case_id"),
            "expected_revision": request.expected_revision,
            "occurred_at": request.payload.get("occurred_at"),
            "reason": request.payload.get("reason"),
        }, request.actor_id), request)

    def record_restoration(self, request: CaseCommandRequest) -> CaseCommandResult:
        return self._mapped(self._execute({
            "contract_version": 1, "operation": "record_restoration",
            "operation_id": request.operation_id,
            "case_id": request.payload.get("case_id"),
            "expected_revision": request.expected_revision,
            "occurred_at": request.payload.get("occurred_at"),
            "reason": request.payload.get("reason"),
        }, request.actor_id), request)

    def close(self, request: CaseCommandRequest) -> CaseCommandResult:
        return self._mapped(self._execute({
            "contract_version": 1, "operation": "close",
            "operation_id": request.operation_id,
            "case_id": request.payload.get("case_id"),
            "expected_revision": request.expected_revision,
            "occurred_at": request.payload.get("occurred_at"),
            "confirmation_evidence": request.payload.get("confirmation_evidence", []),
            "close_reason": request.payload.get("close_reason"),
            "supervisor_id": request.payload.get("supervisor_id"),
        }, request.actor_id), request)

    # -- shared helpers ------------------------------------------------------

    def _execute(self, data: dict[str, Any], actor_id: str) -> dict[str, Any]:
        request = _validated(data)
        return self._service.execute(request, actor_id=actor_id)

    def _mapped(self, result: dict[str, Any], request: CaseCommandRequest) -> CaseCommandResult:
        outcome = result.get("outcome")
        case_id = result.get("case_id") or request.payload.get("case_id")
        revisions = [item.get("revision") for item in result.get("affected_records", [])
                     if item.get("revision")]
        if outcome == "accepted":
            return CaseCommandResult(outcome="accepted", case_id=case_id,
                                     revision=revisions[-1] if revisions else None,
                                     receipt=result)
        if outcome in {"pending", "review_required"}:
            return CaseCommandResult(outcome="pending", case_id=case_id, receipt=result)
        code = result.get("code", "")
        if code in self._STALE_CODES:
            mapped = "stale"
        elif code == "operation_conflict":
            mapped = "conflict"
        elif code == "forbidden":
            mapped = "denied"
        else:
            mapped = "invalid"
        return CaseCommandResult(outcome=mapped, case_id=case_id, receipt=result)


class ServiceLevelsClockEvaluator:
    """CS05 ``ServiceClockEvaluator`` boundary over the real CS03 evaluator.

    Reads the vault-local policy store (``.vex-local/service-levels``), resolves the
    binding at the supplied instant, and evaluates the case with CS03's pure
    ``evaluate_case``. Returns None when the case has no bound policy, matching the
    protocol's documented shape.
    """

    def __init__(self, vault: Any, store: PolicyStore | None = None) -> None:
        self._vault = vault
        self._store = store if store is not None else PolicyStore(policy_store_path(vault))

    def evaluate(self, case_id: str, evaluation_instant: datetime) -> CaseClockEvaluation | None:
        snapshot = load_snapshot(self._vault)
        doc = snapshot.documents.get(case_id)
        if doc is None or doc.record.type != "case":
            return None
        case = doc.record
        events = sorted(
            (document.record for document in snapshot.documents.values()
             if document.record.type == "case_event"
             and document.record.case_id == case_id),
            key=lambda record: record.sequence,
        )
        binding = resolve_binding(case, self._store, bound_at=evaluation_instant)
        if binding.state != "bound":
            return None
        policy = self._store.get_policy(binding.policy_id, binding.policy_version)
        result = evaluate_case(case, events, binding, policy,
                               evaluated_at=evaluation_instant)
        clock = result["clocks"]["first_response"]
        state = _CLOCK_STATE_MAP.get(clock["state"], "unknown")
        due_at = clock["due_at"]
        return CaseClockEvaluation(
            policy_source=f"{binding.policy_id}@v{binding.policy_version}",
            clock="first_response",
            due_at=datetime.fromisoformat(due_at) if due_at else None,
            remaining_seconds=clock["remaining_seconds"],
            state=state,
            evaluated_at=evaluation_instant,
            evidence_ids=list(clock["evidence_ids"]),
            coverage="known" if clock["state"] not in {"pending", "unknown_coverage"}
            else "unknown",
        )


def _validated(data: dict[str, Any]):
    try:
        return validate_case_operation(data)
    except ValidationError as exc:
        raise VaultFailure("invalid_record", str(exc)) from exc


__all__ = [
    "HostedCaseOperations",
    "IntakeCaseOperations",
    "ServiceLevelsClockEvaluator",
]