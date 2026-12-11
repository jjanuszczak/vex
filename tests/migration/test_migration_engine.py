import hashlib

from vex.migration import apply_import, plan_import
from vex.vault import load_snapshot, open_vault


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_plan_apply_retry_and_replan_are_stable(tmp_path):
    source = tmp_path / "legacy"
    destination = tmp_path / "private-vault"
    _write(
        source / "Organizations" / "Example.md",
        "---\nid: org_example\norganization-name: Example Org\n"
        "domain: example.test\n---\nOrganization body\n",
    )
    _write(
        source / "Accounts" / "Example-Account.md",
        '---\naccount-name: Example Account\norganization: "[[Organizations/Example]]"\n'
        "owner: test_owner\n---\nAccount body\n",
    )
    _write(
        source / "Notes" / "Reference.md",
        "---\nid: note_reference\ntitle: Reference\nnote-type: context\n"
        "owner: test_owner\n---\nSee [[Accounts/Example-Account]].\n",
    )

    manifest = plan_import(source, destination, {"default_owner": "test_owner"})
    assert not manifest["blocking_issues"]
    generated_id = next(row["id"] for row in manifest["records"] if row["type"] == "account")
    expected_id = "ACCOUNT_" + hashlib.sha256(b"Accounts/Example-Account.md").hexdigest()
    assert generated_id == expected_id

    result = apply_import(source, destination, manifest, actor_id="test_operator")
    assert result.outcome == "succeeded"
    retry = apply_import(source, destination, manifest, actor_id="test_operator")
    assert retry.model_dump() == result.model_dump()

    snapshot = load_snapshot(open_vault(destination))
    assert snapshot.valid
    assert len(snapshot.documents) == 3
    account = snapshot.documents[generated_id].record
    assert account.organization_id == "org_example"
    note = snapshot.documents["note_reference"]
    assert "[[Accounts/" in note.body

    second_plan = plan_import(source, destination, {"default_owner": "test_owner"})
    assert not second_plan["changes"]
    assert {row["disposition"] for row in second_plan["records"]} == {"identical"}


def test_override_replaces_invalid_legacy_id_and_preserves_it(tmp_path):
    source = tmp_path / "legacy"
    destination = tmp_path / "private-vault"
    rel = "Organizations/Example.md"
    _write(
        source / rel,
        "---\nid: invalid legacy id\norganization-name: Example Org\n---\n",
    )
    without_override = plan_import(source, destination, {"default_owner": "test_owner"})
    assert without_override["blocking_issues"]

    proposed_id = "ORGANIZATION_" + hashlib.sha256(rel.encode()).hexdigest()
    options = {
        "default_owner": "test_owner",
        "overrides": {rel: {"id": proposed_id}},
    }
    with_override = plan_import(source, destination, options)
    assert not with_override["blocking_issues"]
    assert with_override["records"][0]["frontmatter"]["legacy"]["legacy_id"] == "invalid legacy id"
