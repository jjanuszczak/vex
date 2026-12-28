"""O02 intake health and scheduling: bounded local schedules, health views, and telemetry.

I01 owns durable capture, leases, retention, and cursor changes; adapters own provider
limits and errors. This module adds the operator health view, an explicitly enabled poll
schedule persisted outside the vault, bounded catch-up, backoff with injected jitter, and
sanitized telemetry for K03. Health output never carries opaque cursors, restricted
evidence references, or captured source text.
"""

from __future__ import annotations

import random
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from vex.intake.service import IntakeFailure, IntakeService
from vex.source_contract import AuthorizationAdapterError, RetryableAdapterError

SCHEDULING_CONTRACT_VERSION = 1
COVERAGE_GAP_SECONDS = 86400
EVIDENCE_EXPIRY_WARNING_DAYS = 3
ACTIONABLE_STATUSES = ("queued", "policy_review", "deferred", "leased")


class ScheduleConfig(BaseModel):
    """One connection's schedule; the operator must explicitly enable it."""

    model_config = ConfigDict(extra="forbid")

    connection_id: str = Field(min_length=1)
    enabled: bool = False
    paused: bool = False
    interval_seconds: int = Field(default=3600, ge=60, le=86400)
    page_budget: int = Field(default=2, ge=1, le=20)
    backoff_base_seconds: int = Field(default=30, ge=1, le=3600)
    backoff_max_seconds: int = Field(default=1800, ge=1, le=86400)
    backlog_limit: int = Field(default=50, ge=1, le=1000)
    version: Literal[1] = 1


def schedule_path(vault: object) -> Path:
    """Schedule state lives with intake state, outside the vault."""
    from vex.intake.service import _state_path

    return _state_path(vault).parent / "schedules.sqlite3"


class ScheduleStore:
    """Per-connection schedule, backoff state, and sanitized run log outside the vault."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS schedules(
                    connection_id TEXT PRIMARY KEY, config_json TEXT NOT NULL,
                    last_run REAL, consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    backoff_until REAL, last_outcome TEXT
                );
                CREATE TABLE IF NOT EXISTS runs(
                    run_id TEXT PRIMARY KEY, connection_id TEXT NOT NULL,
                    started_at REAL NOT NULL, finished_at REAL NOT NULL,
                    outcome TEXT NOT NULL, pages INTEGER NOT NULL DEFAULT 0,
                    accepted INTEGER NOT NULL DEFAULT 0, error_code TEXT
                );
                CREATE INDEX IF NOT EXISTS runs_connection ON runs(connection_id, started_at);
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        return db

    def get(self, connection_id: str) -> ScheduleConfig | None:
        with self._connect() as db:
            row = db.execute("SELECT config_json FROM schedules WHERE connection_id=?",
                             (connection_id,)).fetchone()
        return ScheduleConfig.model_validate_json(row["config_json"]) if row else None

    def state(self, connection_id: str) -> dict:
        with self._connect() as db:
            row = db.execute("SELECT last_run,consecutive_failures,backoff_until,last_outcome "
                             "FROM schedules WHERE connection_id=?", (connection_id,)).fetchone()
        if row is None:
            return {"last_run": None, "consecutive_failures": 0, "backoff_until": None,
                    "last_outcome": None}
        return dict(row)

    def upsert(self, config: ScheduleConfig) -> None:
        with self._connect() as db:
            db.execute("""INSERT INTO schedules(connection_id,config_json) VALUES(?,?)
                          ON CONFLICT(connection_id) DO UPDATE SET config_json=excluded.config_json""",
                       (config.connection_id, config.model_dump_json()))

    def set_enabled(self, connection_id: str, *, enabled: bool, paused: bool | None = None) -> ScheduleConfig:
        config = self.get(connection_id) or ScheduleConfig(connection_id=connection_id)
        config.enabled = enabled
        if paused is not None:
            config.paused = paused
        self.upsert(config)
        return config

    def record_run(self, connection_id: str, outcome: str, *, started_at: float,
                   finished_at: float, pages: int = 0, accepted: int = 0,
                   error_code: str | None = None, config: ScheduleConfig | None = None,
                   consecutive_failures: int = 0, backoff_until: float | None = None,
                   advance_schedule: bool = True) -> str:
        """Append one sanitized run; only scheduling outcomes move the cadence clock.

        Transient failures and refusals leave `last_run` untouched so the bounded
        backoff, not the schedule interval, governs the next attempt.
        """
        run_id = "run_" + uuid.uuid4().hex[:20]
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""INSERT INTO runs(run_id,connection_id,started_at,finished_at,outcome,
                          pages,accepted,error_code) VALUES(?,?,?,?,?,?,?,?)""",
                       (run_id, connection_id, started_at, finished_at, outcome, pages, accepted, error_code))
            prior = db.execute("SELECT last_run FROM schedules WHERE connection_id=?",
                               (connection_id,)).fetchone()
            last_run = finished_at if advance_schedule else (prior["last_run"] if prior else None)
            db.execute("""INSERT INTO schedules(connection_id,config_json,last_run,
                          consecutive_failures,backoff_until,last_outcome) VALUES(?,?,?,?,?,?)
                          ON CONFLICT(connection_id) DO UPDATE SET
                          config_json=excluded.config_json, last_run=excluded.last_run,
                          consecutive_failures=excluded.consecutive_failures,
                          backoff_until=excluded.backoff_until, last_outcome=excluded.last_outcome""",
                       (connection_id, (config or self.get(connection_id) or
                           ScheduleConfig(connection_id=connection_id)).model_dump_json(),
                        last_run, consecutive_failures, backoff_until, outcome))
            db.execute("COMMIT")
        return run_id

    def recent_runs(self, connection_id: str | None = None, limit: int = 50) -> list[dict]:
        with self._connect() as db:
            if connection_id:
                rows = db.execute("SELECT * FROM runs WHERE connection_id=? ORDER BY started_at DESC LIMIT ?",
                                  (connection_id, limit)).fetchall()
            else:
                rows = db.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]


class ScheduledRunner:
    """Bounded, explicitly enabled polling with lease coalescing and injected boundaries."""

    def __init__(self, vault: object, *, intake: IntakeService | None = None,
                 schedules: ScheduleStore | None = None, clock: Callable[[], float] = time.time,
                 adapter_factory: Callable[[str], object] | None = None,
                 credential_resolver: Callable[[str], bool] | None = None,
                 jitter: Callable[[], float] = random.random):
        self.vault = vault
        self.intake = intake or IntakeService(vault)
        self.schedules = schedules or ScheduleStore(schedule_path(vault))
        self.clock = clock
        self.adapter_factory = adapter_factory
        self.credential_resolver = credential_resolver
        self.jitter = jitter

    def _backoff_delay(self, config: ScheduleConfig, failures: int) -> float:
        delay = min(config.backoff_base_seconds * (2 ** max(failures - 1, 0)),
                    config.backoff_max_seconds)
        if config.backoff_base_seconds and delay:
            # Jitter spreads retries in a [0.9x, 1.1x] band; the injected function keeps
            # tests deterministic (jitter 0.5 leaves the delay exact).
            delay *= 0.9 + 0.2 * self.jitter()
        return delay

    def run_connection(self, connection_id: str, *, now: float | None = None) -> dict:
        moment = now if now is not None else self.clock()
        config = self.schedules.get(connection_id)
        if config is None:
            return {"connection_id": connection_id, "outcome": "no_schedule"}
        state = self.schedules.state(connection_id)
        row = next((row for row in self.intake._all_connections() if row["id"] == connection_id), None)
        if row is None:
            return {"connection_id": connection_id, "outcome": "connection_unknown"}
        provider = row["provider"]
        if config.paused:
            return {"connection_id": connection_id, "provider": provider, "outcome": "paused"}
        if not config.enabled:
            return {"connection_id": connection_id, "provider": provider, "outcome": "disabled"}
        if not row["authorized"]:
            return {"connection_id": connection_id, "provider": provider,
                    "outcome": "reauthorization_required"}
        backoff_until = state["backoff_until"]
        if backoff_until and moment < backoff_until:
            return {"connection_id": connection_id, "provider": provider, "outcome": "backoff",
                    "next_attempt": backoff_until}
        last_run = state["last_run"]
        if last_run is not None and moment - last_run < config.interval_seconds:
            return {"connection_id": connection_id, "provider": provider, "outcome": "not_due",
                    "next_attempt": last_run + config.interval_seconds}
        if self.credential_resolver is not None and not self.credential_resolver(connection_id):
            run_id = self.schedules.record_run(connection_id, "reauthorization",
                                               started_at=moment, finished_at=moment, config=config,
                                               advance_schedule=False)
            return {"connection_id": connection_id, "provider": provider,
                    "outcome": "reauthorization_required", "run_id": run_id}
        started = moment
        try:
            adapter = self.adapter_factory(connection_id)
        except Exception:
            failures = state["consecutive_failures"] + 1
            backoff_until = moment + self._backoff_delay(config, failures)
            run_id = self.schedules.record_run(connection_id, "adapter_unavailable",
                                               started_at=started, finished_at=moment,
                                               config=config, consecutive_failures=failures,
                                               backoff_until=backoff_until, error_code="adapter_unavailable",
                                               advance_schedule=False)
            return {"connection_id": connection_id, "provider": provider,
                    "outcome": "adapter_unavailable", "run_id": run_id, "next_attempt": backoff_until}
        try:
            result = self.intake.run_poll(adapter, page_budget=config.page_budget,
                                          connection_id=connection_id)
        except IntakeFailure as exc:
            if exc.code == "poll_lease_busy":
                # Overlapping triggers coalesce through the existing I01 lease.
                return {"connection_id": connection_id, "provider": provider, "outcome": "coalesced"}
            if exc.code == "unauthorized":
                run_id = self.schedules.record_run(connection_id, "reauthorization",
                                                   started_at=started, finished_at=moment,
                                                   config=config, error_code=exc.code,
                                                   advance_schedule=False)
                return {"connection_id": connection_id, "provider": provider,
                        "outcome": "reauthorization_required", "run_id": run_id}
            failures = state["consecutive_failures"] + 1
            backoff_until = moment + self._backoff_delay(config, failures)
            run_id = self.schedules.record_run(connection_id, "failed", started_at=started,
                                               finished_at=moment, config=config,
                                               consecutive_failures=failures, backoff_until=backoff_until,
                                               error_code=exc.code, advance_schedule=False)
            return {"connection_id": connection_id, "provider": provider, "outcome": "failed",
                    "run_id": run_id, "error_code": exc.code, "next_attempt": backoff_until}
        except RetryableAdapterError:
            failures = state["consecutive_failures"] + 1
            backoff_until = moment + self._backoff_delay(config, failures)
            run_id = self.schedules.record_run(connection_id, "failed", started_at=started,
                                               finished_at=moment, config=config,
                                               consecutive_failures=failures, backoff_until=backoff_until,
                                               error_code="retryable", advance_schedule=False)
            return {"connection_id": connection_id, "provider": provider, "outcome": "failed",
                    "run_id": run_id, "error_code": "retryable", "next_attempt": backoff_until}
        except AuthorizationAdapterError:
            run_id = self.schedules.record_run(connection_id, "reauthorization",
                                               started_at=started, finished_at=moment, config=config,
                                               error_code="unauthorized", advance_schedule=False)
            return {"connection_id": connection_id, "provider": provider,
                    "outcome": "reauthorization_required", "run_id": run_id}
        except Exception:
            failures = state["consecutive_failures"] + 1
            backoff_until = moment + self._backoff_delay(config, failures)
            run_id = self.schedules.record_run(connection_id, "failed", started_at=started,
                                               finished_at=moment, config=config,
                                               consecutive_failures=failures, backoff_until=backoff_until,
                                               error_code="internal", advance_schedule=False)
            return {"connection_id": connection_id, "provider": provider, "outcome": "failed",
                    "run_id": run_id, "error_code": "internal", "next_attempt": backoff_until}
        accepted = int(result.get("accepted", 0))
        outcome = "empty" if accepted == 0 else "ready"
        run_id = self.schedules.record_run(connection_id, outcome, started_at=started,
                                           finished_at=moment, pages=int(result.get("pages", 0)),
                                           accepted=accepted, config=config,
                                           consecutive_failures=0, backoff_until=None)
        return {"connection_id": connection_id, "provider": provider, "outcome": outcome,
                "run_id": run_id, "pages": result.get("pages", 0), "accepted": accepted,
                "next_attempt": moment + config.interval_seconds}

    def run_due(self, *, now: float | None = None) -> list[dict]:
        """Run every due connection; one failure never blocks an unrelated connection."""
        moment = now if now is not None else self.clock()
        results = []
        for row in self.intake._all_connections():
            try:
                results.append(self.run_connection(row["id"], now=moment))
            except Exception:
                results.append({"connection_id": row["id"], "outcome": "failed",
                                "error_code": "internal"})
        return results

    def catch_up(self, connection_id: str, *, max_pages: int = 10) -> dict:
        """Bounded catch-up: keep polling until terminal or the page budget is spent."""
        config = self.schedules.get(connection_id)
        if config is None:
            raise IntakeFailure("no_schedule", "connection has no schedule")
        adapter = self.adapter_factory(connection_id)
        pages = 0
        accepted = 0
        runs = 0
        while pages < max_pages:
            budget = min(config.page_budget, max_pages - pages)
            result = self.intake.run_poll(adapter, page_budget=budget, connection_id=connection_id)
            used = int(result.get("pages", 0))
            pages += used
            accepted += int(result.get("accepted", 0))
            runs += 1
            if result.get("status") != "ready":
                break
            if used < budget:
                # The adapter reached a terminal page before spending its budget.
                break
        return {"connection_id": connection_id, "pages": pages, "accepted": accepted, "runs": runs,
                "bounded_by": max_pages}


def connection_health(vault: object, *, intake: IntakeService, schedules: ScheduleStore,
                      clock: Callable[[], float] = time.time,
                      evidence_counter: Callable[[str, str], int] | None = None,
                      index_reader: Callable[[object], object] | None = None) -> list[dict]:
    """One safe health result per connection; never exposes cursors or restricted evidence."""
    now = clock()
    results = []
    for row in intake._all_connections():
        connection_id = row["id"]
        provider = row["provider"]
        config = schedules.get(connection_id)
        state = schedules.state(connection_id)
        with intake._connect() as db:
            counts = {r["status"]: r["n"] for r in db.execute(
                "SELECT status,count(*) n FROM jobs WHERE connection_id=? GROUP BY status",
                (connection_id,))}
            oldest = db.execute(
                "SELECT min(created_at) age FROM jobs WHERE connection_id=? "
                "AND status IN ('queued','leased','policy_review','deferred')",
                (connection_id,)).fetchone()["age"]
        actionable = sum(counts.get(status, 0) for status in ACTIONABLE_STATUSES)
        policy_backlog = counts.get("policy_review", 0) + counts.get("quarantined", 0)
        oldest_age = (now - oldest) if oldest is not None else None
        health_reason = _classify(config, row, state, now, actionable, policy_backlog, oldest_age)
        coverage_gap = bool(
            config and (actionable > config.backlog_limit
                        or (oldest_age is not None and oldest_age > COVERAGE_GAP_SECONDS))
        )
        entry: dict = {
            "connection_id": connection_id,
            "provider": provider,
            "label": _safe_label(row),
            "scopes": _scopes(row),
            "health": health_reason,
            "schedule_enabled": bool(config and config.enabled and not config.paused),
            "last_success": row["last_success"],
            "next_attempt": _next_attempt(config, state, now),
            "queue_counts": counts,
            "actionable": actionable,
            "oldest_item_age_seconds": round(oldest_age) if oldest_age is not None else None,
            "coverage_gap": coverage_gap,
        }
        if evidence_counter is not None:
            entry["evidence_nearing_expiry"] = evidence_counter(vault.vault_id, connection_id)
        if index_reader is not None:
            try:
                status = index_reader(vault)
                if status.generation is not None and status.indexed_at is not None:
                    lag = now - datetime.fromisoformat(status.indexed_at).timestamp()
                    entry["index_lag_seconds"] = round(lag)
                else:
                    entry["index_lag_seconds"] = None
            except Exception:
                entry["index_lag_seconds"] = None  # index lag only when read safely
        results.append(entry)
    return results


def _safe_label(row: sqlite3.Row) -> str:
    return f"{row['provider']}:{row['id']}"


def _scopes(row: sqlite3.Row) -> dict:
    from vex.source_contract import ConnectionConfig

    config = ConnectionConfig.model_validate_json(row["scope_json"])
    return {"collection_ref": config.collection_ref, "account_bound": config.account_ref is not None}


def _classify(config: ScheduleConfig | None, row: sqlite3.Row, state: dict, now: float,
              actionable: int, policy_backlog: int, oldest_age: float | None) -> str:
    if not row["authorized"] or row["health"] in {"unauthorized", "revoked"}:
        return "reauthorization_required"
    if config and config.paused:
        return "paused"
    if config is None or not config.enabled:
        return "healthy" if row["last_success"] else "never_run"
    if policy_backlog:
        return "policy_hold"
    backoff_until = state["backoff_until"]
    if backoff_until and now < backoff_until:
        return "backoff"
    if state["last_run"] is None and row["last_success"] is None:
        return "never_run"
    if state["last_run"] is not None and now > state["last_run"] + config.interval_seconds:
        return "delayed"
    if oldest_age is not None and oldest_age > COVERAGE_GAP_SECONDS:
        return "delayed"
    if state["last_outcome"] == "empty":
        return "empty"
    return "healthy"


def _next_attempt(config: ScheduleConfig | None, state: dict, now: float) -> float | None:
    if config is None or not config.enabled or config.paused:
        return None
    backoff_until = state["backoff_until"]
    if backoff_until and now < backoff_until:
        return backoff_until
    if state["last_run"] is None:
        return now
    return state["last_run"] + config.interval_seconds


def scorecard_input(vault: object, *, schedules: ScheduleStore,
                    limit: int = 200) -> dict:
    """Sanitized aggregates for K03 timely-coverage measurement; no private text or cursors."""
    runs = schedules.recent_runs(limit=limit)
    if not runs:
        return {"contract_version": SCHEDULING_CONTRACT_VERSION, "window": None,
                "connections": [], "note": "no scheduled runs recorded"}
    started = min(run["started_at"] for run in runs)
    finished = max(run["finished_at"] for run in runs)
    connections: dict[str, dict] = {}
    for run in runs:
        entry = connections.setdefault(run["connection_id"], {
            "attempts": 0, "ready": 0, "empty": 0, "failed": 0,
            "reauthorization": 0, "accepted_total": 0, "pages_total": 0,
        })
        entry["attempts"] += 1
        if run["outcome"] in {"ready", "empty"}:
            entry[run["outcome"]] += 1
            entry["accepted_total"] += run["accepted"]
            entry["pages_total"] += run["pages"]
        elif run["outcome"] == "failed":
            entry["failed"] += 1
        elif run["outcome"] == "reauthorization":
            entry["reauthorization"] += 1
    return {
        "contract_version": SCHEDULING_CONTRACT_VERSION,
        "window": {"first_started_at": started, "last_finished_at": finished},
        "connections": connections,
        "denominators": {"attempts": len(runs),
                         "successful": sum(1 for run in runs if run["outcome"] in {"ready", "empty"})},
        "note": "aggregate only; run IDs and counts, no source text or cursors",
    }