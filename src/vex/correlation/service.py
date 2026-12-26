"""Provider-neutral thread context and meeting evidence correlation."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable

from vex.intake import accepted_sources
from vex.source_contract import meeting_lineage_key
from vex.source_contract import SourceInput
from vex.source_contract.models import SourceArtifactFields
from vex.vault import Vault, load_snapshot

# Deterministic isolation of quoted history and signatures before a contribution.
_QUOTE_LINE = re.compile(r"^\s*>")
_ORIGINAL_MESSAGE = re.compile(r"^\s*-{3,}\s*Original Message\s*-{3,}\s*$", re.IGNORECASE)
_RULE_SEPARATOR = re.compile(r"^\s*_{5,}\s*$")
_ON_WROTE = re.compile(r"^On .{0,300} wrote:\s*$", re.IGNORECASE)
_SIGNATURE = re.compile(r"^\s*--\s*$")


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
      CREATE TABLE IF NOT EXISTS groups(group_id TEXT PRIMARY KEY, issued_seq INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS group_members(group_id TEXT NOT NULL, artifact_id TEXT NOT NULL,
        PRIMARY KEY(group_id, artifact_id));
      CREATE TABLE IF NOT EXISTS briefs(group_id TEXT PRIMARY KEY, revision TEXT NOT NULL,
        source_set TEXT NOT NULL, payload TEXT NOT NULL);
    """)
    try:
        db.execute("ALTER TABLE links ADD COLUMN stale INTEGER NOT NULL DEFAULT 0")
    except sqlite3.OperationalError:
        pass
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


def _resolve_alias(db: sqlite3.Connection, group_id: str) -> str:
    seen: set[str] = set()
    while True:
        row = db.execute("SELECT survivor FROM aliases WHERE loser=?", (group_id,)).fetchone()
        if row is None or group_id in seen:
            return group_id
        seen.add(group_id)
        group_id = row["survivor"]


def _issue_and_alias(db: sqlite3.Connection, group_id: str, member_ids: set[str]) -> tuple[str, list[str]]:
    """Issue the computed group, keep an already issued group ID, and map losing IDs.

    Returns the surviving group ID and any family groups that already carry bindings.
    """
    member_rows = db.execute("SELECT group_id, artifact_id FROM group_members").fetchall()
    members_by_group: dict[str, set[str]] = {}
    for row in member_rows:
        members_by_group.setdefault(row["group_id"], set()).add(row["artifact_id"])
    overlapping = [gid for gid, members in members_by_group.items() if members & member_ids]
    if overlapping:
        issued = {row["group_id"]: row["issued_seq"] for row in db.execute("SELECT group_id, issued_seq FROM groups")}
        survivor = min(overlapping, key=lambda gid: (issued.get(gid, 0), gid))
        if survivor != group_id:
            db.execute("INSERT OR IGNORE INTO aliases(loser, survivor) VALUES(?, ?)", (group_id, survivor))
    else:
        survivor = group_id
    if db.execute("SELECT 1 FROM groups WHERE group_id=?", (group_id,)).fetchone() is None:
        seq = db.execute("SELECT COALESCE(MAX(issued_seq), 0) + 1 FROM groups").fetchone()[0]
        db.execute("INSERT INTO groups(group_id, issued_seq) VALUES(?, ?)", (group_id, seq))
    for artifact_id in sorted(member_ids):
        db.execute("INSERT OR IGNORE INTO group_members(group_id, artifact_id) VALUES(?, ?)", (group_id, artifact_id))
    # Family: the survivor plus every group whose alias chain resolves to it.
    family = {survivor}
    for loser, survivor_of in db.execute("SELECT loser, survivor FROM aliases"):
        if _resolve_alias(db, loser) == survivor:
            family.add(loser)
    return survivor, sorted(family)


def _bound_groups(vault: Vault, db: sqlite3.Connection, family: list[str]) -> list[str]:
    """Report family groups that already have a Task or Activity binding for I05 consolidation."""
    snapshot = load_snapshot(vault)
    bindings: dict[str, set[str]] = {}
    for doc in snapshot.documents.values():
        if doc.record.type in {"activity", "task"} and doc.record.evidence_ids:
            for gid in family:
                if {m["artifact_id"] for m in db.execute(
                        "SELECT artifact_id FROM group_members WHERE group_id=?", (gid,))} & set(doc.record.evidence_ids):
                    bindings.setdefault(gid, set()).add(doc.id)
    return sorted(bindings)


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
        with db:
            group_id, family = _issue_and_alias(db, group_id, {r["artifact_id"] for r in members})
        bound = _bound_groups(vault, db, family)
    finally:
        db.close()
    # A missing restricted payload does not expose it; the typed projection remains citeable.
    rev = hashlib.sha256(json.dumps(sorted((r["artifact_id"], r["revision"]) for r in members), separators=(",", ":")).encode()).hexdigest()
    consolidation_review = bound if len(bound) > 1 else []
    return {"group_id": group_id, "revision": "sha256:" + rev,
            "citations": _citations(vault, members), "partial_reasons": unresolved,
            "restricted_evidence_unavailable": any(not r.get("evidence_available") for r in members),
            "consolidation_review": consolidation_review}


def _extract_contribution(content: str) -> tuple[str, bool]:
    """Deterministically isolate the current contribution from quoted history and signatures."""
    lines = content.splitlines()
    kept: list[str] = []
    isolated = False
    for line in lines:
        if _QUOTE_LINE.match(line) or _ORIGINAL_MESSAGE.match(line) or _RULE_SEPARATOR.match(line) \
                or _ON_WROTE.match(line) or _SIGNATURE.match(line):
            isolated = True
            break
        kept.append(line)
    return "\n".join(kept).strip(), isolated


def refresh_thread_brief(vault: Vault, source_id: str, *, state_path: str | Path | None = None,
                         evidence_reader: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
                         commitment_ids: list[str] | None = None) -> dict[str, Any]:
    """Upsert the derived brief by stable group ID; refresh once per changed source revision set."""
    context = build_message_context(vault, source_id, state_path=state_path)
    rows = _sources(vault, state_path)
    start = next(r for r in rows if r["artifact_id"] == source_id)
    _, members, _ = _group(rows, start, vault.vault_id)
    source_set = sorted((r["artifact_id"], r["revision"]) for r in members)
    db = _db(vault, state_path)
    try:
        stored = db.execute("SELECT revision, source_set, payload FROM briefs WHERE group_id=?",
                            (context["group_id"],)).fetchone()
        if stored is not None and stored["revision"] == context["revision"]:
            return {**context, "changed": False, "new_source_ids": [],
                    "brief": json.loads(stored["payload"])}
        prior = {tuple(pair) for pair in json.loads(stored["source_set"])} if stored else set()
        new_source_ids = sorted(aid for aid, revision in source_set if (aid, revision) not in prior)
        contributions = []
        for row in members:
            entry: dict[str, Any] = {"source_id": row["artifact_id"],
                                     "event_time": row["fields"]["details"].get("sent_at"),
                                     "contribution_available": False, "reason": "evidence_unavailable"}
            payload = evidence_reader(row) if evidence_reader is not None else None
            if payload is not None:
                state = payload.get("state")
                content = payload.get("content")
                if state == "headers_only" or (state == "present" and not (content or "").strip()):
                    entry["reason"] = "evidence_only_headers"
                elif state == "present" and content:
                    text, isolated = _extract_contribution(content)
                    if text:
                        entry.update(contribution_available=True, reason=None,
                                     excerpt=text, quoted_history_isolated=isolated)
                    else:
                        entry["reason"] = "evidence_only_headers"
                else:
                    entry["reason"] = "evidence_unavailable"
            contributions.append(entry)
        brief = {"contributions": contributions,
                 "commitment_ids": sorted(commitment_ids or []),
                 "citations": context["citations"],
                 "partial_reasons": context["partial_reasons"]}
        with db:
            db.execute("INSERT OR REPLACE INTO briefs(group_id, revision, source_set, payload) VALUES(?, ?, ?, ?)",
                       (context["group_id"], context["revision"],
                        json.dumps([list(pair) for pair in source_set], separators=(",", ":")),
                        json.dumps(brief, sort_keys=True, separators=(",", ":"))))
    finally:
        db.close()
    return {**context, "changed": True, "new_source_ids": new_source_ids, "brief": brief}


def _reviewed_link_state(vault: Vault, db: sqlite3.Connection, source_ids: list[str],
                         current: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Check stored links against current revisions on read; mark lineage changes stale."""
    revisions = {r["artifact_id"]: r["revision"] for r in current}
    result = []
    for sid in source_ids:
        row = db.execute("SELECT target_id, rejected, actor, reason, revisions, stale FROM links WHERE source_id=?",
                         (sid,)).fetchone()
        if row is None:
            continue
        stored = json.loads(row["revisions"])
        stale = bool(row["stale"]) or any(revisions.get(k) != v for k, v in stored.items())
        if stale and not row["stale"]:
            db.execute("UPDATE links SET stale=1 WHERE source_id=?", (sid,))
        result.append({"source_id": sid, "target_id": row["target_id"],
                       "rejected": bool(row["rejected"]), "actor": row["actor"],
                       "reason": row["reason"], "stale": stale})
    return result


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
    reason_codes = [] if status == "exact" else ["meeting_lineage_ambiguous" if candidates else "meeting_lineage_unresolved"]
    # A cancelled occurrence is status evidence; the recorded interaction history is preserved.
    cancelled = any(r["fields"]["source_kind"] == "calendar_event"
                    and r["fields"]["details"].get("status") == "cancelled" for r in evidence_rows)
    if cancelled:
        reason_codes.append("cancelled_occurrence_status_evidence")
    db = _db(vault, state_path)
    try:
        with db:
            links = _reviewed_link_state(vault, db, [r["artifact_id"] for r in evidence_rows], evidence_rows)
        if any(link["stale"] for link in links):
            reason_codes.append("reviewed_link_stale")
    finally:
        db.close()
    return {"status": status, "reason_codes": reason_codes,
            "source_ids": [r["artifact_id"] for r in [start, *candidates]],
            "evidence_units": [{"unit_id": k, "source_ids": sorted(v)} for k, v in sorted(units.items())],
            "activity_id": activity_matches[0] if len(activity_matches) == 1 else None,
            "activity_conflict": len(activity_matches) > 1,
            "reviewed_links": links, "citations": _citations(vault, evidence_rows)}


def record_reviewed_link(vault: Vault, candidate: dict[str, Any], expected_context_revision: str, actor: str, *, state_path: str | Path | None = None) -> dict[str, Any]:
    source_ids = sorted(set(candidate["source_ids"]))
    current = [r for r in _sources(vault, state_path) if r["artifact_id"] in source_ids]
    current_rev = "sha256:" + hashlib.sha256(json.dumps(sorted((r["artifact_id"], r["revision"]) for r in current), separators=(",", ":")).encode()).hexdigest()
    db = _db(vault, state_path)
    try:
        if current_rev != expected_context_revision or len(current) != len(source_ids):
            # Lineage changed: mark stored links stale and stage review instead of reassigning.
            if source_ids:
                with db:
                    db.execute("UPDATE links SET stale=1 WHERE source_id IN (%s)"
                               % ",".join("?" * len(source_ids)), source_ids)
            return {"status": "stale", "revision": current_rev}
        with db:
            for sid in source_ids:
                db.execute("INSERT OR REPLACE INTO links(source_id,target_id,rejected,actor,reason,revisions) VALUES(?,?,?,?,?,?)",
                           (sid, candidate.get("target_id"), int(bool(candidate.get("rejected"))), actor, candidate.get("reason", "reviewed"), json.dumps({r["artifact_id"]: r["revision"] for r in current}, sort_keys=True)))
    finally:
        db.close()
    return {"status": "recorded", "source_ids": source_ids, "target_id": candidate.get("target_id"), "rejected": bool(candidate.get("rejected")), "actor": actor, "revision": current_rev}