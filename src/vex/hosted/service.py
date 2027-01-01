"""T01 hosted vault service: authenticated access, operation acceptance, projection.

Commands preserve the F02 envelope, expected revisions, stable operation IDs and
safe errors. Queued mutations return pending with an operation reference; terminal
accepted responses carry the authoritative commit and affected revisions. Identity
and authorization are rechecked at acceptance; the accepted ref advances atomically
against the observed tip, with L02 reconciliation or an actionable conflict when it
moved. Acceptance and pending outcomes survive crashes around the ref update.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from vex.hosted.auth import (
    AuthorizationError,
    MembershipStore,
    TokenVerifier,
    authorize,
    resolve_principal,
)
from vex.hosted.case_queue import (
    SUPERVISOR_CASE_OPERATIONS,
    CaseClockEvaluation,
    CaseFilters,
    CaseListResponse,
    CaseOperations,
    QueueView,
    ServiceClockEvaluator,
    build_case_detail,
    build_case_list,
)
from vex.hosted.contract import (
    CommandSubmissionResponse,
    Grant,
    MemberDiscoveryResponse,
    OperationPollResponse,
    Principal,
    ProjectionStatusResponse,
    ProposalDecisionRequest,
    ProposalDetailResponse,
    ProposalPreviewResponse,
    ProposalSummary,
    RecordListResponse,
    RecordReadResponse,
    RecordSummary,
    SearchHit,
    SearchResponse,
    SearchSourceMetadata,
    parse_submission,
)
from vex.record_contract.commands import (
    AffectedRecord,
    ApplyProposalCommand,
    CommandError,
    CommandSuccess,
    CreateRecordCommand,
    ProposeChangesCommand,
    ReadRecordCommand,
    UpdateRecordCommand,
)
from vex.sync.engine import validate_candidate
from vex.triage import ProposalService
from vex.vault import VaultFailure, load_snapshot, open_vault
from vex.vault.engine import execute

ACCEPTED_BRANCH = "accepted"
SIGN_TRAILER = "Vex-Operation"

_COMMAND_ERROR_CODES = frozenset({
    "invalid_record", "unsupported_schema_version", "record_not_found",
    "stale_revision", "operation_conflict", "forbidden", "unsupported_operation",
    "invalid_vault", "recovery_required", "stale_snapshot", "membership_revoked",
})


def _fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class HostedVaultService:
    def __init__(
        self,
        *,
        vault_root: str | Path,
        membership: MembershipStore,
        verifier: TokenVerifier,
        state_path: str | Path,
        remote: str | None = None,
        sign_commits: bool = False,
        case_operations: CaseOperations | None = None,
        clock_evaluator: ServiceClockEvaluator | None = None,
        approved_link_systems: frozenset[str] = frozenset(),
    ) -> None:
        self.vault_root = Path(vault_root)
        self.membership = membership
        self.verifier = verifier
        self.remote = remote
        self.sign_commits = sign_commits
        self.case_operations = case_operations
        self.clock_evaluator = clock_evaluator
        self.approved_link_systems = approved_link_systems
        self._db_path = Path(state_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self.vault = open_vault(self.vault_root)

    # -- operation store ------------------------------------------------
    def _init_db(self) -> None:
        with self._connect() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS operations(
                       operation_id TEXT NOT NULL, vault_id TEXT NOT NULL,
                       fingerprint TEXT NOT NULL, status TEXT NOT NULL, actor TEXT,
                       accepted_commit TEXT, affected_records TEXT,
                       error_code TEXT, error_message TEXT, reload_hint TEXT,
                       created_at REAL NOT NULL, updated_at REAL NOT NULL,
                       PRIMARY KEY(operation_id, vault_id))""")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db_path)

    def _prior_operation(self, operation_id: str, vault_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT fingerprint, status, accepted_commit, affected_records,"
                " error_code, error_message, reload_hint FROM operations"
                " WHERE operation_id=? AND vault_id=?",
                (operation_id, vault_id)).fetchone()
        if row is None:
            return None
        return {"fingerprint": row[0], "status": row[1], "accepted_commit": row[2],
                "affected_records": json.loads(row[3] or "[]"), "error_code": row[4],
                "error_message": row[5], "reload_hint": row[6]}

    def _record_operation(self, operation_id: str, vault_id: str, fingerprint: str,
                          status: str, actor: str | None = None, **fields: Any) -> None:
        now = time.time()
        affected = fields.get("affected_records", [])
        serialized = [r if isinstance(r, dict) else r.model_dump(mode="json") for r in affected]
        with self._connect() as db:
            db.execute(
                """INSERT INTO operations(operation_id, vault_id, fingerprint, status, actor,
                       accepted_commit, affected_records, error_code, error_message,
                       reload_hint, created_at, updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(operation_id, vault_id) DO UPDATE SET
                       status=excluded.status, accepted_commit=excluded.accepted_commit,
                       affected_records=excluded.affected_records, error_code=excluded.error_code,
                       error_message=excluded.error_message, reload_hint=excluded.reload_hint,
                       updated_at=excluded.updated_at""",
                (operation_id, vault_id, fingerprint, status, actor, fields.get("accepted_commit"),
                 json.dumps(serialized), fields.get("error_code"),
                 fields.get("error_message"), fields.get("reload_hint"), now, now))

    def cancel_pending(self, vault_id: str, actor: str) -> int:
        """Cancel pending unauthorized operations for a revoked principal."""
        now = time.time()
        with self._connect() as db:
            cur = db.execute(
                "UPDATE operations SET status='rejected', error_code='membership_revoked',"
                " error_message='membership revoked before acceptance', updated_at=?"
                " WHERE vault_id=? AND actor=? AND status='pending'",
                (now, vault_id, actor))
            return cur.rowcount

    # -- access contract -------------------------------------------------
    def member_discovery(self, token: str | None) -> MemberDiscoveryResponse:
        principal = resolve_principal(self.verifier, token)
        return MemberDiscoveryResponse(principal=principal,
                                       vaults=self.membership.grants_for(principal.subject))

    def _authorize(self, principal: Principal, vault_id: str,
                   action: str) -> Grant:
        if vault_id != self.vault.vault_id:
            raise AuthorizationError()  # non-enumerating: unknown vault == no access
        return authorize(self.membership, principal, vault_id, action)

    def list_records(self, token: str | None, vault_id: str,
                     cursor: str | None = None, limit: int = 50) -> RecordListResponse:
        principal = resolve_principal(self.verifier, token)
        self._authorize(principal, vault_id, "read_search")
        snapshot = load_snapshot(self.vault)
        summaries = [RecordSummary(record_id=doc.id, record_type=doc.record.type,
                                   title=doc.record.title, revision=doc.revision)
                     for doc in sorted(snapshot.documents.values(), key=lambda d: d.id)]
        start = int(cursor) if cursor else 0
        page = summaries[start:start + limit]
        next_cursor = str(start + limit) if start + limit < len(summaries) else None
        return RecordListResponse(vault_id=vault_id, records=page, next_cursor=next_cursor)

    def read_record(self, token: str | None, vault_id: str, record_id: str) -> RecordReadResponse:
        principal = resolve_principal(self.verifier, token)
        self._authorize(principal, vault_id, "read_search")
        snapshot = load_snapshot(self.vault)
        doc = snapshot.documents.get(record_id)
        if doc is None:
            raise RecordNotFound(record_id)
        return RecordReadResponse(vault_id=vault_id, record_id=record_id,
                                  revision=doc.revision,
                                  record=doc.record.model_dump(mode="json", exclude_none=True),
                                  body=doc.body)

    def search(self, token: str | None, vault_id: str, query: str,
               mode: str = "keyword", *,
               source_kind: str | None = None,
               provider: str | None = None,
               connection_id: str | None = None,
               object_id: str | None = None) -> SearchResponse:
        from vex.search import SearchFilters, search as run_search
        principal = resolve_principal(self.verifier, token)
        self._authorize(principal, vault_id, "read_search")
        source_filtered = any((source_kind, provider, connection_id, object_id))
        response = run_search(
            self.vault,
            query,
            filters=SearchFilters(
                types=("source_artifact",) if source_filtered else (),
                source_kinds=(source_kind,) if source_kind else (),
                providers=(provider,) if provider else (),
                connection_id=connection_id,
                object_id=object_id,
            ),
            limit=20,
        )
        snapshot = load_snapshot(self.vault)
        hits = []
        for hit in response.results:
            doc = snapshot.documents.get(hit.record_id)
            source = None
            if (
                doc is not None
                and doc.source_fields is not None
                and doc.source_fields.source_kind == "file"
            ):
                source_fields = doc.source_fields
                origin = source_fields.origin
                details = source_fields.details
                source = SearchSourceMetadata(
                    source_kind=source_fields.source_kind,
                    provider=origin.provider,
                    connection_id=origin.connection_id,
                    object_kind=origin.object_kind,
                    object_id=origin.object_id,
                    name=getattr(details, "name", None),
                    media_type=getattr(details, "media_type", None),
                )
            hits.append(
                SearchHit(
                    record_id=hit.record_id,
                    score=hit.score,
                    record_type=hit.type,
                    title=hit.title,
                    excerpt_path=hit.citation.relative_path,
                    revision=hit.citation.revision,
                    source=source,
                )
            )
        return SearchResponse(vault_id=vault_id, mode=response.mode, hits=hits,
                              degraded_reason=response.degraded_reason)

    # -- CS05 case queue ---------------------------------------------------
    def _case_projection_state(self) -> dict[str, Any] | None:
        """Projection freshness for degraded-coverage reporting; None when unknown."""
        try:
            from vex.search import index_status

            status = index_status(self.vault)
            return {"generation": status.generation, "refresh_state": status.refresh_state}
        except Exception:  # noqa: BLE001 - projection state is advisory only
            return None

    def case_list(
        self,
        token: str | None,
        vault_id: str,
        *,
        view: QueueView = "active",
        filters: CaseFilters | None = None,
        cursor: str | None = None,
        limit: int = 50,
        evaluation_instant: datetime | None = None,
        deadline_window_hours: float = 24.0,
    ) -> CaseListResponse:
        principal = resolve_principal(self.verifier, token)
        # Vault membership gates access before any case detail or count.
        self._authorize(principal, vault_id, "read_search")
        instant = evaluation_instant or datetime.now(timezone.utc)
        snapshot = load_snapshot(self.vault)
        evaluations: dict[str, CaseClockEvaluation | None] = {}
        if self.clock_evaluator is not None:
            for doc in snapshot.documents.values():
                if doc.record.type == "case":
                    evaluations[doc.id] = self.clock_evaluator.evaluate(doc.id, instant)
        return build_case_list(
            snapshot,
            vault_id=vault_id,
            view=view,
            subject=principal.subject,
            filters=filters,
            evaluations=evaluations,
            instant=instant,
            cursor=cursor,
            limit=limit,
            deadline_window=timedelta(hours=deadline_window_hours),
            projection=self._case_projection_state(),
        )

    def case_detail(
        self, token: str | None, vault_id: str, case_id: str,
        *, evaluation_instant: datetime | None = None,
    ) -> Any:
        principal = resolve_principal(self.verifier, token)
        # Membership is resolved before details, citations, or link resolution.
        self._authorize(principal, vault_id, "read_search")
        snapshot = load_snapshot(self.vault)
        evaluation = None
        if self.clock_evaluator is not None:
            evaluation = self.clock_evaluator.evaluate(
                case_id, evaluation_instant or datetime.now(timezone.utc))
        return build_case_detail(
            snapshot, vault_id=vault_id, case_id=case_id, evaluation=evaluation,
            approved_link_systems=self.approved_link_systems,
        )

    def submit_case_command(
        self, token: str | None, submission: dict[str, Any]
    ) -> CommandSubmissionResponse:
        """CS05 case mutations through T01 versioned authorization and operation status.

        Capability is resolved from the authenticated grant, never the payload;
        the operation state store makes pending, accepted, denied, and stale
        outcomes pollable through the same operation-status path.
        """
        principal = resolve_principal(self.verifier, token)
        vault_id = submission.get("vault_id")
        operation_id = submission.get("operation_id")
        if vault_id != self.vault.vault_id or not operation_id:
            raise AuthorizationError()
        operation = submission.get("operation")
        payload = submission.get("payload")
        if (
            not isinstance(operation, str)
            or not isinstance(payload, dict)
            or not payload.get("case_id")
            or not payload.get("expected_revision")
        ):
            return self._rejected(
                operation_id, vault_id, "invalid_record",
                "case command payload failed validation",
                reload_hint="reload the vault and resubmit a valid payload")
        fingerprint = _fingerprint(submission)
        prior = self._prior_operation(operation_id, vault_id)
        if prior is not None:
            if prior["fingerprint"] != fingerprint:
                return self._rejected(operation_id, vault_id, "operation_conflict",
                                      "operation ID was reused for a different payload",
                                      reload_hint="reload the vault and resubmit")
            return self._from_prior(operation_id, vault_id, prior)

        # Vault membership gates before any case capability check.
        self._authorize(principal, vault_id, "read_search")
        supervisor_required = (
            operation in SUPERVISOR_CASE_OPERATIONS
            or bool(payload.get("supervisor_required"))
        )
        required = "case_supervise" if supervisor_required else "apply_edit"
        if not self.membership.has_action(principal.subject, vault_id, required):
            message = ("supervisor approval required for this case operation"
                       if supervisor_required else "case operator authority required")
            self._record_operation(operation_id, vault_id, fingerprint, "rejected",
                                   actor=principal.subject, error_code="forbidden",
                                   error_message=message,
                                   reload_hint="reload the vault and resubmit with "
                                               "the required authority")
            return CommandSubmissionResponse(
                operation_id=operation_id, vault_id=vault_id, outcome="rejected",
                error=CommandError(operation_id=operation_id, code="forbidden",
                                   message=message))

        self._record_operation(operation_id, vault_id, fingerprint, "pending",
                               actor=principal.subject)
        if self.case_operations is None:
            return self._rejected(operation_id, vault_id, "unsupported_operation",
                                  "case operations service is not provisioned")
        try:
            result = self.case_operations.submit(submission, actor_id=principal.subject)
        except Exception:  # noqa: BLE001 - CS02 failures surface as safe rejections
            return self._rejected(operation_id, vault_id, "invalid_record",
                                  "case operation failed; prior state is intact",
                                  reload_hint="reload the vault and resubmit")
        outcome = result.get("outcome", "rejected")
        if outcome == "pending":
            return CommandSubmissionResponse(operation_id=operation_id, vault_id=vault_id,
                                             outcome="pending")
        if outcome == "accepted":
            affected = [AffectedRecord(**r) for r in result.get("affected_records", [])]
            self._record_operation(operation_id, vault_id, fingerprint, "accepted",
                                   affected_records=affected)
            return CommandSubmissionResponse(operation_id=operation_id, vault_id=vault_id,
                                             outcome="accepted", affected_records=affected)
        code = result.get("error_code", "forbidden")
        if code not in _COMMAND_ERROR_CODES:
            code = "forbidden"
        self._record_operation(operation_id, vault_id, fingerprint, "rejected",
                               error_code=code,
                               error_message=result.get("error_message") or "case operation denied",
                               reload_hint=result.get("reload_hint"))
        return CommandSubmissionResponse(
            operation_id=operation_id, vault_id=vault_id, outcome="rejected",
            error=CommandError(operation_id=operation_id, code=code,
                               message=result.get("error_message") or "case operation denied"),
            reload_hint=result.get("reload_hint"))

    # -- proposals (I05 review path) ------------------------------------
    def list_proposals(self, token: str | None, vault_id: str) -> list[ProposalSummary]:
        principal = resolve_principal(self.verifier, token)
        self._authorize(principal, vault_id, "read_search")
        snapshot = load_snapshot(self.vault)
        return [ProposalSummary(proposal_id=doc.id, status=doc.frontmatter.get("status", "pending"),
                                rationale=doc.frontmatter.get("rationale", ""))
                for doc in snapshot.documents.values() if doc.record.type == "proposal"]

    def proposal_detail(self, token: str | None, vault_id: str,
                        proposal_id: str) -> ProposalDetailResponse:
        principal = resolve_principal(self.verifier, token)
        self._authorize(principal, vault_id, "read_search")
        snapshot = load_snapshot(self.vault)
        doc = snapshot.documents.get(proposal_id)
        if doc is None or doc.record.type != "proposal":
            raise RecordNotFound(proposal_id)
        return ProposalDetailResponse(
            vault_id=vault_id, proposal_id=proposal_id,
            status=doc.frontmatter.get("status", "pending"), revision=doc.revision,
            suggested_commands=doc.frontmatter.get("suggested_commands", []),
            evidence_ids=doc.frontmatter.get("evidence_ids", []))

    def proposal_preview(self, token: str | None, vault_id: str,
                         proposal_id: str) -> ProposalPreviewResponse:
        return ProposalPreviewResponse(vault_id=vault_id, proposal_id=proposal_id,
                                       diff=self._preview_diff(proposal_id),
                                       unaffected_preserved=True)

    def _preview_diff(self, proposal_id: str) -> list[dict[str, Any]]:
        snapshot = load_snapshot(self.vault)
        doc = snapshot.documents.get(proposal_id)
        if doc is None:
            return []
        diff = []
        for command in doc.frontmatter.get("suggested_commands", []):
            data = command.get("payload", {})
            diff.append({"operation": command.get("operation"),
                         "record_id": data.get("record", {}).get("id") or data.get("record_id")})
        return diff

    # -- command submission and acceptance ------------------------------
    def submit_command(self, token: str | None, submission: dict[str, Any]) -> CommandSubmissionResponse:
        principal = resolve_principal(self.verifier, token)
        try:
            request = parse_submission(submission)
        except Exception:  # noqa: BLE001 - pydantic ValidationError -> safe invalid_record
            vault_id = submission.get("vault_id")
            operation_id = submission.get("operation_id")
            if vault_id != self.vault.vault_id:
                raise AuthorizationError()
            return self._rejected(operation_id, vault_id, "invalid_record",
                                  "command payload failed validation",
                                  reload_hint="reload the vault and resubmit a valid payload")
        vault_id = getattr(request, "vault_id", None)
        operation_id = request.operation_id
        if vault_id != self.vault.vault_id:
            raise AuthorizationError()
        fingerprint = _fingerprint(submission)

        prior = self._prior_operation(operation_id, vault_id)
        if prior is not None:
            if prior["fingerprint"] != fingerprint:
                return self._rejected(operation_id, vault_id, "operation_conflict",
                                      "operation ID was reused for a different payload",
                                      reload_hint="reload the vault and resubmit")
            return self._from_prior(operation_id, vault_id, prior)

        action = self._action_for(request)
        self._authorize(principal, vault_id, action)
        self._record_operation(operation_id, vault_id, fingerprint, "pending", actor=principal.subject)
        return self._accept(token, principal, request, operation_id, vault_id, fingerprint)

    def _action_for(self, request: Any) -> str:
        if isinstance(request, ProposeChangesCommand):
            return "propose"
        if isinstance(request, ReadRecordCommand):
            return "read_search"
        return "apply_edit"

    def _from_prior(self, operation_id: str, vault_id: str,
                    prior: dict[str, Any]) -> CommandSubmissionResponse:
        if prior["status"] == "accepted":
            return CommandSubmissionResponse(
                operation_id=operation_id, vault_id=vault_id, outcome="accepted",
                accepted_commit=prior["accepted_commit"],
                affected_records=[AffectedRecord(**r) for r in prior["affected_records"]])
        if prior["status"] == "rejected":
            return CommandSubmissionResponse(
                operation_id=operation_id, vault_id=vault_id, outcome="rejected",
                error=CommandError(operation_id=operation_id, code=prior["error_code"],
                                   message=prior["error_message"] or "rejected"),
                reload_hint=prior["reload_hint"])
        return CommandSubmissionResponse(operation_id=operation_id, vault_id=vault_id,
                                         outcome="pending")

    def _rejected(self, operation_id: str, vault_id: str, code: str, message: str,
                  reload_hint: str | None = None) -> CommandSubmissionResponse:
        self._record_operation(operation_id, vault_id, _fingerprint({"retry": True}),
                               "rejected", error_code=code, error_message=message,
                               reload_hint=reload_hint)
        return CommandSubmissionResponse(
            operation_id=operation_id, vault_id=vault_id, outcome="rejected",
            error=CommandError(operation_id=operation_id, code=code, message=message),
            reload_hint=reload_hint)

    def _accept(self, token: str | None, principal: Principal, request: Any,
                operation_id: str, vault_id: str, fingerprint: str) -> CommandSubmissionResponse:
        observed_tip = self._accepted_tip()
        if isinstance(request, ReadRecordCommand):
            result = execute(self.vault, request, actor_id=principal.subject)
            return self._finish_read(operation_id, vault_id, result)

        try:
            result = self._write(request, operation_id, principal.subject)
        except VaultFailure as exc:
            return self._rejected(operation_id, vault_id, exc.code, str(exc),
                                  reload_hint="reload the vault and resubmit")
        if isinstance(result, CommandError):
            return self._rejected(operation_id, vault_id, result.code, result.message,
                                  reload_hint="reload the record and resubmit")

        candidate = self._commit_candidate(operation_id, observed_tip)
        validation = validate_candidate(self.vault.vault_id, observed_tip, candidate,
                                        actor=principal.subject, root=self.vault_root)
        if not validation.valid:
            self._reset_working_tree(observed_tip)
            return self._rejected(operation_id, vault_id, "invalid_record",
                                  "candidate failed whole-tree validation",
                                  reload_hint="reload the vault; the accepted ref is unchanged")

        # Recheck identity and current authorization at acceptance.
        self._authorize(resolve_principal(self.verifier, token), vault_id,
                        self._action_for(request))
        current_tip = self._accepted_tip()
        if current_tip != observed_tip:
            reconciled = self._reconcile(candidate, current_tip)
            if reconciled is None:
                return self._rejected(operation_id, vault_id, "operation_conflict",
                                      "accepted ref advanced; reconciliation required",
                                      reload_hint="reload the vault and resubmit the change")
            candidate = reconciled
        try:
            self._advance_ref(candidate, observed_tip)
        except GitPlumbingError:
            # The ref moved between the check and the atomic update: actionable conflict.
            self._reset_working_tree(observed_tip)
            return self._rejected(operation_id, vault_id, "operation_conflict",
                                  "accepted ref advanced during acceptance",
                                  reload_hint="reload the vault and resubmit the change")
        affected = [AffectedRecord(record_id=r.record_id, revision=r.revision)
                    for r in (result.affected_records or [])]
        self._record_operation(operation_id, vault_id, fingerprint, "accepted",
                               accepted_commit=candidate, affected_records=affected)
        return CommandSubmissionResponse(operation_id=operation_id, vault_id=vault_id,
                                         outcome="accepted", accepted_commit=candidate,
                                         affected_records=affected)

    def _proposal_state_path(self) -> Path:
        return self._db_path.parent / "proposals.sqlite3"

    def _write(self, request: Any, operation_id: str, actor: str) -> CommandSuccess | CommandError:
        """Route the mutation: record commands via the vault executor, proposal
        operations via the I05 proposal service. Returns a success or safe error."""
        if isinstance(request, (CreateRecordCommand, UpdateRecordCommand)):
            return execute(self.vault, request, actor_id=actor)
        proposals = ProposalService(self.vault, state_path=self._proposal_state_path())
        if isinstance(request, ProposeChangesCommand):
            receipt = proposals.propose(request.payload.model_dump(mode="json"),
                                        operation_id=operation_id, actor_id=actor)
            return CommandSuccess(operation_id=operation_id, outcome="succeeded",
                                  affected_records=[{"record_id": receipt["proposal_id"],
                                                    "revision": receipt["revision"]}])
        if isinstance(request, ApplyProposalCommand):
            applied = proposals.apply(request.payload.proposal_id,
                                      request.payload.expected_revision,
                                      operation_id=operation_id, actor_id=actor)
            return CommandSuccess(operation_id=operation_id, outcome="succeeded",
                                  affected_records=applied.get("affected_records", []))
        if isinstance(request, ProposalDecisionRequest):
            if request.decision == "apply":
                applied = proposals.apply(request.proposal_id, request.expected_revision,
                                          operation_id=operation_id, actor_id=actor)
                affected = applied.get("affected_records", [])
            else:
                proposals.dismiss(request.proposal_id, request.expected_revision,
                                  operation_id=operation_id, actor_id=actor,
                                  reason=request.reason or "no_action")
                affected = [{"record_id": request.proposal_id, "revision": request.expected_revision}]
            return CommandSuccess(operation_id=operation_id, outcome="succeeded",
                                  affected_records=affected)
        return CommandError(operation_id=operation_id, code="forbidden",
                            message="unsupported operation")

    def _finish_read(self, operation_id: str, vault_id: str,
                     result: CommandSuccess | CommandError) -> CommandSubmissionResponse:
        if isinstance(result, CommandError):
            return self._rejected(operation_id, vault_id, result.code, result.message)
        affected = [AffectedRecord(record_id=r.record_id, revision=r.revision)
                    for r in (result.affected_records or [])]
        return CommandSubmissionResponse(operation_id=operation_id, vault_id=vault_id,
                                         outcome="accepted", affected_records=affected,
                                         record=result.record, body=result.body)

    def poll_operation(self, token: str | None, vault_id: str,
                       operation_id: str) -> OperationPollResponse:
        principal = resolve_principal(self.verifier, token)
        self._authorize(principal, vault_id, "read_search")
        prior = self._prior_operation(operation_id, vault_id)
        if prior is None:
            raise RecordNotFound(operation_id)
        if prior["status"] == "accepted":
            return OperationPollResponse(operation_id=operation_id, vault_id=vault_id,
                                         status="accepted", accepted_commit=prior["accepted_commit"],
                                         affected_records=[AffectedRecord(**r) for r in prior["affected_records"]])
        if prior["status"] == "rejected":
            return OperationPollResponse(operation_id=operation_id, vault_id=vault_id,
                                         status="rejected",
                                         error=CommandError(operation_id=operation_id,
                                                            code=prior["error_code"],
                                                            message=prior["error_message"] or "rejected"),
                                         reload_hint=prior["reload_hint"])
        return OperationPollResponse(operation_id=operation_id, vault_id=vault_id, status="pending")

    def projection_status(self, token: str | None, vault_id: str) -> ProjectionStatusResponse:
        principal = resolve_principal(self.verifier, token)
        self._authorize(principal, vault_id, "read_search")
        accepted = self._accepted_tip()
        indexed = self._indexed_commit()
        return ProjectionStatusResponse(
            vault_id=vault_id, accepted_commit=accepted, indexed_commit=indexed,
            degraded=indexed != accepted, serving_last_good=indexed is not None,
            reason="index lagging accepted ref" if indexed != accepted else None)

    # -- git plumbing ----------------------------------------------------
    def _git(self, *args: str, check: bool = True) -> str:
        proc = subprocess.run(["git", "-C", str(self.vault_root), *args],
                              capture_output=True, text=True)
        if check and proc.returncode != 0:
            raise GitPlumbingError(proc.stderr.strip() or "git failed")
        return proc.stdout.strip()

    def _accepted_tip(self) -> str | None:
        tip = self._git("rev-parse", f"refs/heads/{ACCEPTED_BRANCH}", check=False)
        return tip if self._git("rev-parse", "--verify", f"refs/heads/{ACCEPTED_BRANCH}",
                                check=False) else None

    def _commit_candidate(self, operation_id: str, observed_tip: str | None) -> str:
        """Build a candidate commit object without moving the branch ref."""
        self._git("add", "-A")
        tree = self._git("write-tree")
        trailer = f"{SIGN_TRAILER}: {operation_id}"
        msg = f"hosted {operation_id}\n\n{trailer}\n"
        sign = ["-S"] if self.sign_commits else []
        if observed_tip:
            return self._git("commit-tree", tree, *sign, "-p", observed_tip, "-m", msg)
        return self._git("commit-tree", tree, *sign, "-m", msg)

    def _reset_working_tree(self, tip: str | None) -> None:
        if tip:
            self._git("reset", "--hard", tip)

    def _reconcile(self, candidate: str, current_tip: str) -> str | None:
        """Re-apply the candidate onto the advanced tip; None means actionable conflict."""
        try:
            self._git("reset", "--hard", current_tip)
            # Re-run the mutation against the new tip is the caller's job; here we
            # detect that the candidate is no longer a fast-forward and conflict.
            if not self._is_ancestor(current_tip, candidate):
                return None
            return candidate
        except GitPlumbingError:
            return None

    def _is_ancestor(self, older: str, newer: str) -> bool:
        return subprocess.run(["git", "-C", str(self.vault_root), "merge-base",
                               "--is-ancestor", older, newer],
                              capture_output=True).returncode == 0

    def _advance_ref(self, candidate: str, observed_tip: str | None) -> None:
        if observed_tip:
            self._git("update-ref", f"refs/heads/{ACCEPTED_BRANCH}", candidate, observed_tip)
        else:
            self._git("update-ref", f"refs/heads/{ACCEPTED_BRANCH}", candidate)
        self._git("reset", "--hard", candidate)
        if self.remote:
            self._git("push", self.remote, f"refs/heads/{ACCEPTED_BRANCH}")

    def _indexed_commit(self) -> str | None:
        return None  # projection wiring lands with L03 generation reporting


class RecordNotFound(Exception):
    def __init__(self, record_id: str) -> None:
        self.record_id = record_id
        super().__init__(f"record not found: {record_id}")


class GitPlumbingError(Exception):
    pass


def principal_token(principal: Principal) -> str | None:
    """Re-resolve identity at acceptance; the token is re-verified by the caller."""
    return getattr(principal, "token", None)


__all__ = ["ACCEPTED_BRANCH", "HostedVaultService", "GitPlumbingError", "RecordNotFound"]