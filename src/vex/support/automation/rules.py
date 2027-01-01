"""CS07 bounded administration slice aligned with X09 workflow administration.

X09 (workflow administration) is not started; this slice consumes the parts of its
model that CS07 needs and records the consumption in the work-package spec. It owns
versioned rule records, dry-run previews, authorized activation and rollback of an
exact version, pause controls, pending decisions bound to their rule version, and
safe operational metrics. It does not own routing policy beyond internal reminders,
weekly review observations, or dedicated provider scope.

Authorization uses the existing T01 grant model: an authorized reviewer holds
``apply_edit`` on the vault; a revoked actor holds nothing and is denied. Recipient
eligibility to receive an internal reminder requires ``read_search``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from vex.hosted.auth import MembershipStore

from .contracts import AWAITING_LIVE_REASON, AutomationError, ReminderRule
from .store import AutomationStore, RuleStore


class RuleAdministration:
    """Versioned rule administration over one vault's automation state."""

    ADMIN_GRANT = "apply_edit"
    RECIPIENT_GRANT = "read_search"

    def __init__(
        self,
        *,
        vault_id: str,
        rules: RuleStore,
        automation: AutomationStore,
        membership: MembershipStore,
        destinations: Any,  # DestinationRegistry; typed late to avoid a cycle
    ):
        self.vault_id = vault_id
        self.rules = rules
        self.automation = automation
        self.membership = membership
        self.destinations = destinations

    # -- authorization ---------------------------------------------------------

    def _require_authorized(self, actor_id: str) -> None:
        if not self.membership.has_action(actor_id, self.vault_id, self.ADMIN_GRANT):
            raise AutomationError(
                "forbidden",
                f"actor {actor_id} lacks the {self.ADMIN_GRANT} grant on {self.vault_id}",
            )

    def recipient_authorized(self, actor_id: str) -> bool:
        return self.membership.has_action(actor_id, self.vault_id, self.RECIPIENT_GRANT)

    # -- rule storage -----------------------------------------------------------

    def save_rule(self, rule: ReminderRule, *, actor_id: str) -> ReminderRule:
        self._require_authorized(actor_id)
        if rule.vault_id != self.vault_id:
            raise AutomationError("vault_scope", f"rule belongs to a different vault: {rule.vault_id}")
        if self.destinations.approved(rule.destination_id) is None:
            raise AutomationError(
                "prohibited_destination",
                f"destination {rule.destination_id!r} is not an approved internal destination",
            )
        # A failed rule can never escalate privileges, weaken review, or make private
        # content public: the only allowed action is an internal operator reminder,
        # enforced by the typed contract, and conditions may only narrow.
        self.rules.save_rule(rule)
        return rule

    # -- activation and rollback ---------------------------------------------------

    def activate(self, rule_id: str, version: int, *, actor_id: str,
                 decided_at: datetime, note: str = "") -> dict[str, Any]:
        self._require_authorized(actor_id)
        rule = self.rules.get_rule(rule_id, version)  # activation requires a stored version
        self._require_no_ambiguous_overlap(rule)
        self.automation.record_decision("activate", rule_id, version, actor_id=actor_id,
                                        decided_at=decided_at, note=note)
        return {"rule_id": rule_id, "version": version, "status": "activated",
                "live_enabled": False, "awaiting": AWAITING_LIVE_REASON}

    def rollback(self, rule_id: str, version: int, *, actor_id: str,
                 decided_at: datetime, note: str = "") -> dict[str, Any]:
        """Roll back to an exact earlier version; future actions under replaced versions stop."""
        self._require_authorized(actor_id)
        rule = self.rules.get_rule(rule_id, version)
        current = self.current_version(rule_id)
        if current is None:
            raise AutomationError("not_active", f"rule {rule_id} was never activated")
        if version >= current:
            raise AutomationError(
                "invalid_rollback",
                f"rollback target v{version} must be earlier than the current v{current}",
            )
        self._require_no_ambiguous_overlap(rule)
        self.automation.record_decision("rollback", rule_id, version, actor_id=actor_id,
                                        decided_at=decided_at, note=note)
        return {"rule_id": rule_id, "version": version, "status": "rolled_back_to",
                "replaced_version": current}

    def current_version(self, rule_id: str) -> int | None:
        return self.automation.current_version(rule_id)

    def _require_no_ambiguous_overlap(self, rule: ReminderRule) -> None:
        """Refuse an activation that overlaps an active rule at equal precedence."""
        for other_id in self.rules.list_rule_ids():
            if other_id == rule.rule_id:
                continue
            current = self.current_version(other_id)
            if current is None:
                continue
            other = self.rules.get_rule(other_id, current)
            if other.vault_id != rule.vault_id:
                continue
            if self.automation.controls(other_id).get("paused"):
                continue  # a paused rule takes no action, so it cannot overlap
            if other.trigger.measure != rule.trigger.measure:
                continue
            if other.trigger.state != rule.trigger.state:
                continue  # warning and breached are distinct, non-overlapping states
            if other.precedence == rule.precedence:
                raise AutomationError(
                    "ambiguous_precedence",
                    f"rules {other_id} and {rule.rule_id} overlap at equal precedence {rule.precedence}",
                )

    # -- pause controls -------------------------------------------------------------

    def pause(self, rule_id: str, *, actor_id: str, decided_at: datetime) -> dict[str, Any]:
        self._require_authorized(actor_id)
        self.rules.get_rule(rule_id, self.current_version(rule_id) or 1)
        self.automation.set_paused(rule_id, paused=True, actor_id=actor_id,
                                   decided_at=decided_at)
        self.automation.record_decision("pause", rule_id,
                                        self.current_version(rule_id) or 1,
                                        actor_id=actor_id, decided_at=decided_at)
        return self.automation.controls(rule_id)

    def resume(self, rule_id: str, *, actor_id: str, decided_at: datetime) -> dict[str, Any]:
        self._require_authorized(actor_id)
        self.rules.get_rule(rule_id, self.current_version(rule_id) or 1)
        self.automation.set_paused(rule_id, paused=False, actor_id=actor_id,
                                   decided_at=decided_at)
        released = self.automation.release_holds(rule_id, ["held_paused"], decided_at)
        self.automation.record_decision("resume", rule_id,
                                        self.current_version(rule_id) or 1,
                                        actor_id=actor_id, decided_at=decided_at)
        return {**self.automation.controls(rule_id), "released_jobs": released}

    # -- operator sign-off (live enablement) ------------------------------------------

    def enable_live(self, rule_id: str, *, actor_id: str, decided_at: datetime,
                    note: str = "") -> dict[str, Any]:
        """Record the operator sign-off that enables a live rule; never part of activation."""
        self._require_authorized(actor_id)
        version = self.current_version(rule_id)
        if version is None:
            raise AutomationError("not_active", f"rule {rule_id} must be activated before sign-off")
        self.automation.set_live(rule_id, version, actor_id=actor_id,
                                 decided_at=decided_at, note=note)
        released = self.automation.release_holds(rule_id, ["held_signoff"], decided_at)
        return {**self.automation.controls(rule_id), "released_jobs": released}

    def pending_live_enablements(self) -> list[dict[str, Any]]:
        """Activated rules awaiting operator sign-off, with the recorded awaiting reason."""
        pending: list[dict[str, Any]] = []
        for rule_id in self.rules.list_rule_ids():
            version = self.current_version(rule_id)
            if version is None:
                continue
            controls = self.automation.controls(rule_id)
            if not controls["live"]:
                pending.append({
                    "rule_id": rule_id, "version": version,
                    "status": "pending_signoff", "awaiting": AWAITING_LIVE_REASON,
                    "paused": bool(controls["paused"]),
                })
        return pending

    def pending_versions(self, rule_id: str) -> list[dict[str, Any]]:
        """Stored versions without a recorded decision, or decided but no longer current."""
        current = self.current_version(rule_id)
        pending = []
        for version in self.rules.versions(rule_id):
            decided = any(
                decision["version"] == version and decision["kind"] in ("activate", "rollback")
                for decision in self.automation.decisions(rule_id)
            )
            if not decided or version != current:
                pending.append({"version": version, "decided": decided, "current": version == current})
        return pending

    # -- active rule views -------------------------------------------------------------

    def active_rules(self, *, now: datetime | None = None) -> list[ReminderRule]:
        """Current-version rules that are activated, not paused, and effective."""
        active: list[ReminderRule] = []
        for rule_id in self.rules.list_rule_ids():
            version = self.current_version(rule_id)
            if version is None:
                continue
            if self.automation.controls(rule_id).get("paused"):
                continue
            rule = self.rules.get_rule(rule_id, version)
            if rule.effective_from is not None and now is not None and now < rule.effective_from:
                continue
            active.append(rule)
        return active

    def is_live(self, rule_id: str) -> bool:
        return bool(self.automation.controls(rule_id).get("live"))

    # -- safe operational metrics ------------------------------------------------------

    def metrics(self) -> dict[str, Any]:
        """Aggregate counts only: no payloads, no evidence text, no external content."""
        job_counts = self.automation.job_counts()
        pending = self.pending_live_enablements()
        rule_states: dict[str, int] = {"activated": 0, "paused": 0, "pending_signoff": 0}
        for rule_id in self.rules.list_rule_ids():
            if self.current_version(rule_id) is None:
                continue
            controls = self.automation.controls(rule_id)
            if controls["paused"]:
                rule_states["paused"] += 1
            else:
                rule_states["activated"] += 1
            if not controls["live"]:
                rule_states["pending_signoff"] += 1
        return {
            "contract_version": 1,
            "rules": rule_states,
            "jobs": job_counts,
            "errors": self.automation.error_counts(),
            "pending_signoff": [item["rule_id"] for item in pending],
            "note": "aggregate only; no rule payloads, evidence, or external content",
        }