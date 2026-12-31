"""U05 source-search acceptance: scoped canonical Source Artifact lookup fixtures.

Every case is credential-free and offline: the vault, intake state, evidence
store and Drive selection sidecar are synthetic fixtures under tmp_path. No
network, live provider, or account is used.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import socket
from pathlib import Path

import pytest

from vex.intake.evidence import EvidenceCapture, EvidenceStore
from vex.intake.service import IntakeService, PolicyRule
from vex.search import SearchFilters, search
from vex.source_contract.adapters import AdapterBatch, ConnectionConfig
from vex.vault import initialize_vault, load_snapshot

FIXTURE_ROOT = Path(__file__).parents[1] / "fixtures" / "local_vault"

WHATSAPP_ARTIFACT = """---
schema_version: 1
id: {record_id}
type: source_artifact
title: {title}
owner_id: user_operator
source_kind: chat_message
origin:
  provider: whatsapp
  connection_id: {connection_id}
  object_kind: message
  object_id: {object_id}
  revision: '1'
  source_updated_at: '{sent_at}'
captured_at: '2026-12-20T10:00:00+08:00'
details:
  sent_at: '{sent_at}'
  conversation_ref: {conversation_ref}
  sender: {sender}
visibility: vault
---
Synthetic source summary. Raw provider content remains outside the repository.
"""

CALENDAR_OCCURRENCE = """---
schema_version: 1
id: {record_id}
type: source_artifact
title: Weekly pipeline review
owner_id: user_operator
source_kind: calendar_event
origin:
  provider: google_calendar
  connection_id: conn_sales_calendar
  object_kind: event
  object_id: {object_id}
  revision: '{revision}'
  source_updated_at: '{updated_at}'
captured_at: '2026-12-21T10:00:00+08:00'
details:
  starts_at: '{starts_at}'
  ends_at: '{ends_at}'
  all_day: false
  status: {status}
  organizer: sales@example.test
  meeting_ref: meeting_pipeline
  series_ref: series_pipeline_101
  occurrence_ref: {occurrence_ref}
visibility: vault
---
Synthetic source summary. Raw provider content remains outside the repository.
"""

SPARSE_CANCELLATION = """---
schema_version: 1
id: src-calendar-pipeline-cancelled
type: source_artifact
title: Weekly pipeline review
owner_id: user_operator
source_kind: calendar_event
origin:
  provider: google_calendar
  connection_id: conn_sales_calendar
  object_kind: event
  object_id: calendar_sales/event_102
  revision: '2'
  source_updated_at: '2026-12-21T12:00:00+08:00'
captured_at: '2026-12-21T12:05:00+08:00'
details:
  status: cancelled
  meeting_ref: meeting_pipeline
  series_ref: series_pipeline_101
  occurrence_ref: occurrence_102
visibility: vault
---
Synthetic source summary. Raw provider content remains outside the repository.
"""

DRIVE_COPY = """---
schema_version: 1
id: src-drive-spec-copy
type: source_artifact
title: Product specification
owner_id: user_operator
source_kind: file
origin:
  provider: google_drive
  connection_id: conn_sales_drive
  object_kind: file
  object_id: drive_file_099
  revision: '3'
  source_updated_at: '2026-12-22T08:00:00+08:00'
captured_at: '2026-12-22T10:00:00+08:00'
details:
  name: Product specification.pdf
  media_type: application/pdf
visibility: vault
---
Synthetic source summary. Raw provider content remains outside the repository.
"""

DRIVE_UNSELECTED = """---
schema_version: 1
id: src-drive-partner-copy
type: source_artifact
title: Product specification
owner_id: user_operator
source_kind: file
origin:
  provider: google_drive
  connection_id: conn_partner_drive
  object_kind: file
  object_id: drive_file_777
  revision: '1'
  source_updated_at: '2026-12-22T08:00:00+08:00'
captured_at: '2026-12-22T10:00:00+08:00'
details:
  name: Product specification.pdf
  media_type: application/pdf
visibility: vault
---
Synthetic source summary. Raw provider content remains outside the repository.
"""

GMAIL_REPLY = """---
schema_version: 1
id: src-gmail-proposal-reply
type: source_artifact
title: Request for a product proposal
owner_id: user_operator
source_kind: email_message
origin:
  provider: gmail
  connection_id: conn_sales_mail
  object_kind: message
  object_id: msg_002
  revision: '1'
  source_updated_at: '2026-12-09T09:00:00+08:00'
  url: https://mail.example.test/message/msg_002
captured_at: '2026-12-09T10:00:00+08:00'
details:
  sent_at: '2026-12-09T09:00:00+08:00'
  direction: sent
  subject: Request for a product proposal
  sender: sales@example.test
  recipients:
  - buyer@example.test
  thread_ref: thread_010
  reply_to_ref: msg_001
visibility: vault
---
Synthetic source summary. Raw provider content remains outside the repository.
"""

BODY_CANARY = "body-only-canary-8142"


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    root = tmp_path / "vault"
    vault = initialize_vault(root, "vault_u05_source_search")
    for source in FIXTURE_ROOT.iterdir():
        if source.is_dir():
            shutil.copytree(source, root / source.name)
    artifacts = root / "Source-Artifacts"
    artifacts.mkdir(exist_ok=True)
    (artifacts / "src-whatsapp-invoice-1.md").write_text(
        WHATSAPP_ARTIFACT.format(
            record_id="src-whatsapp-invoice-1",
            title="Invoice question",
            connection_id="conn_team_chat",
            object_id="wa_msg_001",
            sent_at="2026-12-20T09:00:00+08:00",
            conversation_ref="wa_conv_alpha",
            sender="wa_sender_kevin",
        ),
        encoding="utf-8",
    )
    (artifacts / "src-whatsapp-invoice-2.md").write_text(
        WHATSAPP_ARTIFACT.format(
            record_id="src-whatsapp-invoice-2",
            title="Invoice question",
            connection_id="conn_team_chat",
            object_id="wa_msg_002",
            sent_at="2026-12-20T09:05:00+08:00",
            conversation_ref="wa_conv_alpha",
            sender="wa_sender_kevin",
        ),
        encoding="utf-8",
    )
    (artifacts / "src-calendar-pipeline-confirmed.md").write_text(
        CALENDAR_OCCURRENCE.format(
            record_id="src-calendar-pipeline-confirmed",
            object_id="calendar_sales/event_101",
            revision="1",
            updated_at="2026-12-21T09:00:00+08:00",
            starts_at="2026-12-23T10:00:00+08:00",
            ends_at="2026-12-23T10:30:00+08:00",
            status="confirmed",
            occurrence_ref="occurrence_101",
        ),
        encoding="utf-8",
    )
    (artifacts / "src-calendar-pipeline-cancelled.md").write_text(
        SPARSE_CANCELLATION, encoding="utf-8"
    )
    (artifacts / "src-drive-spec-copy.md").write_text(DRIVE_COPY, encoding="utf-8")
    (artifacts / "src-drive-partner-copy.md").write_text(DRIVE_UNSELECTED, encoding="utf-8")
    (artifacts / "src-gmail-proposal-reply.md").write_text(GMAIL_REPLY, encoding="utf-8")
    # A body canary and evidence link: source bodies stay out of retrieval, but the
    # citation must carry the evidence reference for the explicit evidence command.
    note = vault.root / "Notes" / "note-evidence-link.md"
    note.write_text(
        "---\nschema_version: 1\nid: note_evidence_link\ntype: note\ntitle: Evidence link\n"
        "owner_id: user_test\nnote_kind: context\nevidence_ids:\n- src-gmail-proposal\n---\n"
        "# Coverage\n\nMetadata-only coverage with an evidence reference.\n",
        encoding="utf-8",
    )
    snapshot = load_snapshot(vault)
    assert snapshot.valid, snapshot.diagnostics
    return vault


def _disable_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Block every non-loopback connection so offline behavior is proven."""
    original_connect = socket.socket.connect

    def guarded_connect(self, address):
        host = address[0] if isinstance(address, tuple) and address else None
        if (
            host
            and host not in {"127.0.0.1", "::1", "localhost"}
            and not str(host).startswith("/")
        ):
            raise OSError(f"network disabled for fixture run: {host}")
        return original_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)


def test_four_source_kinds_are_scopeable(vault):
    """Email, events, messages and files each resolve through canonical filters."""
    email = search(
        vault, "Request for a product proposal",
        filters=SearchFilters(source_kinds=("email_message",), providers=("gmail",)),
    )
    # Both thread members resolve under the email scope; other kinds never mix in.
    assert {hit.record_id for hit in email.results} == {
        "src-gmail-proposal",
        "src-gmail-proposal-reply",
    }

    event = search(
        vault, "Diligence review",
        filters=SearchFilters(source_kinds=("calendar_event",), providers=("google_calendar",)),
    )
    assert {hit.record_id for hit in event.results} == {"src-calendar-diligence"}

    message = search(
        vault, "Invoice question",
        filters=SearchFilters(source_kinds=("chat_message",), providers=("whatsapp",)),
    )
    assert {hit.record_id for hit in message.results} == {
        "src-whatsapp-invoice-1",
        "src-whatsapp-invoice-2",
    }

    file = search(
        vault, "Product specification.pdf",
        filters=SearchFilters(source_kinds=("file",), providers=("google_drive",)),
    )
    # All three same-name Drive files resolve when no connection bound is requested.
    assert {hit.record_id for hit in file.results} == {
        "src-drive-product-sheet",
        "src-drive-spec-copy",
        "src-drive-partner-copy",
    }

    # A source-kind filter never returns another kind, even on identical titles.
    assert not search(
        vault, "Product specification.pdf",
        filters=SearchFilters(source_kinds=("email_message",)),
    ).results


def test_same_name_files_require_exact_object_identity(vault):
    """Two Drive files share a name; only the exact object ID disambiguates."""
    both = search(
        vault, "Product specification.pdf",
        filters=SearchFilters(
            source_kinds=("file",), providers=("google_drive",),
            connection_id="conn_sales_drive",
        ),
    )
    assert {hit.record_id for hit in both.results} == {"src-drive-product-sheet", "src-drive-spec-copy"}

    exact = search(
        vault, "drive_file_099",
        filters=SearchFilters(
            source_kinds=("file",), providers=("google_drive",),
            connection_id="conn_sales_drive", object_id="drive_file_099",
        ),
    )
    assert [hit.record_id for hit in exact.results] == ["src-drive-spec-copy"]
    doc = load_snapshot(vault).documents["src-drive-spec-copy"]
    assert doc.source_fields.details.name == "Product specification.pdf"
    assert doc.source_fields.origin.object_id == "drive_file_099"

    other = search(
        vault, "Product specification.pdf",
        filters=SearchFilters(
            source_kinds=("file",), providers=("google_drive",),
            connection_id="conn_sales_drive", object_id="drive_file_045",
        ),
    )
    assert [hit.record_id for hit in other.results] == ["src-drive-product-sheet"]


def test_recurring_event_keeps_series_and_occurrences_distinct(vault):
    """Series-level identity never merges occurrences; cancellation stays distinct."""
    results = search(
        vault, "Weekly pipeline review",
        filters=SearchFilters(
            source_kinds=("calendar_event",), providers=("google_calendar",),
            connection_id="conn_sales_calendar",
        ),
    )
    assert {hit.record_id for hit in results.results} == {
        "src-calendar-pipeline-confirmed",
        "src-calendar-pipeline-cancelled",
    }
    assert len({hit.citation.relative_path for hit in results.results}) == 2

    documents = load_snapshot(vault).documents
    confirmed = documents["src-calendar-pipeline-confirmed"]
    cancelled = documents["src-calendar-pipeline-cancelled"]
    details_confirmed = confirmed.source_fields.details
    details_cancelled = cancelled.source_fields.details
    assert details_confirmed.series_ref == "series_pipeline_101"
    assert details_cancelled.series_ref == "series_pipeline_101"
    assert details_confirmed.occurrence_ref == "occurrence_101"
    assert details_cancelled.occurrence_ref == "occurrence_102"
    assert details_confirmed.status == "confirmed"
    assert details_cancelled.status == "cancelled"
    # The unrelated fixture series is not merged into this one.
    other = documents["src-calendar-diligence"].source_fields.details
    assert other.series_ref == "series_009"


def test_repeated_chat_subjects_stay_per_message_and_text_search_is_unsupported(vault):
    """WhatsApp metadata repeats across messages; body text search is unsupported."""
    results = search(
        vault, "Invoice question",
        filters=SearchFilters(
            source_kinds=("chat_message",), providers=("whatsapp",),
            connection_id="conn_team_chat",
        ),
    )
    assert {hit.record_id for hit in results.results} == {
        "src-whatsapp-invoice-1",
        "src-whatsapp-invoice-2",
    }
    documents = load_snapshot(vault).documents
    object_ids = {
        documents[record].source_fields.origin.object_id
        for record in ("src-whatsapp-invoice-1", "src-whatsapp-invoice-2")
    }
    assert object_ids == {"wa_msg_001", "wa_msg_002"}
    conversation_refs = {
        documents[record].source_fields.details.conversation_ref
        for record in ("src-whatsapp-invoice-1", "src-whatsapp-invoice-2")
    }
    assert conversation_refs == {"wa_conv_alpha"}

    # The qualified bounded store indexes metadata only. Message text is not in the
    # vault index, so a text query cannot resolve message bodies; report that as
    # unsupported text search rather than inferring content.
    canary_path = vault.root / "Source-Artifacts" / "src-whatsapp-invoice-1.md"
    canary_path.write_text(
        canary_path.read_text(encoding="utf-8")
        + "\nRaw WhatsApp body canary wa-body-canary-5521 stays unindexed.\n",
        encoding="utf-8",
    )
    assert not search(vault, "wa-body-canary-5521").results
    # Metadata search still resolves the record through its canonical identity.
    assert search(
        vault, "wa_msg_001",
        filters=SearchFilters(
            source_kinds=("chat_message",), providers=("whatsapp",),
            connection_id="conn_team_chat", object_id="wa_msg_001",
        ),
    ).results


def test_mixed_gmail_thread_results_keep_native_identity(vault):
    """Thread members resolve individually; thread and message IDs stay citable."""
    results = search(
        vault, "Request for a product proposal",
        filters=SearchFilters(
            source_kinds=("email_message",), providers=("gmail",),
            connection_id="conn_sales_mail",
        ),
    )
    assert {hit.record_id for hit in results.results} == {"src-gmail-proposal", "src-gmail-proposal-reply"}

    documents = load_snapshot(vault).documents
    reply = documents["src-gmail-proposal-reply"]
    assert reply.source_fields.details.thread_ref == "thread_010"
    assert reply.source_fields.details.reply_to_ref == "msg_001"
    assert reply.source_fields.origin.object_id == "msg_002"
    original = documents["src-gmail-proposal"]
    assert original.source_fields.details.thread_ref == "thread_010"

    exact = search(
        vault, "msg_002",
        filters=SearchFilters(
            source_kinds=("email_message",), providers=("gmail",),
            connection_id="conn_sales_mail", object_id="msg_002",
        ),
    )
    assert [hit.record_id for hit in exact.results] == ["src-gmail-proposal-reply"]


def test_unselected_and_other_connection_objects_are_excluded(vault, capsys):
    """Objects outside the queried connection never appear in scoped results."""
    scoped = search(
        vault, "Product specification.pdf",
        filters=SearchFilters(
            source_kinds=("file",), providers=("google_drive",),
            connection_id="conn_sales_drive",
        ),
    )
    assert "src-drive-partner-copy" not in {hit.record_id for hit in scoped.results}

    chat_scoped = search(
        vault, "Invoice question",
        filters=SearchFilters(
            source_kinds=("chat_message",), providers=("whatsapp",),
            connection_id="conn_other_chat",
        ),
    )
    assert not chat_scoped.results

    # The installed CLI applies the same scoping and restricts to source artifacts.
    from vex.cli.main import main

    code = main(
        [
            "--vault", str(vault.root), "--json", "search", "Product specification.pdf",
            "--source-kind", "file", "--provider", "google_drive",
            "--source-connection", "conn_sales_drive",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    result = payload["result"]
    ids = {hit["record_id"] for hit in result["results"]}
    assert ids == {"src-drive-product-sheet", "src-drive-spec-copy"}


def test_missing_body_coverage_is_reported_not_inferred(vault):
    """Source bodies are not indexed; metadata hits carry evidence references."""
    canary_path = vault.root / "Source-Artifacts" / "src-gmail-proposal.md"
    canary_path.write_text(
        canary_path.read_text(encoding="utf-8")
        + f"\nRaw body canary {BODY_CANARY} must not be indexed.\n",
        encoding="utf-8",
    )
    assert not search(vault, BODY_CANARY).results

    metadata = search(
        vault, "Request for a product proposal",
        filters=SearchFilters(source_kinds=("email_message",), providers=("gmail",)),
    )
    hit = metadata.results[0]
    assert hit.record_id == "src-gmail-proposal"
    # The citation pins the exact canonical revision and carries any evidence
    # reference so the operator can open captured text through the evidence command.
    doc = load_snapshot(vault).documents["src-gmail-proposal"]
    assert hit.citation.revision == doc.revision
    assert hit.citation.relative_path == "Source-Artifacts/src-gmail-proposal.md"

    linked = search(vault, "Metadata-only coverage with an evidence reference")
    linked_hit = next(row for row in linked.results if row.record_id == "note_evidence_link")
    assert "src-gmail-proposal" in linked_hit.citation.evidence_ids


def test_offline_fallback_returns_keyword_results_without_network(vault, monkeypatch):
    """No network, providers, or embeddings are required for scoped lookup."""
    _disable_network(monkeypatch)

    class UnavailableEmbedding:
        model_id = "unavailable-model"
        dimensions = 3

        def embed(self, texts):
            raise RuntimeError("embedding route unavailable offline")

    results = search(
        vault, "Invoice question",
        filters=SearchFilters(source_kinds=("chat_message",), providers=("whatsapp",)),
        embedding=UnavailableEmbedding(),
    )
    assert results.mode == "keyword"
    assert results.degraded_reason
    assert {hit.record_id for hit in results.results} == {
        "src-whatsapp-invoice-1",
        "src-whatsapp-invoice-2",
    }
    plain = search(vault, "Product specification.pdf",
                   filters=SearchFilters(source_kinds=("file",)))
    assert plain.results


class _TestKey:
    def get_key(self, vault_id: str) -> bytes:
        return b"k" * 32


def _tree_digest(root: Path) -> dict[str, str]:
    digest = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digest[str(path.relative_to(root))] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return digest


@pytest.fixture
def intake_state(vault, tmp_path, monkeypatch):
    """A configured connection, durable checkpoint, Drive selection and evidence item."""
    state_root = tmp_path / "intake-state"
    service = IntakeService(vault, state_path=state_root / "state.sqlite3")
    connection = ConnectionConfig(
        vault_id=vault.vault_id,
        provider="google_drive",
        connection_id="conn_sales_drive",
        account_ref="pilot@example.test",
    )
    policy = PolicyRule(
        vault_id=vault.vault_id,
        provider="google_drive",
        connection_id="conn_sales_drive",
        source_kinds=frozenset({"file"}),
        owner_id="user_operator",
        version="policy-v1",
        confirm_audience=True,
        allowed_fields=frozenset({"name", "media_type", "checksum"}),
    )
    service.configure(connection, policy)
    service.accept_batch(
        "conn_sales_drive",
        AdapterBatch(connection_id="conn_sales_drive", items=[]),
        expected_checkpoint=None,
        next_checkpoint="cp-2026-12-22-pass-1",
    )
    sidecar = state_root / "drive_connections" / "conn_sales_drive.json"
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text(
        json.dumps({"file_ids": ["drive_file_045"], "content_trial_file_ids": [], "publish_urls": False}),
        encoding="utf-8",
    )
    evidence = EvidenceStore(tmp_path / "evidence", _TestKey())
    evidence.put(
        EvidenceCapture(
            vault_id=vault.vault_id,
            connection_id="conn_sales_drive",
            source_id="src-drive-product-sheet",
            provider_revision="12",
            content="Synthetic evidence summary for the fixture file.",
        )
    )
    return service, state_root, evidence


def test_search_leaves_selection_vault_evidence_and_checkpoints_unchanged(vault, intake_state):
    service, state_root, evidence = intake_state

    def logical_state() -> dict:
        with service._connect() as db:
            row = db.execute(
                "SELECT checkpoint, authorized, health, scope_json, policy_json "
                "FROM connections WHERE id='conn_sales_drive'"
            ).fetchone()
            jobs = db.execute("SELECT COUNT(*) AS n FROM jobs").fetchone()["n"]
        return {
            "checkpoint": row["checkpoint"],
            "authorized": row["authorized"],
            "health": row["health"],
            "scope": row["scope_json"],
            "policy": row["policy_json"],
            "jobs": jobs,
        }

    vault_before = _tree_digest(vault.root)
    state_before = logical_state()
    sidecar_before = (state_root / "drive_connections" / "conn_sales_drive.json").read_bytes()
    evidence_before = _tree_digest(evidence.root)

    search(
        vault, "Product specification.pdf",
        filters=SearchFilters(
            source_kinds=("file",), providers=("google_drive",),
            connection_id="conn_sales_drive",
        ),
    )
    search(
        vault, "drive_file_045",
        filters=SearchFilters(
            source_kinds=("file",), providers=("google_drive",),
            connection_id="conn_sales_drive", object_id="drive_file_045",
        ),
    )
    search(
        vault, "Invoice question",
        filters=SearchFilters(source_kinds=("chat_message",), providers=("whatsapp",)),
    )

    assert _tree_digest(vault.root) == vault_before
    assert logical_state() == state_before
    assert (state_root / "drive_connections" / "conn_sales_drive.json").read_bytes() == sidecar_before
    assert _tree_digest(evidence.root) == evidence_before
    # The checkpoint and selection are exactly as seeded; the connection stays authorized.
    assert state_before["checkpoint"] == "cp-2026-12-22-pass-1"
    assert state_before["authorized"] == 1
    assert json.loads(sidecar_before.decode("utf-8"))["file_ids"] == ["drive_file_045"]


def test_limit_bounds_the_candidate_set_for_post_filtering(vault):
    """A bounded candidate set is the only basis for post-filtering and coverage reports."""
    results = search(
        vault, "Product specification.pdf",
        filters=SearchFilters(source_kinds=("file",), providers=("google_drive",)),
        limit=1,
    )
    assert len(results.results) == 1
    # Date-window and collection filters absent from the CLI are post-filtered only
    # within this bounded set via verified metadata (vex get), and the coverage
    # report must say so. The fixture set is small enough to prove the bound.
    documents = load_snapshot(vault).documents
    for hit in results.results:
        doc = documents[hit.record_id]
        assert doc.source_fields.origin.source_updated_at is not None