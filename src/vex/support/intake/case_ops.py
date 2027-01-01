"""Injected CS02 case-operations boundary for CS04 apply.

CS02 owns the case workflow service (``src/vex/support/case_operations.py``).
CS04 codes against this thin protocol so the reviewed intake apply path works
before CS02 lands. Every command carries an explicit expected revision on
mutations and a unique operation ID; exact repeats are idempotent and reuse of
an operation ID for different intent is a conflict.

Documented payload shapes (CS02 owns final validation):

- ``new``: ``account_id``, ``queue_key``, ``title``, ``received_at``,
  ``received_at_provenance``, ``captured_at``, ``intake_channel``,
  ``primary_source_id``, ``reporter_contact_id``, ``reporter_role``,
  ``reporter_authority``, classification/severity/priority/impact inputs,
  ``evidence_ids``, optional ``escalation`` (``{"link": {...}, "note": str}``).
  Produces the Case plus its ``opened`` event (and optional escalation link).
- ``log_contact``: ``case_id``, ``direction``, ``occurred_at``, ``event_kind``
  (``acknowledged`` or ``substantive_contact``), audience-safe ``summary``,
  ``evidence_ids``, ``source_artifact_id``. Records the interaction Activity and
  the case event; receipt-only kinds never count as a first response.
- ``link_external_work``: ``case_id``, ``link`` (``namespace``, ``kind``,
  ``external_id``), ``note``. Records a minimal approved escalation status and
  the opaque external reference; Vex sends nothing itself.
- ``reopen``: ``case_id``, ``reason``, ``evidence_ids``. Starts a new work
  cycle preserving the original receipt time and prior outcomes.
- ``resolve``: ``case_id``, ``reason_code``, ``outcome_summary``,
  ``customer_notified_event_id`` or ``supervisor_exception``, ``evidence_ids``.

The full CS02 command list is ``new``, ``get``, ``list``, ``assign``,
``classify``, ``log_contact``, ``wait``, ``resume``, ``link_external_work``,
``record_restoration``, ``resolve``, ``close`` and ``reopen``. CS04 calls the
subset above; the protocol documents the rest for CS02's own surface.
"""

from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

CS02_COMMANDS = frozenset({
    "new", "get", "list", "assign", "classify", "log_contact", "wait", "resume",
    "link_external_work", "record_restoration", "resolve", "close", "reopen",
})
CS04_USED_COMMANDS = frozenset({
    "new", "log_contact", "link_external_work", "reopen", "resolve",
})

CommandName = Literal[
    "new", "get", "list", "assign", "classify", "log_contact", "wait", "resume",
    "link_external_work", "record_restoration", "resolve", "close", "reopen"
]
Outcome = Literal["accepted", "denied", "invalid", "stale", "conflict", "pending"]


class CaseCommandRequest(BaseModel):
    """One CS02 command request; actor identity comes from execution context."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    command: CommandName
    operation_id: str = Field(min_length=1)
    actor_id: str = Field(min_length=1)
    expected_revision: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class CaseCommandResult(BaseModel):
    """CS02's accepted revision and receipt, or the standard denied outcome."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    outcome: Outcome
    case_id: str | None = None
    revision: str | None = None
    receipt: dict[str, Any] | None = None


class CaseOperations(Protocol):
    """CS02's case workflow service surface as consumed by CS04."""

    def new(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def get(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def list_cases(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def assign(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def classify(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def log_contact(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def wait(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def resume(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def link_external_work(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def record_restoration(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def resolve(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def close(self, request: CaseCommandRequest) -> CaseCommandResult: ...

    def reopen(self, request: CaseCommandRequest) -> CaseCommandResult: ...