"""Published O01 operation-contract fixtures validate against the versioned contract."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vex.operations.contract import (
    ActivityLogRequest,
    LeadConversionRequest,
    OpportunityCloseRequest,
    PipelineExceptionView,
    TaskListView,
    TaskReuseRequest,
    TransferApplyRequest,
)

FIXTURE_ROOT = Path(__file__).parents[1] / "fixtures" / "operations" / "v1"
REQUEST_MODELS = {
    "task-reuse": TaskReuseRequest,
    "activity-log": ActivityLogRequest,
    "lead-convert-commercial": LeadConversionRequest,
    "opportunity-stage": None,  # CLI staged-change shape: opportunity_id, target_stage, reason, evidence_ids
    "opportunity-close": OpportunityCloseRequest,
    "transfer-apply": TransferApplyRequest,
}
RESPONSE_MODELS = {
    "task-list": TaskListView,
    "pipeline-exceptions": PipelineExceptionView,
}


@pytest.mark.parametrize("name", sorted(REQUEST_MODELS))
def test_request_fixtures_validate(name: str):
    data = json.loads((FIXTURE_ROOT / "requests" / f"{name}.json").read_text(encoding="utf-8"))
    assert data["contract_version"] == 1
    assert data["operation_id"]
    model = REQUEST_MODELS[name]
    if model is not None:
        model.model_validate(data)
    else:
        assert {"opportunity_id", "operation_id", "target_stage", "reason", "evidence_ids"} <= set(data)


@pytest.mark.parametrize("name", sorted(RESPONSE_MODELS))
def test_response_fixtures_validate(name: str):
    data = json.loads((FIXTURE_ROOT / "responses" / f"{name}.json").read_text(encoding="utf-8"))
    view = RESPONSE_MODELS[name].model_validate(data)
    assert view.contract_version == 1
    assert view.vault_id