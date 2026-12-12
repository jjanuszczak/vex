from __future__ import annotations

import shutil
import hashlib
import json
from pathlib import Path

from vex.correlation import build_message_context, correlate_meeting, record_reviewed_link
from vex.intake import accepted_sources
from vex.vault import Vault

ROOT = Path(__file__).parents[2]


def fixture_vault(tmp_path: Path):
    root = tmp_path / "vault"
    shutil.copytree(ROOT / "tests/fixtures/local_vault", root)
    return Vault(root, "fixture-vault")


def test_meeting_lineage_groups_calendar_meet_and_granola(tmp_path: Path):
    vault = fixture_vault(tmp_path)
    result = correlate_meeting(vault, "src-meet-diligence", state_path=tmp_path / "intake.sqlite3")
    assert result["status"] == "exact"
    assert {"src-calendar-diligence", "src-granola-diligence", "src-meet-diligence"} <= set(result["source_ids"])
    assert len([u for u in result["evidence_units"] if u["unit_id"] == "drive:drive_file_045"]) == 1
    assert set(next(u for u in result["evidence_units"] if u["unit_id"] == "drive:drive_file_045")["source_ids"]) == {"src-meet-diligence", "src-drive-product-sheet"}


def test_reviewed_link_is_revision_checked_and_idempotent(tmp_path: Path):
    vault = fixture_vault(tmp_path)
    state = tmp_path / "intake.sqlite3"
    rows = accepted_sources(vault, state_path=state)
    row = next(r for r in rows if r["artifact_id"] == "src-meet-diligence")
    rev = "sha256:" + hashlib.sha256(json.dumps([[row["artifact_id"], row["revision"]]], separators=(",", ":")).encode()).hexdigest()
    candidate = {"source_ids": ["src-meet-diligence"], "target_id": "act-intro-call", "reason": "operator confirmed"}
    assert record_reviewed_link(vault, candidate, rev, "user_fixture", state_path=state)["status"] == "recorded"
    assert record_reviewed_link(vault, candidate, "sha256:stale", "user_fixture", state_path=state)["status"] == "stale"


def test_unknown_message_is_not_a_vault_source(tmp_path: Path):
    vault = fixture_vault(tmp_path)
    try:
        build_message_context(vault, "missing", state_path=tmp_path / "intake.sqlite3")
    except KeyError as exc:
        assert exc.args == ("missing",)
    else:
        raise AssertionError("missing source should be rejected")


def message(artifact: str, object_id: str, *, native: str | None = None, parent: str | None = None, conversation: str = "room"):
    return {
        "artifact_id": artifact,
        "revision": "sha256:" + artifact,
        "fields": {
            "source_kind": "chat_message",
            "origin": {"provider": "google_chat", "connection_id": "conn_chat", "object_kind": "message", "object_id": object_id},
            "details": {"conversation_ref": conversation, "sent_at": "2026-12-01T10:00:00Z", "thread_ref": native, "reply_to_ref": parent},
        },
    }


def test_reply_chain_walks_back_to_root_and_flags_cycles():
    from vex.correlation.service import _group

    root = message("src-root", "root")
    middle = message("src-middle", "middle", parent="root")
    leaf = message("src-leaf", "leaf", parent="middle")
    group_id, rows, reasons = _group([leaf, root, middle], leaf, "vault")
    assert {row["artifact_id"] for row in rows} == {"src-root", "src-middle", "src-leaf"}
    assert group_id == _group([root, middle, leaf], root, "vault")[0]
    assert reasons == []

    a = message("src-a", "a", parent="b")
    b = message("src-b", "b", parent="a")
    _, _, reasons = _group([a, b], a, "vault")
    assert "reply_cycle" in reasons


def test_chat_threads_in_one_space_stay_separate_and_cross_thread_link_flags():
    from vex.correlation.service import _group

    alpha = message("src-alpha", "alpha", native="thread-alpha")
    beta = message("src-beta", "beta", native="thread-beta")
    cross = message("src-cross", "cross", native="thread-beta", parent="alpha")
    alpha_id, alpha_rows, _ = _group([alpha, beta, cross], alpha, "vault")
    beta_id, beta_rows, reasons = _group([alpha, beta, cross], beta, "vault")
    assert alpha_id != beta_id
    assert {row["artifact_id"] for row in alpha_rows} == {"src-alpha"}
    assert {row["artifact_id"] for row in beta_rows} == {"src-beta", "src-cross"}
    assert any(reason.startswith("cross_thread_link:") for reason in reasons)
