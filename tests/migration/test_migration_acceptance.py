"""L05 acceptance: full synthetic graph import, edge cases, failure and retry behavior."""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path

import pytest

from vex.migration import apply_import, plan_import
from vex.migration import engine as migration_engine
from vex.vault import apply_batch, initialize_vault, load_snapshot, open_vault

FIXTURES = Path(__file__).parents[1] / "fixtures" / "migration"
LEGACY = FIXTURES / "legacy"
BLOCKED = FIXTURES / "blocked"
OWNER = "owner_fixture"
ACTOR = "l05-test-operator"
RECORD_COUNT = 19


def test_full_graph_import_preserves_history_and_finance(tmp_path: Path):
    dest = tmp_path / "private-vault"
    manifest = plan_import(LEGACY, dest, {"default_owner": OWNER})
    assert manifest["blocking_issues"] == []
    assert manifest["counts"]["opportunity"] == 4
    assert manifest["source_root"] == str(LEGACY.resolve())
    assert manifest["destination_root"] == str(dest.resolve())

    result = apply_import(LEGACY, dest, manifest, actor_id=ACTOR)
    assert result.outcome == "succeeded"
    snapshot = load_snapshot(open_vault(dest))
    assert snapshot.valid
    docs = snapshot.documents
    assert len(docs) == RECORD_COUNT

    # Qualified Lead links: contact/organization required fields, converted
    # account/opportunities as related IDs, and resolved evidence.
    lead = docs["lead_jane"].record
    assert lead.contact_id == "contact_jane"
    assert lead.organization_id == "org_example"
    assert {"acct_example", "opp_advisory"} <= set(lead.related_ids)
    assert "src_proposal" in lead.evidence_ids
    assert lead.owner_id == OWNER

    contact = docs["contact_jane"].record
    assert contact.email_addresses == ["jane@examplecapital.test"]
    assert contact.phone_identifiers == ["+63 900 000 0000"]
    assert contact.organization_ids == ["org_example"]

    assert docs["acct_example"].record.organization_id == "org_example"
    org = docs["org_example"]
    assert org.record.title == "Example Capital"
    assert org.record.domain == "examplecapital.test"

    # Product inventory reused across two Opportunities; the Deal-side-only
    # link contributes a deduplicated Product line to the second pursuit.
    product = docs["deal_fintech"].record
    assert product.category == "investment_offering"
    assert product.availability_status == "available"
    advisory = docs["opp_advisory"].record
    investment = docs["opp_investment"].record
    assert advisory.product_lines[0].product_id == "deal_fintech"
    assert investment.product_lines[0].product_id == "deal_fintech"
    assert len(advisory.product_lines) == 1
    assert len(investment.product_lines) == 1
    # Buyer-specific offer/mandate terms stay on the Opportunity line; a
    # Deal-side-only link carries no buyer terms.
    assert advisory.product_lines[0].terms == "Strategic Advisory"
    assert investment.product_lines[0].terms is None

    # Precise raise/valuation amounts as decimal Money with the record currency.
    attrs = product.attributes
    assert attrs.target_raise.amount == 8000000
    assert attrs.target_raise.currency == "USD"
    assert attrs.valuation_cap.amount == 40000000
    assert attrs.valuation_cap.currency == "USD"
    assert attrs.founder_contact_ids == ["contact_jane"]
    assert attrs.related_account_ids == ["acct_example"]
    assert set(attrs.related_opportunity_ids) == {"opp_advisory", "opp_investment"}
    assert product.issuer_or_seller_id == "org_example"

    # Opportunity buyer fields, typed commercial value, source-lead/influencer links.
    assert advisory.organization_id == "org_example"
    assert advisory.account_id == "acct_example"
    assert advisory.contact_id == "contact_jane"
    assert advisory.commercial_value.amount == 120000
    assert advisory.commercial_value.currency == "USD"
    assert {"lead_jane", "contact_jane"} <= set(advisory.related_ids)
    assert "src_proposal" in advisory.evidence_ids

    # Alias disagreement: commercial-value wins and the conflict is recorded.
    conflict_row = next(row for row in manifest["records"] if row["id"] == "opp_value_conflict")
    warnings = conflict_row["frontmatter"]["legacy"].get("migration_warnings", [])
    assert any("commercial-value and deal-value disagree" in w for w in warnings)
    assert docs["opp_value_conflict"].record.commercial_value.amount == 5000

    # Engagement requires a won Opportunity; maps contracted value and dates.
    engagement = docs["eng_advisory"].record
    assert engagement.opportunity_id == "opp_retainer_mandate"
    assert engagement.contracted_value.amount == 240000
    assert engagement.contracted_value.currency == "USD"
    assert engagement.start_date == date(2026, 7, 1)
    assert engagement.end_date == date(2026, 12, 31)
    assert {"org_example", "acct_example", "contact_jane"} <= set(engagement.related_ids)

    # Finance chain: workstream -> engagement; invoice links workstream/retainer;
    # payment resolves its invoice; unmodeled fields stay under legacy.
    assert docs["ws_delivery"].record.engagement_id == "eng_advisory"
    retainer = docs["ret_monthly"].record
    assert retainer.engagement_id == "eng_advisory"
    assert retainer.amount.amount == 20000
    assert retainer.amount.currency == "USD"
    assert retainer.cadence == "monthly"
    assert retainer.period_start == date(2026, 7, 1)
    assert retainer.period_end == date(2026, 12, 31)
    invoice = docs["inv_july"].record
    assert invoice.engagement_id == "eng_advisory"
    assert {"ws_delivery", "ret_monthly"} <= set(invoice.related_ids)
    assert invoice.amount.amount == 20000
    assert invoice.issue_date == date(2026, 7, 1)
    assert invoice.due_date == date(2026, 7, 31)
    assert invoice.legacy["invoice-number"] == "INV-001"
    payment = docs["pay_july"].record
    assert payment.invoice_ids == ["inv_july"]
    assert payment.amount.amount == 20000
    assert payment.received_date == date(2026, 7, 15)
    assert payment.payment_method == "wire"
    assert payment.status == "received"

    # Source artifact keeps F02 wrapper fields and resolves the summary-note link.
    source = docs["src_proposal"].record
    assert source.source_system == "gmail"
    assert source.source_type == "email_message"
    assert source.external_id == "msg_001"
    assert source.revision == "1"
    assert "note_context" in source.related_ids

    # Activity, task and inbox mappings.
    assert docs["act_intro"].record.activity_kind == "call"
    assert docs["act_intro"].record.occurred_at is not None
    # A bare-name frontmatter reference resolves to the unique contact.
    assert "contact_jane" in docs["act_intro"].record.related_ids
    task = docs["task_review"].record
    assert task.status == "completed"
    assert task.due_on == date(2026, 12, 1)
    assert task.review_on == date(2026, 12, 5)
    assert docs["inbox_raw"].record.status == "new"
    assert docs["inbox_raw"].record.captured_at is not None

    # Note body text preserved; links rewritten; code fence untouched; evidence link.
    note = docs["note_context"]
    assert note.record.note_kind == "context"
    assert note.record.evidence_ids == ["act_intro"]
    body = note.body
    assert "[[Organizations/example-capital--" in body
    assert "|Example-Capital]]" in body
    assert "[[Contacts/jane-doe--" in body and "|Jane Doe]]" in body
    assert "#summary" in body
    assert "[[Notes/Does-Not-Exist]]" in body
    assert "[[Activities/Intro-Call]] inside a code fence stays untouched." in body
    note_row = next(row for row in manifest["records"] if row["id"] == "note_context")
    assert any("unresolved body link" in w for w in note_row["warnings"])


def test_blocked_tree_reports_each_edge_case(tmp_path: Path):
    manifest = plan_import(BLOCKED, tmp_path / "dest", {"default_owner": OWNER})
    issues = manifest["blocking_issues"]
    assert any("lead requires contact_id or organization_id" in i for i in issues)
    assert any("waiting task lacks a review date" in i for i in issues)
    assert any("unknown task status; requires review" in i for i in issues)
    assert any("required amount lacks a currency" in i for i in issues)
    assert any("ambiguous amount syntax for amount" in i for i in issues)
    assert sum("account.organization_id" in i for i in issues) == 2
    blocked_ids = {row["id"] for row in manifest["records"] if row["disposition"] == "blocked"}
    assert {"lead_early", "task_waiting", "task_cancelled", "ret_no_currency",
            "inv_ambiguous", "acct_ambiguous", "acct_missing"} <= blocked_ids
    assert any("invalid explicit legacy ID" in i
               for row in manifest["records"] for i in row["blocking_issues"])
    assert manifest["exclusions"] == [
        {"path": "Accounts/Broken.md", "reason": "parse failure: ScannerError"}
    ]
    with pytest.raises(ValueError, match="blocking issues"):
        apply_import(BLOCKED, tmp_path / "dest", manifest, actor_id=ACTOR)


def test_write_failure_leaves_no_partial_candidate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import vex.vault.engine as vault_engine

    dest = tmp_path / "dest"
    manifest = plan_import(LEGACY, dest, {"default_owner": OWNER})
    assert manifest["blocking_issues"] == []

    real_replace = os.replace
    calls = {"n": 0}

    def failing_replace(src, dst, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("simulated write failure")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(vault_engine.os, "replace", failing_replace)
    with pytest.raises(OSError, match="simulated write failure"):
        apply_import(LEGACY, dest, manifest, actor_id=ACTOR)

    # Only the first two records landed; the durable journal remains.
    assert len(list(dest.rglob("*.md"))) == 2
    assert list((dest / ".git" / "vex-journal").glob("*.json"))

    # Recovery replays the journal; no partial candidate is accepted.
    snapshot = load_snapshot(open_vault(dest))
    assert snapshot.valid
    assert len(snapshot.documents) == RECORD_COUNT

    monkeypatch.undo()
    retry = apply_import(LEGACY, dest, manifest, actor_id=ACTOR)
    assert retry.outcome == "succeeded"
    assert len(load_snapshot(open_vault(dest)).documents) == RECORD_COUNT


def test_reapply_and_replan_are_byte_identical(tmp_path: Path):
    dest = tmp_path / "dest"
    manifest = plan_import(LEGACY, dest, {"default_owner": OWNER})
    first = apply_import(LEGACY, dest, manifest, actor_id=ACTOR)
    retry = apply_import(LEGACY, dest, manifest, actor_id=ACTOR)
    assert retry.model_dump() == first.model_dump()

    snapshot = load_snapshot(open_vault(dest))
    before = {doc.path: doc.raw for doc in snapshot.documents.values()}

    second = plan_import(LEGACY, dest, {"default_owner": OWNER})
    assert second["changes"] == []
    assert {row["disposition"] for row in second["records"]} == {"identical"}
    assert second["counts"] == manifest["counts"]

    after_snapshot = load_snapshot(open_vault(dest))
    after = {doc.path: doc.raw for doc in after_snapshot.documents.values()}
    assert after == before
    assert len(after) == RECORD_COUNT


def test_destination_collision_is_a_reviewable_conflict(tmp_path: Path):
    dest = tmp_path / "dest"
    vault = initialize_vault(dest, "vault_migration_test")
    # Seed the organization the collision references so the graph stays valid.
    apply_batch(
        vault,
        [{
            "operation": "create",
            "frontmatter": {
                "schema_version": 1, "id": "org_example", "type": "organization",
                "title": "Example Capital", "owner_id": OWNER, "domain": "examplecapital.test",
            },
            "body": "",
        }],
        actor_id=ACTOR,
        operation_id="op-collision-org",
    )
    apply_batch(
        vault,
        [{
            "operation": "create",
            "frontmatter": {
                "schema_version": 1, "id": "opp_advisory", "type": "opportunity",
                "title": "Different advisory", "owner_id": OWNER,
                "stage": "discovery", "organization_id": "org_example",
            },
            "body": "Pre-existing destination record.\n",
        }],
        actor_id=ACTOR,
        operation_id="op-collision-seed",
    )
    manifest = plan_import(LEGACY, dest, {"default_owner": OWNER})
    collision = next(row for row in manifest["records"] if row["id"] == "opp_advisory")
    assert collision["disposition"] == "conflict"
    assert "destination has a different record with this ID" in collision["blocking_issues"]
    with pytest.raises(ValueError, match="blocking issues"):
        apply_import(LEGACY, dest, manifest, actor_id=ACTOR)


def test_cli_plan_then_apply_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    dest = tmp_path / "dest"
    manifest_path = tmp_path / "manifest.json"
    monkeypatch.setattr(
        sys, "argv",
        ["vex.migration", "plan", "--source", str(LEGACY), "--vault", str(dest),
         "--manifest", str(manifest_path), "--default-owner", OWNER],
    )
    migration_engine.main()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["blocking_issues"] == []
    assert manifest["manifest_digest"]

    monkeypatch.setattr(
        sys, "argv",
        ["vex.migration", "apply", "--source", str(LEGACY), "--vault", str(dest),
         "--manifest", str(manifest_path), "--actor-id", ACTOR],
    )
    migration_engine.main()
    snapshot = load_snapshot(open_vault(dest))
    assert snapshot.valid
    assert len(snapshot.documents) == RECORD_COUNT


def test_cli_overrides_recorded_and_honored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    dest = tmp_path / "dest"
    manifest_path = tmp_path / "manifest.json"
    overrides_path = tmp_path / "overrides.json"
    overrides = {"Inbox/Raw-Notes.md": {"id": "inbox_custom"}}
    overrides_path.write_text(json.dumps(overrides), encoding="utf-8")
    monkeypatch.setattr(
        sys, "argv",
        ["vex.migration", "plan", "--source", str(LEGACY), "--vault", str(dest),
         "--manifest", str(manifest_path), "--default-owner", OWNER,
         "--overrides", str(overrides_path)],
    )
    migration_engine.main()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["options"]["overrides"] == overrides
    inbox = next(row for row in manifest["records"] if row["source_path"] == "Inbox/Raw-Notes.md")
    assert inbox["id"] == "inbox_custom"


def test_cli_rejects_unknown_override_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    overrides_path = tmp_path / "overrides.json"
    overrides_path.write_text(json.dumps({"Notes/Nope.md": {"id": "x"}}), encoding="utf-8")
    monkeypatch.setattr(
        sys, "argv",
        ["vex.migration", "plan", "--source", str(LEGACY), "--vault", str(tmp_path / "dest"),
         "--manifest", str(tmp_path / "m.json"), "--overrides", str(overrides_path)],
    )
    with pytest.raises(ValueError, match="unknown source paths"):
        migration_engine.main()


def test_cli_default_currency_resolves_missing_currency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    manifest_path = tmp_path / "m.json"
    monkeypatch.setattr(
        sys, "argv",
        ["vex.migration", "plan", "--source", str(BLOCKED), "--vault", str(tmp_path / "dest"),
         "--manifest", str(manifest_path), "--default-owner", OWNER,
         "--default-currency", "USD"],
    )
    migration_engine.main()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    retainer = next(row for row in manifest["records"] if row["id"] == "ret_no_currency")
    assert "required amount lacks a currency" not in retainer["blocking_issues"]
    assert retainer["frontmatter"]["amount"]["currency"] == "USD"
    assert retainer["disposition"] == "create"