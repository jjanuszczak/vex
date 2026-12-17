import json

from vex.cli.main import main
from vex.intake.evidence import EvidenceCapture, EvidenceStore, MacOSKeychain
from vex.vault import initialize_vault


def test_installed_cli_opens_private_evidence_explicitly_and_denies_wrong_connection(
        tmp_path, monkeypatch, capsys):
    vault = initialize_vault(tmp_path / "vault", "vault_cli_evidence")
    evidence_root = tmp_path / "local-evidence"
    monkeypatch.setenv("VEX_EVIDENCE_DIR", str(evidence_root))
    monkeypatch.setattr(MacOSKeychain, "get_key", lambda self, vault_id: b"x" * 32)
    store = EvidenceStore(evidence_root, MacOSKeychain(), forbidden_roots=(vault.root,))
    item = store.put(EvidenceCapture(vault.vault_id, "conn_local", "src_local", "r1",
                                     "offline-private-canary"))
    args = ["--vault", str(vault.root), "--json", "evidence", "open", item["reference"],
            "--revision", item["revision"], "--connection", "conn_local"]
    assert main(args) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["result"]["content"] == "offline-private-canary"

    args[-1] = "conn_wrong"
    assert main(args) == 2
    assert "offline-private-canary" not in capsys.readouterr().out
