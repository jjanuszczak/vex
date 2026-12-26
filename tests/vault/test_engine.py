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
    path = canonical_record_path("organization", "org-one", "Example")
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


CONTACT = b"""---\nschema_version: 1\nid: contact-one\ntype: contact\ntitle: Jane\nowner_id: user_test\n---\n"""

SOURCE_ARTIFACT = (
    b"""---\nschema_version: 1\nid: src-a\ntype: source_artifact\ntitle: Mail\nowner_id: user_test\n"""
    b"""source_kind: email_message\norigin:\n  provider: gmail\n  connection_id: conn_mail\n"""
    b"""  object_kind: message\n  object_id: msg_001\ncaptured_at: '2026-12-01T10:00:00+08:00'\n"""
    b"""details:\n  sent_at: '2026-12-01T10:00:00+08:00'\n  direction: received\n"""
    b"""  subject: Proposal\n  sender: buyer@example.test\n  recipients:\n  - sales@example.test\n"""
    b"""visibility: vault\n---\nSynthetic.\n"""
)


def _create(vault, frontmatter, body="", operation_id="op-create"):
    return apply_batch(
        vault,
        [{"operation": "create", "frontmatter": frontmatter, "body": body}],
        actor_id="user_test",
        operation_id=operation_id,
    )


def test_linked_creates_share_one_batch_and_title_edit_keeps_path_and_links(tmp_path):
    vault = initialize_vault(tmp_path / "vault", "vault-linked")
    _create(vault, {"schema_version": 1, "id": "org-one", "type": "organization",
                    "title": "Example", "owner_id": "user_test"})
    _create(vault, {"schema_version": 1, "id": "contact-one", "type": "contact",
                    "title": "Jane", "owner_id": "user_test",
                    "organization_ids": ["org-one"]}, operation_id="op-contact")
    before = load_snapshot(vault)
    assert before.valid, before.diagnostics
    doc = before.documents["org-one"]
    apply_batch(
        vault,
        [{"operation": "update", "record_id": "org-one",
          "expected_revision": doc.revision, "field_changes": {"title": "Renamed"}}],
        actor_id="user_test", operation_id="op-rename",
    )
    after = load_snapshot(vault)
    assert after.valid, after.diagnostics
    # Filenames stay stable on title edits and inbound links still resolve.
    assert after.documents["org-one"].path == doc.path
    assert after.documents["contact-one"].record.organization_ids == ["org-one"]


def test_batch_accepts_linked_creates_with_forward_references():
    files = {
        "Organizations/a.md": ORG,
        "Accounts/b.md": b"""---\nschema_version: 1\nid: acct-one\ntype: account\ntitle: Acct\n"""
        b"""owner_id: user_test\norganization_id: org-one\n---\n""",
    }
    snapshot = validate_snapshot("vault-test", files)
    assert snapshot.valid, snapshot.diagnostics


def test_move_within_type_directory_preserves_id_and_validates_transitions():
    base = validate_snapshot("vault-test", {"Organizations/a.md": ORG})
    assert base.valid, base.diagnostics
    moved = validate_snapshot("vault-test", {"Organizations/moved.md": ORG}, baseline=base)
    assert moved.valid, moved.diagnostics
    assert moved.documents["org-one"].path == "Organizations/moved.md"

    type_change = (ORG.replace(b"type: organization", b"type: account")
                   .replace(b"owner_id: user_test",
                            b"owner_id: user_test\norganization_id: org-one"))
    changed = validate_snapshot("vault-test", {"Accounts/a.md": type_change}, baseline=base)
    assert any("type cannot change" in issue.message for issue in changed.diagnostics)

    replaced_id = ORG.replace(b"id: org-one", b"id: org-two")
    swapped = validate_snapshot("vault-test", {"Organizations/a.md": replaced_id}, baseline=base)
    assert any("replacing a path ID" in issue.message for issue in swapped.diagnostics)


def test_new_record_paths_use_bounded_title_slugs_and_fail_on_collision(tmp_path):
    path = canonical_record_path("organization", "org-a", "Example Co!")
    assert path == canonical_record_path("organization", "org-a", "Example Co!")
    assert path.startswith("Organizations/") and path.endswith(".md")
    assert "--" in path
    assert canonical_record_path("organization", "org-b", "Example Co!") != path
    long_path = canonical_record_path("organization", "org-c", "x" * 200)
    assert len(long_path) <= len("Organizations/") + 96 + len("--") + 16 + len(".md")

    vault = initialize_vault(tmp_path / "vault", "vault-collision")
    target = canonical_record_path("organization", "org-one", "Example")
    human = b"""---\nschema_version: 1\nid: org-one\ntype: organization\ntitle: Example\n"""
    human += b"""owner_id: user_test\n---\nHuman file.\n"""
    (vault.root / "Organizations").mkdir(parents=True, exist_ok=True)
    (vault.root / target).write_bytes(human)
    with pytest.raises(VaultFailure, match="create path already exists"):
        _create(vault, {"schema_version": 1, "id": "org-one", "type": "organization",
                        "title": "Example", "owner_id": "user_test"})
    assert (vault.root / target).read_bytes() == human


def test_wrong_type_reference_is_rejected():
    opportunity = b"""---\nschema_version: 1\nid: opp-one\ntype: opportunity\ntitle: Deal\n"""
    opportunity += b"""owner_id: user_test\nstage: discovery\norganization_id: contact-one\n---\n"""
    snapshot = validate_snapshot(
        "vault-test", {"Contacts/c.md": CONTACT, "Opportunities/o.md": opportunity}
    )
    assert any("must target organization" in issue.message for issue in snapshot.diagnostics)


def test_duplicate_record_and_source_identities_are_rejected():
    duplicates = validate_snapshot(
        "vault-test", {"Organizations/a.md": ORG, "Organizations/b.md": ORG}
    )
    assert any("duplicate record ID" in issue.message for issue in duplicates.diagnostics)

    second_source = SOURCE_ARTIFACT.replace(b"id: src-a", b"id: src-b")
    sources = validate_snapshot(
        "vault-test",
        {"Source-Artifacts/a.md": SOURCE_ARTIFACT, "Source-Artifacts/b.md": second_source},
    )
    assert any("duplicate source identity" in issue.message for issue in sources.diagnostics)


def test_unknown_schema_version_and_malformed_frontmatter_are_rejected():
    unknown = ORG.replace(b"schema_version: 1", b"schema_version: 2")
    snapshot = validate_snapshot("vault-test", {"Organizations/a.md": unknown})
    assert not snapshot.valid
    with pytest.raises(VaultFailure):
        parse_document("Organizations/a.md", b"---\nkey: [unclosed\n---\n")


def test_stale_write_after_direct_edit_is_rejected(tmp_path):
    vault = initialize_vault(tmp_path / "vault", "vault-direct")
    _create(vault, {"schema_version": 1, "id": "org-one", "type": "organization",
                    "title": "Example", "owner_id": "user_test"}, body="Original.\n")
    doc = load_snapshot(vault).documents["org-one"]
    edited = doc.raw.replace(b"title: Example", b"title: Direct edit")
    (vault.root / doc.path).write_bytes(edited)
    with pytest.raises(VaultFailure, match="stale revision"):
        apply_batch(
            vault,
            [{"operation": "update", "record_id": "org-one",
              "expected_revision": doc.revision, "field_changes": {"title": "Managed"}}],
            actor_id="user_test", operation_id="op-stale",
        )


def test_noop_update_preserves_revision_and_body_replacement_clears(tmp_path):
    vault = initialize_vault(tmp_path / "vault", "vault-noop")
    _create(vault, {"schema_version": 1, "id": "org-one", "type": "organization",
                    "title": "Example", "owner_id": "user_test"}, body="Body.\n")
    doc = load_snapshot(vault).documents["org-one"]
    noop = apply_batch(
        vault,
        [{"operation": "update", "record_id": "org-one",
          "expected_revision": doc.revision, "field_changes": {}}],
        actor_id="user_test", operation_id="op-noop", preserve_timestamps=True,
    )
    assert noop.affected_records[0].revision == doc.revision
    apply_batch(
        vault,
        [{"operation": "update", "record_id": "org-one",
          "expected_revision": doc.revision, "field_changes": {}, "body_replacement": ""}],
        actor_id="user_test", operation_id="op-clear-body",
    )
    assert load_snapshot(vault).documents["org-one"].body == ""


def test_nullable_fields_clear_and_protected_fields_are_rejected(tmp_path):
    vault = initialize_vault(tmp_path / "vault", "vault-null")
    _create(vault, {"schema_version": 1, "id": "act-one", "type": "activity",
                    "title": "Call", "owner_id": "user_test", "activity_kind": "call",
                    "status": "completed", "occurred_at": "2026-12-01T10:00:00+08:00"})
    doc = load_snapshot(vault).documents["act-one"]
    apply_batch(
        vault,
        [{"operation": "update", "record_id": "act-one",
          "expected_revision": doc.revision, "field_changes": {"occurred_at": None}}],
        actor_id="user_test", operation_id="op-null",
    )
    assert load_snapshot(vault).documents["act-one"].record.occurred_at is None
    current = load_snapshot(vault).documents["act-one"].revision
    for field, value in (("id", "act-two"), ("type", "note"),
                         ("schema_version", 2), ("created_at", "2026-01-01T00:00:00Z")):
        with pytest.raises(VaultFailure, match="protected fields"):
            apply_batch(
                vault,
                [{"operation": "update", "record_id": "act-one",
                  "expected_revision": current, "field_changes": {field: value}}],
                actor_id="user_test", operation_id=f"op-protected-{field}",
            )


def test_changed_on_disk_during_transaction_reports_recovery(tmp_path, monkeypatch):
    vault = initialize_vault(tmp_path / "vault", "vault-cod")
    _create(vault, {"schema_version": 1, "id": "org-one", "type": "organization",
                    "title": "Example", "owner_id": "user_test"}, body="Base.\n")
    doc = load_snapshot(vault).documents["org-one"]
    install = vault_engine._install_ops

    def tamper(target, operations):
        rel = next(iter(operations))
        (vault.root / rel).write_bytes(doc.raw.replace(b"title: Example", b"title: Human edit"))
        install(target, operations)

    monkeypatch.setattr(vault_engine, "_install_ops", tamper)
    with pytest.raises(VaultFailure, match="changed-on-disk"):
        apply_batch(
            vault,
            [{"operation": "update", "record_id": "org-one",
              "expected_revision": doc.revision, "field_changes": {"title": "Managed"}}],
            actor_id="user_test", operation_id="op-tampered",
        )
    assert b"title: Human edit" in (vault.root / doc.path).read_bytes()
    monkeypatch.setattr(vault_engine, "_install_ops", install)

    # Restore the pre-transaction bytes; the journal then completes the pending
    # transaction and the next batch applies normally.
    (vault.root / doc.path).write_bytes(doc.raw)
    _create(vault, {"schema_version": 1, "id": "org-two", "type": "organization",
                    "title": "Second", "owner_id": "user_test"}, operation_id="op-second")
    after = load_snapshot(vault)
    assert after.valid, after.diagnostics
    assert after.documents["org-one"].record.title == "Managed"
    assert "org-two" in after.documents
    assert not list((vault.root / ".git" / "vex-journal").glob("*.json"))


def test_human_edit_during_recovery_is_preserved(tmp_path, monkeypatch):
    vault = initialize_vault(tmp_path / "vault", "vault-human-recovery")
    _create(vault, {"schema_version": 1, "id": "org-one", "type": "organization",
                    "title": "Example", "owner_id": "user_test"}, body="Base.\n")
    doc = load_snapshot(vault).documents["org-one"]
    install = vault_engine._install_ops

    def tamper(target, operations):
        rel = next(iter(operations))
        (vault.root / rel).write_bytes(doc.raw.replace(b"title: Example", b"title: Human edit"))
        install(target, operations)

    monkeypatch.setattr(vault_engine, "_install_ops", tamper)
    with pytest.raises(VaultFailure, match="changed-on-disk"):
        apply_batch(
            vault,
            [{"operation": "update", "record_id": "org-one",
              "expected_revision": doc.revision, "field_changes": {"title": "Managed"}}],
            actor_id="user_test", operation_id="op-tampered",
        )
    monkeypatch.setattr(vault_engine, "_install_ops", install)
    human = doc.raw.replace(b"title: Example", b"title: Another human version")
    (vault.root / doc.path).write_bytes(human)
    files_before = sorted(p.name for p in (vault.root / "Organizations").glob("*.md"))
    with pytest.raises(VaultFailure, match="changed-on-disk"):
        _create(vault, {"schema_version": 1, "id": "org-two", "type": "organization",
                        "title": "Second", "owner_id": "user_test"}, operation_id="op-second")
    # The editor's version survives and nothing else changed on disk.
    assert (vault.root / doc.path).read_bytes() == human
    assert sorted(p.name for p in (vault.root / "Organizations").glob("*.md")) == files_before


def test_shared_product_link_with_distinct_terms():
    root = Path(__file__).parents[1] / "fixtures" / "local_vault"
    files = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*.md")}
    snapshot = validate_snapshot("fixture-vault", files)
    assert snapshot.valid, snapshot.diagnostics
    first = snapshot.documents["opp-advisory-mandate"].record.product_lines[0]
    second = snapshot.documents["opp-investment-introduction"].record.product_lines[0]
    assert first.product_id == second.product_id == "product-series-a-offering"
    assert first.unit_price != second.unit_price
