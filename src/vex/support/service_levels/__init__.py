"""CS03 service levels and metrics: versioned policy, priority mapping, clocks, reporting.

This subpackage owns the offline service policy store, the deterministic priority
mapping, the three contractual clock measures, and support reporting. It does not
own case operations (CS02), support intake (CS04), or the shared queue (CS05);
those packages consume the policy-binding entry point, the clock evaluation
signature, and the reporting API published here.
"""

from .clocks import (
    CLOCK_CONTRACT_VERSION,
    ClockError,
    accepted_events,
    add_service_time,
    evaluate_case,
    evaluate_enhancement_goal,
    evaluate_first_response,
    evaluate_next_update,
    evaluate_resolution,
    evaluate_snapshot,
    open_intervals_utc,
    service_seconds_between,
)
from .policy import (
    POLICY_CONTRACT_VERSION,
    ActivationDecision,
    ClockTarget,
    EnhancementGoal,
    ExternalClockOwner,
    ExternalObservation,
    PolicyBinding,
    PolicyClocks,
    PolicyStore,
    PolicyTarget,
    ServiceCalendar,
    ServicePolicy,
    ServicePolicyError,
    SupervisorDecision,
    WeeklyWindow,
    policy_store_path,
    rebind_with_supervisor_decision,
    resolve_binding,
)
from .priority import (
    ASSESSMENT_FLAG,
    PRIORITY_MAPPING_VERSION,
    PriorityMappingError,
    PriorityOverride,
    map_priority,
    supervisor_priority_override,
)
from .reporting import (
    REPORT_CONTRACT_VERSION,
    ReportingError,
    nearest_rank_percentile,
    service_level_report,
    summarize_durations,
)

__all__ = [
    "ASSESSMENT_FLAG",
    "ActivationDecision",
    "CLOCK_CONTRACT_VERSION",
    "ClockError",
    "ClockTarget",
    "EnhancementGoal",
    "ExternalClockOwner",
    "ExternalObservation",
    "POLICY_CONTRACT_VERSION",
    "PRIORITY_MAPPING_VERSION",
    "PolicyBinding",
    "PolicyClocks",
    "PolicyStore",
    "PolicyTarget",
    "PriorityMappingError",
    "PriorityOverride",
    "REPORT_CONTRACT_VERSION",
    "ReportingError",
    "ServiceCalendar",
    "ServicePolicy",
    "ServicePolicyError",
    "SupervisorDecision",
    "WeeklyWindow",
    "accepted_events",
    "add_service_time",
    "evaluate_case",
    "evaluate_enhancement_goal",
    "evaluate_first_response",
    "evaluate_next_update",
    "evaluate_resolution",
    "evaluate_snapshot",
    "map_priority",
    "nearest_rank_percentile",
    "open_intervals_utc",
    "policy_store_path",
    "rebind_with_supervisor_decision",
    "resolve_binding",
    "service_level_report",
    "service_seconds_between",
    "summarize_durations",
    "supervisor_priority_override",
]