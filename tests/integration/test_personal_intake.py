"""Credential-free G02 path from provider adapters through cited retrieval."""

from __future__ import annotations

import json
import getpass
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from vex.connectors.gmail import GmailAdapter
from vex.connectors.google_calendar import GwsCliCalendarClient, GwsCliSnapshotAdapter, SnapshotProtocolError
from vex.intake import IntakeService, PolicyRule
from vex.intake.evidence import EvidenceStore
from vex.triage import TriageService
from vex.search import search
from vex.source_contract import ConnectionConfig, PollRequest
from vex.vault import initialize_vault, load_snapshot

ROOT = Path(__file__).parents[2]
NOW = datetime(2026, 12, 11, 12, tzinfo=UTC)


class FakeGmail:
    def __init__(self, received: dict, sent: dict):
        self.pages = [
            {"messages": [{"id": received["id"]}], "nextPageToken": "page-2"},
            {"messages": [{"id": sent["id"]}]},
        ]
        self.messages = {received["id"]: received, sent["id"]: sent}

    def list_messages(self, *, query, page_token, page_size):
        return self.pages.pop(0)

    def get_message(self, message_id):
        return self.messages[message_id]


class FakeCalendar:
    def __init__(self, event):
        self.pages = [
            {"events": [], "nextPageToken": "page-2"},
            {"isError": True, "content": [{"text": "DLP rejected private-calendar-canary"}]},
            {"events": [event]},
        ]
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        return subprocess.CompletedProcess(args, 0, json.dumps(self.pages.pop(0)), "")


def _fixture(path: str) -> dict:
    return json.loads((ROOT / path).read_text())


def test_personal_intake_polls_and_publishes_bounded_sources(tmp_path: Path, monkeypatch, capsys):
    """Pages commit through intake; retries remain idempotent and sources searchable."""
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "search"))
    vault = initialize_vault(tmp_path / "vault", "vault_g02_pilot")
    state = tmp_path / "state"
    actor = f"local:{getpass.getuser()}"
    evidence = EvidenceStore(state / "evidence", type("K", (), {"get_key": lambda self, vault_id: b"z" * 32})(),
                             clock=lambda: NOW, forbidden_roots=(vault.root,))
    intake = IntakeService(vault, state_path=state / "intake.sqlite3")
    intake.evidence_store = evidence
    gmail_config = ConnectionConfig(vault_id=vault.vault_id, provider="gmail",
                                   connection_id="conn_g02_mail", account_ref="pilot@example.test")
    calendar_config = ConnectionConfig(vault_id=vault.vault_id, provider="google_calendar",
                                       connection_id="conn_g02_calendar", collection_ref="cal-A")
    for config, kinds in ((gmail_config, {"email_message"}),
                          (calendar_config, {"calendar_event"})):
        intake.configure(config, PolicyRule(vault_id=vault.vault_id, provider=config.provider,
            connection_id=config.connection_id, source_kinds=frozenset(kinds), owner_id="owner_local",
            version="g02-fixture-v1", confirm_audience=True,
            capture_review_evidence=config.provider == "google_calendar",
            actor_id=actor if config.provider == "google_calendar" else None,
            evidence_audience="pilot-vault" if config.provider == "google_calendar" else None))

    received = _fixture("tests/fixtures/connectors/gmail/received-message.json")
    sent = _fixture("tests/fixtures/connectors/gmail/sent-message.json")
    gmail = GmailAdapter(FakeGmail(received, sent), gmail_config, policy_version="g02-fixture-v1",
                         clock=lambda: NOW, lookback_days=30, page_size=1)
    checkpoint = None
    for page in range(2):
        polled = gmail.poll(PollRequest(connection=gmail_config, checkpoint=checkpoint))
        intake.accept_batch(gmail_config.connection_id, polled.batch,
                            expected_checkpoint=checkpoint,
                            next_checkpoint=polled.proposed_checkpoint)
        while intake.process_next():
            pass
        checkpoint = polled.proposed_checkpoint
    assert checkpoint

    event = {"id": "g02-event", "etag": '"r1"', "updated": "2026-12-10T00:00:00Z",
             "summary": "G02 synthetic review", "description": "private-description-canary",
             "start": {"dateTime": "2026-12-12T10:00:00+08:00"},
             "end": {"dateTime": "2026-12-12T11:00:00+08:00"}, "status": "confirmed"}
    runner = FakeCalendar(event)
    client = GwsCliCalendarClient("/usr/local/bin/gwscli", runner=runner)
    calendar = GwsCliSnapshotAdapter(client, calendar_config, calendar_ids={"cal-A"},
        policy_version="g02-fixture-v1", time_zone="Asia/Manila",
        clock=lambda: NOW, page_size=1)
    assert intake.run_poll(calendar, page_budget=1)["accepted"] == 0
    with pytest.raises(SnapshotProtocolError, match="provider_policy_blocked") as exc:
        intake.run_poll(calendar, page_budget=1)
    assert "private-calendar-canary" not in str(exc.value)
    resumed = IntakeService(vault, state_path=state / "intake.sqlite3")
    resumed.evidence_store = evidence
    assert resumed.run_poll(calendar, page_budget=1)["accepted"] == 1
    assert runner.calls[1] == runner.calls[2] == [*runner.calls[0], "--pageToken", "page-2"]
    queued = resumed.review_queue()
    calendar_row = next(row for row in queued if row["source_kind"] == "calendar_event")
    assert calendar_row["candidate_id"].startswith("candidate_")
    assert calendar_row["evidence_ref"]
    assert not [doc for doc in load_snapshot(vault).documents.values()
                if doc.source_fields and doc.source_fields.source_kind == "calendar_event"]
    evidence_ref = calendar_row["evidence_ref"]
    reference, revision = evidence_ref.split("@", 1)
    triage = TriageService(vault, intake_state_path=state / "intake.sqlite3",
                           triage_state_path=state / "triage.sqlite3")
    triage.evidence_store = evidence
    staged = triage.triage(calendar_row["candidate_id"], actor_id=actor)
    assert staged["status"] == "pending"
    assert staged["proposal_id"].startswith("localproposal_")
    proposal = triage.private_review(staged["proposal_id"], actor_id=actor)
    assert proposal["diff"]["frontmatter"]["type"] == "source_artifact"
    assert not [doc for doc in load_snapshot(vault).documents.values()
                if doc.source_fields and doc.source_fields.source_kind == "calendar_event"]
    import importlib
    cli_module = importlib.import_module("vex.cli.main")
    monkeypatch.setattr(cli_module, "TriageService", lambda _vault: triage)
    from vex.cli.main import main as vex_main
    assert vex_main(["--vault", str(vault.root), "--json", "triage", "--source",
                     calendar_row["candidate_id"]]) == 0
    assert json.loads(capsys.readouterr().out)["result"]["proposal_id"] == staged["proposal_id"]
    assert vex_main(["--vault", str(vault.root), "--json", "review", staged["proposal_id"]]) == 0
    review_output = json.loads(capsys.readouterr().out)["result"]
    assert review_output["diff"] == proposal["diff"]
    restarted_evidence = EvidenceStore(state / "evidence", type("K", (), {"get_key": lambda self, vault_id: b"z" * 32})(), clock=lambda: NOW)
    opened = restarted_evidence.read(reference=reference, revision=revision,
        vault_id=vault.vault_id, connection_id=calendar_config.connection_id,
        actor_id=actor, allowed_actor_id=actor)
    assert opened["content"] == "private-description-canary"
    while resumed.process_next():
        pass

    snapshot = load_snapshot(vault)
    sources = [doc for doc in snapshot.documents.values() if doc.source_fields]
    assert len(sources) == 3
    assert {doc.source_fields.source_kind for doc in sources} == {"email_message", "calendar_event"}
    assert all(doc.source_fields.origin.connection_id in {"conn_g02_mail", "conn_g02_calendar"}
               for doc in sources)
    assert intake.status()["counts"].get("processed") == 3
    calendar_source = next(doc for doc in sources if doc.source_fields.source_kind == "calendar_event")
    hit = next(result for result in search(vault, calendar_source.id).results
               if result.record_id == calendar_source.id)
    assert hit.citation.revision == calendar_source.revision
    assert not search(vault, "private-calendar-canary").results
    assert not search(vault, "private-description-canary").results


def test_reviewed_gmail_referral_reuses_records_on_calendar_followup(tmp_path, monkeypatch, capsys):
    """Start from an empty vault using the default-account CLI workflow."""
    import importlib
    from vex.connectors.gmail import GwsCliGmailClient
    from vex.intake.evidence import MacOSKeychain
    from vex.vault import open_vault

    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "search"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("VEX_EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setattr(MacOSKeychain, "get_key", lambda self, vault_id: b"r" * 32)
    monkeypatch.setattr("shutil.which", lambda binary: "/opt/google/bin/gwscli")

    account = "pilot@example.test"

    def invoke(self, args):
        if args[1:] == ["version"]:
            return b"gwscli version 1.0.6.1026726559"
        assert args[1:] == ["auth", "status"]
        return (b"Granted the following scopes:\n"
                b"  - https://www.googleapis.com/auth/gmail.messages.readonly\n"
                b"  - https://www.googleapis.com/auth/calendar.events.readonly\n"
                b"  - https://www.googleapis.com/auth/calendar\n"
                b"\nLogged in as the following user:\n" + json.dumps({"emailAddress": account}).encode())

    monkeypatch.setattr(GwsCliGmailClient, "_invoke", invoke)
    cli = importlib.import_module("vex.cli.main")
    vault_path = tmp_path / "vault"

    def run(*args, exit_code=0):
        assert cli.main(["--vault", str(vault_path), "--json", *args]) == exit_code
        return json.loads(capsys.readouterr().out)

    setup = ("setup", str(vault_path), "--use-default-google")
    initialized = run(*setup)["result"]
    assert run(*setup)["result"] == initialized
    vault = open_vault(vault_path)
    intake = IntakeService(vault)

    def stage(effects):
        candidate, = intake.review_queue()
        effects_path = tmp_path / "effects.json"
        effects_path.write_text(json.dumps({"effects": effects}))
        staged = run("triage", "--source", candidate["candidate_id"], "--effects-file",
                     str(effects_path))["result"]
        return run("review", staged["proposal_id"])["result"]

    def approval_args(proposal, operation, *effect_ids):
        selection = [part for effect_id in effect_ids for part in ("--include-effect", effect_id)]
        return ("review", proposal["proposal_id"], "--apply",
                "--expected-revision", proposal["review_revision"], "--operation-id", operation,
                *selection)

    def create_effect(record_type, record_id, title, body="", **fields):
        return {"effect_id": f"create_{record_type}", "label": f"Create {title}",
                "operation": "create", "body": body,
                "record": {"schema_version": 1, "id": record_id, "type": record_type,
                           "title": title, "owner_id": "owner_local", **fields}}

    received = _fixture("tests/fixtures/connectors/gmail/received-message.json")
    sent = _fixture("tests/fixtures/connectors/gmail/sent-message.json")
    referral = ("I can introduce Jordan Lee at Cedar Markets to discuss software for their OTC desk. "
                "REFERRAL_PRIVATE_FIXTURE")
    received["plaintextBody"] = referral
    received["payload"]["headers"][0]["value"] = "Introducer <introducer@example.test>"
    gmail = FakeGmail(received, sent)
    gmail.session_status = GwsCliGmailClient().session_status
    monkeypatch.setattr("vex.connectors.gmail.GwsCliGmailClient", lambda **kwargs: gmail)
    monkeypatch.setattr("vex.connectors.gmail.GmailAdapter",
                        lambda client, config, **kwargs: GmailAdapter(client, config, clock=lambda: NOW, **kwargs))
    poll_gmail = ("intake", "poll", "--provider", "gmail", "--page-budget", "1")
    account = "other@example.test"
    assert run(*poll_gmail, exit_code=5)["error"]["code"] == "account_binding_changed"
    account = "pilot@example.test"
    assert run(*poll_gmail)["result"]["accepted"] == 1
    assert run(*setup)["result"] == initialized
    candidate, = run("intake", "review")["result"]["items"]
    ref, revision = candidate["evidence_ref"].split("@")
    captured = run("evidence", "open", ref, "--revision", revision,
                   "--connection", candidate["connection_id"])["result"]
    assert "REFERRAL_PRIVATE_FIXTURE" in json.dumps(captured)
    effects = [
        create_effect("organization", "org_cedar", "Cedar Markets", "Operates an OTC desk."),
        create_effect("contact", "contact_jordan", "Jordan Lee", organization_ids=["org_cedar"]),
        create_effect("lead", "lead_cedar_otc", "Cedar Markets OTC desk software",
                      "Referral offered. Confirm fit, volume, budget, authority, need, and timeline.",
                      status="prospect", contact_id="contact_jordan", organization_id="org_cedar",
                      lead_score=5, lead_score_method="b2b-v1"),
        create_effect("task", "task_cedar_deadline", "Set a deadline for OTC desk qualification",
                      status="todo", due_on="2026-12-12", related_ids=["lead_cedar_otc"]),
    ]
    proposal = stage(effects)
    gmail_id = proposal["diff"]["frontmatter"]["id"]
    assert not load_snapshot(vault).documents
    rejected = run(*approval_args(proposal, "op_missing_dependency", "create_lead"), exit_code=1)
    assert rejected["error"]["code"] == "invalid_record"
    assert not load_snapshot(vault).documents
    approval = approval_args(proposal, "op_gmail_referral", *(effect["effect_id"] for effect in effects))
    applied = run(*approval)["result"]
    assert applied["status"] == "applied"
    assert run(*approval)["result"] == applied
    before = load_snapshot(vault).documents
    assert Path(before["org_cedar"].path).name.startswith("cedar-markets--")
    assert before["lead_cedar_otc"].record.status == "prospect"
    assert before["lead_cedar_otc"].record.evidence_ids == [gmail_id]
    assert before[gmail_id].source_fields.source_kind == "email_message"

    event = {"id": "referral_followup", "etag": '"r1"', "updated": "2026-12-10T00:00:00Z",
             "summary": "Cedar Markets referral review",
             "description": "Internal reminder for the same desk pursuit. CALENDAR_PRIVATE_FIXTURE",
             "start": {"dateTime": "2026-12-12T10:00:00+08:00"},
             "end": {"dateTime": "2026-12-12T11:00:00+08:00"}, "status": "confirmed"}
    runner = FakeCalendar(event)
    runner.pages = [{"events": [event]}, {"events": [event]}]
    monkeypatch.setattr("vex.connectors.google_calendar.GwsCliCalendarClient",
                        lambda: GwsCliCalendarClient("/usr/local/bin/gwscli", runner=runner))
    monkeypatch.setattr("vex.connectors.google_calendar.GwsCliSnapshotAdapter",
                        lambda client, config, **kwargs: GwsCliSnapshotAdapter(
                            client, config, clock=lambda: NOW, **kwargs))
    poll_calendar = ("intake", "poll", "--provider", "google_calendar", "--page-budget", "1")
    assert run(*poll_calendar)["result"]["accepted"] == 1
    assert "--calendarId" in runner.calls[0] and "primary" in runner.calls[0]
    leads = run("list", "--type", "lead", "--related-to", "org_cedar")["result"]["records"]
    lead, = leads
    followup = stage([{"effect_id": "cite_followup", "label": "Cite the Calendar follow-up",
                      "operation": "update", "record_id": lead["record"]["id"],
                      "expected_revision": lead["revision"]}])
    calendar_id = followup["diff"]["frontmatter"]["id"]
    assert run(*approval_args(followup, "op_calendar_followup", "cite_followup"))["result"]["status"] == "applied"
    assert run("validate")["result"]["valid"]
    after = load_snapshot(vault).documents
    assert set(after) == set(before) | {calendar_id}
    assert after["lead_cedar_otc"].body == before["lead_cedar_otc"].body
    assert after[calendar_id].source_fields.source_kind == "calendar_event"
    for record_id in ("org_cedar", "contact_jordan", "task_cedar_deadline"):
        assert after[record_id].revision == before[record_id].revision
        assert after[record_id].record.evidence_ids == [gmail_id]
    contact = run("get", "contact_jordan")["result"]["record"]
    assert contact["organization_ids"] == ["org_cedar"]
    assert not contact["email_addresses"]
    saved_lead = run("get", "lead_cedar_otc")["result"]["record"]
    assert saved_lead["contact_id"] == "contact_jordan"
    assert saved_lead["organization_id"] == "org_cedar"
    assert saved_lead["evidence_ids"] == [gmail_id, calendar_id]
    assert saved_lead["status"] == "prospect"
    assert (saved_lead["lead_score"], saved_lead["lead_score_method"]) == (5, "b2b-v1")
    task = run("get", "task_cedar_deadline")["result"]["record"]
    assert task["related_ids"] == ["lead_cedar_otc"]
    assert (task["owner_id"], task["due_on"]) == ("owner_local", "2026-12-12")
    hit = next(result for result in search(vault, "Cedar Markets OTC desk software").results
               if result.record_id == "lead_cedar_otc")
    assert hit.citation.revision == after["lead_cedar_otc"].revision
    assert run(*poll_calendar)["result"]["accepted"] == 0
    for canary in ("REFERRAL_PRIVATE_FIXTURE", "CALENDAR_PRIVATE_FIXTURE"):
        assert not search(vault, canary).results
    assert intake.review_queue() == []
