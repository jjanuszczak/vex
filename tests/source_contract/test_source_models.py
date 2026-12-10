import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from vex.source_contract.models import (
    CalendarEventDetails,
    CalendarEventInput,
    ChatMessageInput,
    EmailMessageInput,
    FileInput,
    MeetingNoteInput,
    SourceArtifactFields,
    compare_source_freshness,
    google_drive_file_key,
    meeting_lineage_key,
    persisted_source_fields,
    source_identity,
    source_input_json_schema,
    source_revision,
    thread_context_key,
    validate_source_artifact,
    validate_source_input,
)


FIXTURES = Path(__file__).parents[1] / "fixtures" / "sources"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_source(path: str):
    return validate_source_input(load_json(FIXTURES / path))


def test_all_six_source_variants_and_valid_examples() -> None:
    values = [validate_source_input(load_json(path)) for path in sorted((FIXTURES / "valid").glob("*.json"))]
    assert {value.source_kind for value in values} == {
        "email_message", "chat_message", "calendar_event", "meeting_note", "file", "app_entry"
    }
    assert any(isinstance(value, EmailMessageInput) for value in values)
    assert any(isinstance(value, ChatMessageInput) for value in values)
    assert any(isinstance(value, CalendarEventInput) for value in values)
    assert any(isinstance(value, MeetingNoteInput) for value in values)
    assert any(isinstance(value, FileInput) for value in values)


def test_gold_markdown_source_artifacts_validate_both_contract_layers() -> None:
    files = sorted((FIXTURES / "gold").glob("*.md"))
    assert len(files) == 7
    for path in files:
        document = path.read_text(encoding="utf-8")
        frontmatter = document.split("---", 2)[1]
        combined = validate_source_artifact(yaml.safe_load(frontmatter))
        assert combined.record.type == "source_artifact"
        assert combined.source_fields.visibility == "vault"


def test_gold_source_artifacts_reject_fields_outside_both_contract_layers() -> None:
    document = (FIXTURES / "gold" / "src-gmail-proposal.md").read_text(encoding="utf-8")
    frontmatter = yaml.safe_load(document.split("---", 2)[1])
    frontmatter["delivery_id"] = "should-not-persist"
    with pytest.raises(ValueError, match="unsupported Source Artifact fields"):
        validate_source_artifact(frontmatter)


@pytest.mark.parametrize(
    ("filename", "message"),
    [
        ("unsupported-version.json", "intake_version"),
        ("missing-origin.json", "origin"),
        ("wrong-detail-variant.json", "details"),
        ("no-offset.json", "UTC offset"),
        ("malformed-all-day-interval.json", "exclusive"),
        ("app-entry-unapproved-field.json", "unapproved"),
    ],
)
def test_invalid_source_inputs_fail_with_useful_validation(filename: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        validate_source_input(load_json(FIXTURES / "invalid" / filename))


def test_upserts_need_details_and_deletes_may_carry_identity_only() -> None:
    deletion = load_source("replay/upstream-delete.json")
    assert deletion.operation == "delete"
    assert deletion.details is None
    invalid_upsert = load_json(FIXTURES / "replay" / "upstream-delete.json")
    invalid_upsert["operation"] = "upsert"
    with pytest.raises(ValidationError, match="upsert requires typed details"):
        validate_source_input(invalid_upsert)


def test_capture_time_does_not_change_identity_or_source_revision_on_replay() -> None:
    original = load_source("replay/gmail-received-quoted-reply.json")
    duplicate = load_source("replay/gmail-received-duplicate-delivery.json")
    assert source_identity("vault_demo", original) == source_identity("vault_demo", duplicate)
    assert source_revision(original) == source_revision(duplicate) == "opaque:rev-2"

    # Without an upstream revision, capture metadata is excluded from the normalized content digest.
    no_revision = original.model_copy(update={"origin": original.origin.model_copy(update={"revision": None})})
    recaptured = no_revision.model_copy(update={"captured_at": datetime(2026, 12, 8, 12, tzinfo=timezone.utc)})
    assert source_revision(no_revision) == source_revision(recaptured)
    evidence_replayed = no_revision.model_copy(update={"evidence_ref": "new-restricted-pointer"})
    assert source_revision(no_revision) == source_revision(evidence_replayed)


def test_revision_freshness_uses_timestamps_and_never_lexical_revision_order() -> None:
    latest = load_source("replay/gmail-later-revision.json")
    older = load_source("replay/gmail-older-replay.json")
    assert compare_source_freshness(latest, older) == "newer"
    assert compare_source_freshness(older, latest) == "older"
    unknown = older.model_copy(update={
        "origin": older.origin.model_copy(update={"revision": "different-opaque-token", "source_updated_at": None})
    })
    assert compare_source_freshness(unknown, latest) == "unknown"
    wrong_object = latest.model_copy(update={"origin": latest.origin.model_copy(update={"object_id": "different-message"})})
    with pytest.raises(ValueError, match="matching source identity"):
        compare_source_freshness(wrong_object, older)


def test_sparse_calendar_cancellation_preserves_occurrence_identity() -> None:
    scheduled = load_source("valid/calendar-event.json")
    cancellation = load_source("replay/calendar-cancellation.json")
    assert isinstance(cancellation.details, CalendarEventDetails)
    assert cancellation.details.status == "cancelled"
    assert cancellation.details.starts_at is None
    assert cancellation.details.occurrence_ref == "occurrence_027"
    assert source_identity("vault_demo", scheduled) == source_identity("vault_demo", cancellation)
    assert compare_source_freshness(cancellation, scheduled) == "newer"


def test_chat_threads_and_reply_only_messages_remain_scoped() -> None:
    alpha = load_source("replay/google-chat-thread-alpha.json")
    beta = load_source("replay/google-chat-thread-beta.json")
    reply = load_source("replay/telegram-reply-only.json")
    alpha_key = thread_context_key("vault_demo", alpha)
    beta_key = thread_context_key("vault_demo", beta)
    reply_key = thread_context_key("vault_demo", reply)
    assert alpha_key is not None and beta_key is not None and reply_key is not None
    assert alpha_key != beta_key
    assert alpha_key[4] == "thread"
    assert reply_key[4] == "reply"
    same_native_id_other_conversation = beta.model_copy(update={
        "details": beta.details.model_copy(update={
            "conversation_ref": "spaces/space_02",
            "thread_ref": alpha.details.thread_ref,
        })
    })
    assert thread_context_key("vault_demo", same_native_id_other_conversation) != alpha_key
    other_connection = alpha.model_copy(update={"origin": alpha.origin.model_copy(update={"connection_id": "conn_other"})})
    assert thread_context_key("vault_demo", other_connection) != alpha_key


def test_meeting_lineage_and_exact_drive_backing_file_are_available() -> None:
    calendar = load_source("valid/calendar-event.json")
    granola = load_source("valid/meeting-note-granola.json")
    meet = load_source("valid/meeting-note-meet.json")
    drive = load_source("valid/drive-file.json")
    assert {meeting_lineage_key(item) for item in (calendar, granola, meet)} == {"meeting_027"}
    assert google_drive_file_key(meet) == google_drive_file_key(drive) == "drive_file_045"


def test_source_artifact_projection_omits_operational_fields() -> None:
    source = load_source("valid/email-message.json")
    source = source.model_copy(update={"evidence_ref": "restricted_evidence_001"})
    persisted = persisted_source_fields(source)
    data = persisted.model_dump(mode="json")
    assert data["visibility"] == "vault"
    assert "operation" not in data
    assert "intake_version" not in data
    assert "evidence_ref" not in data


def test_published_input_schema_matches_pydantic() -> None:
    schema_path = Path(__file__).parents[2] / "docs" / "contracts" / "sources-v1.schema.json"
    published = json.loads(schema_path.read_text(encoding="utf-8"))
    assert published == source_input_json_schema()

    fields_schema_path = schema_path.with_name("source-artifact-fields-v1.schema.json")
    published_fields = json.loads(fields_schema_path.read_text(encoding="utf-8"))
    assert published_fields == SourceArtifactFields.model_json_schema()
