from pathlib import Path

import pytest

import vex.vault.engine as vault_engine
from vex.vault import (
    VaultFailure,
    apply_batch,
    canonical_record_path,
    initialize_vault,
    load_snapshot,
    parse_document,
    render_updated_document,
    validate_snapshot,
)


ORG = b"""---\nschema_version: 1\nid: org-one\ntype: organization\ntitle: Example\nowner_id: user_test\ncreated_at: 2026-01-01T00:00:00Z # retain comment\n---\nBody with **formatting**.\n"""


def test_parse_and_update_keep_body_and_untouched_frontmatter_bytes():
    doc = parse_document("Organizations/human-name.md", ORG)
    rendered = render_updated_document(doc, {"title": "Renamed"})
    assert b"created_at: 2026-01-01T00:00:00Z # retain comment\n" in rendered
    assert rendered.endswith(b"Body with **formatting**.\n")
    assert parse_document(doc.path, rendered).record.title == "Renamed"


def test_crlf_frontmatter_keeps_crlf_after_typed_edit():
    raw = ORG.replace(b"\n", b"\r\n")
    doc = parse_document("Organizations/human-name.md", raw)
    rendered = render_updated_document(doc, {"title": "Renamed"})
    assert b"\n" not in rendered.replace(b"\r\n", b"")
    assert parse_document(doc.path, rendered).record.title == "Renamed"


def test_rejects_duplicate_keys_and_non_markdown_path():
    with pytest.raises(VaultFailure):
        parse_document("Organizations/a.md", b"---\nid: a\nid: b\n---\n")
    with pytest.raises(VaultFailure):
        parse_document("../outside.md", ORG)
    with pytest.raises(VaultFailure):
        parse_document("Organizations/a.md", b"---\na: &x value\nb: *x\n---\n")


def test_snapshot_resolves_graph_and_reports_missing_reference():
    missing = ORG.replace(b"id: org-one", b"id: org-one") + b""
    other = b"""---\nschema_version: 1\nid: acct-one\ntype: account\ntitle: Account\nowner_id: user_test\norganization_id: absent\n---\n"""
    snapshot = validate_snapshot(
        "vault-test", {"Organizations/a.md": missing, "Accounts/b.md": other}
    )
    assert any("does not exist" in issue.message for issue in snapshot.diagnostics)


def test_local_vault_fixture_wraps_f02_records_and_f03_sources():
    root = Path(__file__).parents[1] / "fixtures" / "local_vault"
    files = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*.md")}
    snapshot = validate_snapshot("fixture-vault", files)
    assert snapshot.valid, snapshot.diagnostics
    assert len(snapshot.documents) == 25
    assert sum(doc.source_fields is not None for doc in snapshot.documents.values()) == 7


def test_batch_is_atomic_validates_and_returns_revisions(tmp_path: Path):
    vault = initialize_vault(tmp_path / "vault", "vault-test")
    result = apply_batch(
        vault,
        [
            {
                "operation": "create",
                "frontmatter": {
                    "schema_version": 1,
                    "id": "org-one",
                    "type": "organization",
                    "title": "Example",
                    "owner_id": "user_test",
                },
                "body": "Synthetic.",
            }
        ],
        actor_id="user_test",
        operation_id="op-1",
    )
    path = canonical_record_path("organization", "org-one")
    assert (vault.root / path).is_file()
    assert result.affected_records[0].record_id == "org-one"
    retry = apply_batch(
        vault,
        [
            {
                "operation": "create",
                "frontmatter": {
                    "schema_version": 1,
                    "id": "org-one",
                    "type": "organization",
                    "title": "Example",
                    "owner_id": "user_test",
                },
                "body": "Synthetic.",
            }
        ],
        actor_id="user_test",
        operation_id="op-1",
    )
    assert retry == result
    with pytest.raises(VaultFailure, match="different intent"):
        apply_batch(
            vault,
            [
                {
                    "operation": "create",
                    "frontmatter": {
                        "schema_version": 1,
                        "id": "org-two",
                        "type": "organization",
                        "title": "Other",
                        "owner_id": "user_test",
                    },
                    "body": "Synthetic.",
                }
            ],
            actor_id="user_test",
            operation_id="op-1",
        )
    with pytest.raises(VaultFailure):
        apply_batch(
            vault,
            [
                {
                    "operation": "create",
                    "frontmatter": {
                        "schema_version": 1,
                        "id": "acct-one",
                        "type": "account",
                        "title": "Bad",
                        "owner_id": "user_test",
                        "organization_id": "missing",
                    },
                    "body": "",
                }
            ],
            actor_id="user_test",
            operation_id="op-2",
        )
    assert len(list((vault.root / "Accounts").glob("*.md"))) == 0


def test_typed_update_checks_revision_and_preserves_body(tmp_path: Path):
    vault = initialize_vault(tmp_path / "vault", "vault-test")
    apply_batch(
        vault,
        [
            {
                "operation": "create",
                "frontmatter": {
                    "schema_version": 1,
                    "id": "org-one",
                    "type": "organization",
                    "title": "Example",
                    "owner_id": "user_test",
                },
                "body": "Human-authored paragraph.\n",
            }
        ],
        actor_id="user_test",
        operation_id="create-org",
    )
    doc = load_snapshot(vault).documents["org-one"]
    changed = apply_batch(
        vault,
        [
            {
                "operation": "update",
                "record_id": doc.id,
                "expected_revision": doc.revision,
                "field_changes": {"title": "Renamed"},
            }
        ],
        actor_id="user_test",
        operation_id="rename-org",
    )
    updated = load_snapshot(vault).documents["org-one"]
    assert updated.record.title == "Renamed"
    assert updated.body == "Human-authored paragraph.\n"
    assert updated.revision == changed.affected_records[0].revision
    with pytest.raises(VaultFailure, match="stale revision"):
        apply_batch(
            vault,
            [
                {
                    "operation": "update",
                    "record_id": doc.id,
                    "expected_revision": doc.revision,
                    "field_changes": {"title": "Stale"},
                }
            ],
            actor_id="user_test",
            operation_id="stale-rename",
        )


def test_initialize_refuses_nonempty_directory(tmp_path: Path):
    root = tmp_path / "not-empty"
    root.mkdir()
    (root / "notes.md").write_text("existing")
    with pytest.raises(VaultFailure):
        initialize_vault(root, "vault-test")


def test_snapshot_completes_journal_after_interrupted_batch(tmp_path: Path, monkeypatch):
    vault = initialize_vault(tmp_path / "vault", "vault-test")
    install = vault_engine._install_ops
    interrupted = False

    def fail_after_first_replacement(target, operations):
        nonlocal interrupted
        if not interrupted:
            interrupted = True
            first_path = next(iter(operations))
            install(target, {first_path: operations[first_path]})
            raise OSError("simulated process interruption")
        install(target, operations)

    monkeypatch.setattr(vault_engine, "_install_ops", fail_after_first_replacement)
    with pytest.raises(OSError, match="interruption"):
        apply_batch(
            vault,
            [
                {
                    "operation": "create",
                    "frontmatter": {
                        "schema_version": 1,
                        "id": "org-recovered",
                        "type": "organization",
                        "title": "Recovered",
                        "owner_id": "user_test",
                    },
                    "body": "",
                }
            ],
            actor_id="user_test",
            operation_id="recover-op",
        )
    monkeypatch.setattr(vault_engine, "_install_ops", install)
    snapshot = load_snapshot(vault)
    assert snapshot.valid
    assert "org-recovered" in snapshot.documents
    assert not list((vault.root / ".git" / "vex-journal").glob("*.json"))
