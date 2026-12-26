"""I04 meeting correlation: cancelled occurrences, ambiguous lineage, Activity bindings and stale links."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from vex.correlation import correlate_meeting, record_reviewed_link
from vex.intake import accepted_sources
from vex.record_contract import validate_record
from vex.vault import Vault, apply_batch, load_snapshot

ROOT = Path(__file__).parents[2]
CALENDAR_FIXTURE = ROOT / "tests/fixtures/local_vault/Source-Artifacts/src-calendar-diligence.md"


def fixture_vault(tmp_path: Path) -> Vault:
    root = tmp_path / "vault"
    shutil.copytree(ROOT / "tests/fixtures/local_vault", root)
    return Vault(root, "fixture-vault")


def add_calendar_variant(vault: Vault, artifact_id: str, object_id: str, *,
                        occurrence_ref: str, status: str = "confirmed",
                        meeting_ref: str = "meeting_027", title: str = "Diligence review") -> None:
    text = CALENDAR_FIXTURE.read_text()
    text = text.replace("id: src-calendar-diligence", f"id: {artifact_id}")
    text = text.replace("title: Diligence review", f"title: {title}")
    text = text.replace("object_id: calendar_sales/event_027", f"object_id: calendar_sales/{object_id}")
    text = text.replace("occurrence_ref: occurrence_027", f"occurrence_ref: {occurrence_ref}")
    text = text.replace("status: confirmed", f"status: {status}")
    text = text.replace("meeting_ref: meeting_027", f"meeting_ref: {meeting_ref}")
    (vault.root / "Source-Artifacts" / f"{artifact_id}.md").write_text(text)


def test_cancelled_occurrence_is_status_evidence_and_history_is_preserved(tmp_path):
    vault = fixture_vault(tmp_path)
    add_calendar_variant(vault, "src-calendar-cancelled", "event_027_cancelled",
                         occurrence_ref="occurrence_027", status="cancelled")
    result = correlate_meeting(vault, "src-meet-diligence", state_path=tmp_path / "state.sqlite3")
    assert result["status"] == "exact"
    assert "cancelled_occurrence_status_evidence" in result["reason_codes"]
    assert {"src-calendar-diligence", "src-calendar-cancelled"} <= set(result["source_ids"])


def test_series_wide_code_reused_across_occurrences_is_ambiguous(tmp_path):
    vault = fixture_vault(tmp_path)
    add_calendar_variant(vault, "src-calendar-series-reuse", "event_099",
                         occurrence_ref="occurrence_099")
    result = correlate_meeting(vault, "src-meet-diligence", state_path=tmp_path / "state.sqlite3")
    assert result["status"] == "candidate"
    assert "meeting_lineage_ambiguous" in result["reason_codes"]
    assert {"src-calendar-diligence", "src-calendar-series-reuse"} <= set(result["source_ids"])


def test_same_title_without_lineage_does_not_join(tmp_path):
    vault = fixture_vault(tmp_path)
    add_calendar_variant(vault, "src-calendar-same-title", "event_500",
                         occurrence_ref="occurrence_500", meeting_ref="meeting_500",
                         title="Diligence review")
    # The same-title calendar event keeps its own unrelated lineage; correlating it
    # must not join the original same-title meeting.
    result = correlate_meeting(vault, "src-calendar-same-title", state_path=tmp_path / "state.sqlite3")
    assert result["status"] == "candidate"
    assert "meeting_lineage_unresolved" in result["reason_codes"]
    assert result["source_ids"] == ["src-calendar-same-title"]


def test_single_activity_binding_is_returned_and_conflict_is_reported(tmp_path):
    vault = fixture_vault(tmp_path)
    snapshot = load_snapshot(vault)
    activity = {"schema_version": 1, "id": "act-diligence-notes", "type": "activity",
                "title": "Diligence call", "owner_id": "user_fixture", "activity_kind": "call",
                "status": "completed", "occurred_at": "2026-12-08T10:00:00+08:00",
                "evidence_ids": ["src-meet-diligence"]}
    validate_record(activity)
    apply_batch(vault, [{"operation": "create", "frontmatter": activity, "body": "Diligence call."}],
                actor_id="tester", operation_id="op-diligence-activity",
                expected_snapshot=snapshot.fingerprint)
    result = correlate_meeting(vault, "src-meet-diligence", state_path=tmp_path / "state.sqlite3")
    assert result["activity_id"] == "act-diligence-notes"
    assert result["activity_conflict"] is False

    snapshot = load_snapshot(vault)
    conflict = {"schema_version": 1, "id": "act-diligence-second", "type": "activity",
                "title": "Diligence call duplicate", "owner_id": "user_fixture",
                "activity_kind": "call", "status": "completed",
                "occurred_at": "2026-12-08T10:00:00+08:00",
                "evidence_ids": ["src-meet-diligence"]}
    validate_record(conflict)
    apply_batch(vault, [{"operation": "create", "frontmatter": conflict, "body": "Duplicate."}],
                actor_id="tester", operation_id="op-diligence-conflict",
                expected_snapshot=snapshot.fingerprint)
    result = correlate_meeting(vault, "src-meet-diligence", state_path=tmp_path / "state2.sqlite3")
    assert result["activity_id"] is None
    assert result["activity_conflict"] is True


def _link_revision(vault: Vault, source_id: str, state: Path) -> str:
    row = next(r for r in accepted_sources(vault, state_path=state) if r["artifact_id"] == source_id)
    return "sha256:" + hashlib.sha256(
        json.dumps([[row["artifact_id"], row["revision"]]], separators=(",", ":")).encode()).hexdigest()


def test_reviewed_link_stale_on_lineage_change_and_rejections_preserved(tmp_path):
    vault = fixture_vault(tmp_path)
    state = tmp_path / "state.sqlite3"
    revision = _link_revision(vault, "src-meet-diligence", state)
    recorded = record_reviewed_link(vault, {"source_ids": ["src-meet-diligence"],
                                            "target_id": "act-intro-call",
                                            "reason": "operator confirmed"}, revision, "tester",
                                    state_path=state)
    assert recorded["status"] == "recorded"
    record_reviewed_link(vault, {"source_ids": ["src-granola-diligence"], "rejected": True,
                                 "reason": "different meeting"}, _link_revision(vault, "src-granola-diligence", state),
                         "tester", state_path=state)

    result = correlate_meeting(vault, "src-meet-diligence", state_path=state)
    links = {link["source_id"]: link for link in result["reviewed_links"]}
    assert links["src-meet-diligence"]["stale"] is False
    assert links["src-granola-diligence"]["rejected"] is True

    path = vault.root / "Source-Artifacts" / "src-meet-diligence.md"
    path.write_text(path.read_text().replace("title: Diligence review smart notes",
                                             "title: Diligence review smart notes (updated)"))
    changed = correlate_meeting(vault, "src-meet-diligence", state_path=state)
    links = {link["source_id"]: link for link in changed["reviewed_links"]}
    assert links["src-meet-diligence"]["stale"] is True
    assert "reviewed_link_stale" in changed["reason_codes"]