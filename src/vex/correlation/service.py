"""Provider-neutral thread context and meeting evidence correlation."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from vex.intake import accepted_sources
from vex.source_contract import meeting_lineage_key
from vex.source_contract import SourceInput
from vex.source_contract.models import SourceArtifactFields
from vex.vault import Vault, load_snapshot


def _state_path(vault: Vault) -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    path = base / "vex" / "correlation" / vault.vault_id / "state.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _db(vault: Vault, path: str | Path | None = None) -> sqlite3.Connection:
    db = sqlite3.connect(path or _state_path(vault), timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
      CREATE TABLE IF NOT EXISTS aliases(loser TEXT PRIMARY KEY, survivor TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS links(source_id TEXT PRIMARY KEY, target_id TEXT, rejected INTEGER NOT NULL DEFAULT 0,
        actor TEXT NOT NULL, reason TEXT NOT NULL, revisions TEXT NOT NULL);
    """)
    return db


def _sources(vault: Vault, state_path: str | Path | None = None) -> list[dict[str, Any]]:
    rows = accepted_sources(vault, state_path=state_path)
    return [r for r in rows if not r.get("deleted") and r.get("fields")]


def build_candidate_context(vault: Vault, source: SourceInput) -> dict[str, Any]:
    """Correlate an unpublished candidate against current CRM and accepted sources."""
    snapshot = load_snapshot(vault)
    contacts = []
    candidates = []
    if source.source_kind == "email_message" and source.details is not None:
        sender = source.details.sender.casefold()
        contacts = [{"record_id": doc.id, "revision": doc.revision}
            for doc in snapshot.documents.values() if doc.record.type == "contact"
            and sender in {email.casefold() for email in doc.record.email_addresses}]
    elif source.source_kind == "calendar_event" and source.details is not None:
        occurrence = source.details.occurrence_ref
        if occurrence:
            candidates = [{"record_id": doc.id, "revision": doc.revision}
                for doc in snapshot.documents.values() if doc.source_fields
                and doc.source_fields.source_kind == "calendar_event"
                and doc.source_fields.details.occurrence_ref == occurrence]
    return {"status": "exact" if len(contacts) == 1 else "candidate" if contacts or candidates else "unresolved",
            "contact_matches": contacts, "occurrence_matches": candidates,
            "candidate_revision": source.origin.revision}


def _identity(row: dict[str, Any]) -> tuple[str, str, str, str]:
    o = row["fields"]["origin"]
    details = row["fields"]["details"]
    scope = details.get("conversation_ref", "mailbox") if row["fields"]["source_kind"] in {"email_message", "chat_message"} else ""
    return o["provider"], o["connection_id"], scope, o["object_id"]


def _lineage(row: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    f = row["fields"]
    d = f["details"]
    native = d.get("thread_ref")
    parent = d.get("reply_to_ref")
    return native, parent, d.get("conversation_ref")


def _group(rows: list[dict[str, Any]], start: dict[str, Any], vault_id: str) -> tuple[str, list[dict[str, Any]], list[str]]:
    scope = _identity(start)[:3]
    scoped = [r for r in rows if _identity(r)[:3] == scope]
    by_message: dict[str, list[dict[str, Any]]] = {}
    for row in scoped:
        by_message.setdefault(_identity(row)[3], []).append(row)
    native, _, _ = _lineage(start)
    members: dict[str, dict[str, Any]] = {}
    unresolved: set[str] = set()
    if native:
        members.update({r["artifact_id"]: r for r in scoped if _lineage(r)[0] == native})
    else:
        members[start["artifact_id"]] = start
    changed = True
    while changed:
        changed = False
        member_ids = set(members)
        member_native = {_lineage(r)[0] for r in members.values()} - {None}
        for row in scoped:
            if row["artifact_id"] in member_ids:
                continue
            row_native, parent, _ = _lineage(row)
            children_of_members = parent is not None and any(
                _identity(parent_row)[3] == parent for parent_row in members.values()
            )
            parent_is_member = any(
                _identity(row)[3] == _lineage(parent_row)[1]
                for parent_row in members.values() if _lineage(parent_row)[1]
            )
            parent_rows = by_message.get(parent or "", [])
            parent_native = {_lineage(parent_row)[0] for parent_row in parent_rows} - {None}
            if parent_rows and row_native and parent_native and parent_native.isdisjoint({row_native}):
                unresolved.add(f"cross_thread_link:{row['artifact_id']}")
            if not (children_of_members or parent_is_member):
                continue
            if (row_native and member_native and row_native not in member_native) or (
                parent_native and member_native and parent_native.isdisjoint(member_native)
            ):
                unresolved.add(f"cross_thread_link:{row['artifact_id']}")
                continue
            members[row["artifact_id"]] = row
            changed = True
    # Explicit reply references are opaque IDs scoped to provider, connection and conversation.
    for row in members.values():
        parent = _lineage(row)[1]
        if parent and parent not in by_message:
            unresolved.add("missing_parent")
    # Detect cycles by following each member's parent chain.
    for row in members.values():
        seen: set[str] = set()
        current = row
        while True:
            message_id = _identity(current)[3]
            if message_id in seen:
                unresolved.add("reply_cycle")
                break
            seen.add(message_id)
            parent = _lineage(current)[1]
            matches = by_message.get(parent or "", [])
            if not matches:
                break
            current = matches[0]
    root = start
    seen_roots: set[str] = set()
    while _lineage(root)[1]:
        parent = _lineage(root)[1]
        if parent in seen_roots:
            break
        seen_roots.add(parent)
        matches = by_message.get(parent, [])
        if not matches or matches[0]["artifact_id"] not in members:
            break
        root = matches[0]
    if native:
        group_key = [vault_id, *scope, "thread", native]
    else:
        group_key = [vault_id, *scope, "reply", _identity(root)[3]]
    group_id = "thread_" + hashlib.sha256(json.dumps(group_key, separators=(",", ":")).encode()).hexdigest()[:20]
    ordered = sorted(members.values(), key=lambda r: (r["fields"]["details"].get("sent_at", ""), r["artifact_id"]))
    return group_id, ordered, sorted(unresolved)


def _citations(vault: Vault, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    snap = load_snapshot(vault)
    return [{"source_id": r["artifact_id"], "revision": r["revision"],
             "event_time": r["fields"]["details"].get("sent_at") or r["fields"]["details"].get("observed_at"),
             "provenance_url": r["fields"]["origin"].get("url"),
             "evidence_available": bool(r.get("evidence_available")),
             "deleted": bool(r.get("deleted"))}
            for r in rows if r["artifact_id"] in snap.documents and snap.documents[r["artifact_id"]].source_fields]


def build_message_context(vault: Vault, source_id: str, *, state_path: str | Path | None = None) -> dict[str, Any]:
    rows = _sources(vault, state_path)
    start = next((r for r in rows if r["artifact_id"] == source_id), None)
    if start is None:
        raise KeyError(source_id)
    group_id, members, unresolved = _group(rows, start, vault.vault_id)
    db = _db(vault, state_path)
    try:
        aliases = dict(db.execute("SELECT loser,survivor FROM aliases"))
        while group_id in aliases:
            group_id = aliases[group_id]
    finally:
        db.close()
    # A missing restricted payload does not expose it; the typed projection remains citeable.
    rev = hashlib.sha256(json.dumps(sorted((r["artifact_id"], r["revision"]) for r in members), separators=(",", ":")).encode()).hexdigest()
    return {"group_id": group_id, "revision": "sha256:" + rev,
            "citations": _citations(vault, members), "partial_reasons": unresolved,
            "restricted_evidence_unavailable": any(not r.get("evidence_available") for r in members)}


def refresh_thread_brief(vault: Vault, source_id: str, *, state_path: str | Path | None = None) -> dict[str, Any]:
    context = build_message_context(vault, source_id, state_path=state_path)
    rows = _sources(vault, state_path)
    _, members, _ = _group(rows, next(r for r in rows if r["artifact_id"] == source_id), vault.vault_id)
    context["new_source_ids"] = sorted(r["artifact_id"] for r in members)
    context["contributions"] = [{"source_id": r["artifact_id"], "event_time": r["fields"]["details"].get("sent_at"), "contribution_available": False} for r in members]
    return context


def correlate_meeting(vault: Vault, source_id: str, *, state_path: str | Path | None = None) -> dict[str, Any]:
    rows = _sources(vault, state_path)
    start = next((r for r in rows if r["artifact_id"] == source_id), None)
    if start is None:
        raise KeyError(source_id)
    f = SourceArtifactFields.model_validate(start["fields"])
    lineage = meeting_lineage_key(f)
    candidates = []
    if lineage:
        candidates = [r for r in rows if r["artifact_id"] != source_id and r["fields"].get("source_kind") in {"calendar_event", "meeting_note"} and r["fields"].get("details", {}).get("meeting_ref") == lineage]
    # Reused lineage across occurrences is ambiguous; do not auto-link.
    occurrence_keys = {r["fields"]["details"].get("occurrence_ref") or r["fields"]["origin"]["object_id"] for r in candidates if r["fields"]["source_kind"] == "calendar_event"}
    status = "exact" if lineage and len(occurrence_keys) == 1 and candidates else "candidate" if candidates or lineage else "unresolved"
    units: dict[str, list[str]] = {}
    evidence_rows = [start, *candidates]
    for r in list(evidence_rows):
        d, origin = r["fields"]["details"], r["fields"]["origin"]
        unit = origin["object_id"]
        if origin["provider"] == "google_meet" and d.get("backing_file_ref"):
            file_match = next((x for x in rows if x["fields"]["origin"]["provider"] == "google_drive" and x["fields"]["origin"]["object_id"] == d["backing_file_ref"]), None)
            if file_match:
                evidence_rows.append(file_match)
                unit = "drive:" + d["backing_file_ref"]
                units.setdefault(unit, []).append(file_match["artifact_id"])
        units.setdefault(unit, []).append(r["artifact_id"])
    snap = load_snapshot(vault)
    activity_matches = [doc.id for doc in snap.documents.values() if doc.record.type == "activity" and set(doc.record.evidence_ids) & {r["artifact_id"] for r in evidence_rows}]
    return {"status": status, "reason_codes": [] if status == "exact" else ["meeting_lineage_ambiguous" if candidates else "meeting_lineage_unresolved"],
            "source_ids": [r["artifact_id"] for r in [start, *candidates]], "evidence_units": [{"unit_id": k, "source_ids": sorted(v)} for k,v in sorted(units.items())],
            "activity_id": activity_matches[0] if len(activity_matches) == 1 else None,
            "activity_conflict": len(activity_matches) > 1, "citations": _citations(vault, evidence_rows)}


def record_reviewed_link(vault: Vault, candidate: dict[str, Any], expected_context_revision: str, actor: str, *, state_path: str | Path | None = None) -> dict[str, Any]:
    source_ids = sorted(set(candidate["source_ids"]))
    current = [r for r in _sources(vault, state_path) if r["artifact_id"] in source_ids]
    current_rev = "sha256:" + hashlib.sha256(json.dumps(sorted((r["artifact_id"], r["revision"]) for r in current), separators=(",", ":")).encode()).hexdigest()
    if current_rev != expected_context_revision or len(current) != len(source_ids):
        return {"status": "stale", "revision": current_rev}
    db = _db(vault, state_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        for sid in source_ids:
            db.execute("INSERT OR REPLACE INTO links(source_id,target_id,rejected,actor,reason,revisions) VALUES(?,?,?,?,?,?)",
                       (sid, candidate.get("target_id"), int(bool(candidate.get("rejected"))), actor, candidate.get("reason", "reviewed"), json.dumps({r["artifact_id"]: r["revision"] for r in current}, sort_keys=True)))
        db.commit()
    finally:
        db.close()
    return {"status": "recorded", "source_ids": source_ids, "target_id": candidate.get("target_id"), "rejected": bool(candidate.get("rejected")), "actor": actor, "revision": current_rev}
