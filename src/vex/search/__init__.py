"""Local, rebuildable search projection over a Vex Markdown vault."""

from .embeddings import (
    DEFAULT_DIMENSIONS,
    DEFAULT_MODEL_ID,
    FastEmbedAdapter,
    default_model_cache_dir,
    provision_model,
)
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
    "DEFAULT_DIMENSIONS",
    "DEFAULT_MODEL_ID",
    "EmbeddingAdapter",
    "FastEmbedAdapter",
    "SearchFilters",
    "SearchHit",
    "SearchResponse",
    "SearchStatus",
    "default_model_cache_dir",
    "index_status",
    "provision_model",
    "rebuild",
    "refresh",
    "search",
]
