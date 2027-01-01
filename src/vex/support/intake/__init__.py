"""Reviewed support intake (CS04): binding, matching, proposals and apply."""

from .binding import (
    GMAIL_FALLBACK_SCOPE,
    GMAIL_PREFERRED_SCOPE,
    SUPPORT_READ_ACTIONS,
    SupportBinding,
    SupportBindingError,
    activate_support_connection,
    build_support_adapter,
    verify_preflight,
)
from .case_ops import (
    CS02_COMMANDS,
    CS04_USED_COMMANDS,
    CaseCommandRequest,
    CaseCommandResult,
    CaseOperations,
)
from .matching import MatchResult, MatchSuggestion, match_candidate
from .plan import SpecialistReferenceRequired, build_case_plan
from .service import SupportFailure, SupportIntakeService

__all__ = [
    "CS02_COMMANDS",
    "CS04_USED_COMMANDS",
    "CaseCommandRequest",
    "CaseCommandResult",
    "CaseOperations",
    "GMAIL_FALLBACK_SCOPE",
    "GMAIL_PREFERRED_SCOPE",
    "MatchResult",
    "MatchSuggestion",
    "SUPPORT_READ_ACTIONS",
    "SpecialistReferenceRequired",
    "SupportBinding",
    "SupportBindingError",
    "SupportFailure",
    "SupportIntakeService",
    "activate_support_connection",
    "build_case_plan",
    "build_support_adapter",
    "match_candidate",
    "verify_preflight",
]