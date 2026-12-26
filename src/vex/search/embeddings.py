"""Local embedding adapter boundary for hybrid search.

Model provisioning is a deployment choice separate from search: assets are
downloaded once into the machine-local Vex state directory and then reused
offline. Refresh, rebuild, and search never request the network themselves;
a missing or failing adapter degrades retrieval to keyword mode with a reason.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

DEFAULT_MODEL_ID = "BAAI/bge-small-en-v1.5"
DEFAULT_DIMENSIONS = 384


def default_model_cache_dir(model_id: str = DEFAULT_MODEL_ID) -> Path:
    """Machine-local provisioning location, outside the vault and code repository."""
    configured = os.environ.get("VEX_STATE_DIR")
    base = (
        Path(configured).expanduser()
        if configured
        else Path.home() / ".local" / "share" / "vex"
    )
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", model_id)
    return base / "models" / slug


class FastEmbedAdapter:
    """Injectable embedding adapter backed by fastembed's local ONNX runtime.

    The optional ``semantic`` extra provides fastembed; the lazy import keeps
    ordinary fixture runs free of model downloads and heavy dependencies.
    """

    def __init__(
        self,
        model_id: str = DEFAULT_MODEL_ID,
        *,
        dimensions: int = DEFAULT_DIMENSIONS,
        cache_dir: Path | str | None = None,
    ) -> None:
        self.model_id = model_id
        self.dimensions = dimensions
        self._cache_dir = (
            Path(cache_dir) if cache_dir is not None else default_model_cache_dir(model_id)
        )
        self._model: Any = None

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir

    @property
    def provisioned(self) -> bool:
        """True when at least one ONNX asset exists in the cache directory."""
        return self._cache_dir.is_dir() and any(self._cache_dir.rglob("*.onnx"))

    def _ensure_model(self) -> Any:
        if self._model is None:
            from fastembed import TextEmbedding  # lazy import: optional extra

            self._model = TextEmbedding(model_name=self.model_id, cache_dir=str(self._cache_dir))
        return self._model

    def embed(self, texts: list[str]) -> list[list[float]]:
        model = self._ensure_model()
        return [[float(value) for value in vector] for vector in model.embed(texts)]


def provision_model(
    model_id: str = DEFAULT_MODEL_ID, cache_dir: Path | str | None = None
) -> FastEmbedAdapter:
    """Download and verify model assets once. Requires network on the first call only."""
    adapter = FastEmbedAdapter(model_id, cache_dir=cache_dir)
    adapter.embed(["vex model provisioning check"])
    return adapter