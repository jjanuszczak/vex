import json
from pathlib import Path

from vex.cli.main import main
from vex.intake.evidence import MacOSKeychain
from vex.source_contract import AdapterBatch, AdapterCapabilities, AdapterDescriptor, ConnectionConfig, PollBatch
from vex.vault import initialize_vault, load_snapshot


class FakePollAdapter:
    def __init__(self, provider, connection, source, content):
        self.provider, self.connection, self.source, self.content = provider, connection, source, content
        self.evidence_capture = None

    @property
    def descriptor(self):
        kind = "email_message" if self.provider == "gmail" else "calendar_event"
        return AdapterDescriptor(provider=self.provider, source_kinds=[kind],
                                 capabilities=AdapterCapabilities(polling=True))

    def poll(self, request):
        ref = self.evidence_capture(request.connection, self.source, self.content, "present")
        source = self.source.model_copy(update={"evidence_ref": ref})
        return PollBatch(batch=AdapterBatch(connection_id=self.connection.connection_id, items=[source]),
                         proposed_checkpoint="page_done", has_more=False)


def test_installed_poll_queue_triage_review_for_gmail_and_calendar(tmp_path, monkeypatch, capsys):
    import vex.connectors.gmail as gmail
    import vex.connectors.google_calendar as calendar
    # Credential-free CI runs have no gwscli on PATH; the adapters are faked below.
    monkeypatch.setattr("shutil.which", lambda name: "/usr/local/bin/gwscli")
    monkeypatch.setattr(gmail.GwsCliGmailClient, "session_status",
                        lambda self: ("pilot@example.test",
                                      {"https://www.googleapis.com/auth/gmail.messages.readonly"}))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("VEX_EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setattr(MacOSKeychain, "get_key", lambda self, vault_id: b"k" * 32)
    vault = initialize_vault(tmp_path / "vault", "vault_poll_cli_test")
    actor = f"local:{__import__('getpass').getuser()}"
    fixtures = [
        ("gmail", "tests/fixtures/sources/valid/email-message.json", "Private Gmail body"),
        ("google_calendar", "tests/fixtures/sources/valid/calendar-event.json", "Private event description"),
    ]
    configs = []
    for index, (provider, fixture_path, content) in enumerate(fixtures, start=1):
        source_data = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
        connection_id = f"conn_cli_{index}"
        source_data["origin"]["provider"] = provider
        source_data["origin"]["connection_id"] = connection_id
        if provider == "google_calendar":
            source_data["origin"]["provider"] = "google_calendar"
        from vex.source_contract import validate_source_input
        source = validate_source_input(source_data)
        connection = {"vault_id": vault.vault_id, "provider": provider,
                      "connection_id": connection_id,
                      **({"account_ref": "pilot@example.test"} if provider == "gmail" else {"collection_ref": "primary"})}
        policy = {"vault_id": vault.vault_id, "provider": provider, "connection_id": connection_id,
            "source_kinds": [source.source_kind], "owner_id": "owner_local", "version": "test-v1",
            "confirm_audience": True, "capture_review_evidence": True,
            "actor_id": actor, "evidence_audience": "local-test", "allowed_fields": []}
        config = {"connection": connection, "policy": policy, "calendar_ids": ["primary"],
                  "page_size": 1, "lookback_days": 1}
        file = tmp_path / f"{provider}.json"
        file.write_text(json.dumps(config), encoding="utf-8")
        configs.append((provider, file, source, content, connection))

    for expected_candidates, (provider, file, source, content, connection_data) in enumerate(configs, start=1):
        connection = ConnectionConfig.model_validate(connection_data)
        def factory(*args, _p=provider, _c=connection, _s=source, _t=content, **kwargs):
            return FakePollAdapter(_p, _c, _s, _t)
        if provider == "gmail":
            monkeypatch.setattr(gmail, "GmailAdapter", factory)
        else:
            monkeypatch.setattr(calendar, "GwsCliSnapshotAdapter", factory)
        argv = ["--vault", str(vault.root), "--json", "intake", "poll", "--connection-file", str(file)]
        assert main(argv) == 0
        result = json.loads(capsys.readouterr().out)["result"]
        assert result["review_candidates"] == expected_candidates
        assert not [doc for doc in load_snapshot(vault).documents.values() if doc.source_fields]
        queue = json.loads(_capture(main, capsys, ["--vault", str(vault.root), "--json", "intake", "review"]))["result"]["items"]
        candidate = next(row["candidate_id"] for row in queue if row["connection_id"] == connection_data["connection_id"])
        assert main(["--vault", str(vault.root), "--json", "triage", "--source", candidate]) == 0
        staged = json.loads(capsys.readouterr().out)["result"]
        assert staged["status"] == "pending"
        assert main(["--vault", str(vault.root), "--json", "review", staged["proposal_id"]]) == 0
        proposal = json.loads(capsys.readouterr().out)["result"]
        assert proposal["diff"]["frontmatter"]["type"] == "source_artifact"
        assert content not in json.dumps(proposal)
        assert not [doc for doc in load_snapshot(vault).documents.values() if doc.source_fields]


def _capture(main_fn, capsys, argv):
    assert main_fn(argv) == 0
    return capsys.readouterr().out
