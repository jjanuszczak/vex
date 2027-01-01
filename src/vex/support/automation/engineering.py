"""CS07 engineering integration: reviewed links plus ONE read-only status observation.

The integration starts from a reviewed external link recorded through CS02
(``link_external``) and observes one approved engineering system read-only through an
injected fake transport tied to an approved credential. Observations preserve freshness
(the observation age is reported against the system's maximum age), provenance (system,
observed time, observation ID), and safe errors (no raw provider payload ever escapes).

A status change may suggest an internal follow-up. It can never close the Vex case,
mark a customer informed, or broadcast to other Accounts: those remain operator
decisions through CS02. Later create or outbound actions require their own
authorization, destination qualification, and explicit scope; this slice records the
gate and never sends.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Protocol

from .contracts import (
    ENGINEERING_CLOSING_STATUSES,
    ENGINEERING_STATUSES,
    AutomationError,
    EngineeringStatus,
    EngineeringSystem,
)
from .reminders import CaseBoundary
from .store import AutomationStore


class EngineeringTransport(Protocol):
    """Injected read-only transport for one approved engineering system.

    Returns the raw provider payload for one external ID; the integration normalizes,
    freshness-checks, and never lets raw content escape into aggregates or diagnostics.
    """

    def fetch_status(self, system_id: str, external_id: str) -> dict[str, Any]: ...


class EngineeringSystemRegistry:
    """Approved engineering systems by namespace; anything else is prohibited."""

    def __init__(self, systems: list[EngineeringSystem]):
        self._by_id = {s.system_id: s for s in systems}
        self._approved_by_namespace = {
            s.namespace: s for s in systems if s.approved
        }

    @classmethod
    def from_json(cls, path: Any) -> EngineeringSystemRegistry:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls([EngineeringSystem.model_validate(item) for item in data])

    def get(self, system_id: str) -> EngineeringSystem | None:
        return self._by_id.get(system_id)

    def approved_by_namespace(self, namespace: str) -> EngineeringSystem | None:
        return self._approved_by_namespace.get(namespace)


class EngineeringIntegration:
    """Read-only observation and follow-up suggestion over injected boundaries."""

    def __init__(
        self,
        *,
        cases: CaseBoundary,
        registry: EngineeringSystemRegistry,
        transport: EngineeringTransport,
        credential_resolver: Callable[[str], bool],
        automation: AutomationStore,
        membership: Any = None,
        vault_id: str = "",
    ):
        self.cases = cases
        self.registry = registry
        self.transport = transport
        self.credential_resolver = credential_resolver
        self.automation = automation
        self.membership = membership
        self.vault_id = vault_id

    # -- read-only observation ---------------------------------------------------

    def observe(self, case_id: str, *, now: datetime) -> dict[str, Any]:
        """Observe every approved engineering link on one case; safe on every path."""
        links = self.cases.case_links(case_id)
        if not links:
            return {"case_id": case_id, "outcome": "no_links", "observations": []}
        results: list[dict[str, Any]] = []
        for link in links:
            namespace = link.get("namespace", "")
            external_id = link.get("external_id", "")
            system = self.registry.approved_by_namespace(namespace)
            if system is None:
                results.append({
                    "outcome": "prohibited_destination",
                    "namespace": namespace,
                    "external_id": external_id,
                    "note": "namespace is not an approved engineering system",
                })
                continue
            if not self.credential_resolver(system.credential_id):
                results.append({
                    "outcome": "credential_required",
                    "system_id": system.system_id,
                    "external_id": external_id,
                })
                continue
            try:
                raw = self.transport.fetch_status(system.system_id, external_id)
            except Exception:
                # Safe error: the raw provider payload never escapes.
                results.append({
                    "outcome": "observation_failed",
                    "error_code": "observation_failed",
                    "system_id": system.system_id,
                    "external_id": external_id,
                })
                continue
            status = self._normalize(raw, system, external_id, now)
            prior = self.automation.latest_observation(
                case_id, system.system_id, external_id)
            observation_id = self.automation.record_observation(
                case_id=case_id, system_id=system.system_id, external_id=external_id,
                status=status.status, observed_at=status.observed_at,
                detail=status.detail, fresh=not self._is_stale(status, system, now),
                now=now,
            )
            entry: dict[str, Any] = {
                "outcome": "observed",
                "observation_id": observation_id,
                "system_id": system.system_id,
                "external_id": external_id,
                "status": status.status,
                "stale": self._is_stale(status, system, now),
                "provenance": {
                    "system_id": system.system_id,
                    "observed_at": status.observed_at.isoformat(),
                    "observation_id": observation_id,
                },
            }
            if prior is not None and prior["status"] != status.status:
                suggestion_id = self._suggest_follow_up(
                    case_id, observation_id, prior["status"], status.status, now)
                entry["suggestion_id"] = suggestion_id
            results.append(entry)
        return {"case_id": case_id, "outcome": "observed", "observations": results}

    def _normalize(self, raw: dict[str, Any], system: EngineeringSystem,
                   external_id: str, now: datetime) -> EngineeringStatus:
        status_value = raw.get("status")
        if status_value not in ENGINEERING_STATUSES:
            status_value = "unknown"
        observed_at = now
        raw_observed = raw.get("observed_at")
        if isinstance(raw_observed, datetime):
            observed_at = raw_observed
        elif isinstance(raw_observed, str):
            try:
                observed_at = datetime.fromisoformat(raw_observed)
            except ValueError:
                observed_at = now
        detail = str(raw.get("detail", ""))[:200]
        return EngineeringStatus(
            system_id=system.system_id, external_id=external_id,
            status=status_value, observed_at=observed_at, detail=detail,
        )

    @staticmethod
    def _is_stale(status: EngineeringStatus, system: EngineeringSystem,
                  now: datetime) -> bool:
        age = (now - status.observed_at).total_seconds()
        return age > system.max_observation_age_seconds

    def _suggest_follow_up(self, case_id: str, observation_id: str,
                           from_status: str, to_status: str, now: datetime) -> str:
        if to_status in ENGINEERING_CLOSING_STATUSES:
            note = (
                f"Engineering item {to_status}; operator review whether a customer update "
                "is needed. The Vex case is not closed, the customer is not marked informed, "
                "and nothing is broadcast to other Accounts."
            )
        else:
            note = f"Engineering status changed {from_status} -> {to_status}; internal follow-up suggested."
        return self.automation.record_suggestion(
            case_id=case_id, observation_id=observation_id,
            from_status=from_status, to_status=to_status,
            suggested_action="internal_follow_up", note=note, now=now,
        )

    def follow_ups(self, case_id: str) -> list[dict[str, Any]]:
        return self.automation.suggestions_for_case(case_id)

    # -- later outbound actions: their own authorization and explicit scope --------

    def grant_outbound_scope(self, system_id: str, scope: str, *, actor_id: str,
                             granted_at: datetime, note: str = "") -> dict[str, Any]:
        """An authorized reviewer grants one explicit outbound scope to one actor."""
        if self.membership is not None and self.vault_id:
            if not self.membership.has_action(actor_id, self.vault_id, "apply_edit"):
                raise AutomationError(
                    "forbidden", f"actor {actor_id} cannot grant outbound scope")
        system = self.registry.get(system_id)
        if system is None or not system.approved:
            raise AutomationError("prohibited_destination",
                                  f"system {system_id!r} is not an approved engineering system")
        scope_id = self.automation.grant_outbound_scope(
            system_id=system_id, scope=scope, actor_id=actor_id,
            granted_at=granted_at, note=note)
        return {"scope_id": scope_id, "system_id": system_id, "scope": scope,
                "actor_id": actor_id}

    def request_outbound(self, system_id: str, scope: str, *, actor_id: str) -> dict[str, Any]:
        """Gate a later create/outbound action; the slice records, it never sends."""
        system = self.registry.get(system_id)
        if system is None or not system.approved:
            return {"outcome": "prohibited_destination", "system_id": system_id}
        if not self.automation.has_outbound_scope(system_id, scope, actor_id):
            return {"outcome": "outbound_not_authorized", "system_id": system_id,
                    "scope": scope,
                    "reason": "explicit scope grant required for this actor and system"}
        return {"outcome": "authorized_pending", "system_id": system_id, "scope": scope,
                "sent": False,
                "note": "recorded, not sent; live outbound needs provider qualification"}