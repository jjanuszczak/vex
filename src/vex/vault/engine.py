"""Markdown vault engine shared by local commands and Git candidate checks."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

import yaml
from pydantic import ValidationError

from vex.record_contract.commands import (
    CommandError,
    CommandSuccess,
    CreateRecordCommand,
    ReadRecordCommand,
    UpdateRecordCommand,
)
from vex.record_contract.models import validate_record
from vex.source_contract.models import SourceArtifactFields

MARKER = "vex-vault.json"
FORMAT_DIRS = {
    "organization": "Organizations",
    "account": "Accounts",
    "contact": "Contacts",
    "lead": "Leads",
    "opportunity": "Opportunities",
    "product": "Products",
    "activity": "Activities",
    "note": "Notes",
    "source_artifact": "Source-Artifacts",
    "inbox_item": "Inbox",
    "task": "Tasks",
    "proposal": "Proposals",
    "engagement": "Engagements",
    "workstream": "Workstreams",
    "retainer": "Retainers",
    "invoice": "Invoices",
    "payment": "Payments",
    "case": "Cases",
    "case_event": "Case-Events",
}

# Case lifecycle rules owned by CS01. The transition table decides which status
# changes are legal; each legal transition demands a matching attributable event.
CASE_TRANSITION_EVENT_KINDS: dict[tuple[str, str], frozenset[str]] = {
    ("new", "in_progress"): frozenset({"assigned", "acknowledged"}),
    ("new", "resolved"): frozenset({"resolution", "closure"}),
    ("in_progress", "waiting_customer"): frozenset({"waiting"}),
    ("in_progress", "waiting_internal"): frozenset({"waiting"}),
    ("in_progress", "resolved"): frozenset({"resolution"}),
    ("waiting_customer", "waiting_internal"): frozenset({"waiting"}),
    ("waiting_internal", "waiting_customer"): frozenset({"waiting"}),
    ("waiting_customer", "in_progress"): frozenset({"resuming", "restoration"}),
    ("waiting_internal", "in_progress"): frozenset({"resuming", "restoration"}),
    ("waiting_customer", "resolved"): frozenset({"resolution"}),
    ("waiting_internal", "resolved"): frozenset({"resolution"}),
    ("resolved", "closed"): frozenset({"closure"}),
    ("resolved", "new"): frozenset({"reopening"}),
    ("resolved", "in_progress"): frozenset({"reopening"}),
    ("closed", "new"): frozenset({"reopening"}),
    ("closed", "in_progress"): frozenset({"reopening"}),
}

# Governed case fields that direct file edits may not change without a matching
# attributable event in the same accepted candidate. Narrative fields (title, body,
# related_ids, evidence_ids, outcome_summary, and intake metadata) stay editable.
CASE_GOVERNED_FIELD_KINDS: dict[str, frozenset[str]] = {
    "assignee_state": frozenset({"assigned"}),
    "assignee_id": frozenset({"assigned"}),
    "queue_key": frozenset({"assigned"}),
    "classification": frozenset({"classification_amended"}),
    "severity": frozenset({"classification_amended"}),
    "priority": frozenset({"classification_amended"}),
    "waiting_reason": frozenset({"waiting"}),
    "next_review_at": frozenset({"waiting"}),
    "resolution_reason_code": frozenset({"resolution"}),
    "customer_notified_event_id": frozenset({"resolution", "acknowledged", "substantive_contact"}),
    "supervisor_exception": frozenset({"resolution", "closure"}),
    "duplicate_of_case_id": frozenset({"resolution", "closure"}),
}
PROTECTED = {"id", "type", "schema_version", "created_at", "updated_at"}
SOURCE_KEYS = {"source_kind", "origin", "captured_at", "visibility", "details"}


@dataclass(frozen=True)
class ValidationIssue:
    path: tuple[str | int, ...]
    message: str
    source_file: str | None = None


class VaultFailure(Exception):
    """Typed infrastructure or contract failure at the vault boundary."""

    def __init__(self, code: str, message: str, issues: list[ValidationIssue] | None = None):
        super().__init__(message)
        self.code, self.issues = code, issues or []


@dataclass(frozen=True)
class Document:
    id: str
    record: Any
    source_fields: SourceArtifactFields | None
    frontmatter: dict[str, Any]
    body: str
    path: str
    revision: str
    raw: bytes = field(repr=False)
    frontmatter_bytes: bytes = field(repr=False)


@dataclass
class Snapshot:
    vault_id: str
    documents: dict[str, Document]
    record_paths: dict[str, str]
    diagnostics: list[ValidationIssue]
    path_revisions: dict[str, str]
    reverse_references: dict[str, set[str]]
    fingerprint: str

    @property
    def valid(self) -> bool:
        return not self.diagnostics


@dataclass(frozen=True)
class Vault:
    root: Path
    vault_id: str


def revision_for(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _yaml_load(raw: bytes, path: str) -> dict[str, Any]:
    class StrictLoader(yaml.SafeLoader):
        pass

    def mapping(loader: StrictLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        result: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise ValueError("frontmatter mapping keys must be strings")
            if key == "<<":
                raise ValueError("YAML merge keys are not supported")
            if key in result:
                raise ValueError(f"duplicate YAML key: {key}")
            result[key] = loader.construct_object(value_node, deep=deep)
        return result

    StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    try:
        text = raw.decode("utf-8")
        if any(isinstance(event, yaml.AliasEvent) for event in yaml.parse(text)):
            raise ValueError("YAML aliases are not supported")
        value = yaml.load(text, Loader=StrictLoader)
    except (UnicodeDecodeError, yaml.YAMLError, ValueError) as exc:
        raise VaultFailure("invalid_record", f"{path}: invalid YAML frontmatter: {exc}") from exc
    if not isinstance(value, dict):
        raise VaultFailure("invalid_record", f"{path}: frontmatter must be one YAML mapping")
    return value


def parse_document(path: str | PurePosixPath, data: bytes) -> Document:
    rel = PurePosixPath(path)
    if rel.is_absolute() or ".." in rel.parts or "\\" in str(path):
        raise VaultFailure("invalid_record", "document path must be a vault-relative POSIX path")
    # Split only on exact delimiter lines and preserve all body bytes.
    match = re.match(rb"\A---(?:\r?\n)(.*?)(?:\r?\n)---(?:\r?\n|\Z)", data, re.S)
    if not match:
        raise VaultFailure(
            "invalid_record", f"{rel}: expected UTF-8 YAML frontmatter delimited by ---"
        )
    fm_raw = match.group(1)
    front = _yaml_load(fm_raw, str(rel))
    try:
        record_data = front
        if front.get("type") == "source_artifact" and SOURCE_KEYS.intersection(front):
            record_data = {key: value for key, value in front.items() if key not in SOURCE_KEYS}
        record = validate_record(record_data)
        source = None
        if record.type == "source_artifact" and SOURCE_KEYS.intersection(front):
            source = SourceArtifactFields.model_validate(
                {k: front[k] for k in SOURCE_KEYS if k in front}
            )
    except (ValidationError, KeyError) as exc:
        errors = (
            exc.errors() if isinstance(exc, ValidationError) else [{"loc": (), "msg": str(exc)}]
        )
        issues = [ValidationIssue(tuple(e.get("loc", ())), str(e["msg"]), str(rel)) for e in errors]
        raise VaultFailure("invalid_record", f"{rel}: record validation failed", issues) from exc
    body = data[match.end() :].decode("utf-8")
    return Document(
        record.id, record, source, front, body, str(rel), revision_for(data), data, fm_raw
    )


def render_new_document(frontmatter: Mapping[str, Any], body: str) -> bytes:
    ordered = {key: frontmatter[key] for key in sorted(frontmatter)}
    rendered = yaml.safe_dump(
        ordered,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        explicit_start=False,
        width=1000,
    ).encode("utf-8")
    return b"---\n" + rendered + b"---\n" + body.encode("utf-8")


def render_updated_document(
    document: Document,
    field_changes: Mapping[str, Any],
    body_replacement: str | None = None,
    *,
    managed_timestamp: bool = False,
) -> bytes:
    """Patch only requested top-level YAML entries, leaving all other source bytes intact."""
    protected = PROTECTED - ({"updated_at"} if managed_timestamp else set())
    if protected.intersection(field_changes):
        raise VaultFailure("invalid_record", "managed updates cannot change protected fields")
    if not field_changes:
        fm = document.frontmatter_bytes
    else:
        original = document.frontmatter_bytes
        lines = original.splitlines(keepends=True)
        spans: dict[str, tuple[int, int]] = {}
        current: str | None = None
        start = 0
        for i, line in enumerate(lines):
            m = re.match(rb"^([A-Za-z_][\w-]*):(?:\s|$)", line)
            if m:
                if current is not None:
                    spans[current] = (start, i)
                current, start = m.group(1).decode(), i
        if current is not None:
            spans[current] = (start, len(lines))
        default_eol = b"\r\n" if b"\r\n" in original else b"\n"
        replacements: list[tuple[int, int, bytes]] = []
        additions: list[bytes] = []
        for key, value in field_changes.items():
            if not re.fullmatch(r"[A-Za-z_][\w-]*", key):
                raise VaultFailure("invalid_record", f"invalid top-level field name: {key}")
            replacement = yaml.safe_dump(
                {key: value}, allow_unicode=True, sort_keys=False, width=1000
            ).encode("utf-8")
            if key in spans:
                start, end = spans[key]
                # Inline comments on the changed field remain attached to that field.
                old_line = lines[start]
                eol = old_line[len(old_line.rstrip(b"\r\n")):] or default_eol
                comment = re.search(rb"\s+#.*(?=\r?\n?$)", old_line)
                if comment:
                    header, newline, rest = replacement.partition(b"\n")
                    replacement = header + b" " + comment.group().strip() + newline + rest
                replacements.append((start, end, replacement.replace(b"\n", eol)))
            else:
                additions.append(replacement.replace(b"\n", default_eol))
        # Replace from the bottom so a multiline value cannot shift a later edit's span.
        for start, end, replacement in sorted(replacements, reverse=True):
            lines[start:end] = [replacement]
        if additions and lines and not lines[-1].endswith((b"\n", b"\r")):
            lines[-1] += default_eol
        lines.extend(additions)
        fm = b"".join(lines)
    line_ending = b"\r\n" if b"\r\n" in document.raw[: document.raw.find(b"---", 3)] else b"\n"
    prefix = b"---" + line_ending + fm
    if not fm.endswith((b"\n", b"\r")):
        prefix += line_ending
    prefix += b"---" + line_ending
    body = document.body if body_replacement is None else body_replacement
    return prefix + body.encode("utf-8")


def canonical_record_path(record_type: str, record_id: str, title: str) -> str:
    try:
        directory = FORMAT_DIRS[record_type]
    except KeyError as exc:
        raise VaultFailure("invalid_record", f"unsupported record type: {record_type}") from exc
    if not isinstance(record_id, str) or not isinstance(title, str):
        raise VaultFailure("invalid_record", "new record requires a string ID and title")
    normalized = unicodedata.normalize("NFKC", title).casefold()
    slug = re.sub(r"[^\w]+", "-", normalized).replace("_", "-").strip("-")
    slug = slug.encode("utf-8")[:96].decode("utf-8", errors="ignore").rstrip("-") or record_type
    suffix = hashlib.sha256(record_id.encode("utf-8")).hexdigest()[:16]
    return f"{directory}/{slug}--{suffix}.md"


def _marker(root: Path) -> dict[str, Any]:
    try:
        data = json.loads((root / MARKER).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise VaultFailure("invalid_vault", f"cannot read {MARKER}: {exc}") from exc
    if data.get("format_version") != 1 or not isinstance(data.get("vault_id"), str):
        raise VaultFailure("invalid_vault", "malformed or unsupported vault marker")
    return data


def open_vault(root: str | Path) -> Vault:
    path = Path(root).expanduser().resolve(strict=True)
    if not path.is_dir():
        raise VaultFailure("invalid_vault", "vault root must be a directory")
    for parent in path.parents:
        if (parent / MARKER).exists():
            raise VaultFailure("invalid_vault", "nested vaults are not supported")
    marker = _marker(path)
    git_root = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--show-toplevel"], capture_output=True, text=True
    )
    if git_root.returncode == 0 and Path(git_root.stdout.strip()).resolve() != path:
        raise VaultFailure("invalid_vault", "vault is nested in an unrelated Git repository")
    return Vault(path, marker["vault_id"])


def initialize_vault(root: str | Path, vault_id: str) -> Vault:
    path = Path(root).expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True)
    marker_path = path / MARKER
    expected = {"format_version": 1, "vault_id": vault_id}
    if marker_path.exists():
        if _marker(path) != expected:
            raise VaultFailure(
                "invalid_vault", "existing vault marker conflicts with requested identity"
            )
        return open_vault(path)
    for parent in path.parents:
        if (parent / MARKER).exists():
            raise VaultFailure("invalid_vault", "nested vaults are not supported")
    if any(path.iterdir()):
        # Permit only a pre-existing empty Git repository; never claim a populated directory.
        is_git = (path / ".git").is_dir() and not any(p.name != ".git" for p in path.iterdir())
        if not is_git:
            raise VaultFailure("invalid_vault", "refusing to initialize over conflicting files")
    git_root = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--show-toplevel"], capture_output=True, text=True
    )
    if git_root.returncode == 0 and Path(git_root.stdout.strip()).resolve() != path:
        raise VaultFailure("invalid_vault", "vault is nested in an unrelated Git repository")
    if git_root.returncode != 0:
        subprocess.run(["git", "-C", str(path), "init", "--quiet"], check=True)
    marker_path.write_text(json.dumps(expected, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    ignore = path / ".gitignore"
    if ignore.exists() and ignore.read_bytes():
        raise VaultFailure("invalid_vault", "refusing to overwrite existing ignore rules")
    ignore.write_text(".vex-local/\n", encoding="utf-8")
    return open_vault(path)


def _candidate_paths(files: Mapping[str, bytes]) -> tuple[list[str], list[ValidationIssue]]:
    candidates, issues, folded = [], [], {}
    for raw_path in sorted(files):
        p = PurePosixPath(raw_path)
        if p.is_absolute() or ".." in p.parts or "\\" in raw_path:
            issues.append(ValidationIssue((), "path must be relative and normalized", raw_path))
            continue
        if any(part.startswith(".") for part in p.parts):
            continue
        if p.suffix.lower() != ".md" or len(p.parts) < 2:
            continue
        expected_dirs = set(FORMAT_DIRS.values())
        if p.parts[0] in expected_dirs:
            if p.suffix != ".md":
                issues.append(ValidationIssue((), "managed record files must use .md", raw_path))
            candidates.append(raw_path)
        key = raw_path.casefold()
        if key in folded and folded[key] != raw_path:
            issues.append(
                ValidationIssue((), f"case-folded path collision with {folded[key]}", raw_path)
            )
        folded[key] = raw_path
    return candidates, issues


def _record_refs(doc: Document) -> list[tuple[str, str, str | None]]:
    f = doc.frontmatter
    refs: list[tuple[str, str, str | None]] = []
    targets = {
        "organization_id": "organization",
        "account_id": "account",
        "contact_id": "contact",
        "opportunity_id": "opportunity",
        "engagement_id": "engagement",
        "reporter_contact_id": "contact",
        "product_id": "product",
        "case_id": "case",
        "primary_source_id": "source_artifact",
        "duplicate_of_case_id": "case",
        "customer_notified_event_id": "case_event",
        "corrects_event_id": "case_event",
    }
    if f.get("primary_parent_id"):
        refs.append(("primary_parent_id", f["primary_parent_id"], None))
    for key, expected in targets.items():
        if f.get(key):
            refs.append((key, f[key], expected))
    for key, target in (
        ("organization_ids", "organization"),
        ("invoice_ids", "invoice"),
        ("related_ids", None),
        ("evidence_ids", None),
    ):
        for value in f.get(key, []) or []:
            refs.append((key, value, target))
    for i, line in enumerate(f.get("product_lines", []) or []):
        if isinstance(line, dict) and line.get("product_id"):
            refs.append((f"product_lines.{i}.product_id", line["product_id"], "product"))
    attrs = f.get("attributes") or {}
    if isinstance(attrs, dict):
        for key, target in (
            ("founder_contact_ids", "contact"),
            ("related_account_ids", "account"),
            ("related_opportunity_ids", "opportunity"),
        ):
            for value in attrs.get(key, []) or []:
                refs.append((f"attributes.{key}", value, target))
    issuer = f.get("issuer_or_seller_id")
    if issuer:
        refs.append(("issuer_or_seller_id", issuer, "organization|account|contact"))
    return refs


def _validate_case_graph(docs: dict[str, Document], diagnostics: list[ValidationIssue]) -> None:
    """Case and case-event invariants that hold over the complete candidate tree."""
    cases = {rid: doc for rid, doc in docs.items() if doc.record.type == "case"}
    events = {rid: doc for rid, doc in docs.items() if doc.record.type == "case_event"}

    sequences: dict[str, list[tuple[int, str]]] = {}
    for event_id, doc in events.items():
        f = doc.frontmatter
        sequence = f.get("sequence")
        if isinstance(sequence, int):
            sequences.setdefault(str(f.get("case_id", event_id)), []).append((sequence, doc.path))
        corrected = f.get("corrects_event_id")
        if corrected:
            if corrected == event_id:
                diagnostics.append(
                    ValidationIssue(("corrects_event_id",), "event cannot correct itself", doc.path)
                )
            else:
                target = docs.get(corrected)
                if target is not None and target.record.type == "case_event":
                    if target.frontmatter.get("case_id") != f.get("case_id"):
                        diagnostics.append(
                            ValidationIssue(
                                ("corrects_event_id",),
                                "correction must supersede an event on the same case",
                                doc.path,
                            )
                        )
    # Correction chains must not loop, mirroring the duplicate-link rule.
    for start in events:
        node, seen = start, set()
        while True:
            doc = docs.get(node)
            if doc is None or doc.record.type != "case_event":
                break
            node = doc.frontmatter.get("corrects_event_id")
            if not node:
                break
            if node in seen:
                diagnostics.append(
                    ValidationIssue(("corrects_event_id",), "correction cycle detected", events[start].path)
                )
                break
            seen.add(node)
    for case_id, entries in sequences.items():
        seqs = [value for value, _ in entries]
        path = entries[0][1]
        duplicates = sorted({s for s in seqs if seqs.count(s) > 1})
        for value in duplicates:
            diagnostics.append(
                ValidationIssue(
                    ("sequence",),
                    f"competing transitions: duplicate sequence {value} for case {case_id!r}",
                    path,
                )
            )
        missing = sorted(set(range(1, max(seqs) + 1)) - set(seqs)) if seqs else []
        for value in missing:
            diagnostics.append(
                ValidationIssue(
                    ("sequence",), f"case event sequence for {case_id!r} skips {value}", path
                )
            )

    helpdesk_claims: dict[tuple[str, str], str] = {}
    primary_claims: dict[str, str] = {}
    duplicates_graph: dict[str, str] = {}
    for case_id, doc in cases.items():
        f = doc.frontmatter
        for link in f.get("external_links", []) or []:
            if not isinstance(link, dict):
                continue
            external_id = link.get("external_id")
            if external_id and external_id == doc.id:
                diagnostics.append(
                    ValidationIssue(
                        ("external_links",),
                        "case ID is the operator reference; a raw provider ID cannot double as the case number",
                        doc.path,
                    )
                )
            if link.get("kind") == "external_helpdesk_case" and external_id:
                namespace = link.get("namespace", "")
                if (namespace, external_id) in helpdesk_claims:
                    diagnostics.append(
                        ValidationIssue(
                            ("external_links",),
                            f"help-desk case {external_id!r} already identifies the case at {helpdesk_claims[(namespace, external_id)]}",
                            doc.path,
                        )
                    )
                helpdesk_claims[(namespace, external_id)] = case_id
        primary = f.get("primary_source_id")
        if primary:
            if primary in primary_claims:
                diagnostics.append(
                    ValidationIssue(
                        ("primary_source_id",),
                        f"competing source claims: {primary!r} already claims the case at {primary_claims[primary]}",
                        doc.path,
                    )
                )
            primary_claims[primary] = case_id
        duplicate = f.get("duplicate_of_case_id")
        if duplicate:
            if duplicate == case_id:
                diagnostics.append(
                    ValidationIssue(("duplicate_of_case_id",), "case cannot duplicate itself", doc.path)
                )
            else:
                duplicates_graph[case_id] = duplicate
        notified = f.get("customer_notified_event_id")
        if notified and notified in events:
            event = events[notified]
            if event.frontmatter.get("case_id") != case_id or event.frontmatter.get("event_kind") not in {
                "acknowledged",
                "substantive_contact",
            }:
                diagnostics.append(
                    ValidationIssue(
                        ("customer_notified_event_id",),
                        "notification must cite an acknowledged or substantive-contact event on this case",
                        doc.path,
                    )
                )
        engagement = f.get("engagement_id")
        if engagement and engagement in docs:
            engagement_doc = docs[engagement]
            opportunity_id = engagement_doc.frontmatter.get("opportunity_id")
            opportunity = docs.get(opportunity_id) if opportunity_id else None
            if opportunity is not None:
                lineage_account = opportunity.frontmatter.get("account_id")
                if lineage_account and lineage_account != f.get("account_id"):
                    diagnostics.append(
                        ValidationIssue(
                            ("engagement_id",),
                            "engagement lineage belongs to a different account",
                            doc.path,
                        )
                    )
    for start in duplicates_graph:
        node, seen = start, set()
        while node in duplicates_graph:
            if node in seen:
                diagnostics.append(
                    ValidationIssue(
                        ("duplicate_of_case_id",), "duplicate link cycle detected", cases[start].path
                    )
                )
                break
            seen.add(node)
            node = duplicates_graph[node]
    event_kinds_by_case: dict[str, set[str]] = {}
    for doc in events.values():
        event_kinds_by_case.setdefault(
            str(doc.frontmatter.get("case_id", "")), set()
        ).add(doc.frontmatter.get("event_kind"))
    for case_id, doc in cases.items():
        kinds = event_kinds_by_case.get(case_id, set())
        if not kinds:
            diagnostics.append(
                ValidationIssue(("case_event",), "case requires at least one event", doc.path)
            )
        elif "opened" not in kinds:
            diagnostics.append(
                ValidationIssue(("case_event",), "case requires an opening event", doc.path)
            )


def _validate_case_baseline(
    baseline: Snapshot, docs: dict[str, Document], diagnostics: list[ValidationIssue]
) -> None:
    """Candidate-versus-accepted rules: events immutable, transitions legal, governed fields event-backed."""
    baseline_events = {rid: doc for rid, doc in baseline.documents.items() if doc.record.type == "case_event"}
    baseline_cases = {rid: doc for rid, doc in baseline.documents.items() if doc.record.type == "case"}
    events = {rid: doc for rid, doc in docs.items() if doc.record.type == "case_event"}
    cases = {rid: doc for rid, doc in docs.items() if doc.record.type == "case"}

    for event_id, old in baseline_events.items():
        new = docs.get(event_id)
        if new is None:
            diagnostics.append(
                ValidationIssue(("case_event",), "accepted case events cannot be removed", old.path)
            )
        elif new.revision != old.revision:
            diagnostics.append(
                ValidationIssue(
                    ("case_event",),
                    "accepted case events cannot be modified; supersede with a correction event",
                    new.path,
                )
            )
    for case_id, old in baseline_cases.items():
        if case_id not in docs:
            diagnostics.append(
                ValidationIssue(
                    ("case",), "managed case deletion is disabled in the pilot", old.path
                )
            )

    events_by_case: dict[str, list[Document]] = {}
    for doc in events.values():
        events_by_case.setdefault(doc.frontmatter.get("case_id", ""), []).append(doc)

    for case_id, old in baseline_cases.items():
        new = cases.get(case_id)
        if new is None:
            continue
        old_f, new_f = old.frontmatter, new.frontmatter
        new_events = [doc for doc in events_by_case.get(case_id, []) if doc.id not in baseline_events]
        old_status, new_status = old_f.get("status"), new_f.get("status")
        if old_status != new_status:
            allowed = CASE_TRANSITION_EVENT_KINDS.get((str(old_status), str(new_status)))
            if allowed is None:
                diagnostics.append(
                    ValidationIssue(
                        ("status",),
                        f"invalid case transition {old_status!r} -> {new_status!r}",
                        new.path,
                    )
                )
            else:
                matching = [
                    doc
                    for doc in new_events
                    if doc.frontmatter.get("event_kind") in allowed
                    and (doc.frontmatter.get("event_kind") != "reopening"
                         or doc.frontmatter.get("reopening_reason"))
                ]
                if not matching:
                    kinds = ", ".join(sorted(allowed))
                    diagnostics.append(
                        ValidationIssue(
                            ("status",),
                            f"status change {old_status!r} -> {new_status!r} requires a new event of kind: {kinds}",
                            new.path,
                        )
                    )
                if new_status in {"new", "in_progress"} and (old_status in {"resolved", "closed"}):
                    if old_f.get("received_at") != new_f.get("received_at"):
                        diagnostics.append(
                            ValidationIssue(
                                ("received_at",),
                                "reopening preserves the original receipt time",
                                new.path,
                            )
                        )
        for field_name, kinds in CASE_GOVERNED_FIELD_KINDS.items():
            if old_f.get(field_name) == new_f.get(field_name):
                continue
            if field_name == "status":
                continue
            matching = [
                doc for doc in new_events if doc.frontmatter.get("event_kind") in kinds
            ]
            if not matching:
                kind_list = ", ".join(sorted(kinds))
                diagnostics.append(
                    ValidationIssue(
                        (field_name,),
                        f"governed field {field_name!r} changed without a new event of kind: {kind_list}",
                        new.path,
                    )
                )


def validate_snapshot(
    vault_id: str, files: Mapping[str, bytes], *, baseline: Snapshot | None = None
) -> Snapshot:
    candidates, diagnostics = _candidate_paths(files)
    docs: dict[str, Document] = {}
    paths: dict[str, str] = {}
    revisions = {p: revision_for(b) for p, b in files.items()}
    source_keys: dict[tuple[str, str, str], str] = {}
    for path in candidates:
        if path in docs or path not in files:
            continue
        try:
            doc = parse_document(path, files[path])
        except VaultFailure as exc:
            diagnostics.extend(exc.issues or [ValidationIssue((), str(exc), path)])
            continue
        expected_dir = FORMAT_DIRS[doc.record.type]
        if PurePosixPath(path).parts[0] != expected_dir:
            diagnostics.append(
                ValidationIssue(("type",), f"record belongs under {expected_dir}/", path)
            )
        if doc.id in docs:
            diagnostics.append(
                ValidationIssue(("id",), f"duplicate record ID also at {paths[doc.id]}", path)
            )
            continue
        docs[doc.id], paths[doc.id] = doc, path
        if doc.source_fields:
            o = doc.source_fields.origin
            identity = (o.provider, o.connection_id, o.object_kind + "\0" + o.object_id)
            if identity in source_keys:
                diagnostics.append(
                    ValidationIssue(
                        ("origin",),
                        f"duplicate source identity also at {source_keys[identity]}",
                        path,
                    )
                )
            source_keys[identity] = path
    reverse: dict[str, set[str]] = {}
    graph: dict[str, str] = {}
    for doc in docs.values():
        for field_name, target_id, expected in _record_refs(doc):
            target = docs.get(target_id)
            if target is None:
                diagnostics.append(
                    ValidationIssue(
                        (field_name,), f"reference {target_id!r} does not exist", doc.path
                    )
                )
                continue
            if (
                expected
                and expected != "organization|account|contact"
                and target.record.type != expected
            ):
                diagnostics.append(
                    ValidationIssue((field_name,), f"reference must target {expected}", doc.path)
                )
            if expected == "organization|account|contact" and target.record.type not in {
                "organization",
                "account",
                "contact",
            }:
                diagnostics.append(
                    ValidationIssue(
                        (field_name,),
                        "reference must target organization, account, or contact",
                        doc.path,
                    )
                )
            if field_name not in {"related_ids", "evidence_ids"}:
                reverse.setdefault(target_id, set()).add(doc.id)
        parent = doc.frontmatter.get("primary_parent_id")
        if parent:
            if parent == doc.id:
                diagnostics.append(
                    ValidationIssue(
                        ("primary_parent_id",), "record cannot be its own parent", doc.path
                    )
                )
            else:
                graph[doc.id] = parent
        if doc.record.type == "engagement":
            opportunity_id = doc.frontmatter.get("opportunity_id")
            if opportunity_id and opportunity_id in docs:
                target = docs[opportunity_id]
                if target.frontmatter.get("stage") != "closed-won":
                    diagnostics.append(
                        ValidationIssue(
                            ("opportunity_id",),
                            "engagement requires a closed-won opportunity",
                            doc.path,
                        )
                    )
    for start in graph:
        seen: set[str] = set()
        node = start
        while node in graph:
            if node in seen:
                diagnostics.append(
                    ValidationIssue(
                        ("primary_parent_id",), "primary-parent cycle detected", docs[start].path
                    )
                )
                break
            seen.add(node)
            node = graph[node]
    _validate_case_graph(docs, diagnostics)
    if baseline:
        _validate_case_baseline(baseline, docs, diagnostics)
    if baseline:
        for record_id, old in baseline.documents.items():
            new = docs.get(record_id)
            if new and new.record.type != old.record.type:
                diagnostics.append(
                    ValidationIssue(("type",), "existing record type cannot change", new.path)
                )
        for old_path, old_id in ((p, d.id) for d in baseline.documents.values() for p in [d.path]):
            if old_path in files:
                try:
                    path_doc = parse_document(old_path, files[old_path])
                except VaultFailure:
                    continue
                if path_doc.id != old_id and old_id not in docs:
                    diagnostics.append(
                        ValidationIssue(
                            ("id",), "replacing a path ID requires an explicit create", old_path
                        )
                    )
    pairs = sorted((p, revisions[p]) for p in revisions)
    fp = hashlib.sha256(
        (vault_id + "\n" + json.dumps(pairs, separators=(",", ":"))).encode()
    ).hexdigest()
    return Snapshot(
        vault_id,
        docs,
        paths,
        sorted(diagnostics, key=lambda x: (x.source_file or "", str(x.path), x.message)),
        revisions,
        reverse,
        "sha256:" + fp,
    )


def _read_files(vault: Vault) -> dict[str, bytes]:
    output: dict[str, bytes] = {}
    for directory in FORMAT_DIRS.values():
        base = vault.root / directory
        if not base.exists():
            continue
        for path in base.rglob("*"):
            rel = path.relative_to(vault.root).as_posix()
            if path.is_symlink():
                raise VaultFailure("invalid_vault", f"symlink in managed record tree: {rel}")
            if path.is_file() and path.suffix == ".md":
                output[rel] = path.read_bytes()
    return output


def load_snapshot(vault: Vault) -> Snapshot:
    lock_path = vault.root / ".git" / "vex-write.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _recover(vault)
        return validate_snapshot(vault.vault_id, _read_files(vault))


def _normalize_ref_graph(snapshot: Snapshot) -> None:
    if snapshot.diagnostics:
        raise VaultFailure(
            "invalid_record", "candidate vault validation failed", snapshot.diagnostics
        )


def apply_batch(
    vault: Vault,
    changes: list[dict[str, Any]],
    *,
    actor_id: str,
    operation_id: str,
    expected_snapshot: str | None = None,
    preserve_timestamps: bool = False,
) -> CommandSuccess:
    local = vault.root / ".git" / "vex-write.lock"
    local.parent.mkdir(parents=True, exist_ok=True)
    with local.open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _recover(vault)
        before = load_snapshot_unlocked(vault)
        digest = hashlib.sha256(
            json.dumps(
                {
                    "vault": vault.vault_id,
                    "actor": actor_id,
                    "operation": operation_id,
                    "changes": changes,
                },
                sort_keys=True,
                default=str,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        receipt_relative = f".vex-audit/{hashlib.sha256(operation_id.encode()).hexdigest()}.json"
        receipt_path = vault.root / receipt_relative
        if receipt_path.exists():
            try:
                prior = json.loads(receipt_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise VaultFailure("recovery_required", f"invalid audit receipt: {exc}") from exc
            if prior.get("request_digest") != digest:
                raise VaultFailure(
                    "operation_conflict", "operation ID was already used for different intent"
                )
            return CommandSuccess(
                operation_id=operation_id,
                outcome="succeeded",
                affected_records=prior.get("affected_records", []),
            )
        if expected_snapshot and before.fingerprint != expected_snapshot:
            raise VaultFailure("stale_snapshot", "vault changed since the reviewed plan")
        if before.diagnostics:
            raise VaultFailure(
                "invalid_record", "current vault contains invalid records", before.diagnostics
            )
        files = _read_files(vault)
        staged: dict[str, bytes | None] = {}
        affected: list[dict[str, str]] = []
        now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        for change in changes:
            action = change["operation"]
            if action == "create":
                fm = dict(change["frontmatter"])
                if not preserve_timestamps:
                    fm.setdefault("created_at", now)
                    fm.setdefault("updated_at", now)
                rid, typ = fm.get("id"), fm.get("type")
                target = canonical_record_path(typ, rid, fm.get("title"))
                if target in files or target in staged:
                    raise VaultFailure("invalid_record", f"create path already exists: {target}")
                data = render_new_document(fm, change.get("body", ""))
                staged[target] = data
                affected.append({"record_id": rid, "revision": revision_for(data)})
            elif action == "update":
                rid = change["record_id"]
                doc = before.documents.get(rid)
                if doc is None:
                    raise VaultFailure("record_not_found", f"record not found: {rid}")
                if doc.revision != change["expected_revision"]:
                    raise VaultFailure("stale_revision", f"stale revision for {rid}")
                fields = dict(change.get("field_changes", {}))
                if not preserve_timestamps:
                    fields["updated_at"] = now
                data = render_updated_document(
                    doc,
                    fields,
                    change.get("body_replacement"),
                    managed_timestamp=not preserve_timestamps,
                )
                staged[doc.path] = data
                affected.append({"record_id": rid, "revision": revision_for(data)})
            elif action == "delete":
                rid = change["record_id"]
                doc = before.documents.get(rid)
                if doc is None:
                    raise VaultFailure("record_not_found", f"record not found: {rid}")
                if doc.revision != change["expected_revision"]:
                    raise VaultFailure("stale_revision", f"stale revision for {rid}")
                if doc.record.type in {"case", "case_event"}:
                    # Pilot retention policy: managed deletion is disabled; exceptional
                    # retention actions escalate to the existing owner.
                    raise VaultFailure(
                        "forbidden",
                        f"managed deletion of {doc.record.type} records is disabled in the pilot; "
                        "escalate retention to the existing owner",
                    )
                staged[doc.path] = None
            else:
                raise VaultFailure("unsupported_operation", f"unsupported batch change: {action}")
        candidate = dict(files)
        for path, data in staged.items():
            if data is None:
                candidate.pop(path, None)
            else:
                candidate[path] = data
        after = validate_snapshot(vault.vault_id, candidate, baseline=before)
        _normalize_ref_graph(after)
        receipt = {
            "vault_id": vault.vault_id,
            "actor_id": actor_id,
            "operation_id": operation_id,
            "request_digest": digest,
            "affected_records": affected,
        }
        _commit_transaction(
            vault,
            staged,
            receipt_relative,
            json.dumps(receipt, sort_keys=True, indent=2).encode() + b"\n",
        )
        return CommandSuccess(
            operation_id=operation_id, outcome="succeeded", affected_records=affected
        )


def load_snapshot_unlocked(vault: Vault) -> Snapshot:
    return validate_snapshot(vault.vault_id, _read_files(vault))


def _commit_transaction(
    vault: Vault, staged: dict[str, bytes | None], receipt_path: str, receipt: bytes
) -> None:
    journal_dir = vault.root / ".git" / "vex-journal"
    journal_dir.mkdir(parents=True, exist_ok=True)
    ops: dict[str, dict[str, str | None]] = {}
    for path, after in staged.items():
        full = vault.root / path
        before = full.read_bytes() if full.exists() else None
        ops[path] = {
            "before": None if before is None else before.hex(),
            "after": None if after is None else after.hex(),
            "before_hash": None if before is None else revision_for(before),
            "after_hash": None if after is None else revision_for(after),
        }
    audit = vault.root / receipt_path
    before_audit = audit.read_bytes() if audit.exists() else None
    ops[receipt_path] = {
        "before": None if before_audit is None else before_audit.hex(),
        "after": receipt.hex(),
        "before_hash": None if before_audit is None else revision_for(before_audit),
        "after_hash": revision_for(receipt),
    }
    journal = journal_dir / f"{uuid.uuid4().hex}.json"
    journal.write_text(json.dumps({"ops": ops}, sort_keys=True), encoding="utf-8")
    _install_ops(vault, ops)
    journal.unlink(missing_ok=True)


def _install_ops(vault: Vault, ops: dict[str, dict[str, str | None]]) -> None:
    for rel, item in ops.items():
        target = vault.root / rel
        expected_before = item["before_hash"]
        current = target.read_bytes() if target.exists() and target.is_file() else None
        current_hash = None if current is None else revision_for(current)
        if current_hash == item["after_hash"]:
            continue
        if current_hash != expected_before:
            raise VaultFailure("recovery_required", f"changed-on-disk during transaction: {rel}")
        after = item["after"]
        if after is None:
            target.unlink(missing_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".vex-", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(bytes.fromhex(after))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, target)
        finally:
            Path(name).unlink(missing_ok=True)


def _recover(vault: Vault) -> None:
    directory = vault.root / ".git" / "vex-journal"
    if not directory.exists():
        return
    for journal in sorted(directory.glob("*.json")):
        try:
            data = json.loads(journal.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise VaultFailure(
                "recovery_required", f"cannot read transaction journal: {exc}"
            ) from exc
        _install_ops(vault, data["ops"])
        journal.unlink(missing_ok=True)


def execute(vault: Vault, request: Any, *, actor_id: str) -> CommandSuccess | CommandError:
    """Execute the F02 read/create/update command contract; proposals belong to I05."""
    operation_id = request.operation_id
    if request.vault_id != vault.vault_id:
        return CommandError(
            operation_id=operation_id, code="forbidden", message="vault identity mismatch"
        )
    try:
        if isinstance(request, ReadRecordCommand):
            snapshot = load_snapshot(vault)
            doc = snapshot.documents.get(request.payload.record_id)
            if doc is None:
                return CommandError(
                    operation_id=operation_id, code="record_not_found", message="record not found"
                )
            return CommandSuccess(
                operation_id=operation_id,
                outcome="succeeded",
                record=doc.record,
                body=doc.body,
                affected_records=[{"record_id": doc.id, "revision": doc.revision}],
            )
        if isinstance(request, CreateRecordCommand):
            record = request.payload.record
            return apply_batch(
                vault,
                [
                    {
                        "operation": "create",
                        "frontmatter": record.model_dump(mode="json", exclude_none=True),
                        "body": request.payload.body,
                    }
                ],
                actor_id=actor_id,
                operation_id=operation_id,
            )
        if isinstance(request, UpdateRecordCommand):
            return apply_batch(
                vault,
                [
                    {
                        "operation": "update",
                        "record_id": request.payload.record_id,
                        "expected_revision": request.payload.expected_revision,
                        "field_changes": request.payload.field_changes,
                        "body_replacement": request.payload.body_replacement,
                    }
                ],
                actor_id=actor_id,
                operation_id=operation_id,
            )
        return CommandError(
            operation_id=operation_id,
            code="forbidden",
            message="operation is owned by the proposal service",
        )
    except VaultFailure as exc:
        code = (
            exc.code
            if exc.code
            in {
                "invalid_record",
                "unsupported_schema_version",
                "record_not_found",
                "stale_revision",
                "operation_conflict",
                "forbidden",
            }
            else "invalid_record"
        )
        return CommandError(
            operation_id=operation_id,
            code=code,
            message=str(exc),
            issues=[
                {"path": list(i.path), "message": i.message, "source_file": i.source_file}
                for i in exc.issues
            ]
            or None,
        )
