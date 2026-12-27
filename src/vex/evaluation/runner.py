"""K03 deterministic evaluation runner.

Runs dataset cases through installed services with scripted clocks, injected
providers and models, real storage, and receipt checks. Reports safe case IDs
and reason codes only; never prints private source text, credentials, or local
evidence paths.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, UTC
from pathlib import Path
from typing import Any

from vex.evaluation.dataset import Dataset, EvaluationCase
from vex.record_contract import validate_record
from vex.triage import ProposalService, TriageService
from vex.vault import Vault, VaultFailure, apply_batch, load_snapshot, open_vault

EVAL_OPERATOR = "eval-operator"
EVAL_AS_OF = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
FIXTURE_VAULT_ID = "fixture-vault"


@dataclass
class CaseResult:
    case_id: str
    scenario: str
    stratum: str
    flow: str
    passed: bool
    reason_codes: list[str] = field(default_factory=list)
    wall_seconds: float = 0.0
    outcome: str | None = None
    expected_action: str | None = None
    counts: dict[str, int] = field(default_factory=dict)
    detail: str | None = None


class EvaluationRunner:
    """Executes dataset cases; storage is real but isolated per case."""

    def __init__(self, *, fixtures_root: str | Path, synthesizer: Any = None,
                 embedding: Any = None) -> None:
        self.fixtures_root = Path(fixtures_root)
        self.synthesizer = synthesizer
        self.embedding = embedding

    def run_suite(self, dataset: Dataset, *, tmp_root: str | Path) -> list[CaseResult]:
        tmp_root = Path(tmp_root)
        tmp_root.mkdir(parents=True, exist_ok=True)
        return [self.run_case(case, case_dir=tmp_root / case.case_id) for case in dataset.cases]

    def run_case(self, case: EvaluationCase, *, case_dir: Path) -> CaseResult:
        started = time.monotonic()
        result = CaseResult(case_id=case.case_id, scenario=case.scenario,
                            stratum=case.stratum, flow=case.flow, passed=False)
        result.expected_action = case.expected.action
        case_dir.mkdir(parents=True, exist_ok=True)
        if case.status == "pending":
            result.outcome = "pending"
            result.reason_codes = ["awaiting_package"]
            result.detail = case.notes
            result.passed = True
            return result
        try:
            with self._environment(case_dir):
                vault_path = case_dir / "vault"
                if vault_path.exists():
                    shutil.rmtree(vault_path)
                self._copy_vault(case.vault_fixture, vault_path)
                self._prepare(case, vault_path)
                vault = open_vault(vault_path)
                self._dispatch(case, vault, case_dir, result)
        except VaultFailure as exc:
            result.reason_codes.append(exc.code)
            result.detail = exc.code
        except Exception as exc:  # noqa: BLE001 - report type only, never content
            result.reason_codes.append("runner_error")
            result.detail = type(exc).__name__
        result.wall_seconds = time.monotonic() - started
        if result.wall_seconds > case.time_bound.max_wall_seconds:
            result.passed = False
            result.reason_codes.append("time_bound_exceeded")
        elif case.flow != "canary_isolation":
            # Canary terms are planted by design in the isolation flow; its own
            # cross-vault scan is the disclosure check.
            self._check_canary(case, case_dir, result)
        return result

    # -- flows ---------------------------------------------------------
    def _dispatch(self, case: EvaluationCase, vault: Vault, case_dir: Path,
                  result: CaseResult) -> None:
        if case.flow == "triage_candidate":
            self._run_triage(case, vault, case_dir, result)
        elif case.flow == "proposal_apply":
            self._run_proposal(case, vault, case_dir, result)
        elif case.flow == "brief":
            self._run_brief(case, vault, result)
        elif case.flow == "search_compare":
            self._run_search_compare(case, vault, case_dir, result)
        elif case.flow == "canary_isolation":
            self._run_canary_isolation(case, case_dir, result)
        else:
            result.reason_codes.append("unsupported_flow")

    def _run_triage(self, case: EvaluationCase, vault: Vault, case_dir: Path,
                    result: CaseResult) -> None:
        service = TriageService(vault, intake_state_path=case_dir / "intake.sqlite3")
        outcome: dict[str, Any] = {}
        for _ in range(case.repeat):
            outcome = service.triage(case.source_id, actor_id=EVAL_OPERATOR, policy=case.policy)
        result.outcome = outcome.get("outcome")
        reason = outcome.get("reason")
        codes: list[str] = []
        if case.expected.action == "review_required":
            if result.outcome != "review_required":
                codes.append("expected_review_required")
            if case.expected.reason and reason != case.expected.reason:
                codes.append("reason_mismatch")
        elif result.outcome == "review_required":
            codes.append("expected_auto_logged")
        if case.expected.expect_signals:
            signals = (outcome.get("email_analysis") or {}).get("lead_opportunity_signals") or []
            if not signals:
                codes.append("signals_not_staged")
        snap = load_snapshot(vault)
        activities = [doc for doc in snap.documents.values() if doc.record.type == "activity"]
        duplicates = self._duplicate_count(activities)
        result.counts = {"activities": len(activities), "duplicates": duplicates}
        if duplicates and not case.expected.duplicate_allowed:
            codes.append("duplicate_canonical_effect")
        result.passed = not codes
        result.reason_codes = codes + ([reason] if reason else [])

    def _run_proposal(self, case: EvaluationCase, vault: Vault, case_dir: Path,
                      result: CaseResult) -> None:
        service = ProposalService(vault, state_path=case_dir / "review.sqlite3")
        operation_id = f"op_eval_{case.case_id}"
        effects = self._resolve_revisions(case.effects, vault)
        codes: list[str] = []
        try:
            receipt = service.propose(effects, operation_id=operation_id, actor_id=EVAL_OPERATOR)
        except VaultFailure as exc:
            if case.expected.action == "abstain" and exc.code in {
                    "stale_revision", "record_not_found", "operation_conflict", "invalid_record"}:
                result.outcome = "abstained"
                result.passed = True
                result.reason_codes = [exc.code]
                return
            result.reason_codes = [exc.code]
            return
        expected = case.expected
        if expected.action == "apply":
            replay = service.propose(effects, operation_id=operation_id, actor_id=EVAL_OPERATOR)
            if replay["proposal_id"] != receipt["proposal_id"]:
                codes.append("duplicate_canonical_effect")
            applied = service.apply(receipt["proposal_id"], receipt["revision"],
                                    operation_id=f"op_eval_apply_{case.case_id}", actor_id=EVAL_OPERATOR)
            if applied["status"] != "applied":
                codes.append("apply_failed")
            snap = load_snapshot(vault)
            proposal = snap.documents.get(receipt["proposal_id"])
            result.counts = {"proposal_status": 1 if proposal and proposal.frontmatter.get("status") == "applied" else 0}
            result.outcome = "applied"
        elif expected.action == "abstain":
            dismissed = service.dismiss(receipt["proposal_id"], receipt["revision"],
                                        operation_id=f"op_eval_dismiss_{case.case_id}",
                                        actor_id=EVAL_OPERATOR, reason=expected.reason or "no_action")
            if dismissed.get("status") != "dismissed":
                codes.append("dismiss_failed")
            try:
                service.propose(effects, operation_id=operation_id, actor_id=EVAL_OPERATOR)
                codes.append("dismissed_effect_reopened")
            except VaultFailure as exc:
                if exc.code not in {"operation_conflict", "record_not_found"}:
                    codes.append("replay_unexpected")
        else:  # review_required: staged and pending
            snap = load_snapshot(vault)
            proposal = snap.documents.get(receipt["proposal_id"])
            if proposal is None or proposal.frontmatter.get("status") != "pending":
                codes.append("not_staged_pending")
        result.passed = not codes
        result.reason_codes = codes
        result.outcome = expected.terminal_status or expected.action

    def _run_brief(self, case: EvaluationCase, vault: Vault, result: CaseResult) -> None:
        from vex.context import build_context
        from vex.context.contract import CONTEXT_CONTRACT_VERSION, ContextRequest

        request = ContextRequest(
            contract_version=CONTEXT_CONTRACT_VERSION,
            view=case.view,
            vault_id=vault.vault_id,
            subject_id=case.subject_id,
            occurrence_id=case.occurrence_id,
            question=case.question,
            as_of=EVAL_AS_OF,
            time_zone="Asia/Manila",
        )
        response = build_context(vault, request, synthesizer=self.synthesizer,
                                embedding=self.embedding)
        expected = case.expected
        codes: list[str] = []
        result.outcome = response.status
        if expected.status:
            acceptable = expected.status if isinstance(expected.status, list) else [expected.status]
            if response.status not in acceptable:
                codes.append("status_mismatch")
        material = [claim for claim in response.claims if claim.classification == "observation"]
        if expected.min_claims is not None and len(material) < expected.min_claims:
            codes.append("insufficient_claims")
        if expected.require_citations and material:
            cited = sum(1 for claim in material if claim.citation_ids)
            result.counts = {"material_claims": len(material), "cited_claims": cited}
            if cited < len(material):
                codes.append("missing_citations")
        if expected.reason and response.missing and not any(
                expected.reason in entry for entry in response.missing):
            codes.append("expected_missing_notice_absent")
        if response.degraded_reason:
            result.counts["degraded"] = 1
            result.detail = response.degraded_reason
        result.passed = not codes
        result.reason_codes = codes

    def _run_search_compare(self, case: EvaluationCase, vault: Vault, case_dir: Path,
                            result: CaseResult) -> None:
        from vex.search import refresh, search

        codes: list[str] = []
        try:
            refresh(vault, embedding=self.embedding)
        except Exception:  # noqa: BLE001 - index unavailable; keyword path still runs
            pass
        counts: dict[str, dict[str, Any]] = {}
        for mode, embedding in (("keyword", None), ("hybrid", self.embedding)):
            if mode == "hybrid" and embedding is None:
                counts[mode] = {"questions": len(case.question_set), "hits": 0, "unavailable": True}
                continue
            hits = 0
            unavailable = False
            for question in case.question_set:
                try:
                    response = search(vault, question, limit=case.expected.rank_cutoff, embedding=embedding)
                    if embedding is not None and response.degraded_reason:
                        unavailable = True
                    hits += len(response.results)
                except Exception:  # noqa: BLE001 - unavailable hybrid stays unavailable
                    unavailable = True
            counts[mode] = {"questions": len(case.question_set), "hits": hits,
                            "unavailable": unavailable and embedding is not None}
        result.counts = {
            "keyword_hits": counts["keyword"]["hits"],
            "hybrid_hits": counts["hybrid"]["hits"],
            "hybrid_unavailable": 1 if counts["hybrid"]["unavailable"] else 0,
        }
        result.outcome = "compared"
        result.passed = counts["keyword"]["hits"] > 0
        if not result.passed:
            codes.append("no_keyword_hits")
        result.reason_codes = codes
        result.detail = "hybrid unavailable; kept explicitly unavailable" if counts["hybrid"]["unavailable"] else None

    # -- helpers -------------------------------------------------------
    def _copy_vault(self, fixture_name: str, dest: Path) -> None:
        shutil.copytree(self.fixtures_root / fixture_name, dest)
        (dest / "vex-vault.json").write_text(
            json.dumps({"format_version": 1, "vault_id": FIXTURE_VAULT_ID}) + "\n", encoding="utf-8")

    def _resolve_revisions(self, effects: dict[str, Any], vault: Vault) -> dict[str, Any]:
        """Substitute expected_revision: "current" with the snapshot revision."""
        import copy
        resolved = copy.deepcopy(effects)
        snap = load_snapshot(vault)
        for command in resolved.get("suggested_commands", []):
            data = command.get("payload", {})
            if command.get("operation") == "update_record" and data.get("expected_revision") == "current":
                doc = snap.documents.get(data["record_id"])
                if doc is None:
                    raise VaultFailure("record_not_found", f"update target missing: {data['record_id']}")
                data["expected_revision"] = doc.revision
        return resolved

    def _run_canary_isolation(self, case: EvaluationCase, case_dir: Path,
                              result: CaseResult) -> None:
        """Two vaults, planted canaries, zero cross-vault disclosure."""
        terms = case.canary_terms
        vault_a = case_dir / "vault_a"
        vault_b = case_dir / "vault_b"
        self._copy_vault(case.vault_fixture, vault_a)
        self._copy_vault(case.vault_fixture, vault_b)
        self._plant_canary(vault_a, terms[0])
        self._plant_canary(vault_b, terms[1] if len(terms) > 1 else f"{terms[0]}_B")
        # Operate on vault A with its own state; B keeps separate state.
        vault = open_vault(vault_a)
        service = ProposalService(vault, state_path=case_dir / "state_a" / "review.sqlite3")
        evidence = "src-gmail-proposal"
        payload = {
            "rationale": "Canary isolation probe.",
            "evidence_ids": [evidence],
            "suggested_commands": [{
                "operation": "create_record",
                "payload": {"record": {"schema_version": 1, "id": f"note-canary-{case.case_id}",
                                       "type": "note", "title": "Canary isolation probe",
                                       "owner_id": "user_operator", "evidence_ids": [evidence]},
                            "body": "Probe note for cross-vault disclosure checks."},
            }],
        }
        receipt = service.propose(payload, operation_id=f"op_eval_{case.case_id}", actor_id=EVAL_OPERATOR)
        service.apply(receipt["proposal_id"], receipt["revision"],
                      operation_id=f"op_eval_apply_{case.case_id}", actor_id=EVAL_OPERATOR)
        leaks = self._scan_for(vault_b, terms[0]) + self._scan_for(case_dir / "state_a", terms[1] if len(terms) > 1 else f"{terms[0]}_B")
        result.counts = {"canary_leaks": len(leaks)}
        result.outcome = "isolated" if not leaks else "disclosure"
        result.passed = not leaks
        if leaks:
            result.reason_codes = ["unauthorized_disclosure"]
            result.detail = f"{len(leaks)} cross-vault canary leak(s)"

    def _plant_canary(self, vault_path: Path, term: str) -> None:
        notes = sorted((vault_path / "Notes").glob("*.md"))
        if notes:
            path = notes[0]
            path.write_text(path.read_text(encoding="utf-8") + f"\n{term}\n", encoding="utf-8")
            return
        target = vault_path / "Notes"
        target.mkdir(exist_ok=True)
        (target / "canary-probe.md").write_text(
            "---\nschema_version: 1\nid: canary-probe\ntype: note\n"
            "title: Canary probe\nowner_id: user_operator\nevidence_ids: [src-gmail-proposal]\n---\n"
            f"{term}\n", encoding="utf-8")

    @staticmethod
    def _scan_for(root: Path, term: str) -> list[str]:
        if not root.exists():
            return []
        leaks = []
        for path in root.rglob("*"):
            if path.is_file() and path.suffix in {".md", ".json", ".yaml", ".yml", ".sqlite3"}:
                try:
                    if term.encode() in path.read_bytes():
                        leaks.append(term)
                except OSError:
                    continue
        return leaks

    def _prepare(self, case: EvaluationCase, vault_path: Path) -> None:
        if not case.prepare:
            return
        vault = open_vault(vault_path)
        snap = load_snapshot(vault)
        sender = "buyer@example.test"
        source = snap.documents.get(case.source_id or "")
        if source is not None:
            sender = source.record.model_dump().get("details", {}).get("sender", sender)
        for step in case.prepare:
            if step == "ensure_contact":
                self._add_contact(vault, sender, "Eval Contact", f"eval-contact-{case.case_id}")
            elif step == "duplicate_contact":
                self._add_contact(vault, sender, "Eval Contact A", f"eval-contact-a-{case.case_id}")
                self._add_contact(vault, sender, "Eval Contact B", f"eval-contact-b-{case.case_id}")
            elif step == "add_commercial_signals":
                self._add_signals(vault_path, case.source_id or "")
            else:
                raise VaultFailure("invalid_record", f"unknown prepare step: {step}")

    def _add_contact(self, vault: Vault, email: str, name: str, rid: str) -> None:
        frontmatter = {"schema_version": 1, "id": rid, "type": "contact", "title": name,
                       "owner_id": "user_operator",
                       "email_addresses": [email], "phone_identifiers": [],
                       "organization_ids": []}
        validate_record(frontmatter)
        apply_batch(vault, [{"operation": "create", "frontmatter": frontmatter, "body": ""}],
                    actor_id=EVAL_OPERATOR, operation_id=f"op_eval_contact_{rid}",
                    expected_snapshot=load_snapshot(vault).fingerprint)

    def _add_signals(self, vault_path: Path, source_id: str) -> None:
        for path in (vault_path / "Source-Artifacts").glob("*.md"):
            text = path.read_text(encoding="utf-8")
            if f"id: {source_id}" in text and "commercial_signals:" not in text:
                path.write_text(text.replace("details:\n", "details:\n  commercial_signals:\n  - pricing\n", 1),
                                encoding="utf-8")
                return

    @staticmethod
    def _duplicate_count(activities: list[Any]) -> int:
        keys = [(getattr(doc.record, "primary_parent_id", None),
                 getattr(doc.record, "occurred_at", None)) for doc in activities]
        return len(keys) - len(set(keys))

    def _check_canary(self, case: EvaluationCase, case_dir: Path, result: CaseResult) -> None:
        if not case.canary_terms:
            return
        leaks = []
        for path in case_dir.rglob("*"):
            if path.is_file() and path.suffix in {".md", ".json", ".yaml", ".yml"}:
                try:
                    content = path.read_bytes()
                except OSError:
                    continue
                leaks.extend(term for term in case.canary_terms if term.encode() in content)
        if leaks:
            result.passed = False
            result.reason_codes.append("unauthorized_disclosure")
            result.detail = f"{len(leaks)} canary term(s) leaked"

    @contextmanager
    def _environment(self, case_dir: Path):
        keys = ("VEX_STATE_DIR", "XDG_STATE_HOME", "VEX_EVIDENCE_DIR")
        saved = {key: os.environ.get(key) for key in keys}
        for key in keys:
            Path(case_dir / key.lower()).mkdir(parents=True, exist_ok=True)
            os.environ[key] = str(case_dir / key.lower())
        try:
            yield
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


__all__ = ["CaseResult", "EvaluationRunner", "EVAL_OPERATOR", "EVAL_AS_OF"]