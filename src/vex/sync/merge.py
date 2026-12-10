"""Stable-ID and body-aware merge helpers for candidate Git trees."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Mapping

from vex.vault.engine import Document, Snapshot, parse_document, render_updated_document


_MISSING = object()


@dataclass(frozen=True)
class MergeConflict:
    path: str
    record_id: str | None
    fields: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class MergedRecord:
    path: str
    data: bytes
    record_id: str


@dataclass(frozen=True)
class SemanticMerge:
    records: tuple[MergedRecord, ...]
    conflicts: tuple[MergeConflict, ...]


def _same(doc1: Document | None, doc2: Document | None) -> bool:
    if doc1 is None or doc2 is None:
        return doc1 is doc2
    return doc1.path == doc2.path and doc1.raw == doc2.raw


def _delta(base: Mapping[str, Any], side: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: side.get(key, _MISSING)
        for key in base.keys() | side.keys()
        if base.get(key, _MISSING) != side.get(key, _MISSING)
    }


def _body_changes(base: list[str], side: list[str]) -> list[tuple[int, int, tuple[str, ...]]]:
    matcher = SequenceMatcher(a=base, b=side, autojunk=False)
    return [
        (i1, i2, tuple(side[j1:j2]))
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
    ]


def _overlap(
    left: tuple[int, int, tuple[str, ...]], right: tuple[int, int, tuple[str, ...]]
) -> bool:
    a1, a2, av = left
    b1, b2, bv = right
    if a1 == a2 and b1 == b2 and a1 == b1:
        return av != bv
    if a1 == a2:
        return b1 < a1 < b2
    if b1 == b2:
        return a1 < b1 < a2
    return max(a1, b1) < min(a2, b2)


def merge_body(base_text: str, local_text: str, incoming_text: str) -> str | None:
    """Merge nonoverlapping line edits, returning None when changes overlap."""
    base = base_text.splitlines(keepends=True)
    local = local_text.splitlines(keepends=True)
    incoming = incoming_text.splitlines(keepends=True)
    left, right = _body_changes(base, local), _body_changes(base, incoming)
    for change1 in left:
        for change2 in right:
            if _overlap(change1, change2):
                if change1 == change2:
                    continue
                return None
    combined = list(left)
    for change in right:
        if change not in combined:
            combined.append(change)
    # Apply edits from the end so base offsets remain stable.
    result = list(base)
    for start, end, replacement in sorted(
        combined, key=lambda item: (item[0], item[1]), reverse=True
    ):
        result[start:end] = replacement
    return "".join(result)


def _roundtrip_matches(base: Document, side: Document, changes: Mapping[str, Any]) -> bool:
    del changes
    import re

    def comments(data: bytes) -> list[bytes]:
        return re.findall(rb"(?m)(?:^|\s)(#.*)$", data)

    return comments(base.frontmatter_bytes) == comments(side.frontmatter_bytes)


def _merge_record(
    base: Document, local: Document, incoming: Document
) -> tuple[bytes | None, tuple[str, ...], str | None]:
    base_fields = base.frontmatter
    local_delta = _delta(base_fields, local.frontmatter)
    incoming_delta = _delta(base_fields, incoming.frontmatter)
    conflicts: list[str] = []
    merged: dict[str, Any] = {}
    for field in local_delta.keys() | incoming_delta.keys():
        left = local_delta.get(field, _MISSING)
        right = incoming_delta.get(field, _MISSING)
        if left is not _MISSING and right is not _MISSING:
            if left != right:
                conflicts.append(field)
                continue
            value = left
        else:
            value = left if left is not _MISSING else right
        if value is _MISSING:
            conflicts.append(field)
        else:
            merged[field] = value
    if conflicts:
        return (
            None,
            tuple(sorted(set(conflicts))),
            "different values for the same frontmatter field",
        )
    # Removing a field concurrently with any other edit needs an explicit human choice.
    if not _roundtrip_matches(base, local, local_delta) or not _roundtrip_matches(
        base, incoming, incoming_delta
    ):
        return None, (), "frontmatter formatting or comments changed outside typed field edits"
    body = merge_body(base.body, local.body, incoming.body)
    if body is None:
        return None, ("body",), "overlapping Markdown body edits"
    try:
        data = render_updated_document(base, merged, body)
        parse_document(base.path, data)
    except Exception as exc:
        return None, (), f"could not render semantic merge: {exc}"
    return data, (), None


def semantic_merge(base: Snapshot, local: Snapshot, incoming: Snapshot) -> SemanticMerge:
    """Merge valid snapshots by stable record ID and retain conservative conflicts."""
    records: list[MergedRecord] = []
    conflicts: list[MergeConflict] = []
    ids = sorted(set(base.documents) | set(local.documents) | set(incoming.documents))
    for record_id in ids:
        old = base.documents.get(record_id)
        left = local.documents.get(record_id)
        right = incoming.documents.get(record_id)
        if _same(left, right):
            if left is not None:
                records.append(MergedRecord(left.path, left.raw, record_id))
            continue
        if old is None:
            if left is None and right is not None:
                records.append(MergedRecord(right.path, right.raw, record_id))
            elif right is None and left is not None:
                records.append(MergedRecord(left.path, left.raw, record_id))
            else:
                paths = sorted({left.path, right.path})
                for path in paths:
                    conflicts.append(
                        MergeConflict(
                            path, record_id, (), "both sides added the same ID differently"
                        )
                    )
            continue
        if left is None or right is None:
            survivor = left or right
            if _same(old, survivor):
                continue
            for path in sorted({old.path, survivor.path} if survivor else {old.path}):
                conflicts.append(MergeConflict(path, record_id, (), "delete versus edit or move"))
            continue
        if _same(old, left):
            records.append(MergedRecord(right.path, right.raw, record_id))
            continue
        if _same(old, right):
            records.append(MergedRecord(left.path, left.raw, record_id))
            continue
        if left.path != old.path and right.path != old.path and left.path != right.path:
            for path in sorted({old.path, left.path, right.path}):
                conflicts.append(
                    MergeConflict(
                        path, record_id, (), "both sides moved the record to different paths"
                    )
                )
            continue
        target_path = left.path if left.path != old.path else right.path
        data, fields, reason = _merge_record(old, left, right)
        if reason:
            paths = {target_path, left.path, right.path}
            for path in sorted(paths):
                conflicts.append(MergeConflict(path, record_id, fields, reason))
            continue
        assert data is not None
        records.append(MergedRecord(target_path, data, record_id))
    path_owners: dict[str, str] = {}
    for record in records:
        previous = path_owners.get(record.path)
        if previous is not None and previous != record.record_id:
            conflicts.append(
                MergeConflict(
                    record.path,
                    None,
                    (),
                    f"path collision between IDs {previous} and {record.record_id}",
                )
            )
        path_owners[record.path] = record.record_id
    return SemanticMerge(tuple(records), tuple(conflicts))
