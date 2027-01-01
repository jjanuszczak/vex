"""CS04 reviewed support intake orchestration.

Wraps I01 durable capture, I05 private proposal decisions, the injected CS02
case-operations boundary, and the vault batch writer. Private candidate review
stays with the actor authorized to open device-local evidence; the hosted queue
renders only authorized accepted records (CS05). Restricted evidence remains in
the encrypted local store and is never attached to published records.

The reviewed case plan is stored outside Git next to the intake state so apply
can recheck targets, replay idempotently, and require a fresh review when the
plan or evidence goes stale without disturbing accepted cases.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from vex.intake import IntakeService, PolicyRule
from vex.intake.evidence import EvidenceError, EvidenceStore, MacOSKeychain
from vex.source_contract import validate_source_input
from vex.triage import TriageService
from vex.vault import Vault, load_snapshot

from .binding import (
    SupportBinding,
    SupportBindingError,
    activate_support_connection,
    verify_preflight,
)
from .case_ops import CaseCommandRequest, CaseCommandResult, CaseOperations
from .matching import MatchResult, match_candidate
from .plan import SpecialistReferenceRequired, build_case_plan, build_rationale


class SupportFailure(Exception):
    """Sanitized support intake failure with a stable machine readable code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class SupportIntakeService:
    """Reviewed support intake for one vault and one bound support mailbox."""

    def __init__(
        self,
        vault: Vault,
        *,
        binding: SupportBinding,
        case_operations: CaseOperations,
        intake_state_path: str | Path | None = None,
        triage_state_path: str | Path | None = None,
        evidence_store: EvidenceStore | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        if binding.vault_id != vault.vault_id:
            raise SupportBindingError("vault_scope", "binding belongs to a different vault")
        self.vault = vault
        self.binding = binding
        self.case_operations = case_operations
        self.clock = clock or (lambda: datetime.now(UTC))
        self.intake = IntakeService(vault, state_path=intake_state_path)
        self.triage = TriageService(
            vault,
            intake_state_path=intake_state_path,
            triage_state_path=triage_state_path,
        )
        self._evidence_store_override = evidence_store
        self._init_plan_store()

    # --- Binding and activation -------------------------------------------------

    @property
    def model_processing(self) -> str:
        return "approved" if self.binding.connected_model_approved else "disabled"

    def preflight(self) -> dict[str, Any]:
        """Sanitized pre-live checklist; live access happens only after it passes."""
        return verify_preflight(self.binding)

    def activate(self) -> IntakeService:
        """Verify the binding and configure I01's durable capture policy."""
        service = activate_support_connection(self.vault, self.binding,
                                              state_path=str(self.intake.path))
        self._share_evidence_store()
        return service

    def _share_evidence_store(self) -> None:
        """One encrypted store serves capture and review for this connection."""
        if self._evidence_store_override is not None:
            self.intake.evidence_store = self._evidence_store_override
            self.triage.evidence_store = self._evidence_store_override
            return
        root = Path(os.environ.get(
            "VEX_EVIDENCE_DIR", Path.home() / ".local" / "share" / "vex" / "evidence"
        ))
        store = EvidenceStore(root, MacOSKeychain(), clock=self.clock,
                             forbidden_roots=(self.vault.root, Path.cwd()))
        self.intake.evidence_store = store
        self.triage.evidence_store = store

    def _store(self) -> EvidenceStore:
        if self._evidence_store_override is not None:
            self.intake.evidence_store = self._evidence_store_override
            self.triage.evidence_store = self._evidence_store_override
            return self._evidence_store_override
        self._share_evidence_store()
        assert self.intake.evidence_store is not None
        return self.intake.evidence_store

    # --- Durable reviewed-plan store (outside Git) ------------------------------

    def _plan_db(self) -> sqlite3.Connection:
        path = self.intake.path.parent / "support_plans.sqlite3"
        db = sqlite3.connect(path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS support_plans(
                proposal_id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL,
                match_json TEXT NOT NULL, source_json TEXT NOT NULL,
                artifact_id TEXT NOT NULL, policy_version TEXT NOT NULL,
                created_at TEXT NOT NULL, applied_case_ids TEXT NOT NULL DEFAULT '[]'
            );
        """)
        return db

    def _init_plan_store(self) -> None:
        db = self._plan_db()
        db.close()

    def _store_plan(self, proposal_id: str, candidate_id: str, match: MatchResult,
                    source: Any, artifact_id: str) -> None:
        with self._plan_db() as db:
            db.execute("INSERT OR REPLACE INTO support_plans VALUES(?,?,?,?,?,?,?,?)",
                       (proposal_id, candidate_id, match.model_dump_json(),
                        source.model_dump_json(exclude_none=True), artifact_id,
                        self.binding.policy_version, self.clock().isoformat(), "[]"))

    def _applied_case_ids(self, proposal_id: str) -> list[str]:
        with self._plan_db() as db:
            row = db.execute("SELECT applied_case_ids FROM support_plans WHERE proposal_id=?",
                             (proposal_id,)).fetchone()
        return json.loads(row["applied_case_ids"]) if row else []

    def _mark_applied(self, proposal_id: str, case_ids: list[str]) -> None:
        if not case_ids:
            return
        with self._plan_db() as db:
            row = db.execute("SELECT applied_case_ids FROM support_plans WHERE proposal_id=?",
                             (proposal_id,)).fetchone()
            merged = sorted(set(json.loads(row["applied_case_ids"])) | set(case_ids))
            db.execute("UPDATE support_plans SET applied_case_ids=? WHERE proposal_id=?",
                       (json.dumps(merged), proposal_id))

    def _load_plan(self, proposal_id: str) -> sqlite3.Row:
        with self._plan_db() as db:
            row = db.execute("SELECT * FROM support_plans WHERE proposal_id=?",
                             (proposal_id,)).fetchone()
        if row is None:
            raise SupportFailure("proposal_unavailable",
                                "no reviewed support plan is stored for this proposal")
        return row

    # --- Capture ---------------------------------------------------------------

    def run_poll(self, adapter: Any, *, page_budget: int = 10) -> dict[str, Any]:
        """Drive I02's adapter through I01; the checkpoint moves only after durable capture."""
        return self.intake.run_poll(adapter, connection_id=self.binding.connection_id,
                                    page_budget=page_budget)

    # --- Review and proposal ----------------------------------------------------

    def _check_actor(self, policy: PolicyRule, actor_id: str) -> None:
        if not policy.confirm_audience:
            raise SupportFailure("audience_confirmation_required",
                                "the connection publication audience is not confirmed")
        if not policy.capture_review_evidence or policy.actor_id != actor_id:
            raise SupportFailure("forbidden", "actor is not authorized to review this candidate")

    def _load_candidate(self, candidate_id: str, actor_id: str):
        source, policy, connection_id = self.intake.load_review_candidate(candidate_id)
        self._check_actor(policy, actor_id)
        if not source.evidence_ref or "@" not in source.evidence_ref:
            raise SupportFailure("evidence_unavailable",
                                "candidate has no captured private evidence")
        reference, revision = source.evidence_ref.split("@", 1)
        try:
            result = self._store().read(
                reference=reference, revision=revision, vault_id=self.vault.vault_id,
                connection_id=connection_id, actor_id=actor_id,
                allowed_actor_id=policy.actor_id or "",
            )
        except EvidenceError as exc:
            code = str(exc)
            if code in {"evidence_expired", "evidence_unavailable", "evidence_scope_denied"}:
                raise SupportFailure(code, "restricted evidence is unavailable or expired") from exc
            raise SupportFailure("evidence_unavailable",
                                "restricted evidence cannot be read") from exc
        return source, policy, connection_id, result

    def _match(self, candidate_id: str, actor_id: str):
        source, policy, connection_id, evidence = self._load_candidate(candidate_id, actor_id)
        snapshot = load_snapshot(self.vault)
        accepted = self.intake.accepted_sources()
        evidence_text = evidence.get("content") if evidence.get("state") == "present" else None
        match = match_candidate(
            snapshot=snapshot, accepted=accepted, source=source,
            evidence_text=evidence_text, binding=self.binding,
        )
        return match, source, policy, connection_id

    def review(self, candidate_id: str, *, actor_id: str) -> dict[str, Any]:
        """Return the sanitized match and plan preview; publishes nothing."""
        match, source, policy, connection_id = self._match(candidate_id, actor_id)
        artifact_hint = _candidate_artifact_id(self.vault.vault_id, source, connection_id)
        return {
            "candidate_id": candidate_id,
            "status": match.status,
            "reason": match.reason,
            "case_id": match.case_id,
            "case_revision": match.case_revision,
            "case_status": match.case_status,
            "suggestions": [item.model_dump() for item in match.suggestions],
            "specialist_category": match.specialist_category,
            "receipt_only": match.receipt_only,
            "multiple_requests": match.multiple_requests,
            "private_review": match.private_review,
            "model_processing": match.model_processing,
            "source_object_id": source.origin.object_id,
            "source_revision": source.origin.revision,
            "planned_artifact_id": artifact_hint,
            "connection_id": connection_id,
        }

    def stage(self, candidate_id: str, *, actor_id: str) -> dict[str, Any]:
        """Stage the source-publication proposal through I05; case effects apply later."""
        preflight = verify_preflight(self.binding)
        if not preflight["ok"]:
            failed = [item["check"] for item in preflight["checks"] if not item["ok"]]
            raise SupportFailure("preflight_failed",
                                "binding preflight incomplete: " + ", ".join(failed))
        match, source, policy, connection_id = self._match(candidate_id, actor_id)
        artifact_id = _candidate_artifact_id(self.vault.vault_id, source, connection_id)
        rationale = build_rationale(match, self.binding, artifact_id)
        staged = self.triage.stage_candidate(candidate_id, actor_id=actor_id,
                                             effects={"rationale": rationale})
        self._store_plan(staged["proposal_id"], candidate_id, match, source, artifact_id)
        return {**staged, "match_status": match.status, "planned_artifact_id": artifact_id}

    # --- Decision and apply -----------------------------------------------------

    def decide(
        self,
        proposal_id: str,
        action: str,
        *,
        expected_revision: str,
        operation_id: str,
        actor_id: str,
        effect_ids: list[str] | None = None,
        specialist_reference: str | None = None,
        confirm_request_for_information: bool = False,
    ) -> dict[str, Any]:
        """Apply an approved decision: source through I05, case effects through CS02."""
        if action not in {"apply", "dismiss", "defer"}:
            raise SupportFailure("unsupported_operation", "unknown support decision")
        if action in {"dismiss", "defer"}:
            reason_code = "other" if action == "dismiss" else "operator_deferred"
            result = self.triage.decide_candidate(
                proposal_id, action, expected_revision=expected_revision,
                operation_id=operation_id, actor_id=actor_id, reason_code=reason_code,
            )
            return {"status": result["status"], "proposal_id": proposal_id}

        preflight = verify_preflight(self.binding)
        if not preflight["ok"]:
            failed = [item["check"] for item in preflight["checks"] if not item["ok"]]
            raise SupportFailure("preflight_failed",
                                "binding preflight incomplete: " + ", ".join(failed))

        plan = self._load_plan(proposal_id)
        match = MatchResult.model_validate_json(plan["match_json"])
        source = validate_source_input(json.loads(plan["source_json"]))
        artifact_id = plan["artifact_id"]

        _, policy = self.intake.configured_connection(self.binding.connection_id)
        self._check_actor(policy, actor_id)

        try:
            operations, note = build_case_plan(
                match, binding=self.binding, source=source, artifact_id=artifact_id,
                actor_id=actor_id, specialist_reference=specialist_reference,
                confirm_request_for_information=confirm_request_for_information,
            )
        except SpecialistReferenceRequired as exc:
            raise SupportFailure("specialist_reference_required", str(exc)) from exc
        self._recheck_targets(match, operations, self._applied_case_ids(proposal_id))

        proposal = self.triage.private_review(proposal_id, actor_id=actor_id)
        if proposal is not None and proposal.get("source_published"):
            # The source was already published through this candidate's earlier
            # approval: run only the case effects. Approved source-only publication
            # stays resumable through the existing I05 state.
            case_results = self._run_case_operations(operations)
            self._mark_applied(proposal_id, [item["case_id"] for item in case_results
                                             if item["case_id"]])
            return {
                "status": "source_published",
                "proposal_id": proposal_id,
                "match_status": match.status,
                "note": note,
                "case_operations": case_results,
                "case_ids": [item["case_id"] for item in case_results if item["case_id"]],
            }

        # Source publication first: a later stale case operation leaves the published
        # source intact and the case effects resumable through the I05 follow-up state.
        review_revision = proposal["review_revision"] if proposal else expected_revision
        source_result = self.triage.decide_candidate(
            proposal_id, "apply", expected_revision=review_revision,
            operation_id=operation_id, actor_id=actor_id, effect_ids=effect_ids or [],
        )
        snapshot = load_snapshot(self.vault)
        published = snapshot.documents.get(artifact_id)
        if published is None or not published.source_fields:
            raise SupportFailure("stale_review",
                                "published source identity no longer matches the reviewed plan")

        case_results = self._run_case_operations(operations)
        self._mark_applied(proposal_id, [item["case_id"] for item in case_results
                                         if item["case_id"]])
        return {
            "status": source_result["status"],
            "proposal_id": proposal_id,
            "match_status": match.status,
            "note": note,
            "case_operations": case_results,
            "case_ids": [item["case_id"] for item in case_results if item["case_id"]],
        }

    def _run_case_operations(self, operations: list[CaseCommandRequest]) -> list[dict[str, Any]]:
        case_results: list[dict[str, Any]] = []
        for request in operations:
            result = self._run_case_command(request)
            case_results.append({
                "command": request.command,
                "operation_id": request.operation_id,
                "outcome": result.outcome,
                "case_id": result.case_id,
                "revision": result.revision,
            })
            if result.outcome in {"stale", "conflict", "denied", "invalid"}:
                # The source stays published (resumable); case effects need fresh review.
                raise SupportFailure(
                    "case_" + result.outcome,
                    f"case operation {request.command} returned {result.outcome}; "
                    "the accepted case is preserved and the case effects need fresh review",
                )
        return case_results

    def _run_case_command(self, request: CaseCommandRequest) -> CaseCommandResult:
        method = getattr(self.case_operations, request.command)
        try:
            return method(request)
        except Exception as exc:  # CS02 surfaces typed outcomes; map unexpected failures
            code = getattr(exc, "code", None)
            if code in {"stale_revision", "stale_snapshot"}:
                return CaseCommandResult(outcome="stale")
            if code == "operation_conflict":
                return CaseCommandResult(outcome="conflict")
            if code == "forbidden":
                return CaseCommandResult(outcome="denied")
            raise SupportFailure("case_operation_failed",
                                f"case operation {request.command} failed") from exc

    def _recheck_targets(self, match: MatchResult, operations: list[CaseCommandRequest],
                         applied_case_ids: list[str] | None = None) -> None:
        """Recheck targets, role, audience and source uniqueness at apply time."""
        snapshot = load_snapshot(self.vault)
        applied = set(applied_case_ids or [])
        for request in operations:
            if request.command == "new":
                account = snapshot.documents.get(request.payload.get("account_id") or "")
                if account is None or account.record.type != "account":
                    raise SupportFailure("stale_review", "target Account is no longer available")
                reporter_id = request.payload.get("reporter_contact_id")
                if reporter_id:
                    reporter = snapshot.documents.get(reporter_id)
                    if reporter is None or reporter.record.type != "contact":
                        raise SupportFailure("stale_review",
                                            "target Contact is no longer available")
                continue
            case = snapshot.documents.get(request.payload.get("case_id") or "")
            if case is None or case.record.type != "case":
                raise SupportFailure("stale_review", "target Case is no longer available")
            if request.expected_revision and case.revision != request.expected_revision:
                raise SupportFailure("stale_review",
                                    "target Case changed since review; a fresh review is required")
        primary = next((request.payload.get("primary_source_id")
                        for request in operations if request.command == "new"), None)
        if primary:
            for doc in snapshot.documents.values():
                if doc.record.type == "case" and doc.record.primary_source_id == primary:
                    if doc.id in applied:
                        # Idempotent replay: this plan already created the claiming case.
                        continue
                    raise SupportFailure("stale_review",
                                         "the source is already claimed by an accepted case")


def _candidate_artifact_id(vault_id: str, source: Any, connection_id: str) -> str:
    """Mirror I05's deterministic Source Artifact identity before publication."""
    source_key = json.dumps(
        [vault_id, source.origin.provider, connection_id,
         source.origin.object_kind, source.origin.object_id],
        separators=(",", ":"),
    )
    return "src_" + hashlib.sha256(source_key.encode()).hexdigest()[:24]