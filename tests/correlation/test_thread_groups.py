"""I04 thread grouping, durable aliasing, brief refresh and contribution isolation."""
from __future__ import annotations

import shutil
from pathlib import Path

from vex.correlation import build_message_context, refresh_thread_brief
from vex.record_contract import validate_record
from vex.vault import Vault, apply_batch, load_snapshot

ROOT = Path(__file__).parents[2]

SUMMARY = "Synthetic source summary. Raw provider content remains outside the repository."


def fixture_vault(tmp_path: Path) -> Vault:
    root = tmp_path / "vault"
    shutil.copytree(ROOT / "tests/fixtures/local_vault", root)
    return Vault(root, "fixture-vault")


def add_chat(vault: Vault, artifact_id: str, object_id: str, *, sent_at: str,
             native: str | None = None, parent: str | None = None,
             conversation: str = "room", provider: str = "google_chat",
             connection: str = "conn_chat", sender: str = "party_a") -> None:
    details = [f"  conversation_ref: {conversation}", f"  sent_at: '{sent_at}'", f"  sender: {sender}"]
    if native:
        details.append(f"  thread_ref: {native}")
    if parent:
        details.append(f"  reply_to_ref: {parent}")
    _write_source(vault, artifact_id, provider, connection, object_id, "chat_message", details, sent_at)


def add_email(vault: Vault, artifact_id: str, object_id: str, *, sent_at: str,
              direction: str = "received", thread: str = "t-100",
              connection: str = "conn_mail") -> None:
    details = [
        f"  sent_at: '{sent_at}'",
        f"  direction: {direction}",
        "  subject: Fixture thread",
        "  sender: buyer@example.test",
        "  recipients:",
        "  - sales@example.test",
        f"  thread_ref: {thread}",
    ]
    _write_source(vault, artifact_id, "gmail", connection, object_id, "email_message", details, sent_at)


def _write_source(vault: Vault, artifact_id: str, provider: str, connection: str,
                  object_id: str, kind: str, details: list[str], captured_at: str) -> None:
    lines = [
        "---",
        "schema_version: 1",
        f"id: {artifact_id}",
        "type: source_artifact",
        f"title: {artifact_id}",
        "owner_id: user_operator",
        f"source_kind: {kind}",
        "origin:",
        f"  provider: {provider}",
        f"  connection_id: {connection}",
        "  object_kind: message",
        f"  object_id: {object_id}",
        f"captured_at: '{captured_at}'",
        "details:",
        *details,
        "visibility: vault",
        "---",
        "",
        SUMMARY,
        "",
    ]
    (vault.root / "Source-Artifacts" / f"{artifact_id}.md").write_text("\n".join(lines))


def test_missing_ancestor_uses_provisional_anchor_and_flags_partial(tmp_path):
    vault = fixture_vault(tmp_path)
    add_chat(vault, "src-leaf", "leaf-msg", sent_at="2026-12-01T10:00:00Z", parent="m-gone")
    context = build_message_context(vault, "src-leaf", state_path=tmp_path / "correlation.sqlite3")
    assert "missing_parent" in context["partial_reasons"]
    assert [citation["source_id"] for citation in context["citations"]] == ["src-leaf"]


def test_late_root_arrival_keeps_the_issued_group_id(tmp_path):
    vault = fixture_vault(tmp_path)
    state = tmp_path / "correlation.sqlite3"
    add_chat(vault, "src-leaf", "leaf-msg", sent_at="2026-12-01T10:00:00Z", parent="m-root")
    first = build_message_context(vault, "src-leaf", state_path=state)
    assert "missing_parent" in first["partial_reasons"]

    add_chat(vault, "src-root", "m-root", sent_at="2026-12-01T09:00:00Z")
    second = build_message_context(vault, "src-leaf", state_path=state)
    assert second["group_id"] == first["group_id"]
    assert "missing_parent" not in second["partial_reasons"]
    assert {citation["source_id"] for citation in second["citations"]} == {"src-leaf", "src-root"}
    assert [citation["source_id"] for citation in second["citations"]] == ["src-root", "src-leaf"]

    third = build_message_context(vault, "src-root", state_path=state)
    assert third["group_id"] == first["group_id"]


def test_provisional_group_gains_native_key_and_keeps_issued_id(tmp_path):
    vault = fixture_vault(tmp_path)
    state = tmp_path / "correlation.sqlite3"
    add_chat(vault, "src-leaf", "leaf-msg", sent_at="2026-12-01T10:00:00Z", parent="m-root")
    first = build_message_context(vault, "src-leaf", state_path=state)

    # Late backfill: the missing parent arrives with a native thread and the leaf
    # is revised to carry the same native key.
    (vault.root / "Source-Artifacts" / "src-leaf.md").unlink()
    add_chat(vault, "src-leaf", "leaf-msg", sent_at="2026-12-01T10:00:00Z",
             native="thread-77", parent="m-root")
    add_chat(vault, "src-root", "m-root", sent_at="2026-12-01T09:00:00Z", native="thread-77")
    second = build_message_context(vault, "src-leaf", state_path=state)
    assert second["group_id"] == first["group_id"]
    assert "missing_parent" not in second["partial_reasons"]
    assert {citation["source_id"] for citation in second["citations"]} == {"src-leaf", "src-root"}


def test_consolidation_review_when_merged_groups_have_bindings(tmp_path):
    vault = fixture_vault(tmp_path)
    state = tmp_path / "correlation.sqlite3"
    add_chat(vault, "src-leaf", "leaf-msg", sent_at="2026-12-01T10:00:00Z", parent="m-root")
    first = build_message_context(vault, "src-leaf", state_path=state)
    add_chat(vault, "src-root", "m-root", sent_at="2026-12-01T09:00:00Z")
    second = build_message_context(vault, "src-leaf", state_path=state)
    assert second["consolidation_review"] == []

    snapshot = load_snapshot(vault)
    activities = [
        {"schema_version": 1, "id": "act-leaf-binding", "type": "activity",
         "title": "Leaf binding", "owner_id": "user_fixture", "activity_kind": "call",
         "status": "completed", "occurred_at": "2026-12-01T10:00:00+08:00",
         "evidence_ids": ["src-leaf"]},
        {"schema_version": 1, "id": "act-root-binding", "type": "activity",
         "title": "Root binding", "owner_id": "user_fixture", "activity_kind": "call",
         "status": "completed", "occurred_at": "2026-12-01T09:00:00+08:00",
         "evidence_ids": ["src-root"]},
    ]
    for activity in activities:
        validate_record(activity)
    apply_batch(vault, [{"operation": "create", "frontmatter": activity, "body": "Binding."}
                        for activity in activities],
                actor_id="tester", operation_id="op-bindings",
                expected_snapshot=snapshot.fingerprint)
    third = build_message_context(vault, "src-leaf", state_path=state)
    assert len(third["consolidation_review"]) == 2
    assert first["group_id"] in third["consolidation_review"]


def test_multihop_telegram_reply_chain_groups_under_the_root(tmp_path):
    vault = fixture_vault(tmp_path)
    add_chat(vault, "src-a", "tg-1", sent_at="2026-12-01T09:00:00Z",
             provider="telegram", conversation="tg_chat_9")
    add_chat(vault, "src-b", "tg-2", sent_at="2026-12-01T10:00:00Z", parent="tg-1",
             provider="telegram", conversation="tg_chat_9")
    add_chat(vault, "src-c", "tg-3", sent_at="2026-12-01T11:00:00Z", parent="tg-2",
             provider="telegram", conversation="tg_chat_9")
    context = build_message_context(vault, "src-c", state_path=tmp_path / "correlation.sqlite3")
    assert [citation["source_id"] for citation in context["citations"]] == ["src-a", "src-b", "src-c"]
    assert context["partial_reasons"] == []


def test_gmail_sent_and_received_replies_form_one_ordered_thread(tmp_path):
    vault = fixture_vault(tmp_path)
    add_email(vault, "src-in", "msg-in", sent_at="2026-12-01T09:00:00Z", direction="received")
    add_email(vault, "src-out", "msg-out", sent_at="2026-12-01T10:00:00Z", direction="sent")
    context = build_message_context(vault, "src-in", state_path=tmp_path / "correlation.sqlite3")
    assert [citation["source_id"] for citation in context["citations"]] == ["src-in", "src-out"]


def test_gmail_copies_across_mailboxes_stay_separate(tmp_path):
    vault = fixture_vault(tmp_path)
    add_email(vault, "src-copy-a", "msg-same", sent_at="2026-12-01T09:00:00Z", connection="conn-mail-a")
    add_email(vault, "src-copy-b", "msg-same", sent_at="2026-12-01T09:00:00Z", connection="conn-mail-b")
    state = tmp_path / "correlation.sqlite3"
    first = build_message_context(vault, "src-copy-a", state_path=state)
    second = build_message_context(vault, "src-copy-b", state_path=state)
    assert first["group_id"] != second["group_id"]
    assert [citation["source_id"] for citation in first["citations"]] == ["src-copy-a"]


def test_brief_refreshes_once_per_changed_source_revision_set(tmp_path):
    vault = fixture_vault(tmp_path)
    state = tmp_path / "correlation.sqlite3"
    add_chat(vault, "src-a", "msg-a", sent_at="2026-12-01T10:00:00Z")
    first = refresh_thread_brief(vault, "src-a", state_path=state, commitment_ids=["commit_intro"])
    assert first["changed"] is True
    assert first["brief"]["commitment_ids"] == ["commit_intro"]

    again = refresh_thread_brief(vault, "src-a", state_path=state)
    assert again["changed"] is False
    assert again["new_source_ids"] == []
    assert again["revision"] == first["revision"]

    add_chat(vault, "src-b", "msg-b", sent_at="2026-12-01T11:00:00Z", parent="msg-a")
    backfill = refresh_thread_brief(vault, "src-a", state_path=state, commitment_ids=["commit_intro"])
    assert backfill["changed"] is True
    assert backfill["group_id"] == first["group_id"]
    assert backfill["new_source_ids"] == ["src-b"]
    assert backfill["revision"] != first["revision"]
    settled = refresh_thread_brief(vault, "src-a", state_path=state)
    assert settled["changed"] is False


def test_contribution_isolates_quoted_history_and_signatures(tmp_path):
    vault = fixture_vault(tmp_path)
    add_chat(vault, "src-a", "msg-a", sent_at="2026-12-01T10:00:00Z")
    content = "I will send the revised deck today.\nOn Mon, Dec 1, Alex wrote:\n> The old quote\n-- \nAlex"
    result = refresh_thread_brief(vault, "src-a", state_path=tmp_path / "correlation.sqlite3",
                                  evidence_reader=lambda row: {"state": "present", "content": content})
    entry = result["brief"]["contributions"][0]
    assert entry["contribution_available"] is True
    assert entry["excerpt"] == "I will send the revised deck today."
    assert entry["quoted_history_isolated"] is True


def test_contribution_reasons_for_unavailable_and_headers_only_evidence(tmp_path):
    vault = fixture_vault(tmp_path)
    add_chat(vault, "src-a", "msg-a", sent_at="2026-12-01T10:00:00Z")
    state = tmp_path / "correlation.sqlite3"
    missing = refresh_thread_brief(vault, "src-a", state_path=state)
    assert missing["brief"]["contributions"][0]["reason"] == "evidence_unavailable"

    headers_only = refresh_thread_brief(vault, "src-a", state_path=tmp_path / "headers.sqlite3",
                                        evidence_reader=lambda row: {"state": "headers_only"})
    assert headers_only["brief"]["contributions"][0]["reason"] == "evidence_only_headers"

    empty = refresh_thread_brief(vault, "src-a", state_path=tmp_path / "empty.sqlite3",
                                 evidence_reader=lambda row: {"state": "present", "content": "   "})
    assert empty["brief"]["contributions"][0]["reason"] == "evidence_only_headers"