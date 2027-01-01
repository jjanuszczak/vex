"""CS07 reminder rules and delivery: due-soon/breached reminders to authorized operators.

A reminder is scheduled work, never a page: critical paging stays with the staffed
incident process. Each candidate is reduced to a stable action key built from the case,
the milestone cycle, the rule version, and the threshold, so retries, restarts, and
concurrent workers deduplicate through the durable store. Delivery previews recipients
and the approved payload first, re-confirms the recipient grant and the current case
revision before sending, uses bounded retries with backoff, and relies on destination
idempotency where available. An uncertain delivery to a destination without
deduplication is held for operator reconciliation before resending. Missed jobs are
visible and the manual fallback is recorded, not sent.

Clock results come from CS03 through the injected :class:`ClockBoundary`; case reads
and revisions come from CS02 through the injected :class:`CaseBoundary`. Defaults wire
the real services; tests inject fakes or the real boundaries over a fixture vault.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any, Protocol

from vex.support.case_operations import CaseOperationsService
from vex.support.service_levels import PolicyStore, evaluate_case, resolve_binding
from vex.vault import Vault, VaultFailure, load_snapshot

from .contracts import AutomationError, ReminderRule
from .rules import RuleAdministration
from .store import (
    DEFAULT_MAX_ATTEMPTS,
    RECONCILABLE_STATUSES,
    RETRY_BASE_SECONDS,
    RETRY_MAX_SECONDS,
    AutomationStore,
)


# --- injected boundaries --------------------------------------------------------

class ClockBoundary(Protocol):
    """One case's clock result for one measure at one instant, or None without coverage."""

    def clock_result(self, case_id: str, measure: str, evaluated_at: datetime) -> dict | None: ...


class CaseBoundary(Protocol):
    """Case reads over CS02: listing with revisions, fresh revision, external links."""

    def list_cases(self) -> list[dict[str, Any]]: ...

    def revision(self, case_id: str) -> str | None: ...

    def case_links(self, case_id: str) -> list[dict[str, Any]]: ...


class VaultCaseBoundary:
    """Default case boundary over the real CS02 operations service."""

    def __init__(self, vault: Vault, service: CaseOperationsService | None = None):
        self.vault = vault
        self.service = service or CaseOperationsService(vault)

    def list_cases(self) -> list[dict[str, Any]]:
        return self.service.list_cases()["cases"]

    def revision(self, case_id: str) -> str | None:
        try:
            return self.service.get_case(case_id)["revision"]
        except VaultFailure:
            return None

    def case_links(self, case_id: str) -> list[dict[str, Any]]:
        snapshot = load_snapshot(self.vault)
        doc = snapshot.documents.get(case_id)
        if doc is None or doc.record.type != "case":
            return []
        return [link.model_dump(mode="json") for link in doc.record.external_links]


class VaultClockBoundary:
    """Default clock boundary over the real CS03 evaluator with a pinned policy store."""

    def __init__(self, vault: Vault, store: PolicyStore):
        self.vault = vault
        self.store = store

    def clock_result(self, case_id: str, measure: str, evaluated_at: datetime) -> dict | None:
        snapshot = load_snapshot(self.vault)
        doc = snapshot.documents.get(case_id)
        if doc is None or doc.record.type != "case":
            return None
        events = sorted(
            (document.record for document in snapshot.documents.values()
             if document.record.type == "case_event"
             and document.record.case_id == case_id),
            key=lambda record: record.sequence,
        )
        binding = resolve_binding(doc.record, self.store, bound_at=evaluated_at)
        policy = None
        if binding.policy_id is not None and binding.policy_version is not None:
            policy = self.store.get_policy(binding.policy_id, binding.policy_version)
        result = evaluate_case(doc.record, events, binding, policy, evaluated_at=evaluated_at)
        return result["clocks"].get(measure)


# --- delivery transport ----------------------------------------------------------

class DeliveryError(Exception):
    """Sanitized delivery failure with a stable machine readable code."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message or code}")
        self.code = code


class RetryableDeliveryError(DeliveryError):
    """Transient failure; retry with the same idempotency key is safe."""


class UncertainDeliveryError(DeliveryError):
    """The outcome is unknown; resend safety depends on destination deduplication."""


class PermanentDeliveryError(DeliveryError):
    """The destination rejected the delivery; operator reconciliation is required."""


class DestinationTransport(Protocol):
    """Injected internal destination transport; fakes record calls without sending."""

    def deliver(self, *, destination_id: str, payload: dict, idempotency_key: str) -> dict:
        """Return ``{"outcome": "delivered", "receipt": ...}`` or raise a DeliveryError."""
        ...


# --- stable identity ---------------------------------------------------------------

def action_key(rule_id: str, rule_version: int, case_id: str,
               cycle_started_at: str | None, cycle_due_at: str | None,
               threshold_seconds: int | None) -> str:
    """Stable action key from case, milestone cycle, rule version, and threshold."""
    seed = json.dumps(
        {
            "rule_id": rule_id,
            "rule_version": rule_version,
            "case_id": case_id,
            "cycle_started_at": cycle_started_at,
            "cycle_due_at": cycle_due_at,
            "threshold_seconds": threshold_seconds,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return "rem_" + hashlib.sha256(seed.encode()).hexdigest()[:20]


def cycle_identity(clock_result: dict[str, Any]) -> tuple[str | None, str | None]:
    """The open milestone cycle (start, due) a reminder would target."""
    cycles = clock_result.get("cycles") or []
    for cycle in reversed(cycles):
        if cycle.get("outcome") in ("open", "breached"):
            started = cycle.get("started_at")
            due = cycle.get("due_at")
            if started and due:
                return started, due
    started = clock_result.get("start_at")
    due = clock_result.get("due_at")
    if started and due:
        return started, due
    return None, None


def conditions_match(conditions: Any, entry: dict[str, Any]) -> bool:
    """Typed conditions may only narrow; an empty list imposes no constraint."""
    if conditions.statuses and entry.get("status") not in conditions.statuses:
        return False
    if conditions.severities and entry.get("severity") not in conditions.severities:
        return False
    if conditions.priorities and entry.get("priority") not in conditions.priorities:
        return False
    if conditions.queue_keys and entry.get("queue_key") not in conditions.queue_keys:
        return False
    if conditions.account_ids and entry.get("account_id") not in conditions.account_ids:
        return False
    return True


def build_payload(rule: ReminderRule, clock_result: dict[str, Any], entry: dict[str, Any],
                  recipients: list[str], key: str) -> dict[str, Any]:
    """The approved payload: record IDs, clock facts, and recipients only.

    No body text, no source text, no external payloads: a failed rule can never turn
    private content into a public action, and reminders never page.
    """
    return {
        "kind": "operator_reminder",
        "page": False,
        "action_key": key,
        "rule_id": rule.rule_id,
        "rule_version": rule.version,
        "case_id": entry["case_id"],
        "case_status": entry.get("status"),
        "severity": entry.get("severity"),
        "priority": entry.get("priority"),
        "measure": rule.trigger.measure,
        "clock_state": clock_result.get("state"),
        "due_at": clock_result.get("due_at"),
        "remaining_seconds": clock_result.get("remaining_seconds"),
        "recipients": sorted(recipients),
        "note": "Internal reminder; critical paging stays with the staffed incident process.",
    }


def payload_digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


# --- service ----------------------------------------------------------------------

class ReminderService:
    """Scan, preview, and deliver internal operator reminders over injected boundaries."""

    def __init__(
        self,
        *,
        administration: RuleAdministration,
        automation: AutomationStore,
        cases: CaseBoundary,
        clock: ClockBoundary,
        transport: DestinationTransport,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    ):
        self.administration = administration
        self.automation = automation
        self.cases = cases
        self.clock = clock
        self.transport = transport
        self.max_attempts = max_attempts

    # -- preview and scan ---------------------------------------------------------

    def preview(self, *, rule_id: str | None = None, now: datetime) -> dict[str, Any]:
        """Dry-run set: target IDs, reasons, policy decision, exclusions, proposed changes.

        Preview creates no jobs and delivers nothing; it shows the recipients and the
        approved payload each target would receive.
        """
        rules = self._candidate_rules(rule_id, now)
        entries = self.cases.list_cases()
        claimed: dict[tuple[str, str, str], tuple[str, int]] = {}
        items: list[dict[str, Any]] = []
        for entry in entries:
            for rule in rules:
                slot = (entry["case_id"], rule.trigger.measure, rule.trigger.state)
                leader = claimed.get(slot)
                if leader is not None:
                    if leader[1] > rule.precedence:
                        items.append(self._excluded(entry, rule, "superseded_by_higher_precedence"))
                        continue
                    if leader[1] == rule.precedence:
                        items.append(self._excluded(entry, rule, "ambiguous_precedence"))
                        continue
                evaluation = self._evaluate(entry, rule, now)
                if evaluation["target"]:
                    claimed[slot] = (rule.rule_id, rule.precedence)
                items.append(evaluation)
        targets = sum(1 for item in items if item["target"])
        return {
            "contract_version": 1,
            "vault_id": self.administration.vault_id,
            "evaluated_at": now.isoformat(),
            "dry_run": True,
            "rules": [rule.rule_id for rule in rules],
            "items": items,
            "targets": targets,
            "note": "dry run: no jobs created, nothing delivered",
        }

    def scan(self, *, now: datetime) -> dict[str, Any]:
        """Schedule due reminder work; existing action keys are deduplicated."""
        rules = self._candidate_rules(None, now)
        entries = self.cases.list_cases()
        claimed: dict[tuple[str, str, str], tuple[str, int]] = {}
        scheduled = 0
        deduped = 0
        excluded = 0
        for entry in entries:
            for rule in rules:
                slot = (entry["case_id"], rule.trigger.measure, rule.trigger.state)
                leader = claimed.get(slot)
                if leader is not None and leader[1] >= rule.precedence:
                    excluded += 1
                    continue
                evaluation = self._evaluate(entry, rule, now)
                if evaluation["decision"] == "dedup_existing":
                    # The stable action key already holds this cycle; count the dedup.
                    deduped += 1
                    continue
                if not evaluation["target"]:
                    excluded += 1
                    continue
                claimed[slot] = (rule.rule_id, rule.precedence)
                key = evaluation["proposed_action_key"]
                created = self.automation.schedule_job(
                    action_key=key,
                    rule_id=rule.rule_id,
                    rule_version=rule.version,
                    case_id=entry["case_id"],
                    measure=rule.trigger.measure,
                    clock_state=evaluation["clock_state"],
                    threshold_seconds=rule.trigger.threshold_seconds,
                    cycle_started_at=evaluation["cycle_started_at"],
                    cycle_due_at=evaluation["cycle_due_at"],
                    case_revision=entry["revision"],
                    recipients=evaluation["recipients"],
                    payload_digest=evaluation["payload_digest"],
                    payload=evaluation["payload"],
                    scheduled_at=now,
                    now=now,
                    max_attempts=self.max_attempts,
                )
                if created:
                    scheduled += 1
                    self.automation.record_event(
                        "reminder_scheduled", actor_id=None, occurred_at=now,
                        detail={"action_key": key, "rule_id": rule.rule_id,
                                "case_id": entry["case_id"]},
                    )
                else:
                    deduped += 1
        return {"scheduled": scheduled, "deduped": deduped, "excluded": excluded,
                "note": "action keys deduplicate retries, restarts, and concurrent workers"}

    def _candidate_rules(self, rule_id: str | None, now: datetime) -> list[ReminderRule]:
        rules = self.administration.active_rules(now=now)
        if rule_id is not None:
            rules = [rule for rule in rules if rule.rule_id == rule_id]
        # Highest precedence first so overlap resolution is deterministic.
        return sorted(rules, key=lambda rule: (-rule.precedence, rule.rule_id))

    def _excluded(self, entry: dict[str, Any], rule: ReminderRule, reason: str) -> dict[str, Any]:
        return {
            "case_id": entry["case_id"],
            "rule_id": rule.rule_id,
            "rule_version": rule.version,
            "target": False,
            "decision": "excluded",
            "reason": reason,
            "exclusions": [reason],
            "proposed_action_key": None,
            "recipients": [],
        }

    def _evaluate(self, entry: dict[str, Any], rule: ReminderRule,
                  now: datetime) -> dict[str, Any]:
        """One dry-run evaluation: target decision, reason, exclusions, proposed change."""
        base = {
            "case_id": entry["case_id"],
            "rule_id": rule.rule_id,
            "rule_version": rule.version,
        }
        if not conditions_match(rule.conditions, entry):
            return {**base, "target": False, "decision": "excluded",
                    "reason": "conditions_not_matched",
                    "exclusions": ["conditions_not_matched"], "proposed_action_key": None,
                    "recipients": []}
        clock_result = self.clock.clock_result(entry["case_id"], rule.trigger.measure, now)
        if clock_result is None:
            return {**base, "target": False, "decision": "excluded",
                    "reason": "no_clock_coverage",
                    "exclusions": ["no_clock_coverage"], "proposed_action_key": None,
                    "recipients": []}
        clock_state = clock_result.get("state")
        if clock_state != rule.trigger.state:
            return {**base, "target": False, "decision": "excluded",
                    "reason": f"clock_state_is_{clock_state}",
                    "exclusions": [f"clock_state_is_{clock_state}"],
                    "proposed_action_key": None, "recipients": []}
        if rule.trigger.threshold_seconds is not None:
            remaining = clock_result.get("remaining_seconds")
            if remaining is None:
                return {**base, "target": False, "decision": "excluded",
                        "reason": "remaining_unknown",
                        "exclusions": ["remaining_unknown"], "proposed_action_key": None,
                        "recipients": []}
            if remaining > rule.trigger.threshold_seconds:
                return {**base, "target": False, "decision": "excluded",
                        "reason": "above_threshold",
                        "exclusions": ["above_threshold"], "proposed_action_key": None,
                        "recipients": []}
        started, due = cycle_identity(clock_result)
        if started is None or due is None:
            return {**base, "target": False, "decision": "excluded",
                    "reason": "cycle_not_identifiable",
                    "exclusions": ["cycle_not_identifiable"], "proposed_action_key": None,
                    "recipients": []}
        recipients = [actor for actor in sorted(rule.eligible_actors)
                      if self.administration.recipient_authorized(actor)]
        if not recipients:
            return {**base, "target": False, "decision": "excluded",
                    "reason": "no_authorized_recipients",
                    "exclusions": ["no_authorized_recipients"], "proposed_action_key": None,
                    "recipients": []}
        key = action_key(rule.rule_id, rule.version, entry["case_id"], started, due,
                         rule.trigger.threshold_seconds)
        payload = build_payload(rule, clock_result, entry, recipients, key)
        existing = self.automation.get_job(key)
        if existing is not None:
            # Any existing job (including dismissed/missed) holds the action key; the
            # operator reconciles instead of the scan re-creating it.
            return {**base, "target": False, "decision": "dedup_existing",
                    "reason": f"already_{existing['status']}",
                    "exclusions": [], "proposed_action_key": key,
                    "recipients": recipients, "payload": payload}
        return {
            **base,
            "target": True,
            "decision": "schedule",
            "reason": f"clock_{clock_state}",
            "exclusions": [],
            "proposed_action_key": key,
            "cycle_started_at": started,
            "cycle_due_at": due,
            "clock_state": clock_state,
            "recipients": recipients,
            "payload": payload,
            "payload_digest": payload_digest(payload),
        }

    # -- delivery -------------------------------------------------------------------

    def deliver_due(self, *, now: datetime) -> dict[str, Any]:
        """Deliver every due scheduled job; one failure never blocks an unrelated job."""
        outcomes: dict[str, int] = {}
        for job in self.automation.due_jobs(now):
            outcome = self._deliver(job, now)
            outcomes[outcome] = outcomes.get(outcome, 0) + 1
        return outcomes

    def run(self, *, now: datetime) -> dict[str, Any]:
        """One bounded operational pass: schedule due work, then deliver due jobs."""
        scan = self.scan(now=now)
        delivery = self.deliver_due(now=now)
        return {"scan": scan, "delivery": delivery}

    def _deliver(self, job: dict[str, Any], now: datetime) -> str:
        rule_id = job["rule_id"]
        version = job["rule_version"]
        current = self.administration.current_version(rule_id)
        if current != version:
            self._transition(job["action_key"], "superseded", now,
                             error_code="rule_version_replaced")
            self.automation.record_event(
                "reminder_superseded", actor_id=None, occurred_at=now,
                detail={"action_key": job["action_key"], "rule_id": rule_id,
                        "current_version": current},
            )
            return "superseded"
        controls = self.automation.controls(rule_id)
        if not controls["live"]:
            self._transition(job["action_key"], "held_signoff", now,
                             error_code="awaiting_signoff")
            return "awaiting_signoff"
        if controls["paused"]:
            self._transition(job["action_key"], "held_paused", now, error_code="paused")
            return "paused"
        recipients = [actor for actor in job["recipients"]
                      if self.administration.recipient_authorized(actor)]
        if not recipients:
            status = ("blocked_no_recipients" if not job["recipients"]
                      else "blocked_revoked_grant")
            self._transition(job["action_key"], status, now, error_code="grant_revoked")
            self.automation.record_event(
                "reminder_blocked_grant", actor_id=None, occurred_at=now,
                detail={"action_key": job["action_key"], "case_id": job["case_id"]},
            )
            return status
        revision = self.cases.revision(job["case_id"])
        if revision is None:
            self._transition(job["action_key"], "held_stale_revision", now,
                             error_code="case_not_found")
            return "stale_revision"
        if revision != job["case_revision"]:
            self._transition(job["action_key"], "held_stale_revision", now,
                             error_code="stale_revision")
            self.automation.record_event(
                "reminder_held_stale", actor_id=None, occurred_at=now,
                detail={"action_key": job["action_key"], "case_id": job["case_id"]},
            )
            return "stale_revision"
        rule = self.administration.rules.get_rule(rule_id, version)
        destination = self.administration.destinations.approved(rule.destination_id)
        if destination is None:
            self._transition(job["action_key"], "failed_final", now,
                             error_code="prohibited_destination")
            return "prohibited_destination"
        claimed = self.automation.claim_job(job["action_key"], now)
        if claimed is None:
            return "coalesced"  # a concurrent worker claimed this job first
        # claim_job increments attempts; account for the attempt being made now.
        attempts = int(claimed["attempts"]) + 1
        payload = dict(job["payload"])
        payload["recipients"] = recipients
        try:
            result = self.transport.deliver(
                destination_id=rule.destination_id, payload=payload,
                idempotency_key=job["action_key"],
            )
        except UncertainDeliveryError:
            if destination.dedup_support:
                # Destination idempotency makes a resend safe; retry with the same key.
                return self._retry(job["action_key"], attempts, now, "uncertain_dedup")
            self._transition(job["action_key"], "held_uncertain", now,
                             error_code="uncertain_delivery")
            self.automation.record_event(
                "reminder_held_uncertain", actor_id=None, occurred_at=now,
                detail={"action_key": job["action_key"], "case_id": job["case_id"]},
            )
            return "held_uncertain"
        except RetryableDeliveryError:
            return self._retry(job["action_key"], attempts, now, "retryable")
        except PermanentDeliveryError as exc:
            self._transition(job["action_key"], "failed_final", now,
                             error_code=exc.code, last_error=str(exc)[:200])
            return "permanent_failure"
        except DeliveryError as exc:
            self._transition(job["action_key"], "failed_final", now,
                             error_code=exc.code, last_error=str(exc)[:200])
            return "delivery_error"
        except Exception:
            self._transition(job["action_key"], "failed_final", now,
                             error_code="delivery_error", last_error="unexpected transport error")
            return "delivery_error"
        outcome = result.get("outcome") if isinstance(result, dict) else None
        if outcome == "delivered":
            receipt = str(result.get("receipt", ""))[:200]
            self._transition(job["action_key"], "delivered", now, receipt=receipt)
            self.automation.record_event(
                "reminder_delivered", actor_id=None, occurred_at=now,
                detail={"action_key": job["action_key"], "case_id": job["case_id"],
                        "recipients": recipients},
            )
            return "delivered"
        self._transition(job["action_key"], "failed_final", now,
                         error_code="unexpected_destination_result")
        return "unexpected_result"

    def _retry(self, action_key: str, attempts: int, now: datetime,
               error_code: str) -> str:
        if attempts >= self.max_attempts:
            self._transition(action_key, "failed_final", now, error_code=error_code)
            self.automation.record_event(
                "reminder_retry_exhausted", actor_id=None, occurred_at=now,
                detail={"action_key": action_key},
            )
            return "retry_exhausted"
        delay = min(RETRY_BASE_SECONDS * (2 ** max(attempts - 1, 0)), RETRY_MAX_SECONDS)
        self._transition(action_key, "retry_pending", now, error_code=error_code,
                         next_attempt=now + timedelta(seconds=delay))
        return "retry_pending"

    def _transition(self, action_key: str, status: str, now: datetime, **kwargs: Any) -> None:
        self.automation.transition_job(action_key, status=status, now=now, **kwargs)

    # -- operator reconciliation, missed work, manual fallback -------------------------

    def reconcile(self, action_key: str, *, decision: str, actor_id: str,
                  now: datetime) -> dict[str, Any]:
        """Operator decision on a held, failed, or missed job before resending."""
        job = self.automation.get_job(action_key)
        if job is None:
            raise AutomationError("job_not_found", f"no job: {action_key}")
        if job["status"] not in RECONCILABLE_STATUSES:
            raise AutomationError(
                "invalid_state", f"job {action_key} is {job['status']}, not reconcilable")
        if decision == "resend":
            revision = self.cases.revision(job["case_id"])
            if revision is None:
                raise AutomationError("case_not_found", f"case not found: {job['case_id']}")
            self.automation.rebind_job(action_key, case_revision=revision, now=now)
            self.automation.record_event(
                "reminder_reconciled", actor_id=actor_id, occurred_at=now,
                detail={"action_key": action_key, "decision": "resend"})
            return {"action_key": action_key, "decision": "resend", "status": "scheduled"}
        if decision == "dismiss":
            self._transition(action_key, "dismissed", now)
            self.automation.record_event(
                "reminder_reconciled", actor_id=actor_id, occurred_at=now,
                detail={"action_key": action_key, "decision": "dismiss"})
            return {"action_key": action_key, "decision": "dismiss", "status": "dismissed"}
        raise AutomationError("invalid_decision", f"unknown decision: {decision}")

    def missed_jobs(self, now: datetime, *, grace_seconds: float = 3600.0) -> list[dict[str, Any]]:
        """Scheduled work that never ran (for example, the worker was down)."""
        return self.automation.missed_candidates(now, grace_seconds)

    def mark_missed(self, now: datetime, *, grace_seconds: float = 3600.0) -> dict[str, Any]:
        candidates = self.missed_jobs(now, grace_seconds=grace_seconds)
        keys = [job["action_key"] for job in candidates]
        marked = self.automation.mark_missed(keys, now)
        if marked:
            self.automation.record_event(
                "missed_marked", actor_id=None, occurred_at=now,
                detail={"action_keys": keys})
        return {"missed": marked, "action_keys": keys}

    def record_manual_fallback(self, case_id: str, *, actor_id: str, note: str,
                               now: datetime) -> dict[str, Any]:
        """Record that the operator followed up manually; Vex sends nothing."""
        revision = self.cases.revision(case_id)
        if revision is None:
            raise AutomationError("case_not_found", f"case not found: {case_id}")
        self.automation.record_event(
            "manual_fallback", actor_id=actor_id, occurred_at=now,
            detail={"case_id": case_id, "note": note[:200]},
        )
        return {"case_id": case_id, "recorded": True, "sent": False,
                "note": "recorded, not sent; manual fallback is the documented recovery"}