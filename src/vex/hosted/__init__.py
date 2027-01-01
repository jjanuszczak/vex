"""T01 hosted API and vault access: authenticated transport, per-vault
authorization, protected Git acceptance, hosted projection, and team access."""

from .auth import (
    ROLE_ACTIONS,
    AuthorizationError,
    GitHubOAuthVerifier,
    MembershipStore,
    access_matrix,
    authorize,
    resolve_principal,
)
from .case_queue import (
    CaseClockEvaluation,
    CaseOperations,
    ServiceClockEvaluator,
    account_case_context,
    case_capability,
)
from .contract import HOSTED_CONTRACT_VERSION
from .membership import OffboardResult, TeamMembership
from .service import HostedVaultService

__all__ = [
    "HOSTED_CONTRACT_VERSION",
    "ROLE_ACTIONS",
    "AuthorizationError",
    "CaseClockEvaluation",
    "CaseOperations",
    "GitHubOAuthVerifier",
    "HostedVaultService",
    "MembershipStore",
    "OffboardResult",
    "ServiceClockEvaluator",
    "TeamMembership",
    "access_matrix",
    "account_case_context",
    "authorize",
    "case_capability",
    "resolve_principal",
]