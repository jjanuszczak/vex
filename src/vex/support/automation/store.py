"""CS07 durable state: immutable rule documents plus operational automation state.

Two storage layers mirror the existing patterns:

- ``RuleStore`` keeps immutable, re-validated rule version documents as JSON under
  ``.vex-local/automation/rules/``, mirroring the CS03 policy store (a version's
  content cannot change once written).
- ``AutomationStore`` keeps operational state in one SQLite database beside it:
  administration decisions, pause/live controls, scheduled reminder jobs with their
  action keys, engineering observations, follow-up suggestions, outbound scopes, and
  an audit trail. SQLite provides the durable scheduled work, the unique action-key
  constraint that deduplicates concurrent workers, and bounded transactional state
  transitions that survive restarts.

Everything lives under the vault's gitignored ``.vex-local/`` directory, so no
operational state enters the Git-managed record tree.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .contracts import (
    AutomationError,
    DestinationSpec,
    LiveEnablement,
    ReminderRule,
    RuleActivationDecision,
)

# Job lifecycle. scheduled -> delivered is the only path that sends; every other
# non-terminal status holds for a documented reason or an operator decision.
JOB_STATUSES = (
    "scheduled", "delivered", "retry_pending", "held_uncertain", "held_stale_revision",
    "blocked_revoked_grant", "blocked_no_recipients", "held_signoff", "held_paused",
    "superseded", "missed", "dismissed", "failed_final",
)
TERMINAL_JOB_STATUSES = {"delivered", "dismissed", "missed", "failed_final", "superseded"}
RECONCILABLE_STATUSES = {
    "held_uncertain", "held_stale_revision", "blocked_revoked_grant",
    "blocked_no_recipients", "retry_pending", "failed_final", "missed",
    "held_signoff", "held_paused",
}

DEFAULT_MAX_ATTEMPTS = 3
RETRY_BASE_SECONDS = 30.0
RETRY_MAX_SECONDS = 1800.0
# A claimed job carries this lease so a concurrent worker cannot re-claim it while the
# first worker is still delivering; a crash releases the job when the lease expires.
CLAIM_LEASE_SECONDS = 120.0


def _derived_id(prefix: str, seed: str) -> str:
    return prefix + "_" + hashlib.sha256(seed.encode()).hexdigest()[:20]


def automation_state_path(vault: object) -> Path:
    """Configured automation location: vault-local state outside the Git tree."""
    return Path(vault.root) / ".vex-local" / "automation"


def _epoch(moment: datetime) -> float:
    return moment.timestamp()


class RuleStore:
    """Immutable, re-validated reminder rule versions stored as JSON documents."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _rule_path(self, rule_id: str, version: int) -> Path:
        return self.root / "rules" / rule_id / f"v{version}.json"

    def save_rule(self, rule: ReminderRule) -> None:
        path = self._rule_path(rule.rule_id, rule.version)
        data = rule.model_dump_json(indent=2).encode("utf-8") + b"\n"
        if path.exists():
            if path.read_bytes() != data:
                raise AutomationError(
                    "immutable_version",
                    f"rule {rule.rule_id} v{rule.version} already exists with different content",
                )
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get_rule(self, rule_id: str, version: int) -> ReminderRule:
        path = self._rule_path(rule_id, version)
        if not path.exists():
            raise AutomationError("rule_not_found", f"rule {rule_id} v{version} not found")
        return self._load(path)

    def versions(self, rule_id: str) -> list[int]:
        base = self.root / "rules" / rule_id
        if not base.exists():
            return []
        found = []
        for path in sorted(base.glob("v*.json")):
            try:
                found.append(int(path.stem[1:]))
            except ValueError:
                continue
        return sorted(found)

    def list_rule_ids(self) -> list[str]:
        base = self.root / "rules"
        if not base.exists():
            return []
        return sorted(p.name for p in base.iterdir() if p.is_dir())

    def _load(self, path: Path) -> ReminderRule:
        try:
            return ReminderRule.model_validate_json(path.read_bytes())
        except Exception as exc:
            raise AutomationError("invalid_rule", f"cannot load {path}: {exc}") from exc


class AutomationStore:
    """Durable operational state for rules, jobs, observations, and audit events."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS decisions(
                    decision_id TEXT PRIMARY KEY,
                    rule_id TEXT NOT NULL, version INTEGER NOT NULL,
                    actor_id TEXT NOT NULL, decided_at TEXT NOT NULL,
                    kind TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
                    live_enabled INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS decisions_rule ON decisions(rule_id, decided_at);
                CREATE TABLE IF NOT EXISTS controls(
                    rule_id TEXT PRIMARY KEY,
                    paused INTEGER NOT NULL DEFAULT 0, paused_by TEXT, paused_at TEXT,
                    live INTEGER NOT NULL DEFAULT 0, live_by TEXT, live_at TEXT,
                    pending_reason TEXT
                );
                CREATE TABLE IF NOT EXISTS jobs(
                    action_key TEXT PRIMARY KEY,
                    rule_id TEXT NOT NULL, rule_version INTEGER NOT NULL,
                    case_id TEXT NOT NULL, measure TEXT NOT NULL,
                    clock_state TEXT NOT NULL, threshold_seconds INTEGER,
                    cycle_started_at TEXT, cycle_due_at TEXT,
                    case_revision TEXT NOT NULL, recipients_json TEXT NOT NULL,
                    payload_digest TEXT NOT NULL, payload_json TEXT NOT NULL,
                    scheduled_at REAL NOT NULL, next_attempt REAL, delivered_at REAL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    status TEXT NOT NULL, receipt TEXT, error_code TEXT, last_error TEXT,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS jobs_due ON jobs(status, next_attempt);
                CREATE INDEX IF NOT EXISTS jobs_case ON jobs(case_id);
                CREATE TABLE IF NOT EXISTS observations(
                    observation_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL, system_id TEXT NOT NULL,
                    external_id TEXT NOT NULL, status TEXT NOT NULL,
                    observed_at TEXT NOT NULL, detail TEXT, fresh INTEGER NOT NULL DEFAULT 1,
                    error_code TEXT, created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS observations_case ON observations(case_id);
                CREATE TABLE IF NOT EXISTS suggestions(
                    suggestion_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL, observation_id TEXT,
                    from_status TEXT, to_status TEXT,
                    suggested_action TEXT NOT NULL, note TEXT,
                    consumed INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS suggestions_case ON suggestions(case_id);
                CREATE TABLE IF NOT EXISTS outbound_scopes(
                    scope_id TEXT PRIMARY KEY, system_id TEXT NOT NULL, scope TEXT NOT NULL,
                    actor_id TEXT NOT NULL, granted_at TEXT NOT NULL, note TEXT
                );
                CREATE TABLE IF NOT EXISTS events(
                    event_id TEXT PRIMARY KEY, kind TEXT NOT NULL, actor_id TEXT,
                    occurred_at REAL NOT NULL, detail_json TEXT
                );
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        return db

    # -- administration decisions ------------------------------------------

    def record_decision(
        self, kind: str, rule_id: str, version: int, *, actor_id: str,
        decided_at: datetime, note: str = "", live_enabled: bool = False,
    ) -> str:
        decision = RuleActivationDecision(
            rule_id=rule_id, version=version, actor_id=actor_id,
            decided_at=decided_at, kind=kind,  # type: ignore[arg-type]
            note=note, live_enabled=live_enabled,
        )
        seed = json.dumps(
            decision.model_dump(mode="json", exclude_none=True),
            sort_keys=True, separators=(",", ":"),
        )
        decision_id = _derived_id("dec", seed)
        with self._connect() as db:
            db.execute(
                """INSERT INTO decisions(decision_id, rule_id, version, actor_id, decided_at,
                               kind, note, live_enabled) VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(decision_id) DO NOTHING""",
                (decision_id, rule_id, version, actor_id, decided_at.isoformat(),
                 kind, note, int(live_enabled)),
            )
        return decision_id

    def decisions(self, rule_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as db:
            if rule_id:
                rows = db.execute(
                    "SELECT * FROM decisions WHERE rule_id=? ORDER BY decided_at, decision_id",
                    (rule_id,)).fetchall()
            else:
                rows = db.execute("SELECT * FROM decisions ORDER BY decided_at, decision_id").fetchall()
        return [dict(row) for row in rows]

    def current_version(self, rule_id: str) -> int | None:
        """The version named by the latest activate or rollback decision."""
        with self._connect() as db:
            row = db.execute(
                "SELECT version FROM decisions WHERE rule_id=? AND kind IN ('activate','rollback') "
                "ORDER BY decided_at DESC, decision_id DESC LIMIT 1",
                (rule_id,)).fetchone()
        return int(row["version"]) if row else None

    # -- pause and live controls --------------------------------------------

    def set_paused(self, rule_id: str, *, paused: bool, actor_id: str,
                   decided_at: datetime) -> dict[str, Any]:
        with self._connect() as db:
            db.execute(
                """INSERT INTO controls(rule_id, paused, paused_by, paused_at) VALUES(?,?,?,?)
                   ON CONFLICT(rule_id) DO UPDATE SET paused=excluded.paused,
                   paused_by=excluded.paused_by, paused_at=excluded.paused_at""",
                (rule_id, int(paused), actor_id, decided_at.isoformat()),
            )
        return self.controls(rule_id)

    def set_live(self, rule_id: str, version: int, *, actor_id: str,
                 decided_at: datetime, note: str = "") -> dict[str, Any]:
        enablement = LiveEnablement(rule_id=rule_id, version=version, actor_id=actor_id,
                                    decided_at=decided_at, note=note)
        with self._connect() as db:
            db.execute(
                """INSERT INTO controls(rule_id, live, live_by, live_at, pending_reason)
                   VALUES(?,?,?,?,'')
                   ON CONFLICT(rule_id) DO UPDATE SET live=excluded.live,
                   live_by=excluded.live_by, live_at=excluded.live_at,
                   pending_reason=''""",
                (enablement.rule_id, 1, enablement.actor_id,
                 enablement.decided_at.isoformat()),
            )
        self.record_decision("signoff", rule_id, version, actor_id=actor_id,
                             decided_at=decided_at, note=note, live_enabled=True)
        return self.controls(rule_id)

    def controls(self, rule_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM controls WHERE rule_id=?", (rule_id,)).fetchone()
        if row is None:
            return {"rule_id": rule_id, "paused": False, "paused_by": None, "paused_at": None,
                    "live": False, "live_by": None, "live_at": None,
                    "pending_reason": None}
        data = dict(row)
        data["paused"] = bool(data["paused"])
        data["live"] = bool(data["live"])
        return data

    # -- scheduled reminder jobs ---------------------------------------------

    def schedule_job(
        self, *, action_key: str, rule_id: str, rule_version: int, case_id: str,
        measure: str, clock_state: str, threshold_seconds: int | None,
        cycle_started_at: str | None, cycle_due_at: str | None,
        case_revision: str, recipients: list[str], payload_digest: str, payload: dict,
        scheduled_at: datetime, now: datetime, max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    ) -> bool:
        """Insert a scheduled job; the unique action key deduplicates concurrent workers.

        Returns True when this call created the job, False when the key already exists
        in any state (an exact repeat is deduplicated, never re-scheduled).
        """
        moment = _epoch(now)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute(
                """INSERT OR IGNORE INTO jobs(
                       action_key, rule_id, rule_version, case_id, measure, clock_state,
                       threshold_seconds, cycle_started_at, cycle_due_at, case_revision,
                       recipients_json, payload_digest, payload_json, scheduled_at,
                       next_attempt, attempts, max_attempts, status, created_at, updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?, 'scheduled', ?, ?)""",
                (action_key, rule_id, rule_version, case_id, measure, clock_state,
                 threshold_seconds, cycle_started_at, cycle_due_at, case_revision,
                 json.dumps(sorted(recipients)), payload_digest,
                 json.dumps(payload, sort_keys=True), _epoch(scheduled_at),
                 _epoch(scheduled_at), max_attempts, moment, moment),
            )
            db.execute("COMMIT")
            return cur.rowcount > 0

    def get_job(self, action_key: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE action_key=?", (action_key,)).fetchone()
        return self._job_dict(row) if row else None

    def jobs_for_case(self, case_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM jobs WHERE case_id=? ORDER BY created_at, action_key",
                (case_id,)).fetchall()
        return [self._job_dict(row) for row in rows]

    def due_jobs(self, now: datetime) -> list[dict[str, Any]]:
        moment = _epoch(now)
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM jobs WHERE status IN ('scheduled','retry_pending') "
                "AND next_attempt <= ? ORDER BY next_attempt, action_key",
                (moment,)).fetchall()
        return [self._job_dict(row) for row in rows]

    def claim_job(self, action_key: str, now: datetime) -> dict[str, Any] | None:
        """Atomically claim a due job for delivery; a second worker gets None."""
        moment = _epoch(now)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM jobs WHERE action_key=? AND status IN ('scheduled','retry_pending') "
                "AND next_attempt <= ?", (action_key, moment)).fetchone()
            if row is None:
                db.execute("COMMIT")
                return None
            db.execute(
                "UPDATE jobs SET status='retry_pending', attempts=attempts+1, "
                "next_attempt=?, updated_at=? "
                "WHERE action_key=? AND status IN ('scheduled','retry_pending')",
                (_epoch(now) + CLAIM_LEASE_SECONDS, moment, action_key),
            )
            db.execute("COMMIT")
        return self._job_dict(row)

    def transition_job(self, action_key: str, *, status: str, now: datetime,
                       receipt: str | None = None, error_code: str | None = None,
                       last_error: str | None = None, next_attempt: datetime | None = None,
                       expected_statuses: set[str] | None = None) -> bool:
        if status not in JOB_STATUSES:
            raise AutomationError("invalid_status", f"unknown job status: {status}")
        moment = _epoch(now)
        clause = "status IN (%s)" % ",".join("?" for _ in (expected_statuses or set(JOB_STATUSES)))
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute(
                f"UPDATE jobs SET status=?, receipt=?, error_code=?, last_error=?, "
                f"next_attempt=?, delivered_at=COALESCE(?, delivered_at), updated_at=? "
                f"WHERE action_key=? AND {clause}",
                (status, receipt, error_code, last_error,
                 _epoch(next_attempt) if next_attempt else None,
                 moment if status == "delivered" else None, moment, action_key,
                 *(expected_statuses or set(JOB_STATUSES))),
            )
            db.execute("COMMIT")
            return cur.rowcount > 0

    def rebind_job(self, action_key: str, *, case_revision: str, now: datetime) -> bool:
        """Operator reconciliation re-binds a held job to the current case revision."""
        moment = _epoch(now)
        with self._connect() as db:
            db.execute(
                "UPDATE jobs SET status='scheduled', case_revision=?, attempts=0, "
                "next_attempt=?, error_code=NULL, last_error=NULL, updated_at=? "
                "WHERE action_key=?",
                (case_revision, moment, moment, action_key),
            )
            row = db.execute("SELECT status FROM jobs WHERE action_key=?", (action_key,)).fetchone()
        return row is not None

    def release_holds(self, rule_id: str, statuses: list[str], now: datetime) -> int:
        """Release jobs held under a rule when its control changes (resume, sign-off).

        Scheduled work waits for the control; once the control is granted the held jobs
        return to scheduled and re-pass every delivery gate before sending.
        """
        if not statuses:
            return 0
        moment = _epoch(now)
        placeholders = ",".join("?" for _ in statuses)
        with self._connect() as db:
            cur = db.execute(
                f"UPDATE jobs SET status='scheduled', next_attempt=?, updated_at=? "
                f"WHERE rule_id=? AND status IN ({placeholders})",
                (moment, moment, rule_id, *statuses),
            )
        return cur.rowcount

    def missed_candidates(self, now: datetime, grace_seconds: float) -> list[dict[str, Any]]:
        cutoff = _epoch(now) - grace_seconds
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM jobs WHERE status='scheduled' AND next_attempt <= ? "
                "ORDER BY next_attempt", (cutoff,)).fetchall()
        return [self._job_dict(row) for row in rows]

    def mark_missed(self, action_keys: list[str], now: datetime) -> int:
        moment = _epoch(now)
        marked = 0
        with self._connect() as db:
            for key in action_keys:
                cur = db.execute(
                    "UPDATE jobs SET status='missed', updated_at=? WHERE action_key=? "
                    "AND status='scheduled'", (moment, key))
                marked += cur.rowcount
        return marked

    def job_counts(self) -> dict[str, int]:
        with self._connect() as db:
            rows = db.execute("SELECT status, count(*) n FROM jobs GROUP BY status").fetchall()
        return {row["status"]: row["n"] for row in rows}

    def error_counts(self) -> dict[str, int]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT error_code, count(*) n FROM jobs WHERE error_code IS NOT NULL "
                "GROUP BY error_code").fetchall()
        return {row["error_code"]: row["n"] for row in rows}

    # -- audit trail ----------------------------------------------------------

    def record_event(self, kind: str, *, actor_id: str | None, occurred_at: datetime,
                     detail: dict | None = None) -> str:
        event_id = "evt_" + uuid.uuid4().hex[:20]
        with self._connect() as db:
            db.execute(
                "INSERT INTO events(event_id, kind, actor_id, occurred_at, detail_json) "
                "VALUES(?,?,?,?,?)",
                (event_id, kind, actor_id, _epoch(occurred_at),
                 json.dumps(detail or {}, sort_keys=True)),
            )
        return event_id

    def recent_events(self, kind: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as db:
            if kind:
                rows = db.execute(
                    "SELECT * FROM events WHERE kind=? ORDER BY occurred_at DESC, event_id LIMIT ?",
                    (kind, limit)).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM events ORDER BY occurred_at DESC, event_id LIMIT ?",
                    (limit,)).fetchall()
        return [dict(row) for row in rows]

    # -- engineering observations and suggestions ------------------------------

    def record_observation(self, *, case_id: str, system_id: str, external_id: str,
                           status: str, observed_at: datetime, detail: str,
                           fresh: bool, error_code: str | None = None,
                           now: datetime) -> str:
        observation_id = _derived_id(
            "obs", json.dumps([case_id, system_id, external_id, status,
                               observed_at.isoformat()], separators=(",", ":"))
        )
        with self._connect() as db:
            db.execute(
                """INSERT OR IGNORE INTO observations(
                       observation_id, case_id, system_id, external_id, status,
                       observed_at, detail, fresh, error_code, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (observation_id, case_id, system_id, external_id, status,
                 observed_at.isoformat(), detail, int(fresh), error_code, _epoch(now)),
            )
        return observation_id

    def latest_observation(self, case_id: str, system_id: str,
                          external_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM observations WHERE case_id=? AND system_id=? AND external_id=? "
                "AND error_code IS NULL ORDER BY observed_at DESC, rowid DESC LIMIT 1",
                (case_id, system_id, external_id)).fetchone()
        return dict(row) if row else None

    def record_suggestion(self, *, case_id: str, observation_id: str | None,
                          from_status: str | None, to_status: str | None,
                          suggested_action: str, note: str, now: datetime) -> str:
        suggestion_id = _derived_id(
            "sug", json.dumps([case_id, observation_id, from_status, to_status],
                              separators=(",", ":"))
        )
        with self._connect() as db:
            db.execute(
                """INSERT OR IGNORE INTO suggestions(
                       suggestion_id, case_id, observation_id, from_status, to_status,
                       suggested_action, note, created_at) VALUES(?,?,?,?,?,?,?,?)""",
                (suggestion_id, case_id, observation_id, from_status, to_status,
                 suggested_action, note, _epoch(now)),
            )
        return suggestion_id

    def suggestions_for_case(self, case_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM suggestions WHERE case_id=? ORDER BY created_at, suggestion_id",
                (case_id,)).fetchall()
        return [dict(row) for row in rows]

    # -- outbound scopes --------------------------------------------------------

    def grant_outbound_scope(self, *, system_id: str, scope: str, actor_id: str,
                             granted_at: datetime, note: str = "") -> str:
        scope_id = _derived_id("scope", json.dumps([system_id, scope, actor_id],
                                                   separators=(",", ":")))
        with self._connect() as db:
            db.execute(
                """INSERT OR IGNORE INTO outbound_scopes(scope_id, system_id, scope,
                       actor_id, granted_at, note) VALUES(?,?,?,?,?,?)""",
                (scope_id, system_id, scope, actor_id, granted_at.isoformat(), note),
            )
        return scope_id

    def has_outbound_scope(self, system_id: str, scope: str, actor_id: str) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM outbound_scopes WHERE system_id=? AND scope=? AND actor_id=?",
                (system_id, scope, actor_id)).fetchone()
        return row is not None

    # -- helpers ------------------------------------------------------------------

    @staticmethod
    def _job_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["recipients"] = json.loads(data.pop("recipients_json"))
        data["payload"] = json.loads(data.pop("payload_json"))
        return data


class DestinationRegistry:
    """Approved internal destinations; anything unlisted or unapproved is prohibited."""

    def __init__(self, destinations: list[DestinationSpec] | None = None):
        self._destinations = {d.destination_id: d for d in (destinations or [])}

    @classmethod
    def from_json(cls, path: str | Path) -> DestinationRegistry:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls([DestinationSpec.model_validate(item) for item in data])

    def get(self, destination_id: str) -> DestinationSpec | None:
        return self._destinations.get(destination_id)

    def approved(self, destination_id: str) -> DestinationSpec | None:
        spec = self._destinations.get(destination_id)
        return spec if spec is not None and spec.approved else None

    def all(self) -> list[DestinationSpec]:
        return sorted(self._destinations.values(), key=lambda item: item.destination_id)