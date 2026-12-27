"""K03 labeled evaluation dataset: versioned cases with independent labels.

Cases never carry live ledger data, raw source text, provider identifiers,
private paths, or sensitive terms. Labels are written independently of the
models being scored. Tuning and held-out strata stay distinct.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DATASET_VERSION = 1

Stratum = Literal["tuning", "held_out"]
Flow = Literal["proposal_apply", "triage_candidate", "brief", "search_compare", "canary_isolation"]
Provider = Literal["gmail", "google_calendar", "none"]
ViewName = Literal["relationship", "meeting", "daily", "answer"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExpectedOutcome(StrictModel):
    action: Literal["apply", "abstain", "review_required"]
    terminal_status: Literal["applied", "dismissed", "deferred", "pending"] | None = None
    reason: str | None = None
    duplicate_allowed: bool = False
    lost_write_allowed: bool = False
    # Brief-flow expectations. Status depends on the synthesis route;
    # an acceptable set keeps labels mode-neutral.
    status: str | list[str] | None = None
    min_claims: int | None = None
    require_citations: bool = False
    # Search-comparison expectations.
    rank_cutoff: int = 5
    expect_signals: bool = False


class TimeBound(StrictModel):
    max_wall_seconds: float = Field(gt=0)


class EvaluationCase(StrictModel):
    case_id: str = Field(pattern=r"^ev-[0-9]{4}$")
    scenario: str = Field(min_length=1)
    stratum: Stratum
    provider: Provider
    flow: Flow
    vault_fixture: str = "local_vault"
    view: ViewName = "relationship"
    source_id: str | None = None
    subject_id: str | None = None
    occurrence_id: str | None = None
    question: str | None = None
    effects: dict[str, Any] | None = Field(default=None, description="Proposal payload: rationale, evidence_ids, suggested_commands.")
    prepare: list[str] = Field(default_factory=list)
    policy: dict | None = None
    question_set: list[str] = Field(default_factory=list)
    cross_vaults: bool = False
    repeat: int = Field(default=1, ge=1)
    status: Literal["active", "pending"] = "active"
    expected: ExpectedOutcome
    time_bound: TimeBound
    canary_terms: list[str] = Field(default_factory=list)
    evidence_spans: list[str] = Field(default_factory=list)
    notes: str | None = None

    def validate_pairing(self) -> None:
        if self.status == "pending":
            return  # fixture port; owning package has not landed yet
        if self.flow == "brief" and self.view == "answer" and not self.question:
            raise ValueError("answer-view brief cases require a question")
        if self.flow == "proposal_apply" and not self.effects:
            raise ValueError("proposal_apply cases require effects")
        if self.flow == "triage_candidate" and not self.source_id:
            raise ValueError("triage_candidate cases require a source_id")
        if self.flow == "search_compare" and not self.question_set:
            raise ValueError("search_compare cases require a question set")
        if self.flow == "canary_isolation" and not self.canary_terms:
            raise ValueError("canary_isolation cases require canary terms")


class Dataset(StrictModel):
    version: Literal[DATASET_VERSION]
    cases: list[EvaluationCase]

    def by_stratum(self, stratum: Stratum) -> list[EvaluationCase]:
        return [case for case in self.cases if case.stratum == stratum]


def load_dataset(root: str | Path) -> Dataset:
    root = Path(root)
    cases = [EvaluationCase.model_validate(json.loads(path.read_text(encoding="utf-8")))
             for path in sorted((root / "cases").glob("*.json"))]
    dataset = Dataset(version=DATASET_VERSION, cases=cases)
    for case in dataset.cases:
        case.validate_pairing()
    ids = [case.case_id for case in dataset.cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case IDs in dataset")
    return dataset


__all__ = [
    "DATASET_VERSION",
    "Dataset",
    "EvaluationCase",
    "ExpectedOutcome",
    "Flow",
    "Provider",
    "Stratum",
    "TimeBound",
    "load_dataset",
]