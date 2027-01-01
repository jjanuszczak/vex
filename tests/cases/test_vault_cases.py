"""CS01 vault entry-point tests: fixtures, batch lifecycle, rollback, replay, retention.

Everything is synthetic; no credentials, no live providers, no private vaults.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from vex.vault import (
    VaultFailure,
    apply_batch,
    initialize_vault,
    load_snapshot,
    validate_snapshot,
)

FIXTURES = Path(__file__).parents[1] / "fixtures" / "cases"
MAPPING = yaml.safe_load((FIXTURES / "mapping.yaml").read_text(encoding="utf-8"))


def fixture_files(relative: str) -> dict[str, bytes]:
    root = FIXTURES / relative
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*.md")}


def write_tree(vault_root: Path, files: dict[str, bytes]) -> None:
    for relative, data in files.items():
        target = vault_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def account_batch(vault) -> None:
    apply_batch(
        vault,
        [
            {
                "operation": "create",
                "frontmatter": {
                    "schema_version": 1,
                    "id": "acct-cases",
                    "type": "account",
                    "title": "Cases account",
                    "owner_id": "user_fixture",
                    "organization_id": "org-cases",
                },
                "body": "Synthetic account.\n",
            },
            {
                "operation": "create",
                "frontmatter": {
                    "schema_version": 1,
                    "id": "org-cases",
                    "type": "organization",
                    "title": "Cases organization",
                    "owner_id": "user_fixture",
                },
                "body": "Synthetic organization.\n",
            },
        ],
        actor_id="user_fixture",
        operation_id="seed-account",
    )


def case_frontmatter(case_id: str, **overrides) -> dict:
    data = {
        "schema_version": 1,
        "id": case_id,
        "type": "case",
        "title": "Synthetic case",
        "owner_id": "user_fixture",
        "account_id": "acct-cases",
        "impact_extent": "unknown",
        "workaround_available": "unknown",
        "urgency": "unknown",
        "classification": "unclassified",
        "severity": "unknown",
        "priority": "unassessed",
        "queue_key": "cs-triage",
        "assignee_state": "unassigned",
        "received_at": "2026-12-10T09:15:00+08:00",
        "received_at_provenance": "verified_message_header",
        "status": "new",
    }
    data.update(overrides)
    return data


def event_frontmatter(event_id: str, case_id: str, kind: str, sequence: int, **overrides) -> dict:
    data = {
        "schema_version": 1,
        "id": event_id,
        "type": "case_event",
        "title": "Synthetic event",
        "owner_id": "user_fixture",
        "case_id": case_id,
        "event_kind": kind,
        "sequence": sequence,
        "actor_id": "agent-marco",
        "occurred_at": "2026-12-10T09:20:00+08:00",
        "recorded_at": "2026-12-10T09:21:00+08:00",
    }
    data.update(overrides)
    return data


def create_case(vault, case_id: str, operation_id: str, **overrides):
    return apply_batch(
        vault,
        [
            {
                "operation": "create",
                "frontmatter": case_frontmatter(case_id, **overrides),
                "body": "Synthetic case body.\n",
            },
            {
                "operation": "create",
                "frontmatter": event_frontmatter(f"evt-{case_id}-opened", case_id, "opened", 1),
                "body": "Opening event.\n",
            },
        ],
        actor_id="user_fixture",
        operation_id=operation_id,
    )


def test_valid_fixture_validates_through_snapshot() -> None:
    snapshot = validate_snapshot("fixture-vault", fixture_files("valid"))
    assert snapshot.valid, snapshot.diagnostics
    assert sum(d.record.type == "case" for d in snapshot.documents.values()) == 11
    assert sum(d.record.type == "case_event" for d in snapshot.documents.values()) == 30


def test_legacy_fixture_validates_with_no_cases() -> None:
    snapshot = validate_snapshot("fixture-vault", fixture_files("legacy-vault"))
    assert snapshot.valid, snapshot.diagnostics
    assert not any(d.record.type in {"case", "case_event"} for d in snapshot.documents.values())


@pytest.mark.parametrize("entry", MAPPING["snapshot_rejections"], ids=lambda e: e["fixture"])
def test_mapping_snapshot_rejections(entry: dict, tmp_path: Path) -> None:
    files = fixture_files(entry["fixture"])
    snapshot = validate_snapshot("fixture-vault", files)
    assert not snapshot.valid
    assert any(entry["diagnostic_contains"] in issue.message for issue in snapshot.diagnostics)
    # The batch entry point rejects the same tree, reporting the standard outcome code.
    vault = initialize_vault(tmp_path / "vault", "vault-reject")
    write_tree(vault.root, files)
    with pytest.raises(VaultFailure) as failure:
        apply_batch(
            vault,
            [
                {
                    "operation": "create",
                    "frontmatter": {
                        "schema_version": 1,
                        "id": "note-probe",
                        "type": "note",
                        "title": "Probe note",
                        "owner_id": "user_fixture",
                    },
                    "body": "Probe.\n",
                }
            ],
            actor_id="user_fixture",
            operation_id=f"probe-{entry['fixture'].replace('/', '-')}",
        )
    assert failure.value.code == entry["outcome_code"]


def test_mixed_version_upgrade_preserves_existing_record_bytes(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault-upgrade")
    legacy = fixture_files("legacy-vault")
    write_tree(vault.root, legacy)
    before = {rel: (vault.root / rel).read_bytes() for rel in legacy}
    snapshot = load_snapshot(vault)
    assert snapshot.valid
    account_id = next(rid for rid, d in snapshot.documents.items() if d.record.type == "account")
    apply_batch(
        vault,
        [
            {
                "operation": "create",
                "frontmatter": case_frontmatter("case-upgrade", account_id=account_id),
                "body": "Case introduced after the schema upgrade.\n",
            },
            {
                "operation": "create",
                "frontmatter": event_frontmatter("evt-upgrade-opened", "case-upgrade", "opened", 1),
                "body": "Opening event.\n",
            },
        ],
        actor_id="user_fixture",
        operation_id="upgrade-introduce-cases",
    )
    # Additive schema only: every pre-existing record keeps its exact bytes.
    for rel, data in before.items():
        assert (vault.root / rel).read_bytes() == data
    after = load_snapshot(vault)
    assert after.valid
    assert "case-upgrade" in after.documents


def test_batch_creates_case_with_events_atomically_and_replays(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault-lifecycle")
    account_batch(vault)
    result = create_case(vault, "case-replay", "op-create-case")
    assert result.outcome == "succeeded"
    assert {item.record_id for item in result.affected_records} == {"case-replay", "evt-case-replay-opened"}
    snapshot = load_snapshot(vault)
    assert "case-replay" in snapshot.documents
    # Identical retry with the same operation ID returns the original outcome.
    replay = create_case(vault, "case-replay", "op-create-case")
    assert replay.affected_records == result.affected_records
    # Same ID with changed intent is an operation conflict.
    with pytest.raises(VaultFailure) as failure:
        create_case(vault, "case-replay", "op-create-case", status="in_progress",
                    assignee_state="assigned", assignee_id="agent-marco")
    assert failure.value.code == "operation_conflict"


def test_batch_rollback_leaves_no_partial_writes(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault-rollback")
    account_batch(vault)
    before = load_snapshot(vault).fingerprint
    with pytest.raises(VaultFailure) as failure:
        apply_batch(
            vault,
            [
                {
                    "operation": "create",
                    "frontmatter": case_frontmatter("case-no-events"),
                    "body": "Case without its opening event.\n",
                }
            ],
            actor_id="user_fixture",
            operation_id="op-case-no-events",
        )
    assert failure.value.code == "invalid_record"
    assert any(
        "opening event" in issue.message or "at least one event" in issue.message
        for issue in failure.value.issues
    )
    assert load_snapshot(vault).fingerprint == before
    assert not (vault.root / "Cases").exists()


def test_governed_status_change_requires_matching_event(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault-governed")
    account_batch(vault)
    create_case(vault, "case-governed", "op-create")
    snapshot = load_snapshot(vault)
    case_doc = snapshot.documents["case-governed"]
    with pytest.raises(VaultFailure) as failure:
        apply_batch(
            vault,
            [
                {
                    "operation": "update",
                    "record_id": "case-governed",
                    "expected_revision": case_doc.revision,
                    "field_changes": {
                        "status": "in_progress",
                        "assignee_state": "assigned",
                        "assignee_id": "agent-marco",
                    },
                }
            ],
            actor_id="user_fixture",
            operation_id="op-status-without-event",
        )
    assert failure.value.code == "invalid_record"
    assert any("requires a new event of kind" in issue.message for issue in failure.value.issues)
    assert load_snapshot(vault).documents["case-governed"].frontmatter["status"] == "new"

    # State, event, and effects in one batch: the transition is accepted.
    fresh = load_snapshot(vault).documents["case-governed"]
    apply_batch(
        vault,
        [
            {
                "operation": "update",
                "record_id": "case-governed",
                "expected_revision": fresh.revision,
                "field_changes": {
                    "status": "in_progress",
                    "assignee_state": "assigned",
                    "assignee_id": "agent-marco",
                },
            },
            {
                "operation": "create",
                "frontmatter": event_frontmatter(
                    "evt-governed-assigned", "case-governed", "assigned", 2,
                    assignee_id="agent-marco",
                ),
                "body": "Assignment.\n",
            },
        ],
        actor_id="user_fixture",
        operation_id="op-status-with-event",
    )
    accepted = load_snapshot(vault)
    assert accepted.valid
    assert accepted.documents["case-governed"].frontmatter["status"] == "in_progress"


def test_invalid_transitions_are_rejected(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault-transitions")
    account_batch(vault)
    create_case(vault, "case-transition", "op-create")
    snapshot = load_snapshot(vault)
    doc = snapshot.documents["case-transition"]
    # new -> closed skips resolution; resolve before closing.
    with pytest.raises(VaultFailure) as failure:
        apply_batch(
            vault,
            [
                {
                    "operation": "update",
                    "record_id": "case-transition",
                    "expected_revision": doc.revision,
                    "field_changes": {
                        "status": "closed",
                        "resolution_reason_code": "fix-deployed",
                        "outcome_summary": "Done.",
                        "supervisor_exception": "Notification inapplicable.",
                    },
                },
                {
                    "operation": "create",
                    "frontmatter": event_frontmatter("evt-transition-closure", "case-transition", "closure", 2),
                    "body": "Closure.\n",
                },
            ],
            actor_id="user_fixture",
            operation_id="op-invalid-transition",
        )
    assert failure.value.code == "invalid_record"
    assert any("invalid case transition" in issue.message for issue in failure.value.issues)


def test_events_are_immutable_and_managed_deletion_is_disabled(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault-retention")
    account_batch(vault)
    create_case(vault, "case-retention", "op-create")
    snapshot = load_snapshot(vault)
    event_doc = snapshot.documents["evt-case-retention-opened"]

    # Modifying an accepted event fails.
    with pytest.raises(VaultFailure) as failure:
        apply_batch(
            vault,
            [
                {
                    "operation": "update",
                    "record_id": "evt-case-retention-opened",
                    "expected_revision": event_doc.revision,
                    "field_changes": {"title": "Edited opening"},
                }
            ],
            actor_id="user_fixture",
            operation_id="op-modify-event",
        )
    assert failure.value.code == "invalid_record"
    assert any("cannot be modified" in issue.message for issue in failure.value.issues)

    # Managed deletion of events and cases is disabled in the pilot.
    for record_id, code_fragment in (
        ("evt-case-retention-opened", "case_event"),
        ("case-retention", "case"),
    ):
        doc = load_snapshot(vault).documents[record_id]
        with pytest.raises(VaultFailure) as failure:
            apply_batch(
                vault,
                [
                    {
                        "operation": "delete",
                        "record_id": record_id,
                        "expected_revision": doc.revision,
                    }
                ],
                actor_id="user_fixture",
                operation_id=f"op-delete-{record_id}",
            )
        assert failure.value.code == "forbidden"
        assert code_fragment in str(failure.value)
        assert "escalate retention to the existing owner" in str(failure.value)


def test_reopening_preserves_receipt_and_requires_a_reason(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault-reopen")
    account_batch(vault)
    create_case(
        vault, "case-reopen", "op-create",
        assignee_state="assigned", assignee_id="agent-marco",
    )
    snapshot = load_snapshot(vault)
    case_doc = snapshot.documents["case-reopen"]
    received_at = case_doc.frontmatter["received_at"]

    # Resolution without its event is rejected even when the shape is valid.
    with pytest.raises(VaultFailure) as failure:
        apply_batch(
            vault,
            [
                {
                    "operation": "update",
                    "record_id": "case-reopen",
                    "expected_revision": case_doc.revision,
                    "field_changes": {
                        "status": "resolved",
                        "resolution_reason_code": "fix-deployed",
                        "outcome_summary": "Fixed in the first cycle.",
                        "supervisor_exception": "Notification inapplicable.",
                    },
                }
            ],
            actor_id="user_fixture",
            operation_id="op-resolve-no-event",
        )
    assert failure.value.code == "invalid_record"
    assert any("requires a new event of kind" in issue.message for issue in failure.value.issues)

    # Resolve with the resolution event, then close, then reopen with a reason.
    apply_batch(
        vault,
        [
            {
                "operation": "update",
                "record_id": "case-reopen",
                "expected_revision": load_snapshot(vault).documents["case-reopen"].revision,
                "field_changes": {
                    "status": "resolved",
                    "resolution_reason_code": "fix-deployed",
                    "outcome_summary": "Fixed in the first cycle.",
                    "supervisor_exception": "Notification inapplicable.",
                },
            },
            {
                "operation": "create",
                "frontmatter": event_frontmatter(
                    "evt-reopen-resolution", "case-reopen", "resolution", 2,
                    resolution_reason_code="fix-deployed",
                    outcome_summary="Fixed in the first cycle.",
                    supervisor_exception="Notification inapplicable.",
                ),
                "body": "Resolution.\n",
            },
        ],
        actor_id="user_fixture",
        operation_id="op-resolve",
    )
    apply_batch(
        vault,
        [
            {
                "operation": "update",
                "record_id": "case-reopen",
                "expected_revision": load_snapshot(vault).documents["case-reopen"].revision,
                "field_changes": {"status": "closed"},
            },
            {
                "operation": "create",
                "frontmatter": event_frontmatter("evt-reopen-closure", "case-reopen", "closure", 3),
                "body": "Closure.\n",
            },
        ],
        actor_id="user_fixture",
        operation_id="op-close",
    )
    # Reopening without its reason-bearing event is rejected.
    with pytest.raises(VaultFailure) as failure:
        apply_batch(
            vault,
            [
                {
                    "operation": "update",
                    "record_id": "case-reopen",
                    "expected_revision": load_snapshot(vault).documents["case-reopen"].revision,
                    "field_changes": {"status": "in_progress"},
                }
            ],
            actor_id="user_fixture",
            operation_id="op-reopen-no-event",
        )
    assert failure.value.code == "invalid_record"
    apply_batch(
        vault,
        [
            {
                "operation": "update",
                "record_id": "case-reopen",
                "expected_revision": load_snapshot(vault).documents["case-reopen"].revision,
                "field_changes": {"status": "in_progress"},
            },
            {
                "operation": "create",
                "frontmatter": event_frontmatter(
                    "evt-reopen-reopening", "case-reopen", "reopening", 4,
                    reopening_reason="Customer reported the issue again.",
                ),
                "body": "Reopening for a new work cycle.\n",
            },
        ],
        actor_id="user_fixture",
        operation_id="op-reopen",
    )
    reopened = load_snapshot(vault).documents["case-reopen"]
    assert reopened.frontmatter["status"] == "in_progress"
    # The original receipt survives the new work cycle.
    assert reopened.frontmatter["received_at"] == received_at


def test_competing_source_claims_and_duplicate_links_fail_the_batch(tmp_path: Path) -> None:
    vault = initialize_vault(tmp_path / "vault", "vault-claims")
    account_batch(vault)
    apply_batch(
        vault,
        [
            {
                "operation": "create",
                "frontmatter": {
                    "schema_version": 1,
                    "id": "src-shared",
                    "type": "source_artifact",
                    "title": "Shared intake artifact",
                    "owner_id": "user_fixture",
                },
                "body": "Metadata-only artifact.\n",
            }
        ],
        actor_id="user_fixture",
        operation_id="op-source-artifact",
    )
    create_case(vault, "case-claim-a", "op-create-a", primary_source_id="src-shared")
    with pytest.raises(VaultFailure) as failure:
        apply_batch(
            vault,
            [
                {
                    "operation": "create",
                    "frontmatter": case_frontmatter(
                        "case-claim-b", primary_source_id="src-shared"),
                    "body": "Second primary claim on the same artifact.\n",
                },
                {
                    "operation": "create",
                    "frontmatter": event_frontmatter("evt-claim-b-opened", "case-claim-b", "opened", 1),
                    "body": "Opening.\n",
                },
                {
                    "operation": "create",
                    "frontmatter": case_frontmatter("case-claim-a2", duplicate_of_case_id="case-claim-a2"),
                    "body": "Self duplicate.\n",
                },
                {
                    "operation": "create",
                    "frontmatter": event_frontmatter("evt-claim-a2-opened", "case-claim-a2", "opened", 1),
                    "body": "Opening.\n",
                },
            ],
            actor_id="user_fixture",
            operation_id="op-claims",
        )
    assert failure.value.code == "invalid_record"
    messages = " ".join(issue.message for issue in failure.value.issues)
    assert "competing source claims" in messages
    assert "cannot duplicate itself" in messages
    assert not (vault.root / "Cases" / "case-claim-b.md").exists()