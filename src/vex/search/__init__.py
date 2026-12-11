"""Local, rebuildable search projection over a Vex Markdown vault."""

from .engine import (
    Citation,
    EmbeddingAdapter,
    SearchFilters,
    SearchResponse,
    SearchStatus,
    SearchHit,
    index_status,
    rebuild,
    refresh,
    search,
)

__all__ = [
    "Citation",
    "EmbeddingAdapter",
    "SearchFilters",
    "SearchHit",
    "SearchResponse",
    "SearchStatus",
    "index_status",
    "rebuild",
    "refresh",
    "search",
]
