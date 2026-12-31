"""Installed CLI contract: exit codes, JSON envelopes, and mutable-state outcomes."""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
from pathlib import Path

import pytest

from vex.cli.main import main
from vex.intake.evidence import EvidenceCapture, EvidenceStore, MacOSKeychain
from vex.vault import initialize_vault

ROOT = Path(__file__).parents[2]


@pytest.fixture
def vault_root(tmp_path: Path) -> Path:
    return initialize_vault(tmp_path / "vault", "vault_cli_contract").root


def cli(vault: Path, capsys, *args: str) -> tuple[int, dict | None, str]:
    """Invoke the installed command in-process and parse its JSON contract."""
    code = main(["--vault", str(vault), "--json", *args])
    captured = capsys.readouterr()
    try:
        return code, json.loads(captured.out), captured.err
    except json.JSONDecodeError:
        return code, None, captured.err


def write_fields(tmp_path: Path, name: str, data: dict) -> str:
    path = tmp_path / name
    path.write_text(json.dumps(data))
    return str(path)


def test_init_reports_identity_and_identical_repeat_succeeds(tmp_path: Path, capsys):
    dest = tmp_path / "dest"
    code = main(["--json", "init", str(dest), "--vault-id", "vault_init_repeat"])
    assert code == 0
    first = json.loads(capsys.readouterr().out)
    assert first["result"]["vault_id"] == "vault_init_repeat"
    assert Path(first["result"]["root"]).is_dir()
    code = main(["--json", "init", str(dest), "--vault-id", "vault_init_repeat"])
    assert code == 0
    assert json.loads(capsys.readouterr().out)["result"]["vault_id"] == "vault_init_repeat"


def test_new_create_get_roundtrip_and_generated_ids(vault_root: Path, capsys, tmp_path: Path):
    code, payload, _ = cli(vault_root, capsys, "new", "note", "--title", "Generated note",
                           "--owner-id", "u_test")
    assert code == 0, payload
    record_id = payload["result"]["affected_records"][0]["record_id"]
    revision = payload["result"]["affected_records"][0]["revision"]
    assert record_id.startswith("note_") and len(record_id) == len("note_") + 32

    code, got, _ = cli(vault_root, capsys, "get", record_id)
    assert code == 0, got
    result = got["result"]
    assert result["record"]["title"] == "Generated note"
    assert result["record"]["type"] == "note"
    assert result["revision"] == revision
    assert result["body"] == ""
    assert (vault_root / result["path"]).is_file()


def test_new_rejects_envelope_overrides_and_operation_without_id(
        vault_root: Path, capsys, tmp_path: Path):
    code, payload, _ = cli(vault_root, capsys, "new", "note", "--title", "T",
                           "--owner-id", "u", "--id", "note_override",
                           "--fields", write_fields(tmp_path, "f.json", {"id": "note_other"}))
    assert code == 2 and payload["error"]["code"] == "invalid_input"
    assert "envelope" in payload["error"]["message"]

    code, payload, _ = cli(vault_root, capsys, "new", "note", "--title", "T", "--owner-id", "u",
                           "--operation-id", "op_without_id")
    assert code == 2 and payload["error"]["code"] == "invalid_usage"
    assert "--operation-id requires an explicit --id" in payload["error"]["message"]


def test_list_filters_ordering_and_invalid_drafts(vault_root: Path, capsys, tmp_path: Path):
    cli(vault_root, capsys, "new", "product", "--title", "Probe Product", "--owner-id", "u",
        "--id", "prod_x",
        "--fields", write_fields(tmp_path, "prod.json", {
            "category": "investment_offering", "availability_status": "available"}))
    cli(vault_root, capsys, "new", "organization", "--title", "Probe Org", "--owner-id", "u",
        "--id", "org_x", "--fields", write_fields(tmp_path, "org.json", {"domain": "o.test"}))
    cli(vault_root, capsys, "new", "note", "--title", "Child note", "--owner-id", "u",
        "--id", "note_child",
        "--fields", write_fields(tmp_path, "note.json", {"primary_parent_id": "org_x"}))
    code, payload, _ = cli(vault_root, capsys, "new", "opportunity", "--title", "Probe Opp",
                           "--owner-id", "u", "--id", "opp_x",
                           "--fields", write_fields(tmp_path, "opp.json", {
                               "stage": "discovery", "organization_id": "org_x",
                               "product_lines": [{"product_id": "prod_x",
                                                  "unit_price": {"amount": "10.00",
                                                                 "currency": "USD"}}]}))
    assert code == 0, payload

    # Product-specific filters select Products even without --type product.
    code, payload, _ = cli(vault_root, capsys, "list", "--category", "investment_offering")
    assert code == 0
    ids = [row["record"]["id"] for row in payload["result"]["records"]]
    assert ids == ["prod_x"]
    code, payload, _ = cli(vault_root, capsys, "list", "--availability", "available")
    assert [row["record"]["id"] for row in payload["result"]["records"]] == ["prod_x"]

    # Canonical links resolve in both directions through the graph.
    code, payload, _ = cli(vault_root, capsys, "list", "--related-to", "org_x")
    assert {row["record"]["id"] for row in payload["result"]["records"]} == {"note_child", "opp_x"}
    code, payload, _ = cli(vault_root, capsys, "list", "--related-to", "prod_x")
    assert {row["record"]["id"] for row in payload["result"]["records"]} == {"opp_x"}

    # Rows are ordered by type, title, then ID; invalid drafts are reported and omitted.
    code, payload, _ = cli(vault_root, capsys, "list")
    types = [row["record"]["type"] for row in payload["result"]["records"]]
    assert types == sorted(types)
    (vault_root / "Notes").mkdir(exist_ok=True)
    (vault_root / "Notes" / "broken.md").write_text("---\nid: [broken\n---\n", encoding="utf-8")
    code, payload, _ = cli(vault_root, capsys, "list")
    assert code == 0
    assert payload["result"]["invalid_drafts"]
    assert not any(row["record"]["id"] == "broken" for row in payload["result"]["records"])


def test_execute_native_f02_shapes_and_stale_revision(vault_root: Path, capsys, tmp_path: Path):
    create = {"command_version": 1, "vault_id": "vault_cli_contract", "operation_id": "op_create",
              "operation": "create_record",
              "payload": {"record": {"schema_version": 1, "id": "note_exec", "type": "note",
                                     "title": "Executed", "owner_id": "u"}, "body": "exec body"}}
    create_file = tmp_path / "create.json"
    create_file.write_text(json.dumps(create))
    code, payload, _ = cli(vault_root, capsys, "execute", str(create_file))
    # execute emits the native F02 success object with no CLI wrapper.
    assert code == 0
    assert "cli_version" not in payload
    assert payload["operation_id"] == "op_create" and payload["outcome"] == "succeeded"

    read = {"command_version": 1, "vault_id": "vault_cli_contract", "operation_id": "op_read",
            "operation": "read_record", "payload": {"record_id": "note_exec"}}
    read_file = tmp_path / "read.json"
    read_file.write_text(json.dumps(read))
    code, payload, _ = cli(vault_root, capsys, "execute", str(read_file))
    assert code == 0 and "cli_version" not in payload
    assert payload["record"]["title"] == "Executed" and payload["body"] == "exec body"

    revision = payload["affected_records"][0]["revision"]
    update = {"command_version": 1, "vault_id": "vault_cli_contract", "operation_id": "op_update",
              "operation": "update_record",
              "payload": {"record_id": "note_exec", "expected_revision": revision,
                          "field_changes": {"title": "Renamed"}}}
    update_file = tmp_path / "update.json"
    update_file.write_text(json.dumps(update))
    code, payload, _ = cli(vault_root, capsys, "execute", str(update_file))
    assert code == 0 and payload["outcome"] == "succeeded"
    new_revision = payload["affected_records"][0]["revision"]

    stale = {**update, "operation_id": "op_stale",
             "payload": {**update["payload"], "expected_revision": revision}}
    stale_file = tmp_path / "stale.json"
    stale_file.write_text(json.dumps(stale))
    code, payload, _ = cli(vault_root, capsys, "execute", str(stale_file))
    assert code == 4 and payload["code"] == "stale_revision"
    code, after, _ = cli(vault_root, capsys, "get", "note_exec")
    assert after["result"]["revision"] == new_revision
    assert after["result"]["record"]["title"] == "Renamed"


def test_execute_retry_idempotent_and_changed_operation_conflicts(
        vault_root: Path, capsys, tmp_path: Path):
    command = {"command_version": 1, "vault_id": "vault_cli_contract", "operation_id": "op_retry",
               "operation": "create_record",
               "payload": {"record": {"schema_version": 1, "id": "note_retry", "type": "note",
                                      "title": "Retry", "owner_id": "u"}, "body": "retry body"}}
    path = tmp_path / "retry.json"
    path.write_text(json.dumps(command))
    before = None
    for _ in range(2):
        code, payload, _ = cli(vault_root, capsys, "execute", str(path))
        assert code == 0, payload
        if before is None:
            before = payload
    assert payload == before  # identical operation ID replays the original receipt

    note_path = next(vault_root.rglob("*--*.md"))
    bytes_before = note_path.read_bytes()
    changed = {**command, "operation_id": "op_retry_changed"}
    changed_path = tmp_path / "retry-changed.json"
    changed_path.write_text(json.dumps(changed))
    code, payload, _ = cli(vault_root, capsys, "execute", str(changed_path))
    assert code == 2 and payload["code"] == "invalid_record"
    assert "already exists" in payload["message"]
    assert note_path.read_bytes() == bytes_before


def test_execute_bad_input_envelope_and_stdin(vault_root: Path, capsys, tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    code, payload, _ = cli(vault_root, capsys, "execute", str(bad))
    assert code == 2
    assert payload["cli_version"] == 1 and payload["command"] == "execute"
    assert payload["error"]["code"] == "invalid_input"

    command = {"command_version": 1, "vault_id": "vault_cli_contract", "operation_id": "op_stdin",
               "operation": "create_record",
               "payload": {"record": {"schema_version": 1, "id": "note_stdin", "type": "note",
                                      "title": "Stdin", "owner_id": "u"}, "body": ""}}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(command)))
    code, payload, _ = cli(vault_root, capsys, "execute", "-")
    assert code == 0 and payload["outcome"] == "succeeded"


def test_wrong_vault_id_is_forbidden_without_disclosure(vault_root: Path, capsys, tmp_path: Path):
    cli(vault_root, capsys, "new", "note", "--title", "Secret title", "--owner-id", "u",
        "--id", "note_secret")
    note_path = next(vault_root.rglob("*--*.md"))
    note_path.write_bytes(note_path.read_bytes() + b"\nSecret body canary\n")
    read = {"command_version": 1, "vault_id": "vault_other", "operation_id": "op_wrong",
            "operation": "read_record", "payload": {"record_id": "note_secret"}}
    path = tmp_path / "wrong-vault.json"
    path.write_text(json.dumps(read))
    code, payload, err = cli(vault_root, capsys, "execute", str(path))
    assert code == 5
    # execute errors keep the native F02 shape without a CLI wrapper.
    assert payload["code"] == "forbidden"
    assert "Secret title" not in json.dumps(payload)
    assert "Secret body canary" not in json.dumps(payload)
    assert "Secret body canary" not in err


def test_unknown_record_exit_three(vault_root: Path, capsys):
    code, payload, _ = cli(vault_root, capsys, "get", "record_missing")
    assert code == 3
    assert payload["error"]["code"] == "record_not_found"


def test_validate_exit_codes_and_issue_paths(vault_root: Path, capsys):
    code, payload, _ = cli(vault_root, capsys, "validate")
    assert code == 0 and payload["result"]["valid"] is True

    (vault_root / "Notes").mkdir(exist_ok=True)
    (vault_root / "Notes" / "broken.md").write_text("---\nid: [broken\n---\n", encoding="utf-8")
    code, payload, _ = cli(vault_root, capsys, "validate")
    assert code == 2
    result = payload["result"]
    assert result["valid"] is False
    issue = next(item for item in result["issues"] if item["path"] and "broken" in item["path"])
    assert not Path(issue["path"]).is_absolute()
    assert isinstance(issue["field"], list)


def test_search_cites_uncommitted_edit_and_distinguishes_refresh_failure(
        vault_root: Path, capsys, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import vex.search.engine as search_engine

    cli(vault_root, capsys, "new", "note", "--title", "Cited note", "--owner-id", "u",
        "--id", "note_cited")
    note_path = next(vault_root.rglob("*--*.md"))
    note_path.write_bytes(
        note_path.read_bytes() + b"\n# Citation heading\n\nunique-phrase-cli citation target\n")
    code, payload, _ = cli(vault_root, capsys, "search", "unique-phrase-cli")
    assert code == 0
    hit = next(row for row in payload["result"]["results"] if row["record_id"] == "note_cited")
    citation = hit["citation"]
    assert citation["relative_path"] == note_path.relative_to(vault_root).as_posix()
    assert citation["heading_path"] == ["Citation heading"]
    file_bytes = note_path.read_bytes()
    lines = file_bytes.splitlines()
    assert lines[citation["start_line"] - 1: citation["end_line"]] == [b"unique-phrase-cli citation target"]
    assert citation["revision"] == "sha256:" + hashlib.sha256(file_bytes).hexdigest()

    # An empty successful result is distinct from a refresh failure.
    code, payload, _ = cli(vault_root, capsys, "search", "zzz-no-such-phrase-xyz")
    assert code == 0 and payload["result"]["results"] == []
    assert payload["result"]["refresh_state"] == "ready"

    note_path.write_bytes(note_path.read_bytes() + b"\n# Second heading\n\nmore text\n")

    def fail_write(temp: Path, projection):
        raise OSError("simulated interrupted publish")

    monkeypatch.setattr(search_engine, "_write_tables", fail_write)
    code, payload, _ = cli(vault_root, capsys, "search", "unique-phrase-cli")
    assert code == 0
    result = payload["result"]
    assert result["refresh_state"] == "refresh_failed"
    assert "simulated interrupted publish" in result["degraded_reason"]
    assert any(w["message"].startswith("refresh failed") for w in result["validation_warnings"])


def test_search_scoped_drive_files(vault_root: Path, capsys):
    source = ROOT / "tests/fixtures/local_vault/Source-Artifacts/src-drive-product-sheet.md"
    target = vault_root / "Source-Artifacts" / source.name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")

    code, payload, _ = cli(
        vault_root,
        capsys,
        "search",
        "Product specification.pdf",
        "--source-kind",
        "file",
        "--provider",
        "google_drive",
    )
    assert code == 0
    assert [hit["record_id"] for hit in payload["result"]["results"]] == ["src-drive-product-sheet"]

    code, payload, _ = cli(
        vault_root,
        capsys,
        "search",
        "drive_file_045",
        "--source-kind",
        "file",
        "--provider",
        "google_drive",
        "--source-connection",
        "conn_sales_drive",
        "--source-object-id",
        "drive_file_045",
    )
    assert code == 0
    assert [hit["record_id"] for hit in payload["result"]["results"]] == ["src-drive-product-sheet"]

    code, payload, _ = cli(
        vault_root,
        capsys,
        "search",
        "Product specification.pdf",
        "--source-kind",
        "file",
        "--provider",
        "google_drive",
        "--source-connection",
        "other_connection",
    )
    assert code == 0 and payload["result"]["results"] == []


def test_index_status_and_rebuild(vault_root: Path, capsys):
    code, payload, _ = cli(vault_root, capsys, "index", "status")
    assert code == 0 and payload["result"]["refresh_state"] == "missing"
    cli(vault_root, capsys, "new", "note", "--title", "Indexed", "--owner-id", "u",
        "--id", "note_indexed")
    code, payload, _ = cli(vault_root, capsys, "index", "rebuild")
    assert code == 0 and payload["result"]["refresh_state"] == "ready"
    assert payload["result"]["record_count"] >= 1
    generation = payload["result"]["generation"]
    code, payload, _ = cli(vault_root, capsys, "index", "status")
    assert code == 0 and payload["result"]["refresh_state"] == "ready"
    assert payload["result"]["generation"] == generation
    code, payload, _ = cli(vault_root, capsys, "index", "rebuild")
    assert code == 0 and payload["result"]["refresh_state"] == "ready"
    assert payload["result"]["generation"] != generation


def test_review_lists_proposals_readonly_and_not_found(vault_root: Path, capsys, tmp_path: Path):
    # Proposal evidence must be a record present in the vault; write a valid source artifact.
    source_dir = vault_root / "Source-Artifacts"
    source_dir.mkdir(exist_ok=True)
    (source_dir / "src-review-evidence.md").write_text(
        "---\nschema_version: 1\nid: src_review\ntype: source_artifact\n"
        "title: Review evidence\nowner_id: u\nsource_kind: email_message\n"
        "origin:\n  provider: local-test\n  connection_id: conn_review\n"
        "  object_kind: message\n  object_id: msg_review\n"
        "captured_at: '2026-12-01T00:00:00+00:00'\n"
        "details:\n  sent_at: '2026-12-01T00:00:00+00:00'\n  direction: received\n"
        "  subject: Evidence\n  sender: a@example.test\n  recipients:\n  - b@example.test\n"
        "visibility: vault\n---\nSynthetic review evidence.\n",
        encoding="utf-8",
    )
    code, payload, _ = cli(vault_root, capsys, "validate")
    assert code == 0, payload
    propose = {"command_version": 1, "vault_id": "vault_cli_contract", "operation_id": "op_propose",
               "operation": "propose_changes",
               "payload": {"rationale": "Review rationale canary", "evidence_ids": ["src_review"],
                           "suggested_commands": [{
                               "operation": "create_record",
                               "payload": {"record": {"schema_version": 1, "id": "note_suggested",
                                                      "type": "note", "title": "Suggested",
                                                      "owner_id": "u"}, "body": ""}}]}}
    path = tmp_path / "propose.json"
    path.write_text(json.dumps(propose))
    code, payload, _ = cli(vault_root, capsys, "execute", str(path))
    assert code == 0 and payload["outcome"] == "pending"
    proposal_id = payload["affected_records"][0]["record_id"]

    files_before = {p: p.read_bytes() for p in vault_root.rglob("*.md")}
    code, payload, _ = cli(vault_root, capsys, "review")
    assert code == 0
    listed = next(item for item in payload["result"]["proposals"] if item["id"] == proposal_id)
    assert listed["rationale"] == "Review rationale canary"
    assert listed["evidence_ids"] == ["src_review"]
    assert listed["suggested_commands"]
    assert listed["status"] == "pending"
    # Viewing never changes state.
    assert {p: p.read_bytes() for p in vault_root.rglob("*.md")} == files_before

    code, payload, _ = cli(vault_root, capsys, "review", "proposal_missing")
    assert code == 3 and payload["error"]["code"] == "record_not_found"


def test_sync_local_only_without_remote(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = initialize_vault(tmp_path / "solo", "vault_local_only").root
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}

    def git(*args: str) -> None:
        result = subprocess.run(["git", "-C", str(root), *args], env=env, capture_output=True,
                                text=True)
        assert result.returncode == 0, result.stderr

    git("init", "-q", "-b", "main")
    git("config", "user.name", "CLI Test")
    git("config", "user.email", "cli@example.test")
    git("add", "-A")
    git("commit", "-qm", "seed")
    code, payload, _ = cli(root, capsys, "sync")
    assert code == 0
    assert payload["result"]["status"] == "local_only"


def test_json_usage_failure_emits_cli_error_envelope(capsys):
    code = main(["--json", "bogus"])
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["cli_version"] == 1
    assert payload["error"]["code"] == "invalid_usage"


def test_evidence_invalid_and_expired_do_not_disclose(
        vault_root: Path, capsys, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    evidence_root = tmp_path / "evidence"
    monkeypatch.setenv("VEX_EVIDENCE_DIR", str(evidence_root))
    monkeypatch.setattr(MacOSKeychain, "get_key", lambda self, vault_id: b"x" * 32)
    store = EvidenceStore(evidence_root, MacOSKeychain(), forbidden_roots=(vault_root,))
    item = store.put(EvidenceCapture("vault_cli_contract", "conn_local", "src_local", "r1",
                                     "cli-canary-private-text"))
    code, payload, _ = cli(vault_root, capsys, "evidence", "open", item["reference"],
                           "--revision", item["revision"], "--connection", "conn_local")
    assert code == 0
    assert payload["result"]["content"] == "cli-canary-private-text"

    code, payload, err = cli(vault_root, capsys, "evidence", "open", "src_missing",
                            "--revision", "r1", "--connection", "conn_local")
    assert code == 2
    assert payload["error"]["code"] == "evidence_unavailable"
    assert "cli-canary-private-text" not in json.dumps(payload)
    assert str(evidence_root) not in json.dumps(payload) + err

    expired = store.put(EvidenceCapture("vault_cli_contract", "conn_local", "src_local", "r2",
                                        "cli-expired-canary", retention_days=0))
    code, payload, err = cli(vault_root, capsys, "evidence", "open", expired["reference"],
                            "--revision", expired["revision"], "--connection", "conn_local")
    assert code == 2
    assert "cli-expired-canary" not in json.dumps(payload)
    assert str(evidence_root) not in json.dumps(payload) + err

def test_brief_daily_emits_contract_and_readable_output(vault_root: Path, capsys, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    (vault_root / "Tasks").mkdir(exist_ok=True)
    (vault_root / "Tasks" / "task-brief-due.md").write_text(
        "---\nschema_version: 1\nid: task-brief-due\ntype: task\ntitle: Brief due task\n"
        "status: todo\ndue_on: '2026-12-10'\nowner_id: user_fixture\n---\nFixture.\n",
        encoding="utf-8",
    )
    code, payload, _ = cli(
        vault_root, capsys, "brief", "daily", "--as-of", "2026-12-10T09:00:00+08:00"
    )
    assert code == 0
    result = payload["result"]
    assert result["view"] == "daily"
    response = result["response"]
    assert response["contract_version"] == 1
    assert response["status"] in {"ok", "partial"}
    assert any(section["kind"] == "due_today" for section in response["sections"])
    assert result["rendered"]
    assert any("Brief due task" in line for line in result["rendered"])

    code = main(["--vault", str(vault_root), "brief", "daily", "--as-of", "2026-12-10T09:00:00+08:00"])
    assert code == 0
    readable = capsys.readouterr().out
    assert "Brief due task" in readable


def test_brief_relationship_missing_subject_is_no_results(vault_root: Path, capsys):
    code, payload, _ = cli(vault_root, capsys, "brief", "relationship", "contact_missing",
                           "--as-of", "2026-12-10T09:00:00+08:00")
    assert code == 0
    response = payload["result"]["response"]
    assert response["status"] == "no_results"
    assert any("not in the snapshot" in item for item in response["missing"])


def test_brief_rejects_naive_as_of(vault_root: Path, capsys):
    code, payload, err = cli(vault_root, capsys, "brief", "daily", "--as-of", "2026-12-10T09:00:00")
    assert code == 2
    assert payload["error"]["code"] == "invalid_as_of"


def test_brief_output_excludes_private_evidence(vault_root: Path, capsys, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    evidence_root = tmp_path / "evidence"
    monkeypatch.setenv("VEX_EVIDENCE_DIR", str(evidence_root))
    monkeypatch.setattr(MacOSKeychain, "get_key", lambda self, vault_id: b"x" * 32)
    store = EvidenceStore(evidence_root, MacOSKeychain(), forbidden_roots=(vault_root,))
    store.put(EvidenceCapture("vault_cli_contract", "conn_local", "src_local", "r1",
                              "brief-canary-private-text"))
    code, payload, err = cli(vault_root, capsys, "brief", "daily", "--as-of", "2026-12-14T09:00:00+08:00")
    assert code == 0
    output = json.dumps(payload) + err
    assert "brief-canary-private-text" not in output
    assert str(evidence_root) not in output
