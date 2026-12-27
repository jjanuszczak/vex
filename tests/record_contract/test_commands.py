import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from vex.record_contract.commands import COMMAND_ADAPTER, CommandError, CommandSuccess, validate_command


FIXTURE_ROOT = Path(__file__).parents[1] / "fixtures" / "crm" / "commands"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "filename",
    ["create-record.json", "update-record.json", "read-record.json", "propose-changes.json", "apply-proposal.json"],
)
def test_versioned_command_fixtures_validate_and_round_trip(filename: str) -> None:
    command = validate_command(load_json(FIXTURE_ROOT / filename))
    serialized = COMMAND_ADAPTER.dump_json(command)
    assert validate_command(json.loads(serialized)) == command


def test_managed_update_requires_expected_revision() -> None:
    command = load_json(FIXTURE_ROOT / "update-record.json")
    del command["payload"]["expected_revision"]
    with pytest.raises(ValidationError):
        validate_command(command)


@pytest.mark.parametrize(
    "filename",
    ["success-result.json", "pending-result.json", "read-result.json"],
)
def test_success_results_have_explicit_revisions(filename: str) -> None:
    result = CommandSuccess.model_validate(load_json(FIXTURE_ROOT / filename))
    assert result.affected_records[0].revision.startswith("sha256:")
    if filename == "read-result.json":
        assert result.record is not None
        assert result.body == "Synthetic organization fixture."


@pytest.mark.parametrize(
    ("filename", "code"),
    [
        ("invalid-record.json", "invalid_record"),
        ("unsupported-schema-version.json", "unsupported_schema_version"),
        ("record-not-found.json", "record_not_found"),
        ("stale-revision.json", "stale_revision"),
        ("operation-conflict.json", "operation_conflict"),
        ("forbidden.json", "forbidden"),
        ("membership-revoked.json", "membership_revoked"),
    ],
)
def test_error_fixtures_keep_conflict_and_access_outcomes_distinct(filename: str, code: str) -> None:
    error = CommandError.model_validate(load_json(FIXTURE_ROOT / filename))
    assert error.code == code
    if code == "stale_revision":
        assert error.current_revision == "sha256:current-rev-3"


def test_command_error_codes_cover_every_emitted_outcome() -> None:
    """Pin the error-code contract to the codes vault, triage, and hosted actually emit.

    A code written into operation state but absent from the Literal crashes the
    poll and submit responses (G03 deployed-build finding: membership_revoked).
    """
    from typing import get_args

    emitted = {
        # vault engine (L01) and triage (I05) VaultFailure codes
        "invalid_record", "invalid_vault", "recovery_required", "stale_snapshot",
        "record_not_found", "stale_revision", "unsupported_operation",
        "operation_conflict", "forbidden",
        # hosted acceptance (T01)
        "membership_revoked",
        # schema rejection (F02)
        "unsupported_schema_version",
    }
    literal_codes = set(get_args(CommandError.model_fields["code"].annotation))
    assert literal_codes == emitted
    for code in sorted(emitted):
        CommandError(code=code, message="probe")  # every emitted code validates

