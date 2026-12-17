"""Policy-bounded proposal staging and revision-checked review."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from vex.record_contract import validate_record
from vex.vault import Vault, VaultFailure, apply_batch, load_snapshot

PROTECTED_FIELDS = {"id", "type", "schema_version", "owner_id", "evidence_ids", "created_at"}


def _db_path(vault: Vault, state_path: str | Path | None) -> Path:
    if state_path:
        path = Path(state_path)
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
        path = base / "vex" / "triage" / vault.vault_id / "state.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _connect(vault: Vault, state_path: str | Path | None) -> sqlite3.Connection:
    db = sqlite3.connect(_db_path(vault, state_path), timeout=30, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
      CREATE TABLE IF NOT EXISTS proposals(
        proposal_id TEXT PRIMARY KEY, evidence_revisions TEXT NOT NULL,
        target_revisions TEXT NOT NULL, policy_version TEXT NOT NULL,
        extractor TEXT NOT NULL, effect_key TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS intents(
        operation_id TEXT PRIMARY KEY, digest TEXT NOT NULL, actor TEXT NOT NULL,
        changes TEXT NOT NULL, result TEXT
      );
      CREATE TABLE IF NOT EXISTS dismissed(
        effect_key TEXT PRIMARY KEY, proposal_id TEXT NOT NULL,
        actor TEXT NOT NULL, reason TEXT NOT NULL, operation_id TEXT NOT NULL
      );
    """)
    return db


class ProposalService:
    def __init__(self, vault: Vault, *, state_path: str | Path | None = None, policy_version: str = "local-review-v1"):
        self.vault = vault
        self.state_path = state_path
        self.policy_version = policy_version

    def propose(self, payload: dict[str, Any], *, operation_id: str, actor_id: str,
                extractor: str = "operator", effect_key: str | None = None) -> dict[str, Any]:
        snap = load_snapshot(self.vault)
        evidence_ids = sorted(set(payload["evidence_ids"]))
        if len(evidence_ids) != len(payload["evidence_ids"]):
            raise VaultFailure("invalid_record", "proposal evidence IDs must be unique")
        evidence = {rid: snap.documents.get(rid) for rid in evidence_ids}
        if any(doc is None for doc in evidence.values()):
            raise VaultFailure("record_not_found", "proposal evidence is not present in this vault")
        target_revisions: dict[str, str | None] = {}
        suggestions = []
        for item in payload["suggested_commands"]:
            operation, data = item["operation"], dict(item["payload"])
            if operation == "create_record":
                record = dict(data["record"])
                if record.get("type") in {"proposal", "source_artifact"}:
                    raise VaultFailure("invalid_record", "proposals cannot create proposals or edit evidence")
                validate_record(record)
                rid = record["id"]
                if rid in snap.documents:
                    raise VaultFailure("invalid_record", f"suggested record already exists: {rid}")
                target_revisions[rid] = None
            elif operation == "update_record":
                rid = data["record_id"]
                doc = snap.documents.get(rid)
                if doc is None:
                    raise VaultFailure("record_not_found", f"suggested target not found: {rid}")
                if doc.revision != data["expected_revision"]:
                    raise VaultFailure("stale_revision", f"suggested target is stale: {rid}")
                if doc.record.type in {"proposal", "source_artifact"}:
                    raise VaultFailure("invalid_record", "proposal target type is protected")
                changes = set(data.get("field_changes", {}))
                if changes & PROTECTED_FIELDS:
                    raise VaultFailure("invalid_record", "suggestion changes a protected field")
                candidate = doc.record.model_dump(mode="json", exclude_none=True)
                candidate.update(data.get("field_changes", {}))
                validate_record(candidate)
                target_revisions[rid] = doc.revision
            else:
                raise VaultFailure("unsupported_operation", "unsupported suggested operation")
            suggestions.append({"operation": operation, "payload": data})
        digest_data = {"operation_id": operation_id, "payload": payload, "actor": actor_id}
        digest = hashlib.sha256(json.dumps(digest_data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        proposal_id = "proposal_" + hashlib.sha256(operation_id.encode()).hexdigest()[:20]
        stable_effect = effect_key or digest
        check_db = _connect(self.vault, self.state_path)
        try:
            dismissed = check_db.execute("SELECT proposal_id FROM dismissed WHERE effect_key=?", (stable_effect,)).fetchone()
            if dismissed:
                raise VaultFailure("operation_conflict", "this effect was dismissed and cannot be reopened by replay")
            prior_effect = check_db.execute("SELECT proposal_id FROM proposals WHERE effect_key=?", (stable_effect,)).fetchone()
            if prior_effect:
                existing = snap.documents.get(prior_effect["proposal_id"])
                if existing and existing.frontmatter.get("status") == "pending":
                    return {"proposal_id": existing.id, "revision": existing.revision, "status": "pending", "operation_id": operation_id}
        finally:
            check_db.close()
        owner = next(iter(evidence.values())).record.owner_id
        fm = {"schema_version": 1, "id": proposal_id, "type": "proposal", "title": "Review proposed CRM changes",
              "owner_id": owner, "status": "pending", "suggested_commands": suggestions,
              "rationale": payload["rationale"], "evidence_ids": evidence_ids}
        changes = [{"operation": "create", "frontmatter": fm, "body": ""}]
        result = apply_batch(self.vault, changes, actor_id=actor_id, operation_id=operation_id, expected_snapshot=snap.fingerprint)
        revision_map = {rid: doc.revision for rid, doc in evidence.items()}
        db = _connect(self.vault, self.state_path)
        try:
            db.execute("INSERT OR IGNORE INTO proposals VALUES(?,?,?,?,?,?)", (proposal_id,
                json.dumps(revision_map, sort_keys=True), json.dumps(target_revisions, sort_keys=True),
                self.policy_version, extractor, stable_effect))
        finally:
            db.close()
        affected = result.affected_records[0]
        return {"proposal_id": proposal_id, "revision": affected.revision, "status": "pending", "operation_id": operation_id}

    def apply(self, proposal_id: str, expected_revision: str, *, operation_id: str, actor_id: str,
              reviewer: bool = True) -> dict[str, Any]:
        if not reviewer:
            raise VaultFailure("forbidden", "reviewer capability is required")
        db = _connect(self.vault, self.state_path)
        try:
            intent = db.execute("SELECT * FROM intents WHERE operation_id=?", (operation_id,)).fetchone()
            if intent:
                if intent["actor"] != actor_id:
                    raise VaultFailure("forbidden", "operation intent belongs to another actor")
                snap = load_snapshot(self.vault)
                changes = json.loads(intent["changes"])
                result = apply_batch(self.vault, changes, actor_id=actor_id, operation_id=operation_id)
                return {"status": "applied", "proposal_id": proposal_id, "affected_records": result.affected_records}
            snap = load_snapshot(self.vault)
            proposal = snap.documents.get(proposal_id)
            if proposal is None or proposal.record.type != "proposal":
                raise VaultFailure("record_not_found", f"proposal not found: {proposal_id}")
            if proposal.revision != expected_revision:
                raise VaultFailure("stale_revision", "proposal changed since review")
            if proposal.frontmatter.get("status") != "pending":
                raise VaultFailure("operation_conflict", "proposal is already terminal")
            metadata = db.execute("SELECT * FROM proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
            if metadata is None:
                raise VaultFailure("stale_revision", "proposal lacks current review metadata; stage it again")
            if metadata["policy_version"] != self.policy_version:
                raise VaultFailure("stale_revision", "proposal policy changed; stage it again")
            evidence_revisions = json.loads(metadata["evidence_revisions"])
            for rid, revision in evidence_revisions.items():
                doc = snap.documents.get(rid)
                if doc is None or doc.revision != revision:
                    raise VaultFailure("stale_revision", f"proposal evidence changed: {rid}")
            target_revisions = json.loads(metadata["target_revisions"])
            changes: list[dict[str, Any]] = []
            for suggestion in proposal.frontmatter["suggested_commands"]:
                data = suggestion["payload"]
                if suggestion["operation"] == "create_record":
                    changes.append({"operation": "create", "frontmatter": data["record"], "body": data["body"]})
                else:
                    rid = data["record_id"]
                    doc = snap.documents.get(rid)
                    if doc is None or doc.revision != target_revisions.get(rid) or doc.revision != data["expected_revision"]:
                        raise VaultFailure("stale_revision", f"proposal target changed: {rid}")
                    changes.append({"operation": "update", "record_id": rid, "expected_revision": doc.revision,
                                    "field_changes": data.get("field_changes", {}),
                                    "body_replacement": data.get("body_replacement")})
            changes.append({"operation": "update", "record_id": proposal_id, "expected_revision": proposal.revision,
                            "field_changes": {"status": "applied"}})
            digest = hashlib.sha256(json.dumps(changes, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT digest,actor FROM intents WHERE operation_id=?", (operation_id,)).fetchone()
            if prior and (prior["digest"] != digest or prior["actor"] != actor_id):
                db.rollback()
                raise VaultFailure("operation_conflict", "operation ID was reused for different intent")
            db.execute("INSERT OR IGNORE INTO intents(operation_id,digest,actor,changes) VALUES(?,?,?,?)",
                       (operation_id, digest, actor_id, json.dumps(changes, sort_keys=True)))
            db.commit()
        finally:
            db.close()
        result = apply_batch(self.vault, changes, actor_id=actor_id, operation_id=operation_id, expected_snapshot=snap.fingerprint)
        return {"status": "applied", "proposal_id": proposal_id, "affected_records": result.affected_records}

    def dismiss(self, proposal_id: str, expected_revision: str, *, operation_id: str, actor_id: str, reason: str) -> dict[str, Any]:
        if not reason.strip():
            raise VaultFailure("invalid_record", "dismissal reason is required")
        snap = load_snapshot(self.vault)
        proposal = snap.documents.get(proposal_id)
        if proposal is None or proposal.record.type != "proposal":
            raise VaultFailure("record_not_found", f"proposal not found: {proposal_id}")
        if proposal.revision != expected_revision:
            raise VaultFailure("stale_revision", "proposal changed since review")
        if proposal.frontmatter.get("status") != "pending":
            raise VaultFailure("operation_conflict", "proposal is already terminal")
        change = {"operation": "update", "record_id": proposal_id, "expected_revision": expected_revision,
                  "field_changes": {"status": "dismissed"}}
        result = apply_batch(self.vault, [change], actor_id=actor_id, operation_id=operation_id, expected_snapshot=snap.fingerprint)
        metadata = _connect(self.vault, self.state_path)
        try:
            row = metadata.execute("SELECT effect_key FROM proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
            if row:
                metadata.execute("INSERT OR REPLACE INTO dismissed VALUES(?,?,?,?,?)",
                                 (row["effect_key"], proposal_id, actor_id, reason, operation_id))
        finally:
            metadata.close()
        return {"status": "dismissed", "proposal_id": proposal_id, "reason": reason, "affected_records": result.affected_records}


class TriageService:
    """Deterministic routing for accepted evidence; automation requires an explicit rule."""

    def __init__(self, vault: Vault, *, intake_state_path: str | Path | None = None,
                 triage_state_path: str | Path | None = None):
        self.vault = vault
        self.intake_state_path = intake_state_path
        self.proposals = ProposalService(vault, state_path=triage_state_path)
        self.evidence_store = None

    def triage_candidate(self, candidate_id: str, *, actor_id: str) -> dict[str, Any]:
        """Stage a private source publication proposal before a canonical artifact exists."""
        return self._private_candidates().stage(candidate_id, actor_id=actor_id)

    def _private_candidates(self):
        from .private_candidates import PrivateCandidateService
        return PrivateCandidateService(self.vault, intake_state_path=self.intake_state_path,
            triage_state_path=self.proposals.state_path, evidence_store=self.evidence_store)

    def stage_candidate(self, candidate_id: str, *, actor_id: str,
                        effects: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._private_candidates().stage(candidate_id, actor_id=actor_id, effects=effects)

    def decide_candidate(self, proposal_id: str, action: str, *, expected_revision: str,
                         operation_id: str, actor_id: str, effect_ids: list[str] | None = None,
                         reason_code: str | None = None) -> dict[str, Any]:
        return self._private_candidates().decide(proposal_id, action,
            expected_revision=expected_revision, operation_id=operation_id,
            actor_id=actor_id, effect_ids=effect_ids, reason_code=reason_code)

    def recover_private_candidates(self) -> None:
        self._private_candidates().recover()

    def private_review(self, proposal_id: str, *, actor_id: str) -> dict[str, Any] | None:
        return self._private_candidates().review(proposal_id, actor_id=actor_id)

    def triage(self, source_id: str, *, actor_id: str, policy: dict[str, Any] | None = None,
               effects: dict[str, Any] | None = None) -> dict[str, Any]:
        if source_id.startswith("candidate_"):
            return self.stage_candidate(source_id, actor_id=actor_id, effects=effects)
        from vex.correlation import build_message_context
        from vex.intake import accepted_sources

        rows = accepted_sources(self.vault, state_path=self.intake_state_path)
        source = next((row for row in rows if row["artifact_id"] == source_id and not row.get("deleted") and row.get("fields")), None)
        if source is None:
            raise VaultFailure("record_not_found", "source is not currently accepted")
        fields = source["fields"]
        details = fields["details"]
        analysis = None
        if fields["source_kind"] == "email_message":
            actions = details.get("action_strings", [])
            signals = details.get("commercial_signals", [])
            analysis = {
                "activity": {"event_time": details.get("sent_at"),
                             "direction": details.get("direction"),
                             "message_url": details.get("message_url")},
                "task_candidates": [{"action": item, "status": "review_required",
                                     "owner": "unconfirmed"} for item in actions],
                "lead_opportunity_signals": signals,
                "automatic_task_creation": False,
                "automatic_lead_or_opportunity_changes": False,
            }
        snapshot = load_snapshot(self.vault)
        context = None
        if fields["source_kind"] in {"email_message", "chat_message"}:
            context = build_message_context(self.vault, source_id, state_path=self.intake_state_path)
        if policy and self._routine_email_eligible(fields, policy, actor_id):
            sender = details["sender"].strip().casefold()
            matches = [doc for doc in snapshot.documents.values() if doc.record.type == "contact"
                       and any(email.strip().casefold() == sender for email in doc.record.email_addresses)]
            if len(matches) == 1:
                contact = matches[0]
                key = hashlib.sha256(json.dumps([self.vault.vault_id, policy["activity_kind"], source_id], separators=(",", ":")).encode()).hexdigest()
                activity_id = "act_" + key[:20]
                existing = [doc for doc in snapshot.documents.values() if doc.record.type == "activity"
                            and doc.record.id == activity_id]
                if existing:
                    effect = {"outcome": "auto_logged", "activity_id": activity_id, "duplicate": True}
                else:
                    operation_id = "op_" + key[:24]
                    event = {"schema_version": 1, "id": activity_id, "type": "activity",
                             "title": policy.get("activity_title", "Received email"), "owner_id": contact.record.owner_id,
                             "activity_kind": policy["activity_kind"], "status": "completed",
                             "occurred_at": details["sent_at"], "primary_parent_id": contact.id,
                             "evidence_ids": [source_id]}
                    validate_record(event)
                    result = apply_batch(self.vault, [{"operation": "create", "frontmatter": event,
                                                       "body": str(policy.get("approved_summary", ""))}],
                                         actor_id=actor_id, operation_id=operation_id, expected_snapshot=snapshot.fingerprint)
                    effect = {"outcome": "auto_logged", "activity_id": activity_id, "duplicate": False,
                              "revision": result.affected_records[0].revision}
                return {"source_id": source_id, "action_feed": {"label": "[UPDATE]", "action": "Logged received email"},
                        "context_revision": context["revision"] if context else None, **effect}
            reason = "identity_ambiguous" if matches else "identity_unmatched"
        elif policy:
            reason = "policy_rule_not_applicable"
        else:
            reason = "policy_missing"
        return {"source_id": source_id, "outcome": "review_required", "reason": reason,
                "action_feed": {"label": "[ACTION REQUIRED]", "action": "Review source before changing CRM"},
                "context": context, **({"email_analysis": analysis} if analysis else {})}

    @staticmethod
    def _routine_email_eligible(fields: dict[str, Any], policy: dict[str, Any], actor_id: str) -> bool:
        details = fields["details"]
        return bool(policy.get("auto_log") is True and policy.get("policy_version")
                    and policy.get("approved_summary") is not None and policy.get("actor_id") == actor_id
                    and policy.get("source_kind") == "email_message"
                    and policy.get("activity_kind") and fields["source_kind"] == "email_message"
                    and details.get("direction") == "received")
