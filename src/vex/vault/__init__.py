"""Local Markdown vault parsing, validation, and managed writes."""

from .engine import (
    Document,
    Snapshot,
    Vault,
    VaultFailure,
    apply_batch,
    canonical_record_path,
    execute,
    initialize_vault,
    load_snapshot,
    open_vault,
    parse_document,
    render_new_document,
    render_updated_document,
    revision_for,
    validate_snapshot,
)

__all__ = [
    "Document",
    "Snapshot",
    "Vault",
    "VaultFailure",
    "apply_batch",
    "canonical_record_path",
    "execute",
    "initialize_vault",
    "load_snapshot",
    "open_vault",
    "parse_document",
    "render_new_document",
    "render_updated_document",
    "revision_for",
    "validate_snapshot",
]
