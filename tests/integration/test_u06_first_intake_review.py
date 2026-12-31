"""U06 first intake review: installed-CLI walkthrough over both sync routes.

Credential-free synthetic referral against an existing Organization. The local-only
route proves the queued-candidate decisions (selected-effect apply, duplicate-free
replay, stale approval, denial, defer) and labels the approval local. The two-clone
route publishes the reviewed change through the approved U02 path and verifies the
accepted revision and cited record from a second authorized clone with receive-only
sync, keeping local evidence, queue state, and connection settings out of Git.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from vex.cli.main import main as vex_main
from vex.connectors.gmail import GwsCliGmailClient
from vex.intake.evidence import MacOSKeychain
from vex.sync import install_bare_repo_gate
from vex.vault import open_vault

ROOT = Path(__file__).parents[2]
ACTOR = "u06-test-operator"
ACCOUNT = "pilot@example.test"
GOOGLE_READ_GRANTS = {
    "https://www.googleapis.com/auth/gmail.messages.readonly",
    "https://www.googleapis.com/auth/calendar.events.readonly",
}
REFERRAL_CANARY = "U06_REFERRAL_PRIVATE_FIXTURE"
DISMISS_CANARY = "U06_DISMISS_PRIVATE_FIXTURE"
DEFER_CANARY = "U06_DEFER_PRIVATE_FIXTURE"


class FakeGmail:
    """Injected read-only Gmail client serving synthetic pages and messages."""

    def __init__(self, pages: list[dict], messages: dict[str, dict]):
        self.pages = list(pages)
        self.messages = messages
        self.session_status = lambda: (ACCOUNT, set(GOOGLE_READ_GRANTS))

    def list_messages(self, *, query, page_token, page_size):
        return self.pages.pop(0)

    def get_message(self, message_id):
        return self.messages[message_id]


def _referral_message() -> dict:
    message = json.loads((ROOT / "tests/fixtures/connectors/gmail/received-message.json").read_text())
    message["payload"]["headers"][0]["value"] = "Introducer <introducer@example.test>"
    message["plaintextBody"] = (
        "I can introduce Jordan Lee at Cedar Markets to discuss software for their OTC desk. "
        f"{REFERRAL_CANARY}"
    )
    return message


def _simple_message(message_id: str, internal_date: str, subject: str, canary: str) -> dict:
    return {
        "id": message_id,
        "threadId": f"thread_{message_id}",
        "historyId": f"history_{message_id}",
        "internalDate": internal_date,
        "labelIds": ["INBOX"],
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": f"Sender <sender_{message_id}@example.test>"},
                {"name": "To", "value": "Sales <sales@example.test>"},
                {"name": "Subject", "value": subject},
            ],
            "body": {"size": len(canary)},
        },
        "plaintextBody": canary,
    }


def _create_effect(effect_id: str, record_type: str, record_id: str, title: str, **fields) -> dict:
    return {
        "effect_id": effect_id,
        "label": f"Create {title}",
        "operation": "create",
        "body": "",
        "record": {
            "schema_version": 1,
            "id": record_id,
            "type": record_type,
            "title": title,
            "owner_id": "owner_local",
            **fields,
        },
    }


@pytest.fixture
def env(tmp_path: Path, monkeypatch) -> Path:
    """Credential-free environment: fake gwscli account, local state, test sync actor."""
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "index"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("VEX_EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setenv("VEX_SYNC_ACTOR", ACTOR)
    monkeypatch.setattr(MacOSKeychain, "get_key", lambda self, vault_id: b"r" * 32)
    monkeypatch.setattr("shutil.which", lambda binary: "/opt/google/bin/gwscli")

    def invoke(self, args):
        if args[1:] == ["version"]:
            return b"gwscli version 1.0.6.1026726559"
        assert args[1:] == ["auth", "status"]
        return (
            b"Granted the following scopes:\n"
            b"  - https://www.googleapis.com/auth/gmail.messages.readonly\n"
            b"  - https://www.googleapis.com/auth/calendar.events.readonly\n"
            b"\nLogged in as the following user:\n" + json.dumps({"emailAddress": ACCOUNT}).encode()
        )

    monkeypatch.setattr(GwsCliGmailClient, "_invoke", invoke)
    return tmp_path


def _invoke(capsys, vault_path: Path, *args):
    code = vex_main(["--vault", str(vault_path), "--json", *args])
    return code, json.loads(capsys.readouterr().out)


def _ok(capsys, vault_path: Path, *args):
    code, envelope = _invoke(capsys, vault_path, *args)
    assert code == 0, envelope
    return envelope["result"]


def _git(root: Path, *args):
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    assert result.returncode == 0, f"git {' '.join(args)} failed: {result.stderr}"
    return result.stdout.strip()


def _run(command: list[str]):
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, f"{' '.join(command)} failed: {result.stderr}"
    return result.stdout.strip()


def _receivepack_wrapper(tmp_path: Path, name: str, counter: Path) -> str:
    wrapper = tmp_path / f"{name}.sh"
    wrapper.write_text(
        f"#!/bin/sh\nprintf received\\n >> {counter!s}\n"
        f"VEX_SYNC_ACTOR={ACTOR!r} exec git-receive-pack \"$@\"\n"
    )
    wrapper.chmod(0o755)
    return str(wrapper)


def test_u06_local_only_route_decisions_and_local_label(tmp_path: Path, env: Path, monkeypatch, capsys):
    """One authorized connection and vault; queue decisions; approval stays local."""
    vault_path = tmp_path / "vault"
    _ok(capsys, vault_path, "setup", str(vault_path), "--use-default-google")
    vault = open_vault(vault_path)
    _ok(capsys, vault_path, "new", "organization", "--id", "org_cedar",
        "--title", "Cedar Markets", "--owner-id", "owner_local")
    # The vault was seeded and committed before intake; review output stays uncommitted.
    _git(vault_path, "config", "user.name", "U06 Fixture")
    _git(vault_path, "config", "user.email", "u06@example.test")
    _git(vault_path, "config", "commit.gpgsign", "false")
    _git(vault_path, "branch", "-M", "main")
    _git(vault_path, "add", "-A")
    _git(vault_path, "commit", "-m", "Seed vault with existing Organization")

    # Empty queue: show the searched coverage instead of polling an unauthorized source.
    assert _ok(capsys, vault_path, "intake", "review")["items"] == []
    status = _ok(capsys, vault_path, "intake", "status")
    assert {item["provider"] for item in status["connections"]} == {"gmail", "google_calendar"}

    referral = _referral_message()
    dismissed = _simple_message("u06_dismiss", "1797001201000", "Vendor update", DISMISS_CANARY)
    deferred = _simple_message("u06_defer", "1797001202000", "Receipt", DEFER_CANARY)
    messages = {referral["id"]: referral, dismissed["id"]: dismissed, deferred["id"]: deferred}
    pages = [
        {"messages": [{"id": referral["id"]}, {"id": dismissed["id"]}], "nextPageToken": "u06-page-2"},
        {"messages": [{"id": deferred["id"]}]},
    ]
    monkeypatch.setattr("vex.connectors.gmail.GwsCliGmailClient",
                        lambda **kwargs: FakeGmail(pages, messages))
    assert _ok(capsys, vault_path, "intake", "poll", "--provider", "gmail",
               "--page-budget", "2")["accepted"] == 3

    items = _ok(capsys, vault_path, "intake", "review")["items"]
    by_source = {item["source_id"]: item for item in items}
    assert set(by_source) == {referral["id"], dismissed["id"], deferred["id"]}
    assert all(item["evidence_ref"] for item in items)

    # Open only the selected evidence revision through its connection and opaque ref.
    candidate_a = by_source[referral["id"]]
    reference, revision = candidate_a["evidence_ref"].split("@")
    captured = _ok(capsys, vault_path, "evidence", "open", reference,
                   "--revision", revision, "--connection", candidate_a["connection_id"])
    assert REFERRAL_CANARY in captured["content"]

    # Stage typed effects through I05; unselected effects stay reviewable.
    effects = {
        "rationale": "The referral introduces a buyer for the existing Cedar Markets organization.",
        "effects": [
            _create_effect("create_contact", "contact", "contact_jordan", "Jordan Lee",
                           organization_ids=["org_cedar"]),
            _create_effect("create_task", "task", "task_cedar_intro",
                           "Follow up on the Cedar Markets referral",
                           status="todo", due_on="2027-01-15", related_ids=["org_cedar"]),
            _create_effect("create_note", "note", "note_u06_background", "Referral background",
                           note_kind="context"),
        ],
    }
    effects_path = tmp_path / "effects-local.json"
    effects_path.write_text(json.dumps(effects))
    staged = _ok(capsys, vault_path, "triage", "--source", candidate_a["candidate_id"],
                 "--effects-file", str(effects_path))
    proposal_id = staged["proposal_id"]
    review1 = _ok(capsys, vault_path, "review", proposal_id)
    assert len(review1["diff"]["effects"]) == 3
    # Other candidates stay pending while this one is reviewed.
    queue = _ok(capsys, vault_path, "intake", "review")["items"]
    assert [item["proposal_id"] for item in queue if item["source_id"] != referral["id"]] == [None, None]

    # Source-only approval publishes the Source Artifact and keeps the effects pending.
    source_only = _ok(capsys, vault_path, "review", proposal_id, "--apply",
                      "--expected-revision", review1["review_revision"],
                      "--operation-id", "op_u06_local_source")
    assert source_only["status"] == "source_published"
    row = next(item for item in _ok(capsys, vault_path, "intake", "review")["items"]
               if item["candidate_id"] == candidate_a["candidate_id"])
    assert row["status"] == "source_published"

    # A stale approval fails closed and leaves the proposal reviewable.
    code, envelope = _invoke(capsys, vault_path, "review", proposal_id, "--apply",
                             "--expected-revision", review1["review_revision"],
                             "--operation-id", "op_u06_local_stale",
                             "--include-effect", "create_contact")
    assert code == 4
    assert envelope["error"]["code"] == "stale_revision"

    # Reload the diff and renew approval against the current review revision.
    review2 = _ok(capsys, vault_path, "review", proposal_id)
    assert review2["review_revision"] != review1["review_revision"]
    assert review2["source_published"] is True
    assert review2["diff"]["operation"] == "existing"
    decision_args = ("review", proposal_id, "--apply",
                     "--expected-revision", review2["review_revision"],
                     "--operation-id", "op_u06_local_effects",
                     "--include-effect", "create_contact", "--include-effect", "create_task")
    applied = _ok(capsys, vault_path, *decision_args)
    assert applied["status"] == "applied"
    # Duplicate-free replay: the same operation returns the original result.
    assert _ok(capsys, vault_path, *decision_args) == applied
    # One receipt per vault operation: the Organization create, the source approval, and
    # the effects approval; the replay added no new receipt.
    assert len(list((vault.root / ".vex-audit").glob("*.json"))) == 3

    source_id = review1["diff"]["frontmatter"]["id"]
    # The Source Artifact was already published; this batch writes only the selected effects.
    affected = {item["record_id"] for item in applied["result"]["affected_records"]}
    assert affected == {"contact_jordan", "task_cedar_intro"}
    listing = _ok(capsys, vault_path, "list")
    record_ids = {row["record"]["id"] for row in listing["records"]}
    assert {"org_cedar", "contact_jordan", "task_cedar_intro", source_id} <= record_ids
    contact = _ok(capsys, vault_path, "get", "contact_jordan")["record"]
    assert contact["organization_ids"] == ["org_cedar"]
    task = _ok(capsys, vault_path, "get", "task_cedar_intro")["record"]
    assert task["related_ids"] == ["org_cedar"]
    source_doc = _ok(capsys, vault_path, "get", source_id)
    assert source_doc["body"].strip() == ""
    assert source_doc["record"]["source_type"] == "email_message"
    assert "note_u06_background" not in record_ids
    assert _ok(capsys, vault_path, "validate")["valid"]
    assert candidate_a["candidate_id"] not in {
        item["candidate_id"] for item in _ok(capsys, vault_path, "intake", "review")["items"]}

    # Denial removes the candidate and purges its evidence without any Markdown.
    candidate_b = by_source[dismissed["id"]]
    staged_b = _ok(capsys, vault_path, "triage", "--source", candidate_b["candidate_id"])
    review_b = _ok(capsys, vault_path, "review", staged_b["proposal_id"])
    denied = _ok(capsys, vault_path, "review", staged_b["proposal_id"], "--dismiss",
                 "--expected-revision", review_b["review_revision"],
                 "--operation-id", "op_u06_local_dismiss", "--reason", "not_actionable")
    assert denied["status"] == "dismissed"

    # Deferral keeps the candidate visible in the queue with its evidence retained.
    candidate_c = by_source[deferred["id"]]
    staged_c = _ok(capsys, vault_path, "triage", "--source", candidate_c["candidate_id"])
    review_c = _ok(capsys, vault_path, "review", staged_c["proposal_id"])
    deferred_result = _ok(capsys, vault_path, "review", staged_c["proposal_id"], "--defer",
                          "--expected-revision", review_c["review_revision"],
                          "--operation-id", "op_u06_local_defer", "--reason", "operator_deferred")
    assert deferred_result["status"] == "deferred"
    queue = _ok(capsys, vault_path, "intake", "review")["items"]
    assert [item["candidate_id"] for item in queue] == [candidate_c["candidate_id"]]
    assert queue[0]["status"] == "deferred"

    # Metadata/evidence separation: raw text stays local until the deferred item's expiry.
    for canary in (REFERRAL_CANARY, DISMISS_CANARY, DEFER_CANARY):
        assert not any(canary in path.read_text(errors="ignore")
                       for path in vault.root.rglob("*.md"))
    reference_c, revision_c = candidate_c["evidence_ref"].split("@")
    still_local = _ok(capsys, vault_path, "evidence", "open", reference_c,
                      "--revision", revision_c, "--connection", candidate_c["connection_id"])
    assert DEFER_CANARY in still_local["content"]
    remaining = list((tmp_path / "evidence").glob("*.evx"))
    assert len(remaining) == 2  # retained source and proposal for the deferred candidate

    # Local-only route: uncommitted review output is not published; the approval is labeled local.
    code, envelope = _invoke(capsys, vault_path, "sync")
    assert code == 4
    assert envelope["result"]["status"] == "dirty_worktree"
    _git(vault_path, "add", "-A")
    _git(vault_path, "commit", "-m", "Approved first intake review (local)")
    assert _ok(capsys, vault_path, "sync")["status"] == "local_only"


def test_u06_two_clone_publication_and_receive_only_verification(
        tmp_path: Path, env: Path, monkeypatch, capsys):
    """Publish the reviewed change from one clone; verify it from a second clone."""
    source = tmp_path / "source"
    _ok(capsys, source, "setup", str(source), "--use-default-google")
    vault = open_vault(source)
    _ok(capsys, source, "new", "organization", "--id", "org_cedar",
        "--title", "Cedar Markets", "--owner-id", "owner_local")
    _git(source, "config", "user.name", "U06 Fixture")
    _git(source, "config", "user.email", "u06@example.test")
    _git(source, "config", "commit.gpgsign", "false")
    _git(source, "branch", "-M", "main")
    _git(source, "add", "-A")
    _git(source, "commit", "-m", "Seed vault with existing Organization")

    bare = tmp_path / "origin.git"
    _run(["git", "init", "--bare", "--initial-branch=main", str(bare)])
    install_bare_repo_gate(bare, vault_id=vault.vault_id, branch="main", authorized_actor=ACTOR)
    _git(source, "remote", "add", "origin", str(bare))
    _git(source, "push", "-u", "origin", "main")

    clone_a = tmp_path / "clone-a"
    clone_b = tmp_path / "clone-b"
    _run(["git", "clone", str(bare), str(clone_a)])
    _run(["git", "clone", str(bare), str(clone_b)])
    for clone in (clone_a, clone_b):
        _git(clone, "config", "user.name", "U06 Fixture")
        _git(clone, "config", "user.email", "u06@example.test")
        _git(clone, "config", "commit.gpgsign", "false")
    counter_a = tmp_path / "pushes-a.log"
    counter_b = tmp_path / "pushes-b.log"
    _git(clone_a, "config", "remote.origin.receivepack", _receivepack_wrapper(tmp_path, "a", counter_a))
    _git(clone_b, "config", "remote.origin.receivepack", _receivepack_wrapper(tmp_path, "b", counter_b))

    # One authorized connection on the operator clone; one queued referral candidate.
    referral = _referral_message()
    pages = [{"messages": [{"id": referral["id"]}]}]
    monkeypatch.setattr("vex.connectors.gmail.GwsCliGmailClient",
                        lambda **kwargs: FakeGmail(pages, {referral["id"]: referral}))
    assert _ok(capsys, clone_a, "intake", "poll", "--provider", "gmail",
               "--page-budget", "1")["accepted"] == 1
    candidate, = _ok(capsys, clone_a, "intake", "review")["items"]
    reference, revision = candidate["evidence_ref"].split("@")
    captured = _ok(capsys, clone_a, "evidence", "open", reference, "--revision", revision,
                   "--connection", candidate["connection_id"])
    assert REFERRAL_CANARY in captured["content"]

    # Stage the reviewed effects and decide with stable operation IDs.
    effects = {
        "rationale": "The referral introduces a buyer for the existing Cedar Markets organization.",
        "effects": [
            _create_effect("create_contact", "contact", "contact_jordan", "Jordan Lee",
                           organization_ids=["org_cedar"]),
            _create_effect("create_task", "task", "task_cedar_intro",
                           "Follow up on the Cedar Markets referral",
                           status="todo", due_on="2027-01-15", related_ids=["org_cedar"]),
        ],
    }
    effects_path = tmp_path / "effects-two-clone.json"
    effects_path.write_text(json.dumps(effects))
    staged = _ok(capsys, clone_a, "triage", "--source", candidate["candidate_id"],
                 "--effects-file", str(effects_path))
    proposal_id = staged["proposal_id"]
    review1 = _ok(capsys, clone_a, "review", proposal_id)
    source_only = _ok(capsys, clone_a, "review", proposal_id, "--apply",
                      "--expected-revision", review1["review_revision"],
                      "--operation-id", "op_u06_two_clone_source")
    assert source_only["status"] == "source_published"
    code, envelope = _invoke(capsys, clone_a, "review", proposal_id, "--apply",
                             "--expected-revision", review1["review_revision"],
                             "--operation-id", "op_u06_two_clone_stale",
                             "--include-effect", "create_contact")
    assert code == 4
    assert envelope["error"]["code"] == "stale_revision"
    review2 = _ok(capsys, clone_a, "review", proposal_id)
    assert review2["review_revision"] != review1["review_revision"]
    decision_args = ("review", proposal_id, "--apply",
                     "--expected-revision", review2["review_revision"],
                     "--operation-id", "op_u06_two_clone_apply",
                     "--include-effect", "create_contact", "--include-effect", "create_task")
    applied = _ok(capsys, clone_a, *decision_args)
    assert applied["status"] == "applied"
    assert _ok(capsys, clone_a, *decision_args) == applied
    assert _ok(capsys, clone_a, "validate")["valid"]
    assert _ok(capsys, clone_a, "intake", "review")["items"] == []

    source_id = review1["diff"]["frontmatter"]["id"]
    revisions = {record_id: _ok(capsys, clone_a, "get", record_id)["revision"]
                 for record_id in ("org_cedar", "contact_jordan", "task_cedar_intro", source_id)}

    # Hand the reviewed publication to U02: commit the approved files, then publish.
    _git(clone_a, "add", "-A")
    _git(clone_a, "commit", "-m", "Publish approved first intake review")
    published = _ok(capsys, clone_a, "sync", "--remote", "origin", "--branch", "main")
    assert published["status"] == "synced"
    assert counter_a.read_text().count("received") == 1
    remote_tip = _git(bare, "rev-parse", "refs/heads/main")
    assert _git(clone_a, "rev-parse", "HEAD") == remote_tip

    # The second authorized clone receives the change without publishing anything.
    received = _ok(capsys, clone_b, "sync", "--receive-only", "--remote", "origin", "--branch", "main")
    assert received["status"] == "synced"
    # Receive-only never invokes receive-pack: the counter file was never created.
    assert not counter_b.exists() or counter_b.read_text().count("received") == 0
    assert _git(clone_b, "rev-parse", "HEAD") == remote_tip
    assert _ok(capsys, clone_b, "validate")["valid"]
    for record_id, revision in revisions.items():
        assert _ok(capsys, clone_b, "get", record_id)["revision"] == revision

    # Cited retrieval of the approved change from the second clone.
    hits = _ok(capsys, clone_b, "search", "Follow up on the Cedar Markets referral")["results"]
    hit = next(result for result in hits if result["record_id"] == "task_cedar_intro")
    assert hit["citation"]["revision"] == revisions["task_cedar_intro"]

    # Metadata/evidence separation: published metadata travels; local evidence does not.
    assert not _ok(capsys, clone_b, "search", REFERRAL_CANARY)["results"]
    source_doc = _ok(capsys, clone_b, "get", source_id)
    assert source_doc["body"].strip() == ""
    assert source_doc["record"]["source_type"] == "email_message"
    assert not any(canary in path.read_text(errors="ignore")
                   for canary in (REFERRAL_CANARY,)
                   for path in clone_b.rglob("*.md"))
    tree = _git(bare, "ls-tree", "-r", "--name-only", "refs/heads/main").splitlines()
    assert not any(path.endswith((".sqlite3", ".evx")) for path in tree)
    assert not any("connection" in path for path in tree)
    for path in tree:
        assert REFERRAL_CANARY not in _git(bare, "show", f"refs/heads/main:{path}")