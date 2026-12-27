"""K01 context views assemble deterministically and degrade safely."""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from vex.context import ContextRequest, build_context
from vex.search.engine import Citation as SearchCitation
from vex.search.engine import SearchHit
from vex.vault import initialize_vault, load_snapshot

TZ = timezone(timedelta(hours=8))
AS_OF = datetime(2026, 12, 10, 9, 0, tzinfo=TZ)


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    root = tmp_path / "vault"
    vault = initialize_vault(root, "vault_context_test")
    fixture_root = Path(__file__).parents[1] / "fixtures" / "local_vault"
    for source in fixture_root.iterdir():
        if source.is_dir():
            shutil.copytree(source, root / source.name)
    assert load_snapshot(vault).valid
    return vault


def _request(view: str, **kwargs) -> ContextRequest:
    return ContextRequest(contract_version=1, view=view, vault_id="vault_context_test", as_of=AS_OF, **kwargs)


def test_relationship_brief_pins_exact_revisions_and_snapshot(vault):
    response = build_context(vault, _request("relationship", subject_id="contact-jane-doe"))
    snapshot = load_snapshot(vault)
    assert response.status == "partial"
    assert response.degraded_reason == "model unavailable; extractive fallback applied"
    assert response.snapshot.fingerprint == snapshot.fingerprint
    latest = next(section for section in response.sections if section.id == "latest_change")
    claim = next(claim for claim in response.claims if claim.id == latest.claim_ids[0])
    citation = next(citation for citation in response.citations if citation.id == claim.citation_ids[0])
    assert citation.record_id == "contact-jane-doe"
    assert citation.revision == snapshot.documents["contact-jane-doe"].revision
    assert citation.snapshot_identity == snapshot.fingerprint
    assert any(section.id == "active_pursuits" for section in response.sections)
    assert any(section.id == "open_commitments" for section in response.sections)
    assert "stakeholder roles are not supported by the current record contract" in response.missing


def test_ambiguous_namesake_subjects_are_listed_not_merged(vault):
    (vault.root / "Contacts/contact-alex-smith.md").write_text(
        "---\nschema_version: 1\nid: contact-alex-smith\ntype: contact\ntitle: Alex Smith\nowner_id: user_fixture\n"
        "updated_at: '2026-12-01T08:00:00+08:00'\n---\nFixture.\n",
        encoding="utf-8",
    )
    (vault.root / "Contacts/contact-alex-smith-twin.md").write_text(
        "---\nschema_version: 1\nid: contact-alex-smith-twin\ntype: contact\ntitle: Alex Smith\nowner_id: user_fixture\n"
        "updated_at: '2026-12-01T08:00:00+08:00'\n---\nFixture.\n",
        encoding="utf-8",
    )
    response = build_context(vault, _request("relationship", subject_id="contact-alex-smith"))
    assert [subject.record_id for subject in response.ambiguous_subjects] == ["contact-alex-smith-twin"]
    latest = next(section for section in response.sections if section.id == "latest_change")
    claim = next(claim for claim in response.claims if claim.id == latest.claim_ids[0])
    citation = next(citation for citation in response.citations if citation.id == claim.citation_ids[0])
    assert citation.record_id == "contact-alex-smith"


def test_contradictory_sources_remain_visible(vault):
    for record_id, occurred in (("act-kickoff-early", "2026-11-20T10:00:00+08:00"), ("act-kickoff-late", "2026-11-27T10:00:00+08:00")):
        (vault.root / "Activities" / f"{record_id}.md").write_text(
            f"---\nschema_version: 1\nid: {record_id}\ntype: activity\ntitle: Kickoff meeting\n"
            f"activity_kind: meeting\nstatus: completed\noccurred_at: '{occurred}'\nowner_id: user_fixture\n"
            "primary_parent_id: contact-jane-doe\n---\nFixture.\n",
            encoding="utf-8",
        )
    response = build_context(vault, _request("relationship", subject_id="contact-jane-doe"))
    contradictions = next(section for section in response.sections if section.id == "contradictions")
    assert contradictions.advisory and "conflicting dates" in contradictions.advisory
    texts = [claim.text for claim in response.claims]
    assert sum("Sources disagree about when 'Kickoff meeting'" in text for text in texts) == 2


def test_daily_brief_lists_waiting_reviews_and_decisions(vault):
    response = build_context(
        vault,
        ContextRequest(
            contract_version=1,
            view="daily",
            vault_id="vault_context_test",
            as_of=datetime(2026, 12, 14, 9, 0, tzinfo=TZ),
        ),
    )
    kinds = {section.id for section in response.sections}
    assert "waiting_reviews" in kinds
    assert "decisions" in kinds


def test_meeting_prep_reports_occurrence_participants_and_missing_prereads(vault):
    response = build_context(
        vault,
        ContextRequest(
            contract_version=1,
            view="meeting",
            vault_id="vault_context_test",
            occurrence_id="occurrence_027",
            subject_id="contact-jane-doe",
            as_of=datetime(2026, 12, 7, 9, 0, tzinfo=TZ),
        ),
    )
    ids = {section.id for section in response.sections}
    assert "occurrence" in ids
    assert "participants" in ids
    assert "open_commitments" in ids
    assert any("pre-read" in item for item in response.missing)
    claim_text = next(claim.text for claim in response.claims if claim.id == response.sections[0].claim_ids[0])
    assert "2026-12-08T10:00:00+08:00" in claim_text


def test_meeting_flags_quiet_hours_and_handles_cancellations(vault):
    (vault.root / "Source-Artifacts/src-calendar-night.md").write_text(
        "---\nschema_version: 1\nid: src-calendar-night\ntype: source_artifact\ntitle: Night sync\n"
        "owner_id: user_fixture\nsource_kind: calendar_event\n"
        "origin:\n  provider: google_calendar\n  connection_id: conn_sales_calendar\n  object_kind: event\n"
        "  object_id: calendar_sales/event_050\n  revision: '1'\n  source_updated_at: '2026-12-08T09:30:00+08:00'\n"
        "captured_at: '2026-12-08T10:00:00+08:00'\n"
        "details:\n  starts_at: '2026-12-09T23:00:00+08:00'\n  ends_at: '2026-12-09T23:30:00+08:00'\n"
        "  all_day: false\n  status: confirmed\n  organizer: sales@example.test\n  attendees: []\n"
        "  occurrence_ref: occurrence_050\nvisibility: vault\n---\nFixture.\n",
        encoding="utf-8",
    )
    (vault.root / "Source-Artifacts/src-calendar-cancelled.md").write_text(
        "---\nschema_version: 1\nid: src-calendar-cancelled\ntype: source_artifact\ntitle: Cancelled sync\n"
        "owner_id: user_fixture\nsource_kind: calendar_event\n"
        "origin:\n  provider: google_calendar\n  connection_id: conn_sales_calendar\n  object_kind: event\n"
        "  object_id: calendar_sales/event_051\n  revision: '1'\n  source_updated_at: '2026-12-08T09:30:00+08:00'\n"
        "captured_at: '2026-12-08T10:00:00+08:00'\n"
        "details:\n  starts_at: '2026-12-10T10:00:00+08:00'\n  ends_at: '2026-12-10T10:30:00+08:00'\n"
        "  all_day: false\n  status: cancelled\n  organizer: sales@example.test\n  attendees: []\n"
        "  occurrence_ref: occurrence_051\nvisibility: vault\n---\nFixture.\n",
        encoding="utf-8",
    )
    night = build_context(
        vault,
        ContextRequest(contract_version=1, view="meeting", vault_id="vault_context_test", occurrence_id="occurrence_050", as_of=AS_OF),
    )
    assert any(section.id == "quiet_hours_flag" for section in night.sections)
    cancelled = build_context(
        vault,
        ContextRequest(contract_version=1, view="meeting", vault_id="vault_context_test", occurrence_id="occurrence_051", as_of=AS_OF),
    )
    status_section = next(section for section in cancelled.sections if section.id == "occurrence_status")
    claim = next(claim for claim in response_claims(cancelled) if claim.id == status_section.claim_ids[0])
    assert "cancelled" in claim.text


def response_claims(response):
    return response.claims


def test_cited_answer_returns_ranked_evidence_without_a_model(vault):
    note = vault.root / "Notes/note-answer-phrase.md"
    note.write_text(
        "---\nschema_version: 1\nid: note-answer-phrase\ntype: note\ntitle: Answer phrase\nowner_id: user_fixture\n---\n# Context\n\nThe zephyr-quasar certification covers diligence review.\n",
        encoding="utf-8",
    )
    response = build_context(
        vault,
        ContextRequest(
            contract_version=1,
            view="answer",
            vault_id="vault_context_test",
            question="what does the zephyr-quasar certification cover",
            as_of=AS_OF,
        ),
    )
    assert response.status == "partial"
    assert response.degraded_reason == "model unavailable; ranked cited evidence returned instead of synthesis"
    citation = next(citation for citation in response.citations if citation.record_id == "note-answer-phrase")
    snapshot = load_snapshot(vault)
    assert citation.revision == snapshot.documents["note-answer-phrase"].revision
    assert citation.relative_path == "Notes/note-answer-phrase.md"
    answer_section = next(section for section in response.sections if section.id == "answer")
    assert answer_section.claim_ids


def test_question_outside_coverage_returns_insufficient_evidence(vault):
    response = build_context(
        vault,
        ContextRequest(
            contract_version=1,
            view="answer",
            vault_id="vault_context_test",
            question="zorbital flux capacitor certification",
            as_of=AS_OF,
        ),
    )
    assert response.status == "insufficient_evidence"
    assert not response.claims
    assert "no indexed or snapshot evidence matched the question" in response.missing


def test_uncommitted_markdown_edit_appears_with_current_local_revision(vault):
    note = vault.root / "Notes/note-uncommitted.md"
    note.write_text(
        "---\nschema_version: 1\nid: note-uncommitted\ntype: note\ntitle: Uncommitted\nowner_id: user_fixture\n---\nBody text.\n",
        encoding="utf-8",
    )
    note.write_text(
        "---\nschema_version: 1\nid: note-uncommitted\ntype: note\ntitle: Uncommitted\nowner_id: user_fixture\n---\nThe orion-revised phrase now lives here.\n",
        encoding="utf-8",
    )
    response = build_context(
        vault,
        ContextRequest(
            contract_version=1,
            view="answer",
            vault_id="vault_context_test",
            question="where does the orion-revised phrase live",
            as_of=AS_OF,
        ),
    )
    citation = next(citation for citation in response.citations if citation.record_id == "note-uncommitted")
    assert citation.revision == load_snapshot(vault).documents["note-uncommitted"].revision


def test_mixed_vault_ids_are_rejected(vault):
    with pytest.raises(ValueError):
        build_context(
            vault,
            ContextRequest(contract_version=1, view="daily", vault_id="other_vault", as_of=AS_OF),
        )


class FakeSynthesizer:
    model_id = "fake-model-v1"

    def synthesize(self, passages, prompt, budget_chars):
        return [
            {"text": "The certification covers diligence review.", "classification": "inference", "citation_ids": passages[0]["citation_ids"]},
            {"text": "Unsupported speculation.", "classification": "inference", "citation_ids": ["k-does-not-exist"]},
        ]


def test_synthesized_claims_are_validated_against_selected_passages(vault):
    note = vault.root / "Notes/note-synth.md"
    note.write_text(
        "---\nschema_version: 1\nid: note-synth\ntype: note\ntitle: Synth\nowner_id: user_fixture\n---\nThe zephyr-quasar certification covers diligence review.\n",
        encoding="utf-8",
    )
    response = build_context(
        vault,
        ContextRequest(
            contract_version=1,
            view="answer",
            vault_id="vault_context_test",
            question="what does the zephyr-quasar certification cover",
            as_of=AS_OF,
        ),
        synthesizer=FakeSynthesizer(),
    )
    assert any(claim.classification == "inference" for claim in response.claims)
    assert any("dropped" in note for note in response.coverage.notes)
    valid_ids = {citation.id for citation in response.citations}
    for claim in response.claims:
        assert all(cid in valid_ids for cid in claim.citation_ids)


class StubRetriever:
    def retrieve(self, vault, query, limit):
        hit = SearchHit(
            record_id="contact-jane-doe",
            type="contact",
            title="Jane Doe",
            excerpt="Historical excerpt.",
            score=1.0,
            citation=SearchCitation(
                vault_id=vault.vault_id,
                record_id="contact-jane-doe",
                relative_path="Contacts/contact-jane-doe.md",
                revision="stale-rev",
                heading_path=(),
                start_line=1,
                end_line=2,
                historical=True,
            ),
        )
        return ("keyword", [hit], None)


def test_stale_citations_degrade_safely(vault):
    response = build_context(
        vault,
        ContextRequest(
            contract_version=1,
            view="answer",
            vault_id="vault_context_test",
            question="anything",
            as_of=AS_OF,
        ),
        retriever=StubRetriever(),
        synthesizer=FakeSynthesizer(),
    )
    assert response.status == "stale_projection"
    assert any("stale" in note for note in response.coverage.notes)
    assert any(citation.stale for citation in response.citations)


def test_removed_evidence_is_excluded_and_flagged(vault):
    (vault.root / "Activities/act-intro-call.md").unlink()
    response = build_context(vault, _request("relationship", subject_id="contact-jane-doe"))
    assert response.status == "partial"
    assert any("validation warning" in note for note in response.coverage.notes)
    assert all(citation.record_id != "act-intro-call" for citation in response.citations)

def test_quiet_hours_flag_wraps_midnight(vault):
    (vault.root / "Source-Artifacts/src-calendar-after-midnight.md").write_text(
        "---\nschema_version: 1\nid: src-calendar-after-midnight\ntype: source_artifact\ntitle: After midnight sync\n"
        "owner_id: user_fixture\nsource_kind: calendar_event\n"
        "origin:\n  provider: google_calendar\n  connection_id: conn_sales_calendar\n  object_kind: event\n"
        "  object_id: calendar_sales/event_060\n  revision: '1'\n  source_updated_at: '2026-12-08T09:30:00+08:00'\n"
        "captured_at: '2026-12-08T10:00:00+08:00'\n"
        "details:\n  starts_at: '2026-12-09T01:00:00+08:00'\n  ends_at: '2026-12-09T01:30:00+08:00'\n"
        "  all_day: false\n  status: confirmed\n  organizer: sales@example.test\n  attendees: []\n"
        "  occurrence_ref: occurrence_060\nvisibility: vault\n---\nFixture.\n",
        encoding="utf-8",
    )
    response = build_context(
        vault,
        ContextRequest(contract_version=1, view="meeting", vault_id="vault_context_test", occurrence_id="occurrence_060", as_of=AS_OF),
    )
    assert any(section.id == "quiet_hours_flag" for section in response.sections)


def test_moved_occurrence_resolves_to_latest_capture(vault):
    base = (
        "owner_id: user_fixture\nsource_kind: calendar_event\n"
        "origin:\n  provider: google_calendar\n  connection_id: conn_sales_calendar\n  object_kind: event\n"
        "  object_id: calendar_sales/event_070\n  revision: '{revision}'\n  source_updated_at: '2026-12-08T09:30:00+08:00'\n"
        "captured_at: '{captured}'\n"
        "details:\n  starts_at: '{start}'\n  ends_at: '{end}'\n  all_day: false\n  status: confirmed\n"
        "  organizer: sales@example.test\n  attendees: []\n  occurrence_ref: occurrence_070\nvisibility: vault\n"
    )
    (vault.root / "Source-Artifacts/src-calendar-move-old.md").write_text(
        "---\nschema_version: 1\nid: src-calendar-move-old\ntype: source_artifact\ntitle: Moved sync (old)\n"
        + base.format(revision="1", captured="2026-12-08T10:00:00+08:00", start="2026-12-09T10:00:00+08:00", end="2026-12-09T10:30:00+08:00")
        + "---\nFixture.\n",
        encoding="utf-8",
    )
    (vault.root / "Source-Artifacts/src-calendar-move-new.md").write_text(
        "---\nschema_version: 1\nid: src-calendar-move-new\ntype: source_artifact\ntitle: Moved sync (new)\n"
        + base.format(revision="2", captured="2026-12-09T12:00:00+08:00", start="2026-12-10T14:00:00+08:00", end="2026-12-10T14:30:00+08:00")
        + "---\nFixture.\n",
        encoding="utf-8",
    )
    response = build_context(
        vault,
        ContextRequest(contract_version=1, view="meeting", vault_id="vault_context_test", occurrence_id="occurrence_070", as_of=AS_OF),
    )
    occurrence_claim = next(claim for claim in response.claims if claim.id == response.sections[0].claim_ids[0])
    assert "2026-12-10T14:00:00+08:00" in occurrence_claim.text
    citation = next(citation for citation in response.citations if citation.id == occurrence_claim.citation_ids[0])
    assert citation.record_id == "src-calendar-move-new"


def test_daily_brief_handles_work_near_midnight(vault):
    (vault.root / "Tasks/task-midnight-boundary.md").write_text(
        "---\nschema_version: 1\nid: task-midnight-boundary\ntype: task\ntitle: Midnight boundary task\n"
        "status: todo\ndue_on: '2026-12-11'\nowner_id: user_fixture\n---\nFixture.\n",
        encoding="utf-8",
    )
    response = build_context(
        vault,
        ContextRequest(
            contract_version=1,
            view="daily",
            vault_id="vault_context_test",
            as_of=datetime(2026, 12, 10, 23, 30, tzinfo=TZ),
        ),
    )
    kinds = {section.id: section for section in response.sections}
    assert "due_today" not in kinds
    task_claim_texts = [claim.text for claim in response.claims if "Midnight boundary task" in claim.text]
    assert not task_claim_texts or all("due today" not in text for text in task_claim_texts)
