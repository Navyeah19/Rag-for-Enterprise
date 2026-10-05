"""Sentence-Transformers provider — runs embedding models locally via PyTorch / HuggingFace.

Configuration:
  - EMBEDDING_MODEL: path to local directory (e.g. models/all-MiniLM-L6-v2)
                     or HuggingFace model ID
"""

import logging
import os
from pathlib import Path

from backend.config import settings

logger = logging.getLogger(__name__)


class SentenceTransformersEmbeddingProvider:
    """Local embedding generation using sentence-transformers."""

    name = "sentence-transformers"

    def __init__(self, model_path: str | None = None):
        from sentence_transformers import SentenceTransformer

        raw_path = model_path or settings.embedding_model
        resolved_path = self._resolve_model_path(raw_path)

        logger.info(
            "loading_sentence_transformer",
            extra={"raw_path": raw_path, "resolved_path": str(resolved_path)},
        )

        try:
            self.model = SentenceTransformer(str(resolved_path), local_files_only=True)
        except Exception:
            # Fallback if local_files_only raises or if downloading from HF hub
            self.model = SentenceTransformer(str(resolved_path))

        logger.info(
            "sentence_transformer_loaded",
            extra={"model": str(resolved_path)},
        )

    @staticmethod
    def _resolve_model_path(path_str: str) -> str | Path:
        p = Path(path_str)
        if p.exists():
            return p.resolve()

        # Try relative to backend / project root (Rag1/Rag1)
        root = Path(__file__).resolve().parent.parent.parent
        candidate = root / path_str
        if candidate.exists():
            return candidate.resolve()

        # Try relative to parent of root (Rag1)
        parent_candidate = root.parent / path_str
        if parent_candidate.exists():
            return parent_candidate.resolve()

        return path_str

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        embeddings = self.model.encode(
            texts,
            show_progress_bar=False,
            normalize_embeddings=True,
        )
        return [list(map(float, vector)) for vector in embeddings]
