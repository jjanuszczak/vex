"""CS05 shared fixtures for the case queue tests: synthetic, credential-free.

Two Git-backed vaults and two actors with overlapping display names are built
deterministically at a fixed clock. Canaries mark restricted source text,
attachment names, and case existence in the wrong vault so every surface can be
scanned for leaks. No private vault data, credentials, or provider payloads.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

# Fixed evaluation instant for deterministic deadline views and counts.
FIXED_NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)

CANARY_RESTRICTED_TEXT = "CANARY-RESTRICTED-7391"
CANARY_ATTACHMENT_NAME = "CANARY-attachment-5582.pdf"
CANARY_BETA_CASE = "CANARY-BETA-4412"
CANARY_TENANT_LABEL = "TENANT-CANARY-9317"

DIRECTORY_BY_TYPE = {
    "case": "Cases",
    "case_event": "Case-Events",
    "account": "Accounts",
    "organization": "Organizations",
    "contact": "Contacts",
    "product": "Products",
    "activity": "Activities",
    "task": "Tasks",
    "note": "Notes",
    "source_artifact": "Source-Artifacts",
}


def _iso(moment: datetime) -> str:
    return moment.isoformat()


def _record_files(root: Path, records: list[tuple[dict[str, Any], str]]) -> None:
    """Write each record as Markdown with YAML frontmatter under its type dir."""
    for frontmatter, body in records:
        directory = DIRECTORY_BY_TYPE[frontmatter["type"]]
        target = root / directory / f"{frontmatter['id']}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        frontmatter = dict(frontmatter)
        frontmatter["schema_version"] = 1
        text = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True)
        target.write_text(f"---\n{text}---\n{body}\n", encoding="utf-8")


def _git_vault(root: Path, vault_id: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "vex-vault.json").write_text(
        json.dumps({"format_version": 1, "vault_id": vault_id}), encoding="utf-8")
    for args in (["init", "-q", "-b", "accepted", str(root)],
                 ["-C", str(root), "config", "user.email", "fixture@example.test"],
                 ["-C", str(root), "config", "user.name", "Case Fixture"],
                 ["-C", str(root), "add", "-A"],
                 ["-C", str(root), "commit", "-qm", "bootstrap case fixtures"]):
        subprocess.run(["git", *args], check=True, capture_output=True)


def _base(frontmatter: dict[str, Any], *, owner: str = "user_fixture") -> dict[str, Any]:
    record = {"id": frontmatter.pop("id"), "type": frontmatter.pop("type"),
              "title": frontmatter.pop("title"), "owner_id": owner}
    record.update(frontmatter)
    return record


def _case_event(case_id: str, event_id: str, kind: str, sequence: int,
                occurred_at: datetime, actor: str, **extra: Any) -> dict[str, Any]:
    record = _base({"id": event_id, "type": "case_event", "title": f"{kind} on {case_id}"},
                   owner=actor)
    record.update({
        "case_id": case_id, "event_kind": kind, "sequence": sequence, "actor_id": actor,
        "occurred_at": _iso(occurred_at), "recorded_at": _iso(occurred_at + timedelta(minutes=1)),
    })
    record.update(extra)
    return record


def vault_a_records(now: datetime = FIXED_NOW) -> list[tuple[dict[str, Any], str]]:
    """Vault A: the shared support vault under test."""
    records: list[tuple[dict[str, Any], str]] = []
    records.append((_base({"id": "org-alpha", "type": "organization", "title": "Alpha Holdings"}), ""))
    records.append((_base({"id": "org-gamma", "type": "organization", "title": "Gamma Industries"}), ""))
    records.append((_base({"id": "prod-alpha-portal",
                           "type": "product", "title": "Alpha portal",
                           "category": "portal", "availability_status": "available"}), ""))
    records.append((_base({"id": "acct-alpha", "type": "account",
                           "title": "Alpha managed account", "organization_id": "org-alpha"}), ""))
    records.append((_base({"id": "acct-gamma", "type": "account",
                           "title": "Gamma managed account", "organization_id": "org-gamma"}), ""))
    records.append((_base({"id": "contact-reporter", "type": "contact",
                           "title": "Reporter Person", "email_addresses": ["rep@example.test"]}), ""))

    # P1 in-progress, assigned, deadline approaching within the window.
    records.append((_base({
        "id": "case-critical-p1", "type": "case", "title": "Checkout outage for Alpha",
        "account_id": "acct-alpha", "reporter_contact_id": "contact-reporter",
        "reporter_authority": "verified", "impact_extent": "organization",
        "workaround_available": "unavailable", "urgency": "critical",
        "classification": "suspected_defect", "severity": "critical", "priority": "P1",
        "queue_key": "cs-critical", "assignee_state": "assigned", "assignee_id": "agent-two",
        "received_at": _iso(now - timedelta(days=2)),
        "received_at_provenance": "verified_provider", "status": "in_progress",
        "product_id": "prod-alpha-portal",
        "deployment_label": CANARY_TENANT_LABEL,
        "external_links": [
            {"namespace": "helpdesk", "kind": "incident", "external_id": "HD-900"},
            {"namespace": "internal-wiki", "kind": "defect", "external_id": "WIKI-77"},
        ],
        "evidence_ids": ["src-canary-restricted"],
    }, owner="agent-one"), ""))
    records.append((_case_event("case-critical-p1", "evt-p1-opened", "opened", 1,
                                now - timedelta(days=2), "agent-one"), ""))
    records.append((_case_event("case-critical-p1", "evt-p1-ack", "acknowledged", 2,
                                now - timedelta(days=1, hours=-2), "agent-two"), ""))
    records.append((_case_event("case-critical-p1", "evt-p1-contact", "substantive_contact", 3,
                                now - timedelta(hours=20), "agent-two"), ""))

    # P2 unassigned new case with a distant review time.
    records.append((_base({
        "id": "case-unassigned-p2", "type": "case", "title": "Billing question for Gamma",
        "account_id": "acct-gamma", "reporter_authority": "unknown",
        "impact_extent": "single_user", "workaround_available": "available",
        "urgency": "low", "classification": "question", "severity": "low",
        "priority": "P2", "queue_key": "cs-tier1", "assignee_state": "unassigned",
        "received_at": _iso(now - timedelta(days=1)),
        "received_at_provenance": "operator_reported", "status": "new",
    }, owner="queue-steward"), ""))
    records.append((_case_event("case-unassigned-p2", "evt-p2-opened", "opened", 1,
                                now - timedelta(days=1), "queue-steward"), ""))

    # P3 waiting on customer with a review time already past: breached.
    records.append((_base({
        "id": "case-waiting-p3", "type": "case", "title": "Access request stalled",
        "account_id": "acct-alpha", "reporter_authority": "reviewed",
        "impact_extent": "team", "workaround_available": "partial", "urgency": "moderate",
        "classification": "service_request", "severity": "moderate", "priority": "P3",
        "queue_key": "cs-tier1", "assignee_state": "assigned", "assignee_id": "agent-two",
        "received_at": _iso(now - timedelta(days=3)),
        "received_at_provenance": "verified_message_header", "status": "waiting_customer",
        "waiting_reason": "awaiting customer confirmation",
        "next_review_at": _iso(now - timedelta(hours=1)),
    }, owner="agent-one"), ""))
    records.append((_case_event("case-waiting-p3", "evt-p3-opened", "opened", 1,
                                now - timedelta(days=3), "agent-one"), ""))
    records.append((_case_event("case-waiting-p3", "evt-p3-waiting", "waiting", 2,
                                now - timedelta(days=2), "agent-two",
                                waiting_reason="awaiting customer confirmation",
                                next_review_at=_iso(now - timedelta(hours=1))), ""))

    # P4 resolved with a recent material outcome for the account context.
    records.append((_base({
        "id": "case-resolved-p4", "type": "case", "title": "Report export fixed",
        "account_id": "acct-alpha", "reporter_authority": "verified",
        "impact_extent": "team", "workaround_available": "unavailable", "urgency": "moderate",
        "classification": "suspected_defect", "severity": "moderate", "priority": "P4",
        "queue_key": "cs-tier2", "assignee_state": "assigned", "assignee_id": "agent-two",
        "received_at": _iso(now - timedelta(days=6)),
        "received_at_provenance": "verified_provider", "status": "resolved",
        "resolution_reason_code": "defect_fixed",
        "outcome_summary": "Export pipeline repaired; customer confirmed.",
        "customer_notified_event_id": "evt-p4-contact",
        "updated_at": _iso(now - timedelta(days=1)),
    }, owner="agent-one"), ""))
    records.append((_case_event("case-resolved-p4", "evt-p4-opened", "opened", 1,
                                now - timedelta(days=6), "agent-one"), ""))
    records.append((_case_event("case-resolved-p4", "evt-p4-contact", "substantive_contact", 2,
                                now - timedelta(days=2), "agent-two"), ""))
    records.append((_case_event("case-resolved-p4", "evt-p4-resolution", "resolution", 3,
                                now - timedelta(days=1), "agent-two",
                                resolution_reason_code="defect_fixed",
                                outcome_summary="Export pipeline repaired; customer confirmed."), ""))

    # Closed case in the second account and queue.
    records.append((_base({
        "id": "case-closed-p4", "type": "case", "title": "Guidance question answered",
        "account_id": "acct-gamma", "reporter_authority": "unknown",
        "impact_extent": "single_user", "workaround_available": "unknown",
        "urgency": "low", "classification": "question", "severity": "low",
        "priority": "P4", "queue_key": "cs-tier2", "assignee_state": "assigned",
        "assignee_id": "agent-two", "received_at": _iso(now - timedelta(days=10)),
        "received_at_provenance": "unverified", "status": "closed",
        "resolution_reason_code": "answered", "outcome_summary": "Guidance delivered.",
        "supervisor_exception": "customer_notified_via_channel",
        "updated_at": _iso(now - timedelta(days=8)),
    }, owner="agent-one"), ""))
    records.append((_case_event("case-closed-p4", "evt-closed-opened", "opened", 1,
                                now - timedelta(days=10), "agent-one"), ""))
    records.append((_case_event("case-closed-p4", "evt-closed-closure", "closure", 2,
                                now - timedelta(days=8), "agent-two"), ""))

    # Case-linked work: activities, task, internal note.
    records.append((_base({
        "id": "act-customer-update", "type": "activity", "title": "Customer update sent",
        "activity_kind": "customer_update", "status": "completed",
        "occurred_at": _iso(now - timedelta(hours=20)), "related_ids": ["case-critical-p1"],
    }, owner="agent-two"), ""))
    records.append((_base({
        "id": "act-internal-call", "type": "activity", "title": "Internal engineering call",
        "activity_kind": "internal_call", "status": "completed",
        "occurred_at": _iso(now - timedelta(hours=22)), "related_ids": ["case-critical-p1"],
    }, owner="agent-one"), ""))
    records.append((_base({
        "id": "task-followup", "type": "task", "title": "Follow up on defect fix",
        "status": "todo", "related_ids": ["case-critical-p1"],
    }, owner="agent-two"), ""))
    records.append((_base({
        "id": "note-internal", "type": "note", "title": "Internal investigation summary",
        "note_kind": "internal", "related_ids": ["case-critical-p1"],
    }, owner="agent-one"), ""))

    # Restricted source text and attachment name stay behind approved metadata.
    records.append((_base({
        "id": "src-canary-restricted", "type": "source_artifact",
        "title": "Restricted intake attachment",
        "source_kind": "file",
        "origin": {"provider": "google_drive", "connection_id": "conn_support_drive",
                   "object_kind": "file", "object_id": "drive_case_attachment",
                   "revision": "1"},
        "captured_at": _iso(now - timedelta(days=2)),
        "visibility": "vault",
        "details": {"name": CANARY_ATTACHMENT_NAME, "media_type": "application/pdf"},
    }, owner="agent-one"), f"Restricted body text: {CANARY_RESTRICTED_TEXT}"))
    return records


def vault_b_records(now: datetime = FIXED_NOW) -> list[tuple[dict[str, Any], str]]:
    """Vault B: a second vault whose case existence must not leak into vault A."""
    records: list[tuple[dict[str, Any], str]] = []
    records.append((_base({"id": "org-beta", "type": "organization", "title": "Beta Company"}), ""))
    records.append((_base({"id": "acct-beta", "type": "account",
                           "title": "Beta account", "organization_id": "org-beta"}), ""))
    records.append((_base({
        "id": "case-beta-secret", "type": "case",
        "title": f"Beta secret escalation {CANARY_BETA_CASE}",
        "account_id": "acct-beta", "reporter_authority": "unknown",
        "impact_extent": "team", "workaround_available": "unknown", "urgency": "high",
        "classification": "service_request", "severity": "high", "priority": "P2",
        "queue_key": "cs-beta", "assignee_state": "unassigned",
        "received_at": _iso(now - timedelta(days=1)),
        "received_at_provenance": "unverified", "status": "new",
    }, owner="agent-one"), ""))
    records.append((_case_event("case-beta-secret", "evt-beta-opened", "opened", 1,
                                now - timedelta(days=1), "agent-one"), ""))
    return records


def build_git_vault(root: Path, vault_id: str,
                    records: list[tuple[dict[str, Any], str]]) -> Path:
    _record_files(root, records)
    _git_vault(root, vault_id)
    return root


# Set the approaching-deadline review time on the P1 case after event records.
def _apply_case_review_times(records: list[tuple[dict[str, Any], str]],
                             now: datetime = FIXED_NOW) -> None:
    for frontmatter, body in records:
        if frontmatter.get("id") == "case-critical-p1":
            frontmatter["next_review_at"] = _iso(now + timedelta(hours=2))
        if frontmatter.get("id") == "case-unassigned-p2":
            frontmatter["next_review_at"] = _iso(now + timedelta(days=10))


def build_fixture_pair(tmp_path: Path) -> dict[str, Path]:
    """Build both fixture vaults under tmp_path and return their roots."""
    records_a = vault_a_records()
    _apply_case_review_times(records_a)
    root_a = build_git_vault(tmp_path / "vault-a", "cs-queue-a", records_a)
    records_b = vault_b_records()
    root_b = build_git_vault(tmp_path / "vault-b", "cs-queue-b", records_b)
    return {"vault_a": root_a, "vault_b": root_b}


__all__ = [
    "CANARY_ATTACHMENT_NAME",
    "CANARY_BETA_CASE",
    "CANARY_RESTRICTED_TEXT",
    "CANARY_TENANT_LABEL",
    "FIXED_NOW",
    "build_fixture_pair",
    "build_git_vault",
    "vault_a_records",
    "vault_b_records",
]
