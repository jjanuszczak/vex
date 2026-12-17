"""Private I01 candidate proposals and revision-checked decisions."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from vex.record_contract import validate_record
from vex.vault import Vault, VaultFailure, apply_batch, load_snapshot
from vex.intake import IntakeFailure, IntakeService
from vex.intake.evidence import EvidenceCapture, EvidenceError, EvidenceStore, MacOSKeychain

from .service import PROTECTED_FIELDS, _db_path


class PrivateCandidateService:
    """Own encrypted proposal payloads and durable decisions for queued candidates."""

    def __init__(self, vault: Vault, *, intake_state_path=None, triage_state_path=None,
                 evidence_store: EvidenceStore | None = None):
        self.vault = vault
        self.intake = IntakeService(vault, state_path=intake_state_path)
        self.triage_state_path = triage_state_path
        self.evidence_store = evidence_store
        self._ensure_legacy_migrated()

    def _store(self) -> EvidenceStore:
        if self.evidence_store is not None:
            return self.evidence_store
        import os
        root = Path(os.environ.get("VEX_EVIDENCE_DIR", Path.home() / ".local" / "share" / "vex" / "evidence"))
        self.evidence_store = EvidenceStore(root, MacOSKeychain(), forbidden_roots=(self.vault.root,))
        return self.evidence_store

    def _ensure_legacy_migrated(self) -> None:
        """Move old triage-db rows into I01 without decrypting or rewriting their payloads."""
        legacy_path = _db_path(self.vault, self.triage_state_path)
        if legacy_path.resolve() == self.intake.path.resolve() or not legacy_path.exists():
            return
        try:
            with sqlite3.connect(f"file:{legacy_path}?mode=ro", uri=True) as old:
                exists = old.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='private_candidates'").fetchone()
                if not exists:
                    return
                old.row_factory = sqlite3.Row
                rows = old.execute("SELECT * FROM private_candidates").fetchall()
        except sqlite3.Error:
            return
        if not rows:
            return
        with self.intake._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in rows:
                candidate_id = row["candidate_id"]
                try:
                    job_id = int(candidate_id.removeprefix("candidate_"))
                except (ValueError, AttributeError):
                    continue
                job = db.execute("""SELECT j.payload,c.policy_json FROM jobs j
                    JOIN connections c ON c.id=j.connection_id WHERE j.id=?""", (job_id,)).fetchone()
                if job is None:
                    continue
                try:
                    source = json.loads(job["payload"])
                    source_ref, source_revision = source.get("evidence_ref", "").split("@", 1)
                except (ValueError, AttributeError):
                    source_ref, source_revision = "", ""
                try:
                    policy_version = json.loads(job["policy_json"])["version"]
                except (TypeError, ValueError, KeyError):
                    policy_version = ""
                db.execute("""INSERT OR IGNORE INTO private_candidates
                    (proposal_id,candidate_id,connection_id,proposal_ref,proposal_revision,
                     source_ref,source_revision,policy_version,status)
                    VALUES(?,?,?,?,?,?,?,?,?)""",
                    (row["proposal_id"], candidate_id, row["connection_id"], row["evidence_ref"],
                     row["evidence_revision"], source_ref, source_revision, policy_version, row["status"]))
            db.commit()

    def _private_row(self, proposal_id: str) -> sqlite3.Row | None:
        with self.intake._connect() as db:
            return db.execute("SELECT * FROM private_candidates WHERE proposal_id=?", (proposal_id,)).fetchone()

    def _row_for_candidate(self, candidate_id: str) -> sqlite3.Row | None:
        with self.intake._connect() as db:
            return db.execute("SELECT * FROM private_candidates WHERE candidate_id=?", (candidate_id,)).fetchone()

    @staticmethod
    def _review_revision(row: sqlite3.Row) -> str:
        if not row["source_artifact_revision"]:
            return row["proposal_revision"]
        value = f"{row['proposal_revision']}:{row['source_artifact_revision']}:source_published"
        return hashlib.sha256(value.encode()).hexdigest()

    def _validate_effects(self, value: dict[str, Any] | None, source_record: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        if value is None:
            return "Review publication of this captured source.", []
        if not isinstance(value, dict) or set(value) - {"rationale", "effects"}:
            raise VaultFailure("invalid_input", "effects file has unsupported fields")
        rationale = value.get("rationale", "Review publication of this captured source.")
        effects = value.get("effects", [])
        if not isinstance(rationale, str) or len(rationale) > 4000 or not isinstance(effects, list):
            raise VaultFailure("invalid_input", "effects file is malformed")
        snapshot = load_snapshot(self.vault)
        source_id = source_record["id"]
        seen: set[str] = set()
        normalized: list[dict[str, Any]] = []
        for item in effects:
            if not isinstance(item, dict):
                raise VaultFailure("invalid_input", "effect must be an object")
            effect_id, label, operation = item.get("effect_id"), item.get("label"), item.get("operation")
            if not isinstance(effect_id, str) or not effect_id or effect_id in seen:
                raise VaultFailure("invalid_input", "effect IDs must be unique nonempty strings")
            if not isinstance(label, str) or not label.strip() or len(label) > 240:
                raise VaultFailure("invalid_input", "each effect needs a short label")
            seen.add(effect_id)
            if operation == "create":
                record = item.get("record")
                if not isinstance(record, dict) or record.get("type") in {"proposal", "source_artifact"}:
                    raise VaultFailure("invalid_record", "effects cannot create proposals or source artifacts")
                record = dict(record)
                evidence_ids = list(record.get("evidence_ids", []))
                if source_id not in evidence_ids:
                    evidence_ids.append(source_id)
                record["evidence_ids"] = evidence_ids
                try:
                    record = validate_record(record).model_dump(mode="json", exclude_none=True)
                except Exception as exc:
                    raise VaultFailure("invalid_record", "create effect does not match a CRM record contract") from exc
                if record["id"] in snapshot.documents:
                    raise VaultFailure("invalid_record", "create effect target already exists")
                body = item.get("body", "")
                if not isinstance(body, str):
                    raise VaultFailure("invalid_input", "effect body must be text")
                normalized.append({"effect_id": effect_id, "label": label,
                    "operation": operation, "record": record, "body": body})
            elif operation == "update":
                record_id = item.get("record_id")
                doc = snapshot.documents.get(record_id) if isinstance(record_id, str) else None
                if doc is None or doc.record.type in {"proposal", "source_artifact"}:
                    raise VaultFailure("record_not_found", "effect target is unavailable")
                expected = item.get("expected_revision")
                if expected != doc.revision:
                    raise VaultFailure("stale_revision", "effect target changed before proposal staging")
                changes = item.get("field_changes", {})
                if not isinstance(changes, dict) or set(changes) & PROTECTED_FIELDS:
                    raise VaultFailure("invalid_record", "effect changes protected or invalid fields")
                if "evidence_ids" in changes:
                    ids = list(changes["evidence_ids"])
                else:
                    ids = list(doc.record.evidence_ids)
                if source_id not in ids:
                    ids.append(source_id)
                changes = {**changes, "evidence_ids": ids}
                candidate = doc.record.model_dump(mode="json", exclude_none=True)
                candidate.update(changes)
                try:
                    validate_record(candidate)
                except Exception as exc:
                    raise VaultFailure("invalid_record", "update effect does not match the target record contract") from exc
                body_replacement = item.get("body_replacement")
                if body_replacement is not None and not isinstance(body_replacement, str):
                    raise VaultFailure("invalid_input", "body_replacement must be text")
                normalized.append({"effect_id": effect_id, "label": label,
                    "operation": operation, "record_id": record_id,
                    "expected_revision": expected, "field_changes": changes,
                    "body_replacement": body_replacement})
            else:
                raise VaultFailure("unsupported_operation", "effects support create and update only")
        return rationale, normalized

    def stage(self, candidate_id: str, *, actor_id: str, effects: dict[str, Any] | None = None) -> dict[str, Any]:
        self.recover()
        source, policy, connection_id = self.intake.load_review_candidate(candidate_id)
        if not policy.capture_review_evidence or policy.actor_id != actor_id or not policy.confirm_audience:
            raise VaultFailure("forbidden", "actor or publication audience is not authorized")
        if not source.evidence_ref or "@" not in source.evidence_ref:
            raise VaultFailure("record_not_found", "candidate evidence is unavailable")
        reference, evidence_revision = source.evidence_ref.split("@", 1)
        store = self._store()
        try:
            store.read(reference=reference, revision=evidence_revision, vault_id=self.vault.vault_id,
                connection_id=connection_id, actor_id=actor_id, allowed_actor_id=policy.actor_id or "")
        except EvidenceError as exc:
            raise VaultFailure("stale_revision", "candidate evidence is unavailable or changed") from exc
        prior = self._row_for_candidate(candidate_id)
        followup = bool(prior and prior["source_artifact_revision"])
        if followup and effects is None and prior["policy_version"] != policy.version:
            raise VaultFailure("stale_revision", "follow-up policy changed; refresh and restage the CRM effects")
        if (prior and prior["status"] in {"pending", "deferred", "source_published"} and effects is None
                and prior["policy_version"] == policy.version):
            return {"candidate_id": candidate_id, "proposal_id": prior["proposal_id"],
                    "status": prior["status"], "review_revision": self._review_revision(prior)}
        if prior and prior["status"] not in {"pending", "deferred", "source_published"}:
            raise VaultFailure("operation_conflict", "candidate already has a terminal decision")
        if followup and (not prior["proposal_ref"] or not prior["proposal_revision"]):
            if not effects or not effects.get("effects"):
                raise VaultFailure("invalid_input", "source is already published; follow-up triage needs CRM effects")

        from vex.source_contract import persisted_source_fields, validate_source_artifact
        from vex.correlation import build_candidate_context
        fields = persisted_source_fields(source).model_dump(mode="json", exclude_none=True)
        if policy.allowed_fields and isinstance(fields.get("details"), dict):
            fields["details"] = {k: v for k, v in fields["details"].items() if k in policy.allowed_fields}
        required = {"email_message": {"sent_at", "direction", "subject", "sender", "recipients"},
                    "calendar_event": {"status"}}
        if source.source_kind in required and not required[source.source_kind].issubset(fields.get("details", {})):
            return {"candidate_id": candidate_id, "outcome": "no_proposal",
                    "reason": "required_source_fields_not_publishable"}
        source_key = json.dumps([self.vault.vault_id, source.origin.provider, connection_id,
                                 source.origin.object_kind, source.origin.object_id], separators=(",", ":"))
        artifact_id = "src_" + hashlib.sha256(source_key.encode()).hexdigest()[:24]
        origin = dict(fields["origin"])
        origin.pop("url", None)
        record = {"schema_version": 1, "id": artifact_id, "type": "source_artifact",
            "title": f"{source.source_kind.replace('_', ' ').title()} source",
            "owner_id": policy.owner_id, "source_system": source.origin.provider,
            "source_type": source.source_kind, "external_id": source.origin.object_id,
            "revision": evidence_revision, **fields, "origin": origin}
        validate_source_artifact(record)
        source_artifact_revision = ""
        if followup:
            published = load_snapshot(self.vault).documents.get(artifact_id)
            if (published is None or published.revision != prior["source_artifact_revision"]
                    or not published.source_fields
                    or published.source_fields.origin.object_id != source.origin.object_id):
                raise VaultFailure("stale_revision", "published Source Artifact changed since follow-up became available")
            source_artifact_revision = published.revision
        rationale, validated_effects = self._validate_effects(effects, record)
        diff = {"operation": "existing" if followup else "create", "frontmatter": record,
                "body": "", "effects": validated_effects}
        proposal_id = prior["proposal_id"] if prior else "localproposal_" + hashlib.sha256(
            f"{candidate_id}:{evidence_revision}".encode()).hexdigest()[:20]
        proposal = {"proposal_id": proposal_id, "candidate_id": candidate_id,
            "source_revision": evidence_revision, "policy_version": policy.version,
            "source_published": followup,
            "source_artifact_revision": source_artifact_revision or None,
            "status": "pending", "rationale": rationale,
            "relationship_context": build_candidate_context(self.vault, source), "diff": diff}
        stored = store.put(EvidenceCapture(self.vault.vault_id, connection_id, proposal_id,
            evidence_revision, json.dumps(proposal, sort_keys=True, separators=(",", ":")), "present", 30))
        with self.intake._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""INSERT INTO private_candidates
                (proposal_id,candidate_id,connection_id,proposal_ref,proposal_revision,
                 source_ref,source_revision,policy_version,source_artifact_id,
                 source_artifact_revision,status)
                VALUES(?,?,?,?,?,?,?,?,?,?,'pending')
                ON CONFLICT(proposal_id) DO UPDATE SET
                  proposal_ref=excluded.proposal_ref,proposal_revision=excluded.proposal_revision,
                  source_ref=excluded.source_ref,source_revision=excluded.source_revision,
                  policy_version=excluded.policy_version,
                  source_artifact_id=excluded.source_artifact_id,
                  source_artifact_revision=CASE WHEN excluded.source_artifact_revision=''
                    THEN private_candidates.source_artifact_revision
                    ELSE excluded.source_artifact_revision END,
                  status='pending'
                """, (proposal_id, candidate_id, connection_id, stored["reference"], stored["revision"],
                      reference, evidence_revision, policy.version, artifact_id,
                      source_artifact_revision))
            db.execute("UPDATE jobs SET status='queued' WHERE id=? AND status='deferred'",
                       (int(candidate_id.removeprefix("candidate_")),))
            if followup:
                db.execute("UPDATE jobs SET status='queued' WHERE id=? AND status='processed'",
                           (int(candidate_id.removeprefix("candidate_")),))
            db.commit()
        if prior and prior["proposal_revision"] != stored["revision"]:
            store.purge(prior["proposal_ref"], prior["proposal_revision"])
        updated = self._private_row(proposal_id)
        return {"candidate_id": candidate_id, "proposal_id": proposal_id,
                "status": "pending", "review_revision": self._review_revision(updated),
                "effect_count": len(validated_effects)}

    def review(self, proposal_id: str, *, actor_id: str) -> dict[str, Any] | None:
        row = self._private_row(proposal_id)
        if row is None or row["status"] not in {"pending", "deferred", "applying", "source_published"}:
            return None
        store = self._store()
        try:
            result = store.read(reference=row["proposal_ref"], revision=row["proposal_revision"],
                vault_id=self.vault.vault_id, connection_id=row["connection_id"],
                actor_id=actor_id, allowed_actor_id=actor_id)
            proposal = json.loads(result["content"])
            source, policy, connection_id = self.intake.load_review_candidate(row["candidate_id"])
            if policy.actor_id != actor_id or connection_id != row["connection_id"]:
                return None
            if policy.version != row["policy_version"]:
                return None
            if source.evidence_ref != f"{row['source_ref']}@{row['source_revision']}":
                return None
            ref, revision = source.evidence_ref.split("@", 1)
            store.read(reference=ref, revision=revision, vault_id=self.vault.vault_id,
                connection_id=connection_id, actor_id=actor_id, allowed_actor_id=policy.actor_id)
            if row["source_artifact_revision"]:
                source_id = row["source_artifact_id"] or proposal.get("diff", {}).get("frontmatter", {}).get("id")
                source_doc = load_snapshot(self.vault).documents.get(source_id)
                if source_doc is None or source_doc.revision != row["source_artifact_revision"]:
                    return None
        except (EvidenceError, IntakeFailure, ValueError, TypeError):
            return None
        proposal["status"] = row["status"]
        proposal["review_revision"] = self._review_revision(row)
        if row["source_artifact_revision"]:
            proposal["source_published"] = True
            proposal["source_artifact_revision"] = row["source_artifact_revision"]
            proposal["diff"]["operation"] = "existing"
        return proposal

    def decide(self, proposal_id: str, action: str, *, expected_revision: str,
               operation_id: str, actor_id: str, effect_ids: list[str] | None = None,
               reason_code: str | None = None) -> dict[str, Any]:
        self.recover()
        if action not in {"apply", "dismiss", "defer"}:
            raise VaultFailure("unsupported_operation", "unknown private proposal decision")
        if not operation_id or len(operation_id) > 128 or any(ch.isspace() for ch in operation_id):
            raise VaultFailure("invalid_input", "decision operation ID is invalid")
        row = self._private_row(proposal_id)
        if row is None:
            raise VaultFailure("record_not_found", "private proposal is unavailable")
        effect_ids = effect_ids or []
        if len(set(effect_ids)) != len(effect_ids):
            raise VaultFailure("invalid_input", "effect IDs must not repeat")
        decision_intent = {"proposal_id": proposal_id, "action": action,
            "expected_revision": expected_revision, "operation_id": operation_id,
            "actor_id": actor_id, "effect_ids": sorted(effect_ids), "reason_code": reason_code}
        digest = hashlib.sha256(json.dumps(decision_intent, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
        if row["status"] in {"applied", "dismissed"}:
            if row["decision_operation_id"] == operation_id and row["decision_actor"] == actor_id and row["decision_digest"] == digest:
                return {"proposal_id": proposal_id, "candidate_id": row["candidate_id"],
                        "status": row["status"], "result": json.loads(row["decision_result"] or "{}")}
            raise VaultFailure("operation_conflict", "private proposal already has a terminal decision")
        if (row["source_operation_id"] == operation_id
                and row["source_decision_actor"] == actor_id
                and row["source_decision_digest"] == digest):
            return {"proposal_id": proposal_id, "candidate_id": row["candidate_id"],
                    "status": "source_published",
                    "result": json.loads(row["source_decision_result"] or "{}")}
        if row["status"] == "source_published" and action == "apply" and not effect_ids:
            raise VaultFailure("invalid_input", "source is already published; select at least one CRM effect")
        if row["status"] == "applying":
            if row["decision_operation_id"] != operation_id or row["decision_digest"] != digest:
                raise VaultFailure("operation_conflict", "another decision is already recovering")
            self.recover()
            done = self._private_row(proposal_id)
            if done and done["status"] == "applied":
                return {"proposal_id": proposal_id, "candidate_id": done["candidate_id"],
                        "status": "applied", "result": json.loads(done["decision_result"] or "{}")}
        if row["status"] not in {"pending", "deferred", "source_published"}:
            raise VaultFailure("operation_conflict", "private proposal is not decision-ready")
        if self._review_revision(row) != expected_revision:
            raise VaultFailure("stale_revision", "private proposal changed since review")
        proposal = self.review(proposal_id, actor_id=actor_id)
        if proposal is None:
            raise VaultFailure("stale_revision", "candidate access or evidence revision is no longer valid")
        if action == "apply":
            return self._begin_apply(row, proposal, decision_intent, digest)
        if action == "dismiss" and reason_code not in {
            "false_positive", "duplicate", "not_actionable", "insufficient_evidence", "out_of_scope", "other"
        }:
            raise VaultFailure("invalid_input", "dismissal requires a supported reason code")
        if action == "defer":
            reason_code = reason_code or "operator_deferred"
            if reason_code not in {"operator_deferred", "waiting_for_context", "review_later"}:
                raise VaultFailure("invalid_input", "deferral requires a supported reason code")
        result = {"reason_code": reason_code} if reason_code else {}
        job_id = int(row["candidate_id"].removeprefix("candidate_"))
        with self.intake._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT status FROM private_candidates WHERE proposal_id=?", (proposal_id,)).fetchone()
            if current is None or current["status"] not in {"pending", "deferred"}:
                db.rollback()
                raise VaultFailure("operation_conflict", "another decision changed this proposal")
            reused = db.execute("SELECT proposal_id FROM private_candidates WHERE decision_operation_id=? AND proposal_id<>?",
                (operation_id, proposal_id)).fetchone()
            if reused:
                db.rollback()
                raise VaultFailure("operation_conflict", "operation ID was used for another private proposal")
            status = "dismissed" if action == "dismiss" else "deferred"
            job_status = "dismissed" if action == "dismiss" else "deferred"
            db.execute("""UPDATE private_candidates SET status=?,decision_kind=?,decision_operation_id=?,
                decision_actor=?,decision_digest=?,decision_reason_code=?,decision_result=?,cleanup_pending=?
                WHERE proposal_id=?""", (status, action, operation_id, actor_id, digest, reason_code,
                    json.dumps(result, sort_keys=True), int(action == "dismiss"), proposal_id))
            db.execute("""UPDATE jobs SET status=?,
                payload=CASE WHEN ?='dismissed' THEN '' ELSE payload END,
                lease_owner=NULL,lease_until=NULL WHERE id=?""",
                (job_status, job_status, job_id))
            db.commit()
        if action == "dismiss":
            self._purge_for_row(self._private_row(proposal_id))
        return {"proposal_id": proposal_id, "candidate_id": row["candidate_id"],
                "status": "dismissed" if action == "dismiss" else "deferred", **result}

    def _begin_apply(self, row: sqlite3.Row, proposal: dict[str, Any],
                     decision_intent: dict[str, Any], digest: str) -> dict[str, Any]:
        effects = {item["effect_id"]: item for item in proposal["diff"].get("effects", [])}
        requested = decision_intent["effect_ids"]
        if set(requested) - set(effects):
            raise VaultFailure("invalid_input", "selected effect is not in the reviewed proposal")
        source_record = proposal["diff"]["frontmatter"]
        snap = load_snapshot(self.vault)
        source_doc = snap.documents.get(source_record["id"])
        changes: list[dict[str, Any]] = []
        if proposal.get("source_published"):
            if source_doc is None or source_doc.revision != proposal.get("source_artifact_revision"):
                raise VaultFailure("stale_revision", "published Source Artifact changed after follow-up review")
        elif source_doc is None:
            changes.append({"operation": "create", "frontmatter": source_record,
                            "body": proposal["diff"].get("body", "")})
        elif (not source_doc.source_fields or source_doc.source_fields.origin.object_id != source_record.get("external_id")
              or source_doc.source_fields.origin.connection_id != source_record.get("origin", {}).get("connection_id")):
            raise VaultFailure("operation_conflict", "source artifact identity conflicts with the vault")
        for effect_id in requested:
            item = effects[effect_id]
            if item["operation"] == "create":
                changes.append({"operation": "create", "frontmatter": item["record"], "body": item.get("body", "")})
            else:
                changes.append({"operation": "update", "record_id": item["record_id"],
                    "expected_revision": item["expected_revision"],
                    "field_changes": item["field_changes"],
                    "body_replacement": item.get("body_replacement")})
        source_only_publish = not proposal.get("source_published") and not requested and source_doc is None
        if not requested and proposal.get("source_published"):
            raise VaultFailure("invalid_input", "follow-up approval must include at least one CRM effect")
        intent = {**decision_intent, "changes": changes, "expected_snapshot": snap.fingerprint,
                  "source_only_publish": source_only_publish,
                  "prior_job_status": "deferred" if row["status"] == "deferred" else "queued"}
        content = json.dumps(intent, sort_keys=True, separators=(",", ":"))
        stored = self._store().put(EvidenceCapture(self.vault.vault_id, row["connection_id"],
            f"decision:{row['proposal_id']}", row["proposal_revision"], content, "present", 30))
        with self.intake._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT status,proposal_revision FROM private_candidates WHERE proposal_id=?",
                (row["proposal_id"],)).fetchone()
            if current is None or current["status"] not in {"pending", "deferred", "source_published"} or current["proposal_revision"] != row["proposal_revision"]:
                db.rollback()
                self._store().purge(stored["reference"], stored["revision"])
                raise VaultFailure("stale_revision", "private proposal changed while preparing approval")
            reused = db.execute("SELECT proposal_id FROM private_candidates WHERE decision_operation_id=? AND proposal_id<>?",
                (decision_intent["operation_id"], row["proposal_id"])).fetchone()
            if reused:
                db.rollback()
                self._store().purge(stored["reference"], stored["revision"])
                raise VaultFailure("operation_conflict", "operation ID was used for another private proposal")
            db.execute("""UPDATE private_candidates SET status='applying',decision_kind='apply',
                decision_operation_id=?,decision_actor=?,decision_ref=?,decision_revision=?,
                decision_digest=?,decision_reason_code=NULL,decision_result=NULL
                WHERE proposal_id=?""", (decision_intent["operation_id"], decision_intent["actor_id"],
                    stored["reference"], stored["revision"], digest, row["proposal_id"]))
            if row["source_artifact_revision"]:
                db.execute("UPDATE jobs SET status='queued' WHERE id=? AND status='processed'",
                           (int(row["candidate_id"].removeprefix("candidate_")),))
            db.commit()
        self._apply_intent(self._private_row(row["proposal_id"]))
        done = self._private_row(row["proposal_id"])
        if done["status"] not in {"applied", "source_published"}:
            raise VaultFailure("stale_revision", "private approval did not reach a committed state")
        return {"proposal_id": row["proposal_id"], "candidate_id": row["candidate_id"],
                "status": done["status"], "result": json.loads(done["decision_result"] or "{}")}

    def _apply_intent(self, row: sqlite3.Row) -> None:
        if not row or row["status"] != "applying":
            return
        store = self._store()
        try:
            result = store.read(reference=row["decision_ref"], revision=row["decision_revision"],
                vault_id=self.vault.vault_id, connection_id=row["connection_id"],
                actor_id=row["decision_actor"], allowed_actor_id=row["decision_actor"])
            intent = json.loads(result["content"])
        except (EvidenceError, ValueError, TypeError) as exc:
            raise VaultFailure("evidence_unavailable", "private approval intent is unavailable") from exc
        # A prior L01 receipt is safe to replay even if provider access was revoked after commit.
        receipt = self.vault.root / ".vex-audit" / (hashlib.sha256(row["decision_operation_id"].encode()).hexdigest() + ".json")
        if not receipt.exists():
            proposal = self.review(row["proposal_id"], actor_id=row["decision_actor"])
            if proposal is None or proposal.get("review_revision") != intent["expected_revision"]:
                self._block_apply(row)
                raise VaultFailure("stale_revision", "evidence or access changed before the vault write")
        try:
            result = apply_batch(self.vault, intent["changes"], actor_id=intent["actor_id"],
                operation_id=intent["operation_id"], expected_snapshot=intent["expected_snapshot"])
        except VaultFailure as exc:
            if exc.code in {"stale_snapshot", "stale_revision", "record_not_found", "invalid_record"} and not receipt.exists():
                self._reset_apply(row, intent)
            raise
        result_data = {"operation_id": result.operation_id,
            "affected_records": [item.model_dump(mode="json") if hasattr(item, "model_dump") else item
                                 for item in result.affected_records]}
        job_id = int(row["candidate_id"].removeprefix("candidate_"))
        published_revision = ""
        if intent.get("source_only_publish"):
            source_id = intent["changes"][0]["frontmatter"]["id"]
            published = load_snapshot(self.vault).documents.get(source_id)
            published_revision = published.revision if published else ""
        with self.intake._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if intent.get("source_only_publish"):
                db.execute("""UPDATE private_candidates SET status='source_published',decision_result=?,
                    source_operation_id=?,source_decision_actor=?,source_decision_digest=?,
                    source_decision_result=?,source_artifact_revision=?,cleanup_pending=1
                    WHERE proposal_id=? AND status='applying' AND decision_operation_id=?""",
                    (json.dumps(result_data, sort_keys=True), intent["operation_id"], intent["actor_id"],
                     row["decision_digest"], json.dumps(result_data, sort_keys=True), published_revision,
                     row["proposal_id"], intent["operation_id"]))
                db.execute("UPDATE jobs SET status='processed',lease_owner=NULL,lease_until=NULL WHERE id=?",
                           (job_id,))
            else:
                db.execute("""UPDATE private_candidates SET status='applied',decision_result=?,cleanup_pending=1
                WHERE proposal_id=? AND status='applying' AND decision_operation_id=?""",
                    (json.dumps(result_data, sort_keys=True), row["proposal_id"], intent["operation_id"]))
                db.execute("UPDATE jobs SET status='processed',payload='',lease_owner=NULL,lease_until=NULL WHERE id=?",
                           (job_id,))
            db.commit()
        if intent.get("source_only_publish"):
            self._purge_source_publish_artifacts(self._private_row(row["proposal_id"]))
        else:
            self._purge_for_row(self._private_row(row["proposal_id"]))

    def _reset_apply(self, row: sqlite3.Row, intent: dict[str, Any]) -> None:
        job_id = int(row["candidate_id"].removeprefix("candidate_"))
        restored = intent.get("prior_job_status", "queued")
        with self.intake._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""UPDATE private_candidates SET status=?,decision_kind=NULL,
                decision_operation_id=NULL,decision_actor=NULL,decision_ref=NULL,decision_revision=NULL,
                decision_digest=NULL,decision_reason_code=NULL WHERE proposal_id=? AND status='applying'""",
                ("deferred" if restored == "deferred" else "pending", row["proposal_id"]))
            db.execute("UPDATE jobs SET status=? WHERE id=?", (restored, job_id))
            db.commit()
        self._store().purge(row["decision_ref"], row["decision_revision"])

    def _block_apply(self, row: sqlite3.Row) -> None:
        job_id = int(row["candidate_id"].removeprefix("candidate_"))
        with self.intake._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""UPDATE private_candidates SET status='policy_review',decision_kind=NULL,
                decision_operation_id=NULL,decision_actor=NULL,decision_ref=NULL,decision_revision=NULL,
                decision_digest=NULL,decision_reason_code='evidence_or_access_changed'
                WHERE proposal_id=? AND status='applying'""", (row["proposal_id"],))
            db.execute("UPDATE jobs SET status='policy_review',error_code='evidence_or_access_changed',"
                "lease_owner=NULL,lease_until=NULL WHERE id=?", (job_id,))
            db.commit()
        self._store().purge(row["decision_ref"], row["decision_revision"])

    def recover(self) -> None:
        self._ensure_legacy_migrated()
        with self.intake._connect() as db:
            rows = db.execute("SELECT * FROM private_candidates WHERE status='applying' OR cleanup_pending=1").fetchall()
            followups = db.execute("SELECT * FROM private_candidates WHERE status='source_published'").fetchall()
        for row in rows:
            if row["status"] == "applying":
                try:
                    self._apply_intent(row)
                except VaultFailure as exc:
                    if exc.code not in {"stale_revision", "stale_snapshot", "operation_conflict"}:
                        raise
            elif row["status"] == "source_published":
                self._purge_source_publish_artifacts(row)
            else:
                self._purge_for_row(row)
        for row in followups:
            try:
                source, policy, connection_id = self.intake.load_review_candidate(row["candidate_id"])
                if policy.actor_id is None or connection_id != row["connection_id"]:
                    raise IntakeFailure("candidate_unavailable", "follow-up access is unavailable")
                reference, revision = source.evidence_ref.split("@", 1)
                self._store().read(reference=reference, revision=revision,
                    vault_id=self.vault.vault_id, connection_id=connection_id,
                    actor_id=policy.actor_id, allowed_actor_id=policy.actor_id)
            except IntakeFailure:
                self._expire_followup(row, "policy_review")
            except EvidenceError as exc:
                if str(exc) in {"evidence_expired", "evidence_unavailable", "evidence_scope_denied"}:
                    self._expire_followup(row, "evidence_expired")
                else:
                    raise

    def _purge_source_publish_artifacts(self, row: sqlite3.Row | None) -> None:
        """Purge the replay intent while retaining source and pending effects until expiry."""
        if row is None or not row["cleanup_pending"]:
            return
        store = self._store()
        for ref_key, revision_key in (("decision_ref", "decision_revision"),):
            ref, rev = row[ref_key], row[revision_key]
            if ref and rev:
                store.purge(ref, rev)
        with self.intake._connect() as db:
            db.execute("UPDATE private_candidates SET cleanup_pending=0,"
                "decision_ref='',decision_revision='' WHERE proposal_id=?",
                (row["proposal_id"],))

    def _expire_followup(self, row: sqlite3.Row, status: str) -> None:
        """End source follow-up when evidence expires or connection access is revoked."""
        store = self._store()
        for ref_key, revision_key in (("source_ref", "source_revision"),
                                      ("proposal_ref", "proposal_revision"),
                                      ("decision_ref", "decision_revision")):
            if row[ref_key] and row[revision_key]:
                store.purge(row[ref_key], row[revision_key])
        job_id = int(row["candidate_id"].removeprefix("candidate_"))
        with self.intake._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""UPDATE private_candidates SET status=?,source_ref='',source_revision='',
                proposal_ref='',proposal_revision='',decision_ref='',decision_revision='',cleanup_pending=0
                WHERE proposal_id=? AND status='source_published'""", (status, row["proposal_id"]))
            db.execute("UPDATE jobs SET status='processed',payload='',error_code=? WHERE id=?",
                       ("evidence_expired" if status == "evidence_expired" else "access_revoked", job_id))
            db.commit()

    def _purge_for_row(self, row: sqlite3.Row | None) -> None:
        if row is None or not row["cleanup_pending"]:
            return
        store = self._store()
        for ref_key, revision_key in (("source_ref", "source_revision"),
                                      ("proposal_ref", "proposal_revision"),
                                      ("decision_ref", "decision_revision")):
            ref, rev = row[ref_key], row[revision_key]
            if ref and rev:
                store.purge(ref, rev)
        with self.intake._connect() as db:
            db.execute("UPDATE private_candidates SET cleanup_pending=0,source_ref='',source_revision='',"
                "proposal_ref='',proposal_revision='',decision_ref='',decision_revision='' WHERE proposal_id=?",
                (row["proposal_id"],))
