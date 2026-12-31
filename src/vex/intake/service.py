"""SQLite queue, checkpointing and policy gated publication into a Vex vault.

Operational state is deliberately outside both the vault and its Git checkout.
Raw provider evidence is never stored by this implementation.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict

from vex.source_contract import (
    AdapterBatch,
    AuthorizationAdapterError,
    ConnectionConfig,
    PollBatch,
    PollRequest,
    SourceAdapter,
    RetryableAdapterError,
    SourceInput,
    persisted_source_fields,
    source_identity,
    source_revision,
    validate_source_input,
)
from vex.vault import Vault, VaultFailure, apply_batch, load_snapshot

LEASE_SECONDS = 60
MAX_ATTEMPTS = 5
MAX_QUEUE_AGE = 7 * 86400


class IntakeFailure(Exception):
    """Sanitized intake failure with a stable machine readable code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class PolicyRule(BaseModel):
    """An explicit publication grant for one connection and source kind."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    vault_id: str
    provider: str
    connection_id: str
    source_kinds: frozenset[str]
    owner_id: str
    version: str
    confirm_audience: bool = False
    allowed_fields: frozenset[str] = frozenset()
    actor_id: str | None = None
    capture_review_evidence: bool = False
    evidence_audience: str | None = None
    erasure: bool = False


def _default_search_verifier(vault: Vault) -> Callable[[str], bool]:
    """True when derived retrieval no longer returns the erased record."""

    def verify(record_id: str) -> bool:
        try:
            from vex.search import search
        except ImportError:
            return True  # no derived retrieval exists to withhold from
        return not any(hit.record_id == record_id for hit in search(vault, record_id).results)

    return verify


def _state_path(vault: Vault) -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    root = base / "vex" / "intake" / vault.vault_id
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root / "state.sqlite3"


def _drive_version_order(source: Any, incoming_revision: str | None,
                         head_revision: str | None) -> str | None:
    """Numeric ordering for Drive versions, which are monotonic per file.

    C03 coordinates this with I01: equal timestamps with different versions
    resolve numerically instead of holding in review. Returns None when numeric
    ordering is unavailable and timestamp evidence must decide.
    """
    if source.origin.provider != "google_drive" or not incoming_revision or not head_revision:
        return None
    try:
        incoming = int(incoming_revision)
        head = int(head_revision)
    except ValueError:
        return None
    if incoming < head:
        return "older"
    if incoming > head:
        return "newer"
    return "same"


class IntakeService:
    """Durable per-vault intake queue and source writer."""

    def __init__(self, vault: Vault, *, state_path: str | Path | None = None):
        self.vault = vault
        self.evidence_store = None
        self.search_verifier: Callable[[str], bool] | None = None
        self.path = Path(state_path) if state_path else _state_path(vault)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._init()
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        return db

    def _init(self) -> None:
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS connections(
                    id TEXT PRIMARY KEY, provider TEXT NOT NULL, scope_json TEXT NOT NULL,
                    checkpoint TEXT, authorized INTEGER NOT NULL DEFAULT 1,
                    health TEXT NOT NULL DEFAULT 'ready', last_success TEXT,
                    lease_owner TEXT, lease_until REAL, policy_json TEXT
                );
                CREATE TABLE IF NOT EXISTS jobs(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, connection_id TEXT NOT NULL,
                    delivery_id TEXT, identity_key TEXT NOT NULL, revision TEXT NOT NULL,
                    operation TEXT NOT NULL, fingerprint TEXT NOT NULL, payload TEXT NOT NULL,
                    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                    available_at REAL NOT NULL, lease_owner TEXT, lease_until REAL,
                    policy_version TEXT, error_code TEXT, created_at REAL NOT NULL,
                    UNIQUE(connection_id, delivery_id, identity_key, revision, operation),
                    FOREIGN KEY(connection_id) REFERENCES connections(id)
                );
                CREATE INDEX IF NOT EXISTS jobs_ready ON jobs(status, available_at, id);
                CREATE UNIQUE INDEX IF NOT EXISTS jobs_revision_identity
                    ON jobs(connection_id,identity_key,revision,operation);
                CREATE TABLE IF NOT EXISTS heads(
                    identity_key TEXT PRIMARY KEY, artifact_id TEXT NOT NULL,
                    revision TEXT NOT NULL, updated_at TEXT, deleted INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS receipts(
                    connection_id TEXT NOT NULL, delivery_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, job_ids TEXT NOT NULL,
                    PRIMARY KEY(connection_id, delivery_id)
                );
                CREATE TABLE IF NOT EXISTS intents(
                    job_id INTEGER PRIMARY KEY, actor_id TEXT NOT NULL, operation_id TEXT NOT NULL,
                    changes_json TEXT NOT NULL, expected_snapshot TEXT NOT NULL,
                    digest TEXT NOT NULL, FOREIGN KEY(job_id) REFERENCES jobs(id)
                );
                CREATE TABLE IF NOT EXISTS tombstones(
                    identity_key TEXT PRIMARY KEY, artifact_id TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS private_candidates(
                    proposal_id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL UNIQUE,
                    connection_id TEXT NOT NULL, proposal_ref TEXT NOT NULL,
                    proposal_revision TEXT NOT NULL, source_ref TEXT NOT NULL DEFAULT '',
                    source_revision TEXT NOT NULL DEFAULT '', policy_version TEXT NOT NULL DEFAULT '',
                    source_artifact_id TEXT NOT NULL DEFAULT '',
                    source_artifact_revision TEXT NOT NULL DEFAULT '',
                    source_operation_id TEXT, source_decision_actor TEXT,
                    source_decision_digest TEXT, source_decision_result TEXT,
                    status TEXT NOT NULL,
                    decision_kind TEXT, decision_operation_id TEXT, decision_actor TEXT,
                    decision_ref TEXT, decision_revision TEXT, decision_digest TEXT,
                    decision_reason_code TEXT, decision_result TEXT,
                    cleanup_pending INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(connection_id) REFERENCES connections(id)
                );
                CREATE INDEX IF NOT EXISTS private_candidates_status
                    ON private_candidates(status, candidate_id);
                CREATE UNIQUE INDEX IF NOT EXISTS private_decision_operation
                    ON private_candidates(decision_operation_id)
                    WHERE decision_operation_id IS NOT NULL;
                CREATE TABLE IF NOT EXISTS approved_summaries(
                    identity_key TEXT PRIMARY KEY, summary TEXT NOT NULL
                );
                INSERT OR IGNORE INTO meta(key,value) VALUES('schema_version','1');
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(private_candidates)")}
            for name, kind in (
                ("source_artifact_id", "TEXT NOT NULL DEFAULT ''"),
                ("source_artifact_revision", "TEXT NOT NULL DEFAULT ''"),
                ("source_operation_id", "TEXT"),
                ("source_decision_actor", "TEXT"),
                ("source_decision_digest", "TEXT"),
                ("source_decision_result", "TEXT"),
            ):
                if name not in columns:
                    db.execute(f"ALTER TABLE private_candidates ADD COLUMN {name} {kind}")

    def configure(self, connection: ConnectionConfig, policy: PolicyRule) -> None:
        if connection.vault_id != self.vault.vault_id or policy.vault_id != self.vault.vault_id:
            raise IntakeFailure("vault_scope", "connection is outside the selected vault")
        if (connection.provider, connection.connection_id) != (policy.provider, policy.connection_id):
            raise IntakeFailure("policy_scope", "policy does not match the connection")
        with self._connect() as db:
            db.execute("""INSERT INTO connections(id,provider,scope_json,policy_json)
                VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET provider=excluded.provider,
                scope_json=excluded.scope_json, policy_json=excluded.policy_json""",
                (connection.connection_id, connection.provider,
                 connection.model_dump_json(exclude_none=True), policy.model_dump_json()))

    def configure_default(self, connection: ConnectionConfig, policy: PolicyRule) -> None:
        """Bind a fresh default connection or verify the existing binding."""
        scope = connection.model_dump_json(exclude_none=True)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT scope_json,authorized FROM connections WHERE id=?",
                             (connection.connection_id,)).fetchone()
            if row is None:
                db.execute("INSERT INTO connections(id,provider,scope_json,policy_json) VALUES(?,?,?,?)",
                           (connection.connection_id, connection.provider, scope, policy.model_dump_json()))
            elif ConnectionConfig.model_validate_json(row["scope_json"]) != connection:
                raise IntakeFailure("account_binding_changed", "active Google account differs from the vault binding")
            elif not row["authorized"]:
                raise IntakeFailure("unauthorized", "default connection was revoked")

    def configured_connection(self, connection_id: str) -> tuple[ConnectionConfig, PolicyRule]:
        row = self._connection(connection_id)
        return (ConnectionConfig.model_validate_json(row["scope_json"]),
                PolicyRule.model_validate_json(row["policy_json"]))

    def _connection(self, connection_id: str) -> sqlite3.Row:
        with self._connect() as db:
            row = db.execute("SELECT * FROM connections WHERE id=?", (connection_id,)).fetchone()
        if row is None:
            raise IntakeFailure("connection_unknown", "connection is not configured")
        if not row["authorized"]:
            raise IntakeFailure("unauthorized", "connection is not authorized")
        return row

    def accept_batch(self, connection_id: str, batch: AdapterBatch, *,
                     expected_checkpoint: str | None = None,
                     next_checkpoint: str | None = None,
                     _poll_owner: str | None = None) -> dict[str, Any]:
        conn = self._connection(connection_id)
        config = ConnectionConfig.model_validate_json(conn["scope_json"])
        if batch.connection_id != connection_id:
            raise IntakeFailure("connection_scope", "page connection does not match")
        normalized: list[tuple[SourceInput, str, str, str, str]] = []
        for item in batch.items:
            if item.origin.provider != config.provider or item.origin.connection_id != connection_id:
                raise IntakeFailure("source_scope", "source is outside configured provider scope")
            identity = source_identity(self.vault.vault_id, item)
            ikey = json.dumps(identity, separators=(",", ":"))
            rev = source_revision(item)
            raw = item.model_dump_json(exclude_none=True)
            material = json.dumps({"source_kind": item.source_kind, "operation": item.operation,
                "details": item.details.model_dump(mode="json", exclude_none=True) if item.details else None},
                sort_keys=True, separators=(",", ":"))
            fingerprint = hashlib.sha256(material.encode()).hexdigest()
            normalized.append((item, ikey, rev, raw, fingerprint))
        policy = PolicyRule.model_validate_json(conn["policy_json"]) if conn["policy_json"] else None
        if policy is None:
            raise IntakeFailure("policy_missing", "connection has no publication policy")
        if any(item.source_kind not in policy.source_kinds for item, *_ in normalized):
            raise IntakeFailure("source_kind_denied", "page includes a source kind outside policy")
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                current = db.execute("SELECT checkpoint,authorized,lease_owner,lease_until FROM connections WHERE id=?",
                                     (connection_id,)).fetchone()
                if not current["authorized"]:
                    raise IntakeFailure("unauthorized", "connection is not authorized")
                if current["checkpoint"] != expected_checkpoint:
                    raise IntakeFailure("checkpoint_conflict", "checkpoint changed during polling")
                if _poll_owner and (current["lease_owner"] != _poll_owner or
                                    current["lease_until"] is None or current["lease_until"] < now):
                    raise IntakeFailure("poll_lease_lost", "poll lease expired before page acceptance")
                if batch.delivery_id:
                    prior = db.execute("SELECT fingerprint,job_ids FROM receipts WHERE connection_id=? AND delivery_id=?",
                                       (connection_id, batch.delivery_id)).fetchone()
                    page_fingerprint = hashlib.sha256("".join(x[4] for x in normalized).encode()).hexdigest()
                    if prior:
                        if prior["fingerprint"] != page_fingerprint:
                            raise IntakeFailure("delivery_conflict", "delivery ID was reused with different content")
                        db.execute("COMMIT")
                        return {"accepted": 0, "duplicate": True, "job_ids": json.loads(prior["job_ids"])}
                ids: list[int] = []
                for item, ikey, rev, raw, fp in normalized:
                    prior_revision = db.execute("SELECT id,fingerprint,status FROM jobs WHERE connection_id=? AND identity_key=? AND revision=? AND operation=?",
                        (connection_id, ikey, rev, item.operation)).fetchone()
                    if prior_revision:
                        if prior_revision["fingerprint"] != fp:
                            db.execute("UPDATE jobs SET status='policy_review',error_code='same_revision_conflict',payload='',lease_owner=NULL,lease_until=NULL WHERE id=?",
                                (prior_revision["id"],))
                        continue
                    cur = db.execute("""INSERT OR IGNORE INTO jobs
                        (connection_id,delivery_id,identity_key,revision,operation,fingerprint,payload,
                         status,available_at,created_at,policy_version)
                        VALUES(?,?,?,?,?,?,?,'queued',?,?,?)""",
                        (connection_id, batch.delivery_id, ikey, rev, item.operation, fp, raw,
                         now, now, policy.version))
                    if cur.rowcount:
                        ids.append(int(cur.lastrowid))
                if batch.delivery_id:
                    page_fingerprint = hashlib.sha256("".join(x[4] for x in normalized).encode()).hexdigest()
                    db.execute("INSERT INTO receipts VALUES(?,?,?,?)",
                               (connection_id, batch.delivery_id, page_fingerprint, json.dumps(ids)))
                db.execute("UPDATE connections SET checkpoint=?,health='ready' WHERE id=?",
                           (next_checkpoint, connection_id))
                db.execute("COMMIT")
                return {"accepted": len(ids), "duplicate": False, "job_ids": ids}
            except Exception:
                db.execute("ROLLBACK")
                raise

    def accept_webhook(self, connection_id: str, batch: AdapterBatch) -> dict[str, Any]:
        """Durably accept an already verified delivery without advancing a poll cursor."""
        if not batch.delivery_id:
            raise IntakeFailure("delivery_id_required", "verified webhook requires a delivery ID")
        current = self._connection(connection_id)["checkpoint"]
        return self.accept_batch(connection_id, batch, expected_checkpoint=current,
                                 next_checkpoint=current)

    def _prepare_adapter_for_poll(self, config: ConnectionConfig, policy: PolicyRule | None,
                                  adapter: SourceAdapter) -> None:
        if policy and policy.capture_review_evidence:
            if not policy.actor_id or not policy.evidence_audience:
                raise IntakeFailure("evidence_policy_missing", "review capture requires actor and audience")
            store = self._evidence_store(policy)
            callback = store.capture_callback(actor_id=policy.actor_id, audience=policy.evidence_audience)
            if not hasattr(adapter, "evidence_capture"):
                raise IntakeFailure("evidence_adapter_unsupported", "adapter cannot capture restricted evidence")
            adapter.evidence_capture = callback
        if policy and policy.capture_review_evidence and self.evidence_store is not None:
            self.evidence_store.purge_expired(self.vault.vault_id, connection_id=config.connection_id)

    def accept_one_off(self, adapter: SourceAdapter, *, connection_id: str, limit: int = 25) -> dict[str, Any]:
        """Accept one complete adapter page without advancing the polling checkpoint.

        The delivery ID is derived only from normalized source identity, revision,
        and operation. Exact replay is idempotent; changed content under the same
        identity and revision is rejected by the existing receipt checks.
        """
        if not 1 <= limit <= 25:
            raise IntakeFailure("invalid_budget", "one-off limit must be between 1 and 25")
        row = self._connection(connection_id)
        config = ConnectionConfig.model_validate_json(row["scope_json"])
        policy = PolicyRule.model_validate_json(row["policy_json"]) if row["policy_json"] else None
        self._prepare_adapter_for_poll(config, policy, adapter)
        try:
            result = adapter.poll(PollRequest(connection=config, checkpoint=None, limit=limit))
        except AuthorizationAdapterError as exc:
            raise IntakeFailure("unauthorized", "provider authorization was denied") from exc
        except RetryableAdapterError as exc:
            raise IntakeFailure("retryable_error", "provider read can be retried") from exc
        if not isinstance(result, PollBatch):
            raise IntakeFailure("reconciliation_required", "one-off ingestion requires a complete page")
        if result.has_more:
            raise IntakeFailure("one_off_page_incomplete", "one-off ingestion requires one complete page")
        items = result.batch.items
        if not items:
            return {"accepted": 0, "duplicate": False, "job_ids": [], "item_count": 0,
                    "status": "no_results"}
        material = sorted(
            [(*source_identity(self.vault.vault_id, item), source_revision(item), item.operation)
             for item in items]
        )
        delivery_id = "one_off_" + hashlib.sha256(
            json.dumps(material, separators=(",", ":")).encode()
        ).hexdigest()
        batch = result.batch.model_copy(update={"delivery_id": delivery_id})
        outcome = self.accept_batch(
            connection_id,
            batch,
            expected_checkpoint=row["checkpoint"],
            next_checkpoint=row["checkpoint"],
        )
        return {**outcome, "item_count": len(items), "status": "queued"}

    def run_poll(self, adapter: SourceAdapter, *, page_budget: int = 10,
                 connection_id: str | None = None) -> dict[str, Any]:
        if page_budget < 1:
            raise IntakeFailure("invalid_budget", "page budget must be positive")
        config = next((ConnectionConfig.model_validate_json(row["scope_json"])
                       for row in self._all_connections()
                       if row["provider"] == adapter.descriptor.provider
                       and (connection_id is None or row["id"] == connection_id)), None)
        if config is None:
            raise IntakeFailure("connection_unknown", "adapter has no configured connection")
        with self._connect() as db:
            policy_row = db.execute("SELECT policy_json FROM connections WHERE id=?",
                                    (config.connection_id,)).fetchone()
        policy = PolicyRule.model_validate_json(policy_row["policy_json"]) if policy_row and policy_row["policy_json"] else None
        self._prepare_adapter_for_poll(config, policy, adapter)
        accepted, pages = 0, 0
        owner = f"poll_{uuid.uuid4().hex}"
        with self._connect() as db:
            cur = db.execute("UPDATE connections SET lease_owner=?,lease_until=? WHERE id=? AND authorized=1 AND (lease_until IS NULL OR lease_until<?)",
                (owner, time.time() + LEASE_SECONDS, config.connection_id, time.time()))
            if cur.rowcount != 1:
                raise IntakeFailure("poll_lease_busy", "another poller holds the connection lease")
        try:
            seen: set[str | None] = set()
            checkpoint = self._connection(config.connection_id)["checkpoint"]
            for _ in range(page_budget):
                if checkpoint in seen:
                    self._set_health(config.connection_id, "checkpoint_stalled")
                    raise IntakeFailure("checkpoint_stalled", "adapter repeated a checkpoint")
                seen.add(checkpoint)
                with self._connect() as db:
                    renewed = db.execute("UPDATE connections SET lease_until=? WHERE id=? AND lease_owner=? AND lease_until>=?",
                        (time.time() + LEASE_SECONDS, config.connection_id, owner, time.time()))
                    if renewed.rowcount != 1:
                        raise IntakeFailure("poll_lease_lost", "poll lease expired")
                try:
                    result = adapter.poll(PollRequest(connection=config, checkpoint=checkpoint))
                except AuthorizationAdapterError:
                    with self._connect() as db:
                        db.execute("UPDATE connections SET authorized=0,health='unauthorized',checkpoint=NULL WHERE id=? AND lease_owner=?",
                                   (config.connection_id, owner))
                    raise IntakeFailure("unauthorized", "provider authorization was denied")
                except RetryableAdapterError:
                    self._set_health(config.connection_id, "retryable_error")
                    raise
                if not isinstance(result, PollBatch):
                    self._set_health(config.connection_id, "reconciliation_required")
                    with self._connect() as db:
                        db.execute("UPDATE connections SET checkpoint=NULL,lease_owner=NULL,lease_until=NULL WHERE id=? AND checkpoint=? AND lease_owner=?",
                                   (config.connection_id, checkpoint, owner))
                    return {"pages": pages, "accepted": accepted, "status": "reconciliation_required"}
                if result.has_more and result.proposed_checkpoint == checkpoint:
                    self._set_health(config.connection_id, "checkpoint_stalled")
                    raise IntakeFailure("checkpoint_stalled", "nonterminal page made no checkpoint progress")
                outcome = self.accept_batch(config.connection_id, result.batch,
                                            expected_checkpoint=checkpoint,
                                            next_checkpoint=result.proposed_checkpoint,
                                            _poll_owner=owner)
                accepted += outcome["accepted"]
                pages += 1
                checkpoint = result.proposed_checkpoint
                if not result.has_more:
                    with self._connect() as db:
                        db.execute("UPDATE connections SET last_success=? WHERE id=?",
                                   (datetime.now(UTC).isoformat(), config.connection_id))
                    break
        finally:
            with self._connect() as db:
                db.execute("UPDATE connections SET lease_owner=NULL,lease_until=NULL WHERE id=? AND lease_owner=?",
                           (config.connection_id, owner))
        return {"pages": pages, "accepted": accepted, "status": "ready"}

    def _all_connections(self) -> list[sqlite3.Row]:
        with self._connect() as db:
            return list(db.execute("SELECT * FROM connections"))

    def _set_health(self, connection_id: str, health: str) -> None:
        with self._connect() as db:
            db.execute("UPDATE connections SET health=? WHERE id=?", (health, connection_id))

    def _evidence_store(self, policy: PolicyRule):
        """Return the restricted-evidence store when capture is configured."""
        if self.evidence_store is not None:
            return self.evidence_store
        if policy is None or not policy.capture_review_evidence:
            return None
        from vex.intake.evidence import EvidenceError, EvidenceStore, MacOSKeychain
        root = Path(os.environ.get("VEX_EVIDENCE_DIR", Path.home() / ".local" / "share" / "vex" / "evidence"))
        try:
            self.evidence_store = EvidenceStore(root, MacOSKeychain(),
                forbidden_roots=(self.vault.root, Path.cwd()))
        except EvidenceError as exc:
            raise IntakeFailure("evidence_store_unavailable", "restricted evidence store is unavailable") from exc
        return self.evidence_store

    def _purge_evidence_for(self, job: sqlite3.Row, policy: PolicyRule | None) -> None:
        """Stop serving and purge every restricted revision of one source identity."""
        store = self._evidence_store(policy)
        if store is None:
            return
        try:
            source = validate_source_input(json.loads(job["payload"]))
        except (ValueError, TypeError):
            return
        from vex.intake.evidence import EvidenceStore
        reference = EvidenceStore.reference(self.vault.vault_id,
                                            source.origin.connection_id, source.origin.object_id)
        for path in sorted(store.root.glob(f"{reference}.*.evx")):
            store.purge(reference, path.name.split(".")[1])

    @staticmethod
    def _referenced_by_other_records(snapshot: Any, record_id: str) -> int:
        target = snapshot.documents.get(record_id)
        names = {record_id}
        if target is not None:
            names.add(Path(target.path).stem)
        count = 0
        for doc in snapshot.documents.values():
            if doc.id == record_id:
                continue
            blob = json.dumps(doc.record.model_dump(mode="json"), default=str)
            linked = any(name in blob for name in names)
            linked = linked or any(f"[[{name}]]" in doc.body or f"[[{name}|" in doc.body for name in names)
            if linked:
                count += 1
        return count

    def process_next(self, *, now: datetime | None = None) -> dict[str, Any] | None:
        clock = (now or datetime.now(UTC)).timestamp()
        worker = f"worker_{uuid.uuid4().hex}"
        with self._connect() as db:
            db.execute("UPDATE jobs SET status='quarantined',error_code='queue_expired',payload='' WHERE status IN ('queued','leased') AND created_at<?",
                       (clock - MAX_QUEUE_AGE,))
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT j.*,c.policy_json,c.authorized FROM jobs j
                JOIN connections c ON c.id=j.connection_id
                WHERE (j.status='queued' AND j.available_at<=?) OR
                      (j.status='leased' AND j.lease_until<?)
                ORDER BY j.id LIMIT 1""", (clock, clock)).fetchone()
            if row is None:
                db.execute("COMMIT")
                return None
            if not row["authorized"]:
                db.execute("UPDATE jobs SET status='policy_review',error_code='unauthorized' WHERE id=?", (row["id"],))
                db.execute("COMMIT")
                return {"status": "policy_review", "reason": "unauthorized"}
            db.execute("UPDATE jobs SET status='leased',lease_owner=?,lease_until=?,attempts=attempts+1 WHERE id=?",
                       (worker, clock + LEASE_SECONDS, row["id"]))
            db.execute("COMMIT")
        try:
            return self._process_job(row, worker)
        except VaultFailure as exc:
            if exc.code in {"stale_revision", "stale_snapshot"}:
                # L01 raises these only after receipt lookup, so no matching operation
                # committed. Discard the plan and retry from a fresh snapshot.
                with self._connect() as db:
                    db.execute("DELETE FROM intents WHERE job_id=?", (row["id"],))
            return self._retry_or_hold(row["id"], "vault_" + exc.code, retryable=exc.code in {"stale_revision", "stale_snapshot"})
        except IntakeFailure as exc:
            return self._retry_or_hold(row["id"], exc.code, retryable=False)

    def _process_job(self, job: sqlite3.Row, worker: str) -> dict[str, Any]:
        source = validate_source_input(json.loads(job["payload"]))
        policy = PolicyRule.model_validate_json(job["policy_json"])
        if not policy.confirm_audience or source.source_kind not in policy.source_kinds:
            return self._finalize(job["id"], worker, "policy_review", "audience_confirmation_required")
        key = job["identity_key"]
        with self._connect() as db:
            intent = db.execute("SELECT * FROM intents WHERE job_id=?", (job["id"],)).fetchone()
        if intent:
            # Replay the byte-for-byte planned operation. L01 checks its immutable receipt
            # before evaluating current revisions, covering a crash after publication.
            changes = json.loads(intent["changes_json"])
            apply_batch(self.vault, changes, actor_id=intent["actor_id"],
                        operation_id=intent["operation_id"],
                        expected_snapshot=intent["expected_snapshot"])
            artifact_id = next((c.get("frontmatter", {}).get("id") for c in changes
                                if c.get("operation") == "create"), None)
            artifact_id = artifact_id or next((c.get("record_id") for c in changes
                                               if c.get("operation") == "update"), None)
            with self._connect() as db:
                db.execute("INSERT INTO heads(identity_key,artifact_id,revision,updated_at,deleted) VALUES(?,?,?,?,0) "
                           "ON CONFLICT(identity_key) DO UPDATE SET artifact_id=excluded.artifact_id,revision=excluded.revision,updated_at=excluded.updated_at,deleted=0",
                           (key, artifact_id, job["revision"], source.origin.source_updated_at.isoformat() if source.origin.source_updated_at else None))
                db.execute("DELETE FROM intents WHERE job_id=?", (job["id"],))
            return self._finalize(job["id"], worker, "processed", None, artifact_id=artifact_id)
        snapshot = load_snapshot(self.vault)
        if snapshot.diagnostics:
            raise IntakeFailure("vault_invalid", "vault validation failed")
        with self._connect() as db:
            head = db.execute("SELECT * FROM heads WHERE identity_key=?", (key,)).fetchone()
        if head:
            if head["revision"] == job["revision"] and source.operation != "delete":
                # The provider may reuse an opaque revision on delete, so a delete
                # with the head revision is a real upstream deletion, not a replay.
                return self._finalize(job["id"], worker, "processed", None, artifact_id=head["artifact_id"])
            drive_order = _drive_version_order(source, job["revision"], head["revision"])
            if drive_order == "older":
                return self._finalize(job["id"], worker, "processed", None, artifact_id=head["artifact_id"])
            if drive_order is None and source.origin.source_updated_at and head["updated_at"]:
                incoming = source.origin.source_updated_at.isoformat()
                if incoming < head["updated_at"]:
                    return self._finalize(job["id"], worker, "processed", None, artifact_id=head["artifact_id"])
                if incoming == head["updated_at"]:
                    return self._finalize(job["id"], worker, "policy_review", "freshness_ambiguous")
            elif drive_order is None and head["revision"]:
                return self._finalize(job["id"], worker, "policy_review", "freshness_ambiguous")
        existing = next((doc for doc in snapshot.documents.values()
                         if doc.source_fields and source_identity(self.vault.vault_id, doc.source_fields)
                         == source_identity(self.vault.vault_id, source)), None)
        artifact_id = existing.id if existing else "src_" + hashlib.sha256(key.encode()).hexdigest()[:24]
        if existing and not head:
            # A source that arrived through Git may predate this machine's operational ledger.
            # Seed the head from typed provenance where it provides comparable ordering evidence.
            prior_time = existing.source_fields.origin.source_updated_at
            incoming_time = source.origin.source_updated_at
            if prior_time and incoming_time:
                if incoming_time < prior_time:
                    return self._finalize(job["id"], worker, "processed", None, artifact_id=artifact_id)
                if incoming_time == prior_time:
                    return self._finalize(job["id"], worker, "policy_review", "freshness_ambiguous")
            elif existing.source_fields.origin.revision != source.origin.revision:
                return self._finalize(job["id"], worker, "policy_review", "freshness_ambiguous")
            with self._connect() as db:
                db.execute("INSERT OR IGNORE INTO heads(identity_key,artifact_id,revision,updated_at) VALUES(?,?,?,?)",
                           (key, artifact_id, existing.source_fields.origin.revision,
                            prior_time.isoformat() if prior_time else None))
        if source.operation == "delete":
            self._purge_evidence_for(job, policy)
            actor = policy.actor_id or f"intake:{source.origin.connection_id}"
            delete_operation = f"delete_{hashlib.sha256((key + job['revision']).encode()).hexdigest()[:32]}"
            if policy.erasure and existing:
                if self._referenced_by_other_records(snapshot, existing.id):
                    # Preserve valid CRM graph references; stage the erasure for review.
                    if "[Upstream source deleted]" not in existing.body:
                        body = existing.body
                        separator = "" if not body or body.endswith("\n") else "\n"
                        apply_batch(self.vault, [{"operation": "update", "record_id": existing.id,
                            "expected_revision": existing.revision,
                            "body_replacement": body + separator + "\n" + "[Upstream source deleted]" + "\n"}],
                            actor_id=actor, operation_id=delete_operation,
                            expected_snapshot=snapshot.fingerprint)
                    self._record_tombstone(key, artifact_id, job, source)
                    return self._finalize(job["id"], worker, "policy_review", "erasure_graph_review",
                                          artifact_id=artifact_id, deleted=True)
                apply_batch(self.vault, [{"operation": "delete", "record_id": existing.id,
                    "expected_revision": existing.revision}], actor_id=actor,
                    operation_id=f"erase_{hashlib.sha256((key + job['revision']).encode()).hexdigest()[:32]}",
                    expected_snapshot=snapshot.fingerprint)
                self._record_tombstone(key, artifact_id, job, source)
                verifier = self.search_verifier or _default_search_verifier(self.vault)
                if not verifier(existing.id):
                    return self._finalize(job["id"], worker, "policy_review", "erasure_search_not_safe",
                                          artifact_id=artifact_id, deleted=True)
                return self._finalize(job["id"], worker, "processed", None,
                                      artifact_id=artifact_id, deleted=True, erased=True)
            if existing:
                marker = "[Upstream source deleted]"
                if marker not in existing.body:
                    body = existing.body
                    separator = "" if not body or body.endswith("\n") else "\n"
                    change = [{"operation": "update", "record_id": existing.id,
                               "expected_revision": existing.revision,
                               "body_replacement": body + separator + "\n" + marker + "\n"}]
                    operation_id = delete_operation
                    apply_batch(self.vault, change, actor_id=actor,
                                operation_id=operation_id, expected_snapshot=snapshot.fingerprint)
            self._record_tombstone(key, artifact_id, job, source)
            return self._finalize(job["id"], worker, "processed", None, artifact_id=artifact_id, deleted=True)
        if source.details is None:
            return self._finalize(job["id"], worker, "quarantined", "missing_details")
        allowed = policy.allowed_fields
        fields = persisted_source_fields(source).model_dump(mode="json", exclude_none=True)
        details = fields.get("details", {})
        if allowed:
            details = {k: v for k, v in details.items() if k in allowed}
        required_detail_fields = {
            "email_message": {"sent_at", "direction", "subject", "sender", "recipients"},
            "chat_message": {"sent_at", "conversation_ref", "sender"},
            "calendar_event": {"status"},
            "meeting_note": {"note_kind"},
            "file": {"name", "media_type"},
            "app_entry": {"entry_kind", "fields"},
        }
        if not required_detail_fields[source.source_kind].issubset(details):
            return self._finalize(job["id"], worker, "policy_review", "required_field_not_publishable")
        if not details:
            return self._finalize(job["id"], worker, "policy_review", "no_publishable_fields")
        fields["details"] = details
        origin = fields["origin"]
        # Evidence pointers are intentionally not copied into the vault.
        record = {
            "schema_version": 1, "id": artifact_id, "type": "source_artifact",
            "title": f"{source.source_kind.replace('_', ' ').title()} source",
            "owner_id": policy.owner_id, "source_system": origin["provider"],
            "source_type": source.source_kind, "external_id": origin["object_id"],
            "revision": job["revision"], **fields,
        }
        record["origin"].pop("url", None)
        if "origin.url" in allowed and source.origin.url is not None:
            record["origin"]["url"] = str(source.origin.url)
        with self._connect() as db:
            summary_row = db.execute("SELECT summary FROM approved_summaries WHERE identity_key=?", (key,)).fetchone()
        body = summary_row["summary"] if summary_row else ""
        changes: list[dict[str, Any]]
        if existing:
            new_fm = {**existing.frontmatter, **record}
            field_changes = {k: v for k, v in new_fm.items()
                             if existing.frontmatter.get(k) != v and k not in {"id", "type", "schema_version", "created_at", "updated_at"}}
            changes = [{"operation": "update", "record_id": existing.id,
                        "expected_revision": existing.revision, "field_changes": field_changes}]
        else:
            changes = [{"operation": "create", "frontmatter": record, "body": ""}]
            changes[0]["body"] = body
        operation_id = f"intake_{hashlib.sha256((str(job['id']) + job['fingerprint']).encode()).hexdigest()[:32]}"
        actor = policy.actor_id or f"intake:{source.origin.connection_id}"
        digest = hashlib.sha256(json.dumps(changes, sort_keys=True, default=str).encode()).hexdigest()
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO intents VALUES(?,?,?,?,?,?)",
                       (job["id"], actor, operation_id, json.dumps(changes), snapshot.fingerprint, digest))
        apply_batch(self.vault, changes, actor_id=actor, operation_id=operation_id,
                    expected_snapshot=snapshot.fingerprint)
        rev = source.origin.source_updated_at.isoformat() if source.origin.source_updated_at else None
        with self._connect() as db:
            db.execute("INSERT INTO heads(identity_key,artifact_id,revision,updated_at,deleted) VALUES(?,?,?,?,0) "
                       "ON CONFLICT(identity_key) DO UPDATE SET artifact_id=excluded.artifact_id,revision=excluded.revision,updated_at=excluded.updated_at,deleted=0",
                       (key, artifact_id, job["revision"], rev))
            db.execute("DELETE FROM intents WHERE job_id=?", (job["id"],))
        return self._finalize(job["id"], worker, "processed", None, artifact_id=artifact_id)

    def _record_tombstone(self, key: str, artifact_id: str, job: sqlite3.Row,
                          source: Any) -> None:
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO tombstones VALUES(?,?,?)",
                       (key, artifact_id, datetime.now(UTC).isoformat()))
            db.execute("INSERT INTO heads(identity_key,artifact_id,revision,updated_at,deleted) VALUES(?,?,?,?,1) "
                "ON CONFLICT(identity_key) DO UPDATE SET artifact_id=excluded.artifact_id,revision=excluded.revision,updated_at=excluded.updated_at,deleted=1",
                (key, artifact_id, job["revision"], source.origin.source_updated_at.isoformat() if source.origin.source_updated_at else None))

    def takeover(self, connection_id: str) -> dict[str, Any]:
        """Explicit runner takeover: review expired coverage and reset the cursor."""
        conn = self._connection(connection_id)
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute("""UPDATE jobs SET status='quarantined',error_code='coverage_expired',
                payload='',lease_owner=NULL,lease_until=NULL
                WHERE connection_id=? AND status IN ('queued','leased') AND created_at<?""",
                (connection_id, now - MAX_QUEUE_AGE))
            quarantined = cur.rowcount
            db.execute("""UPDATE connections SET checkpoint=NULL,health='reconciliation_required',
                lease_owner=NULL,lease_until=NULL WHERE id=?""", (connection_id,))
            db.execute("COMMIT")
        return {"connection_id": connection_id, "provider": conn["provider"],
                "quarantined_expired": quarantined, "checkpoint_reset": True,
                "health": "reconciliation_required"}

    def _finalize(self, job_id: int, worker: str, status: str, reason: str | None,
                  *, artifact_id: str | None = None, deleted: bool = False, erased: bool = False) -> dict[str, Any]:
        with self._connect() as db:
            identity = db.execute("SELECT identity_key FROM jobs WHERE id=?", (job_id,)).fetchone()
            db.execute("UPDATE jobs SET status=?,error_code=?,payload='',lease_owner=NULL,lease_until=NULL WHERE id=? AND lease_owner=?",
                       (status, reason, job_id, worker))
            if status == "processed" and identity:
                db.execute("DELETE FROM approved_summaries WHERE identity_key=?", (identity["identity_key"],))
        result: dict[str, Any] = {"status": status}
        if reason:
            result["reason"] = reason
        if artifact_id:
            result["artifact_id"] = artifact_id
        if deleted:
            result["deleted"] = True
        if erased:
            result["erased"] = True
        return result

    def _retry_or_hold(self, job_id: int, reason: str, *, retryable: bool) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT attempts,created_at FROM jobs WHERE id=?", (job_id,)).fetchone()
            if retryable and row and row["attempts"] < MAX_ATTEMPTS and time.time() - row["created_at"] < MAX_QUEUE_AGE:
                delay = min(30 * (2 ** (row["attempts"] - 1)), 1800)
                db.execute("UPDATE jobs SET status='queued',available_at=?,error_code=?,lease_owner=NULL,lease_until=NULL WHERE id=?",
                           (time.time() + delay, reason, job_id))
                return {"status": "retryable", "reason": reason, "retry_in_seconds": delay}
            db.execute("UPDATE jobs SET status='quarantined',error_code=?,payload='',lease_owner=NULL,lease_until=NULL WHERE id=?",
                       (reason, job_id))
            return {"status": "quarantined", "reason": reason}

    def status(self) -> dict[str, Any]:
        with self._connect() as db:
            counts = {row["status"]: row["n"] for row in db.execute("SELECT status,count(*) n FROM jobs GROUP BY status")}
            connections = list(db.execute("SELECT id,provider,scope_json,policy_json,checkpoint,health,last_success,authorized FROM connections"))
        safe_connections = []
        for row in connections:
            scope = ConnectionConfig.model_validate_json(row["scope_json"])
            policy = PolicyRule.model_validate_json(row["policy_json"]) if row["policy_json"] else None
            safe_connections.append({"connection_id": row["id"], "provider": row["provider"],
                "collection_ref": scope.collection_ref,
                "allowed_source_kinds": sorted(policy.source_kinds) if policy else [],
                "health": row["health"], "last_success": row["last_success"],
                "has_checkpoint": row["checkpoint"] is not None,
                "authorized": bool(row["authorized"])})
        return {"vault_id": self.vault.vault_id, "counts": counts,
                "connections": safe_connections,
                "needs_review": counts.get("policy_review", 0) + counts.get("quarantined", 0)}

    def accepted_sources(self) -> list[dict[str, Any]]:
        snapshot = load_snapshot(self.vault)
        deleted_ids: set[str] = set()
        with self._connect() as db:
            deleted_ids = {row[0] for row in db.execute("SELECT artifact_id FROM tombstones")}
            revoked = {row[0] for row in db.execute("SELECT id FROM connections WHERE health='revoked' OR authorized=0")}
        result = []
        for doc in snapshot.documents.values():
            if doc.source_fields:
                deleted = doc.id in deleted_ids
                entry = {"artifact_id": doc.id, "revision": doc.revision,
                         "fields": None if deleted else doc.source_fields.model_dump(mode="json", exclude_none=True),
                         "evidence_available": False, "deleted": deleted}
                if doc.source_fields.origin.connection_id in revoked:
                    entry["connection_revoked"] = True
                result.append(entry)
        return result

    def review_queue(self) -> list[dict[str, Any]]:
        """Return non-content local review rows; bodies remain in EvidenceStore."""
        with self._connect() as db:
            rows = db.execute("SELECT j.id,j.connection_id,j.payload,j.status,j.created_at,"
                               "p.proposal_id,p.status AS review_status FROM jobs j "
                               "LEFT JOIN private_candidates p ON p.candidate_id='candidate_' || j.id "
                               "WHERE j.status IN ('queued','policy_review','deferred','applying') "
                               "OR p.status='source_published' "
                               "ORDER BY j.id").fetchall()
        result = []
        for row in rows:
            try:
                source = validate_source_input(json.loads(row["payload"]))
            except (ValueError, TypeError):
                continue
            result.append({"job_id": row["id"], "connection_id": row["connection_id"],
                "candidate_id": f"candidate_{row['id']}",
                "source_kind": source.source_kind, "source_id": source.origin.object_id,
                "revision": source_revision(source), "evidence_ref": source.evidence_ref,
                "status": row["review_status"] or row["status"],
                "proposal_id": row["proposal_id"],
                "created_at": row["created_at"]})
        return result

    def load_review_candidate(self, candidate_id: str) -> tuple[SourceInput, PolicyRule, str]:
        if not candidate_id.startswith("candidate_"):
            raise IntakeFailure("candidate_not_found", "review candidate is unavailable")
        try:
            job_id = int(candidate_id.removeprefix("candidate_"))
        except ValueError as exc:
            raise IntakeFailure("candidate_not_found", "review candidate is unavailable") from exc
        with self._connect() as db:
            row = db.execute("SELECT j.*,c.policy_json,c.authorized,p.status AS private_status "
                "FROM jobs j JOIN connections c "
                "ON c.id=j.connection_id LEFT JOIN private_candidates p "
                "ON p.candidate_id='candidate_' || j.id "
                "WHERE j.id=?", (job_id,)).fetchone()
        reviewable = row and (row["status"] in {"queued", "policy_review", "deferred"}
                              or (row["status"] == "processed" and row["private_status"] == "source_published"))
        if not reviewable or not row["authorized"]:
            raise IntakeFailure("candidate_unavailable", "candidate is no longer reviewable")
        if not row["policy_json"]:
            raise IntakeFailure("policy_missing", "candidate review policy is unavailable")
        source = validate_source_input(json.loads(row["payload"]))
        if not source.evidence_ref:
            raise IntakeFailure("evidence_unavailable", "candidate has no captured private evidence")
        return source, PolicyRule.model_validate_json(row["policy_json"]), row["connection_id"]

    def revoke(self, connection_id: str) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE connections SET authorized=0,checkpoint=NULL,health='revoked' WHERE id=?",
                       (connection_id,))
            db.execute("UPDATE jobs SET status='policy_review',payload='',error_code='revoked' WHERE connection_id=? AND status IN ('queued','leased')",
                       (connection_id,))
            db.execute("DELETE FROM receipts WHERE connection_id=?", (connection_id,))
            db.execute("COMMIT")
        with self._connect() as db:
            row = db.execute("SELECT policy_json FROM connections WHERE id=?", (connection_id,)).fetchone()
        policy = PolicyRule.model_validate_json(row["policy_json"]) if row and row["policy_json"] else None
        store = self.evidence_store
        if store is None and policy is not None and policy.capture_review_evidence:
            store = self._evidence_store(policy)
        if store is not None:
            store.purge_connection(self.vault.vault_id, connection_id)


def accepted_sources(vault: Vault, *, state_path: str | Path | None = None) -> list[dict[str, Any]]:
    return IntakeService(vault, state_path=state_path).accepted_sources()


def intake_status(vault: Vault, *, state_path: str | Path | None = None) -> dict[str, Any]:
    return IntakeService(vault, state_path=state_path).status()


def capture_manual(vault: Vault, request: dict[str, Any], actor: str, *,
                   state_path: str | Path | None = None) -> dict[str, Any]:
    """Capture one explicitly approved local file. The file bytes are not retained."""
    path = Path(request["file"])
    if path.is_symlink() or not path.is_file():
        raise IntakeFailure("invalid_file", "manual capture requires a regular non-symlink file")
    limit = int(request.get("max_bytes", 10 * 1024 * 1024))
    if path.stat().st_size > limit:
        raise IntakeFailure("file_too_large", "manual capture exceeds configured size limit")
    if not request.get("confirm_vault_audience"):
        raise IntakeFailure("audience_confirmation_required", "vault audience confirmation is required")
    summary = str(request.get("summary", ""))
    if not summary.strip():
        raise IntakeFailure("summary_required", "approved summary is required")
    capture_id = str(request["capture_id"])
    file_digest = hashlib.sha256(path.read_bytes()).hexdigest()
    media_type = str(request.get("media_type", "application/octet-stream"))
    display_name = str(request.get("display_name", path.name))
    digest = hashlib.sha256(json.dumps({"file": file_digest, "summary": summary,
        "owner_id": request["owner_id"], "display_name": display_name,
        "media_type": media_type, "provenance_url": request.get("provenance_url")},
        sort_keys=True).encode()).hexdigest()
    now = datetime.now(UTC).isoformat()
    source = validate_source_input({
        "intake_version": 1, "operation": "upsert", "source_kind": "file",
        "origin": {"provider": "manual", "connection_id": "manual_local", "object_kind": "capture",
                   "object_id": capture_id, "revision": digest,
                   **({"url": request["provenance_url"]} if request.get("provenance_url") else {})},
        "captured_at": now,
        "details": {"name": display_name, "media_type": media_type, "checksum": digest},
    })
    service = IntakeService(vault, state_path=state_path)
    config = ConnectionConfig(vault_id=vault.vault_id, provider="manual", connection_id="manual_local")
    rule = PolicyRule(vault_id=vault.vault_id, provider="manual", connection_id="manual_local",
                      source_kinds=frozenset({"file"}), owner_id=request["owner_id"], version="manual-v1",
                      confirm_audience=True, allowed_fields=frozenset({"name", "media_type", "checksum"} |
                          ({"origin.url"} if request.get("provenance_url") else set())),
                      actor_id=actor)
    service.configure(config, rule)
    result = service.accept_batch("manual_local", AdapterBatch(connection_id="manual_local", items=[source]))
    key = json.dumps(source_identity(vault.vault_id, source), separators=(",", ":"))
    with service._connect() as db:
        prior = db.execute("SELECT summary FROM approved_summaries WHERE identity_key=?", (key,)).fetchone()
        if prior and prior["summary"] != summary:
            raise IntakeFailure("capture_conflict", "capture ID was reused with a different approved summary")
        db.execute("INSERT OR IGNORE INTO approved_summaries VALUES(?,?)", (key, summary))
    processed = service.process_next() if result["accepted"] else {"status": "processed", "replayed": True}
    return {"capture_id": capture_id, "accepted": result["accepted"], "result": processed,
            "actor": actor, "summary_recorded": True}
