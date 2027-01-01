"""CS07 internal reminders and engineering integration.

This subpackage owns support-specific reminder rules and ONE read-only engineering
handoff observation selected from pilot evidence. It builds a bounded X09-aligned
administration slice (versioned rules, dry-run preview, authorized activation and
rollback of an exact version, pause controls, stable action keys) inside its own
package; X09 itself is not started and remains unclaimed here.

Due times come from CS03 through the injected clock boundary, case reads and revisions
come from CS02 through the injected case boundary, and actors are authorized through
the existing T01 grant model. Reminders never page: critical paging stays with the
staffed incident process. Live enablement requires operator sign-off on top of an
authorized activation and is recorded as pending until the support lead confirms scope
and the destination is qualified.
"""

from .contracts import (
    ALLOWED_ACTIONS,
    AUTOMATION_CONTRACT_VERSION,
    AWAITING_LIVE_REASON,
    AutomationError,
    DestinationSpec,
    EngineeringStatus,
    EngineeringSystem,
    LiveEnablement,
    OutboundScope,
    RuleActivationDecision,
    RuleConditions,
    RuleTrigger,
    ReminderRule,
)
from .engineering import (
    EngineeringIntegration,
    EngineeringSystemRegistry,
    EngineeringTransport,
)
from .reminders import (
    CaseBoundary,
    ClockBoundary,
    DeliveryError,
    DestinationTransport,
    PermanentDeliveryError,
    ReminderService,
    RetryableDeliveryError,
    UncertainDeliveryError,
    VaultCaseBoundary,
    VaultClockBoundary,
    action_key,
    build_payload,
    cycle_identity,
)
from .rules import RuleAdministration
from .store import (
    JOB_STATUSES,
    RECONCILABLE_STATUSES,
    AutomationStore,
    DestinationRegistry,
    RuleStore,
    automation_state_path,
)

__all__ = [
    "ALLOWED_ACTIONS",
    "AUTOMATION_CONTRACT_VERSION",
    "AWAITING_LIVE_REASON",
    "AutomationError",
    "AutomationStore",
    "CaseBoundary",
    "ClockBoundary",
    "DeliveryError",
    "DestinationRegistry",
    "DestinationSpec",
    "DestinationTransport",
    "EngineeringIntegration",
    "EngineeringStatus",
    "EngineeringSystem",
    "EngineeringSystemRegistry",
    "EngineeringTransport",
    "JOB_STATUSES",
    "LiveEnablement",
    "OutboundScope",
    "PermanentDeliveryError",
    "RECONCILABLE_STATUSES",
    "ReminderService",
    "RetryableDeliveryError",
    "RuleAdministration",
    "RuleActivationDecision",
    "RuleConditions",
    "RuleStore",
    "RuleTrigger",
    "ReminderRule",
    "UncertainDeliveryError",
    "VaultCaseBoundary",
    "VaultClockBoundary",
    "action_key",
    "automation_state_path",
    "build_payload",
    "cycle_identity",
]