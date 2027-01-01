"""Disposable local LanceDB projection with exact, cited working-tree revisions."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from vex.vault import Snapshot, Vault, load_snapshot

CHUNKER_VERSION = "atx-paragraph-v1"
MAX_CHARS = 1500
MANIFEST_VERSION = 2
LANCEDB_VERSION = "0.42.1"
FAILURE_FILE = "refresh_failure.json"


class EmbeddingAdapter(Protocol):
    model_id: str
    dimensions: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


@dataclass(frozen=True)
class SearchFilters:
    types: tuple[str, ...] = ()
    product_category: str | None = None
    product_availability: str | None = None
    related_id: str | None = None
    source_kinds: tuple[str, ...] = ()
    providers: tuple[str, ...] = ()
    connection_id: str | None = None
    object_id: str | None = None


@dataclass(frozen=True)
class Citation:
    vault_id: str
    record_id: str
    relative_path: str
    revision: str
    heading_path: tuple[str, ...]
    start_line: int | None
    end_line: int | None
    evidence_ids: tuple[str, ...] = ()
    git_commit: str | None = None
    historical: bool = False


@dataclass(frozen=True)
class SearchHit:
    record_id: str
    type: str
    title: str
    excerpt: str
    score: float
    citation: Citation


@dataclass(frozen=True)
class SearchResponse:
    version: int
    mode: str
    generation: str | None
    refresh_state: str
    validation_warnings: tuple[dict[str, Any], ...]
    results: tuple[SearchHit, ...]
    degraded_reason: str | None = None


@dataclass(frozen=True)
class SearchStatus:
    vault_id: str
    generation: str | None
    indexed_at: str | None
    record_count: int
    chunk_count: int
    refresh_state: str
    validation_warnings: tuple[dict[str, Any], ...]
    model_id: str | None
    dimensions: int | None
    chunker_version: str


@dataclass
class _Projection:
    records: list[dict[str, Any]]
    chunks: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    model_id: str | None
    dimensions: int | None
    embedding_error: str | None = None


def _base_dir() -> Path:
    configured = os.environ.get("VEX_STATE_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".local" / "share" / "vex"


def _projection_root(vault: Vault) -> Path:
    resolved = str(vault.root.resolve())
    key = hashlib.sha256(resolved.encode()).hexdigest()
    return _base_dir() / "indexes" / vault.vault_id / key


def _manifest(root: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if (
        data.get("version") != MANIFEST_VERSION
        or data.get("lancedb_version") != LANCEDB_VERSION
        or not isinstance(data.get("generation"), str)
    ):
        return None
    return data


def _record_refresh_failure(root: Path, snapshot: Snapshot, exc: Exception) -> None:
    """Remember why the newest build failed so readers can suppress stale rows."""
    suppress_all = any(issue.source_file is None for issue in snapshot.diagnostics)
    payload = {
        "reason": f"{type(exc).__name__}: {exc}",
        "failed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "suppress_all": suppress_all,
    }
    try:
        (root / FAILURE_FILE).write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    except OSError:
        pass


def _read_refresh_failure(root: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((root / FAILURE_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _generation_age(indexed_at: str | None) -> str:
    if not indexed_at:
        return "unknown age"
    try:
        then = datetime.strptime(indexed_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return "unknown age"
    seconds = max(0, int((datetime.now(timezone.utc) - then).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h"


def _failed_status(vault: Vault, meta: dict[str, Any] | None, snapshot: Snapshot, exc: Exception) -> SearchStatus:
    return SearchStatus(
        vault.vault_id,
        meta.get("generation") if meta else None,
        meta.get("indexed_at") if meta else None,
        meta.get("record_count", 0) if meta else 0,
        meta.get("chunk_count", 0) if meta else 0,
        "refresh_failed",
        tuple(
            _warnings(snapshot)
            + [{"field": ["refresh"], "message": f"refresh failed: {type(exc).__name__}: {exc}"}]
        ),
        meta.get("model_id") if meta else None,
        meta.get("dimensions") if meta else None,
        meta.get("chunker_version", "unknown") if meta else "unknown",
    )


def _warnings(snapshot: Snapshot) -> list[dict[str, Any]]:
    return [
        {"path": issue.source_file, "field": list(issue.path), "message": issue.message}
        for issue in snapshot.diagnostics
    ]


def _plain(text: str) -> str:
    text = re.sub(r"!?(\[([^]]*)\])\([^)]*\)", r"\2", text)
    text = re.sub(r"\[\[([^]|]+)(?:\|([^]]+))?\]\]", lambda m: m.group(2) or m.group(1), text)
    text = re.sub(r"`{1,3}([^`]+)`{1,3}", r"\1", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[*_~>#]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _split_text(text: str) -> list[str]:
    if len(text) <= MAX_CHARS:
        return [text]
    paras = re.split(r"\n\s*\n", text)
    pieces: list[str] = []
    current = ""
    for para in paras:
        if len(para) > MAX_CHARS:
            if current:
                pieces.append(current)
                current = ""
            # Deterministic hard split, preferring whitespace near the limit.
            while len(para) > MAX_CHARS:
                cut = para.rfind(" ", 0, MAX_CHARS + 1)
                cut = cut if cut > MAX_CHARS // 2 else MAX_CHARS
                pieces.append(para[:cut].strip())
                para = para[cut:].strip()
            if para:
                pieces.append(para)
        elif len(current) + len(para) + 2 > MAX_CHARS:
            if current:
                pieces.append(current)
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current:
        pieces.append(current)
    return pieces or [text[:MAX_CHARS]]


def _chunks(doc: Any) -> list[dict[str, Any]]:
    # Each visible Markdown line retains its original one-based line number.
    lines = doc.body.splitlines()
    sections: list[tuple[tuple[str, ...], list[tuple[int, str]]]] = []
    headings: list[str] = []
    current: list[tuple[int, str]] = []
    fenced = False
    for number, line in enumerate(lines, start=1):
        if re.match(r"^\s*(```|~~~)", line):
            fenced = not fenced
        heading = None if fenced else re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if heading:
            if current:
                sections.append((tuple(headings), current))
            depth, title = len(heading.group(1)), heading.group(2)
            headings = headings[: depth - 1] + [title]
            current = []
        else:
            current.append((number, line))
    if current:
        sections.append((tuple(headings), current))

    result: list[dict[str, Any]] = []
    if not sections:
        sections = [((), [])]
    for section_no, (ancestry, source_lines) in enumerate(sections):
        eligible = [
            (n, t) for n, t in source_lines if t.strip() and not re.match(r"^\s*(```|~~~)", t)
        ]
        source = "\n".join(t for _, t in eligible).strip()
        plain = _plain(source)
        body_offset = len(doc.frontmatter_bytes.splitlines()) + 2
        start = eligible[0][0] + body_offset if eligible else None
        end = eligible[-1][0] + body_offset if eligible else None
        for chunk_no, text in enumerate(_split_text(plain) if plain else [""]):
            chunk_id = f"{doc.id}:{section_no}:{chunk_no}"
            result.append(
                {
                    "chunk_id": chunk_id,
                    "record_id": doc.id,
                    "text": text,
                    "heading_path": list(ancestry),
                    "start_line": start,
                    "end_line": end,
                    "chunk_ordinal": chunk_no,
                    "section_ordinal": section_no,
                    "revision": doc.revision,
                    "path": doc.path,
                }
            )
    return result


def _scalar(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", exclude_none=True)
    if isinstance(value, dict):
        return {k: _scalar(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scalar(v) for v in value]
    return value


def _project(
    snapshot: Snapshot,
    adapter: EmbeddingAdapter | None,
    reusable_vectors: dict[str, list[float]] | None = None,
) -> _Projection:
    records, chunks = [], []
    invalid_paths = {i.source_file for i in snapshot.diagnostics if i.source_file}
    for issue in snapshot.diagnostics:
        if "duplicate record ID" in issue.message or "duplicate source identity" in issue.message:
            old_path = issue.message.rsplit(" at ", 1)[-1]
            invalid_paths.add(old_path)
    conflicted_ids = {doc.id for doc in snapshot.documents.values() if doc.path in invalid_paths}
    for doc in snapshot.documents.values():
        if doc.path in invalid_paths or doc.id in conflicted_ids:
            continue
        record = _scalar(doc.record)
        # Pending/nonfinal proposals and source queue artifacts are never ordinary retrieval.
        if doc.record.type == "proposal" and record.get("status") in {
            "pending",
            "dismissed",
            "superseded",
        }:
            continue
        if doc.record.type == "source_artifact":
            # Keep only safe identity/summary metadata, never indexed provider payloads.
            if doc.source_fields is None:
                continue
            body = ""
        else:
            body = doc.body
        fields = doc.frontmatter
        source_scope = {
            "source_kind": "",
            "provider": "",
            "connection_id": "",
            "object_kind": "",
            "object_id": "",
        }
        if doc.source_fields is not None:
            origin = doc.source_fields.origin
            source_scope.update(
                {
                    "source_kind": doc.source_fields.source_kind,
                    "provider": origin.provider,
                    "connection_id": origin.connection_id,
                    "object_kind": origin.object_kind,
                    "object_id": origin.object_id,
                }
            )
        visible_fields = {
            k: _scalar(v)
            for k, v in fields.items()
            if k not in {"legacy", "details", "raw_content", "payload"}
        }
        if doc.source_fields is not None and doc.source_fields.source_kind == "file":
            # File metadata is approved canonical projection data. Never index the
            # source body or unrelated provider payload fields.
            file_details = _scalar(doc.source_fields.details) or {}
            for key in ("name", "media_type"):
                value = file_details.get(key)
                if value is not None:
                    visible_fields[f"file_{key}"] = value
            if source_scope["object_id"]:
                visible_fields["object_id"] = source_scope["object_id"]
        title = str(record.get("title", ""))
        # Case queue metadata stays searchable; tenant/deployment labels and
        # opaque external IDs are never promoted into indexing diagnostics.
        metadata = " ".join(
            str(v)
            for k, v in visible_fields.items()
            if k in {
                "domain", "sku", "category", "availability_status", "status",
                "file_name", "file_media_type", "object_id",
                "queue_key", "priority", "severity", "classification",
            }
        )
        heading_chunk = {
            "chunk_id": f"{doc.id}:meta:0",
            "record_id": doc.id,
            "text": _plain(f"{title} {metadata}"),
            "heading_path": [],
            "start_line": None,
            "end_line": None,
            "chunk_ordinal": 0,
            "section_ordinal": -1,
            "revision": doc.revision,
            "path": doc.path,
        }
        doc_chunks = [heading_chunk, *(_chunks(doc) if body else [])]
        # Avoid indexing empty body chunks; title/metadata remains searchable.
        doc_chunks = [c for c in doc_chunks if c["text"]]
        relationships = sorted({str(v) for k, v in fields.items() if k.endswith("_id")})
        for key in ("related_ids", "evidence_ids"):
            relationships.extend(str(v) for v in fields.get(key, []) if v)
        for line in fields.get("product_lines", []) or []:
            if isinstance(line, dict) and line.get("product_id"):
                relationships.append(str(line["product_id"]))
        records.append(
            {
                "record_id": doc.id,
                "type": doc.record.type,
                "title": title,
                "owner_id": str(fields.get("owner_id", "")),
                "path": doc.path,
                "revision": doc.revision,
                "evidence_ids": list(fields.get("evidence_ids", [])),
                "related_ids": sorted(set(relationships)),
                "category": str(fields.get("category", "")),
                "availability": str(fields.get("availability_status", "")),
                "fields_json": json.dumps(visible_fields, sort_keys=True, default=str),
                "historical": False,
                **source_scope,
            }
        )
        for c in doc_chunks:
            c.update(source_scope)
            c["vector"] = []
            c["type"] = doc.record.type
            c["title"] = title
            c["evidence_ids"] = list(fields.get("evidence_ids", []))
            c["related_ids"] = sorted(set(relationships))
            c["category"] = str(fields.get("category", ""))
            c["availability"] = str(fields.get("availability_status", ""))
            c["historical"] = False
            chunks.append(c)
    warnings = _warnings(snapshot)
    model_id = adapter.model_id if adapter else None
    dimensions = adapter.dimensions if adapter else None
    embedding_error = None
    if adapter and chunks:
        try:
            reusable_vectors = reusable_vectors or {}
            missing = []
            missing_chunks = []
            for chunk in chunks:
                text_hash = hashlib.sha256(chunk["text"].encode()).hexdigest()
                if text_hash in reusable_vectors:
                    chunk["vector"] = reusable_vectors[text_hash]
                else:
                    missing.append(chunk["text"])
                    missing_chunks.append(chunk)
            vectors = adapter.embed(missing) if missing else []
            if len(vectors) != len(missing_chunks) or any(
                len(v) != adapter.dimensions for v in vectors
            ):
                raise ValueError("embedding adapter returned an invalid vector count or dimension")
            for chunk, vector in zip(missing_chunks, vectors, strict=True):
                chunk["vector"] = [float(v) for v in vector]
        except Exception as exc:
            embedding_error = f"{type(exc).__name__}: {exc}"
            warnings.append({"field": ["embedding"], "message": embedding_error})
    return _Projection(records, chunks, warnings, model_id, dimensions, embedding_error)


def _connect(path: Path) -> Any:
    try:
        import lancedb
    except ImportError as exc:
        raise RuntimeError(
            "LanceDB is unavailable; install the pinned project dependencies"
        ) from exc
    return lancedb.connect(str(path))


def _write_tables(root: Path, projection: _Projection) -> None:
    db = _connect(root)
    if projection.records:
        db.create_table("records", data=projection.records, mode="overwrite")
    if projection.chunks:
        db.create_table("chunks", data=projection.chunks, mode="overwrite")
        from lancedb.index import FTS

        db.open_table("chunks").create_index("text", config=FTS(), replace=True)


def _build(
    vault: Vault,
    snapshot: Snapshot,
    adapter: EmbeddingAdapter | None,
    *,
    retain_last_good: bool = False,
) -> tuple[str, Path]:
    parent = _projection_root(vault)
    parent.mkdir(parents=True, exist_ok=True)
    reusable_vectors: dict[str, list[float]] = {}
    prior = _manifest(parent)
    if (
        adapter
        and prior
        and (prior.get("model_id"), prior.get("dimensions"), prior.get("chunker_version"))
        == (adapter.model_id, adapter.dimensions, CHUNKER_VERSION)
        and prior.get("chunk_count")
    ):
        try:
            for old in _load_rows(parent / prior["generation"], "chunks"):
                vector = old.get("vector")
                if vector and len(vector) == adapter.dimensions:
                    reusable_vectors[hashlib.sha256(old["text"].encode()).hexdigest()] = vector
        except Exception:
            reusable_vectors = {}
    projection = _project(snapshot, adapter, reusable_vectors)
    if retain_last_good:
        _retain_last_good(parent, snapshot, projection)
    generation = uuid.uuid4().hex
    temp = Path(tempfile.mkdtemp(prefix=".build-", dir=parent))
    target = parent / generation
    try:
        _write_tables(temp, projection)
        metadata = {
            "version": MANIFEST_VERSION,
            "lancedb_version": LANCEDB_VERSION,
            "vault_id": vault.vault_id,
            "generation": generation,
            "snapshot_fingerprint": snapshot.fingerprint,
            "indexed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "record_count": len(projection.records),
            "chunk_count": len(projection.chunks),
            "warnings": projection.warnings,
            "model_id": projection.model_id,
            "dimensions": projection.dimensions,
            "chunker_version": CHUNKER_VERSION,
            "degraded_reason": projection.embedding_error,
        }
        # Keep generation metadata next to LanceDB rather than in the vault.
        (temp / "vex-generation.json").write_text(json.dumps(metadata), encoding="utf-8")
        os.replace(temp, target)
        manifest_tmp = parent / ".manifest.tmp"
        manifest_tmp.write_text(json.dumps(metadata, sort_keys=True), encoding="utf-8")
        os.replace(manifest_tmp, parent / "manifest.json")
        return generation, target
    except Exception:
        shutil.rmtree(temp, ignore_errors=True)
        raise


def _retain_last_good(parent: Path, snapshot: Snapshot, projection: _Projection) -> None:
    previous = _manifest(parent)
    if not previous or not previous.get("record_count"):
        return
    if (previous.get("model_id"), previous.get("dimensions")) != (
        projection.model_id,
        projection.dimensions,
    ):
        return
    invalid_paths = {
        issue.source_file
        for issue in snapshot.diagnostics
        if issue.source_file
        and (
            "invalid YAML frontmatter" in issue.message
            or "record validation failed" in issue.message
        )
    }
    if not invalid_paths:
        return
    path = parent / previous["generation"]
    try:
        old_records = _load_rows(path, "records")
        old_chunks = _load_rows(path, "chunks") if previous.get("chunk_count") else []
    except Exception:
        return
    current_ids = set(snapshot.documents)
    for record in old_records:
        if record["path"] not in invalid_paths or record["path"] not in snapshot.path_revisions:
            continue
        if record["record_id"] in current_ids:
            continue
        record["historical"] = True
        projection.records.append(record)
        for chunk in old_chunks:
            if chunk["record_id"] == record["record_id"]:
                chunk["historical"] = True
                projection.chunks.append(chunk)


def _locked(vault: Vault):
    root = _projection_root(vault)
    root.mkdir(parents=True, exist_ok=True)
    lock = (root / "writer.lock").open("a+b")
    fcntl.flock(lock, fcntl.LOCK_EX)
    return root, lock


@contextmanager
def _reader_lease(vault: Vault):
    root = _projection_root(vault)
    root.mkdir(parents=True, exist_ok=True)
    lock = (root / "writer.lock").open("a+b")
    fcntl.flock(lock, fcntl.LOCK_SH)
    try:
        yield
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def refresh(vault: Vault, *, embedding: EmbeddingAdapter | None = None) -> SearchStatus:
    """Reconcile the working tree. Invalid/ambiguous records are withheld immediately."""
    snapshot = load_snapshot(vault)  # L01 lock is released before embeddings/table writes.
    root, lock = _locked(vault)
    try:
        current = _manifest(root)
        if (
            current
            and not _read_refresh_failure(root)
            and current.get("snapshot_fingerprint") == snapshot.fingerprint
            and (
                current.get("model_id") == (embedding.model_id if embedding else None)
                and current.get("dimensions") == (embedding.dimensions if embedding else None)
            )
        ):
            try:
                generation_path = root / current["generation"]
                if current.get("record_count"):
                    _load_rows(generation_path, "records")
                if current.get("chunk_count"):
                    _load_rows(generation_path, "chunks")
                return index_status(vault)
            except Exception:
                # An incomplete/corrupt generation is disposable and rebuilt below.
                pass
        try:
            _, target = _build(vault, snapshot, embedding, retain_last_good=True)
        except Exception as exc:
            # A failed build keeps the last good generation available under the
            # visibility rules; readers suppress known deletions and report the age.
            _record_refresh_failure(root, snapshot, exc)
            return _failed_status(vault, current, snapshot, exc)
        (root / FAILURE_FILE).unlink(missing_ok=True)
        # Remove obsolete generations after atomically publishing the new one.
        for child in root.iterdir():
            if child.is_dir() and child != target and not child.name.startswith(".build-"):
                shutil.rmtree(child, ignore_errors=True)
        return index_status(vault)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def rebuild(vault: Vault, *, embedding: EmbeddingAdapter | None = None) -> SearchStatus:
    """Drop all disposable generations and recreate from canonical files."""
    root = _projection_root(vault)
    if root.exists():
        root.mkdir(parents=True, exist_ok=True)
    snapshot = load_snapshot(vault)
    root, lock = _locked(vault)
    try:
        current = _manifest(root)
        try:
            generation, target = _build(vault, snapshot, embedding)
        except Exception as exc:
            _record_refresh_failure(root, snapshot, exc)
            return _failed_status(vault, current, snapshot, exc)
        (root / FAILURE_FILE).unlink(missing_ok=True)
        for child in root.iterdir():
            if child.is_dir() and child != target and child.name != generation:
                shutil.rmtree(child, ignore_errors=True)
        return index_status(vault)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def index_status(vault: Vault) -> SearchStatus:
    root = _projection_root(vault)
    meta = _manifest(root) if root.exists() else None
    if not meta:
        return SearchStatus(
            vault.vault_id, None, None, 0, 0, "missing", (), None, None, CHUNKER_VERSION
        )
    failure = _read_refresh_failure(root)
    if failure:
        return SearchStatus(
            vault.vault_id,
            meta["generation"],
            meta.get("indexed_at"),
            meta.get("record_count", 0),
            meta.get("chunk_count", 0),
            "refresh_failed",
            tuple(
                meta.get("warnings", [])
                + [{"field": ["refresh"], "message": f"refresh failed: {failure.get('reason')}"}]
            ),
            meta.get("model_id"),
            meta.get("dimensions"),
            meta.get("chunker_version", "unknown"),
        )
    return SearchStatus(
        vault.vault_id,
        meta["generation"],
        meta.get("indexed_at"),
        meta.get("record_count", 0),
        meta.get("chunk_count", 0),
        "ready",
        tuple(meta.get("warnings", [])),
        meta.get("model_id"),
        meta.get("dimensions"),
        meta.get("chunker_version", "unknown"),
    )


def _filters(row: dict[str, Any], filters: SearchFilters) -> bool:
    if filters.types and row.get("type") not in filters.types:
        return False
    if filters.product_category and row.get("category") != filters.product_category:
        return False
    if filters.product_availability and row.get("availability") != filters.product_availability:
        return False
    if filters.related_id and filters.related_id not in row.get("related_ids", []):
        return False
    if filters.source_kinds and row.get("source_kind") not in filters.source_kinds:
        return False
    if filters.providers and row.get("provider") not in filters.providers:
        return False
    if filters.connection_id and row.get("connection_id") != filters.connection_id:
        return False
    if filters.object_id and row.get("object_id") != filters.object_id:
        return False
    return True


def _term_score(query: str, text: str) -> float:
    terms = [t.lower() for t in re.findall(r"[\w]+", query) if len(t) > 1]
    words = re.findall(r"[\w]+", text.lower())
    if not terms or not words:
        return 0.0
    counts = {term: words.count(term) for term in set(terms)}
    if any(counts.get(term, 0) == 0 for term in set(terms)):
        return 0.0
    return sum(counts.get(term, 0) / (1 + 0.15 * len(words)) for term in terms)


def _load_rows(path: Path, table: str) -> list[dict[str, Any]]:
    return _connect(path).open_table(table).to_arrow().to_pylist()


def _sql_in(values: set[str]) -> str:
    escaped = ", ".join("'" + value.replace("'", "''") + "'" for value in sorted(values))
    return f"chunk_id IN ({escaped})" if escaped else "false"


def search(
    vault: Vault,
    query: str,
    *,
    filters: SearchFilters | None = None,
    limit: int = 10,
    embedding: EmbeddingAdapter | None = None,
) -> SearchResponse:
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    filters = filters or SearchFilters()
    status = refresh(vault, embedding=embedding)
    root = _projection_root(vault)
    with _reader_lease(vault):
        meta = _manifest(root)
        if not meta:
            failure = _read_refresh_failure(root)
            if failure:
                return SearchResponse(
                    1,
                    "keyword",
                    None,
                    "refresh_failed",
                    ({"field": ["refresh"], "message": f"refresh failed: {failure.get('reason')}"},),
                    (),
                    f"refresh failed: {failure.get('reason')}; no generation available",
                )
            return SearchResponse(1, "keyword", None, "missing", (), ())
        failure = _read_refresh_failure(root)
        if failure:
            validation_warnings = tuple(status.validation_warnings) + (
                {"field": ["refresh"], "message": f"refresh failed: {failure.get('reason')}"},
            )
            degraded_reason = (
                f"refresh failed: {failure.get('reason')}; serving generation indexed "
                f"{_generation_age(meta.get('indexed_at'))} ago"
            )
        else:
            validation_warnings = tuple(status.validation_warnings)
            degraded_reason = None
        path = root / meta["generation"]
        chunks = _load_rows(path, "chunks") if meta.get("chunk_count") else []
        records = (
            {row["record_id"]: row for row in _load_rows(path, "records")}
            if meta.get("record_count")
            else {}
        )
        eligible = [c for c in chunks if c["record_id"] in records and _filters(c, filters)]
        if status.refresh_state == "refresh_failed":
            # A failed rebuild cannot confirm current exclusions, so withhold rows whose
            # record is gone, renamed, invalid, or whose identity is now ambiguous.
            snapshot = load_snapshot(vault)
            if failure and failure.get("suppress_all"):
                eligible = []
            else:
                eligible = [
                    c
                    for c in eligible
                    if c["record_id"] in snapshot.documents
                    and c.get("path") in snapshot.path_revisions
                ]
        eligible_ids = {c["chunk_id"] for c in eligible}
        vector_order: list[dict[str, Any]] = []
        fts_order: list[dict[str, Any]] = []
        mode, reason = "keyword", meta.get("degraded_reason")
        if failure:
            reason = degraded_reason
        if query.strip() and eligible:
            try:
                table = _connect(path).open_table("chunks")
                fts_order = (
                    table.search(query, query_type="fts")
                    .where(_sql_in(eligible_ids))
                    .limit(len(eligible))
                    .to_list()
                )
            except Exception:
                # Deterministic token ranking below handles FTS parser/index failures.
                fts_order = []
        if embedding and eligible:
            try:
                qv = embedding.embed([query])[0]
                if len(qv) != embedding.dimensions:
                    raise ValueError("query embedding dimension mismatch")
                table = _connect(path).open_table("chunks")
                vector_order = (
                    table.search(qv, vector_column_name="vector")
                    .where(_sql_in(eligible_ids))
                    .limit(len(eligible))
                    .to_list()
                )
                mode = "hybrid"
            except Exception as exc:
                reason = f"embedding unavailable: {type(exc).__name__}: {exc}"
    fts_rows = [
        row
        for row in fts_order
        if row["chunk_id"] in eligible_ids
        and _term_score(query, row["text"] + " " + row["title"]) > 0
    ]
    if fts_rows:
        keyword_order = sorted(
            fts_rows,
            key=lambda c: (
                -_term_score(query, c["text"] + " " + c["title"]),
                c["record_id"],
                c["chunk_ordinal"],
            ),
        )
    else:
        keyword_order = sorted(
            eligible,
            key=lambda c: (
                -_term_score(query, c["text"] + " " + c["title"]),
                c["record_id"],
                c["chunk_ordinal"],
            ),
        )
        keyword_order = [
            c for c in keyword_order if _term_score(query, c["text"] + " " + c["title"]) > 0
        ]
    ranks: dict[str, float] = {}
    best_chunk: dict[str, dict[str, Any]] = {}
    for rank, chunk in enumerate(keyword_order, 1):
        rid = chunk["record_id"]
        ranks[rid] = ranks.get(rid, 0) + 1 / (60 + rank)
        best_chunk.setdefault(rid, chunk)

    if vector_order:
        vector_ids = eligible_ids
        vector_order = sorted(
            (r for r in vector_order if r["chunk_id"] in vector_ids),
            key=lambda c: (c.get("_distance", 0.0), c["record_id"], c["chunk_ordinal"]),
        )
        for rank, row in enumerate(vector_order, 1):
            rid = row["record_id"]
            ranks[rid] = ranks.get(rid, 0) + 1 / (60 + rank)
            best_chunk.setdefault(rid, row)

    query_id = query.strip()
    exact = [rid for rid in records if rid == query_id and _filters(records[rid], filters)]
    if filters.connection_id and filters.object_id == query_id:
        # An explicitly scoped source object ID is an exact identity lookup.
        # Keep it unambiguous by requiring the connection/object filters.
        exact.extend(
            rid
            for rid in records
            if rid not in exact
            and records[rid].get("object_id") == query_id
            and _filters(records[rid], filters)
        )
    ordered = sorted(
        ranks, key=lambda rid: (-ranks[rid], rid, best_chunk[rid].get("chunk_ordinal", 0))
    )
    ordered = exact + [rid for rid in ordered if rid not in exact]
    results: list[SearchHit] = []
    for rid in ordered:
        c = best_chunk.get(rid)
        rec = records[rid]
        if c is None:  # exact ID with no indexed text still returns typed metadata.
            c = {
                "text": rec["title"],
                "heading_path": [],
                "start_line": None,
                "end_line": None,
                "path": rec["path"],
                "revision": rec["revision"],
                "evidence_ids": rec["evidence_ids"],
            }
        historical = bool(c.get("historical", rec.get("historical", False)))
        excerpt = c["text"]
        if historical:
            excerpt = "[Last good indexed revision; current file is invalid] " + excerpt
        citation = Citation(
            vault.vault_id,
            rid,
            c["path"],
            c["revision"],
            tuple(c.get("heading_path") or []),
            c.get("start_line"),
            c.get("end_line"),
            tuple(c.get("evidence_ids") or []),
            historical=historical,
        )
        score = 1.0 if rid in exact else ranks.get(rid, 0.0)
        results.append(SearchHit(rid, rec["type"], rec["title"], excerpt, score, citation))
        if len(results) >= limit:
            break
    return SearchResponse(
        1,
        mode,
        status.generation,
        status.refresh_state,
        validation_warnings,
        tuple(results),
        reason,
    )
