"""Embedding service — provider-agnostic vector generation.

Public interface (unchanged for the rest of the application):
  generate_embeddings(texts) -> list[list[float]]
  generate_embedding(text) -> list[float]

The active provider is chosen from configuration (``EMBEDDING_PROVIDER``).
Batching, retry and progress logging are handled here so every provider
benefits uniformly.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar

from backend.config import settings
from backend.services.evaluation_timing import add_timing_count
from backend.services.providers.base import EmbeddingProvider
from backend.services.providers.gemini import GeminiEmbeddingProvider
from backend.services.providers.ollama import OllamaEmbeddingProvider
from backend.services.providers.sentence_transformers import (
    SentenceTransformersEmbeddingProvider,
)

logger = logging.getLogger(__name__)

from threading import RLock

_PROVIDERS = {
    "ollama": OllamaEmbeddingProvider,
    "gemini": GeminiEmbeddingProvider,
    "sentence-transformers": SentenceTransformersEmbeddingProvider,
    "sentence_transformers": SentenceTransformersEmbeddingProvider,
    "local": SentenceTransformersEmbeddingProvider,
}

_provider: EmbeddingProvider | None = None
_PROVIDER_LOCK = RLock()
_EMBEDDING_CACHE: dict[tuple[str, str], list[float]] = {}
_CACHE_LOCK = RLock()
_MAX_CACHE_SIZE = 4096

_EMBEDDING_CALL_COUNT: ContextVar[int] = ContextVar("embedding_call_count", default=0)


def increment_embedding_call(delta: int = 1) -> None:
    """Increment the per-request embedding API call counter."""
    current = _EMBEDDING_CALL_COUNT.get()
    _EMBEDDING_CALL_COUNT.set(current + delta)


def get_embedding_call_count() -> int:
    """Return the current per-request embedding API call count."""
    return _EMBEDDING_CALL_COUNT.get()


def clear_embedding_cache() -> None:
    """Clear in-memory embedding cache."""
    with _CACHE_LOCK:
        _EMBEDDING_CACHE.clear()


def get_embedding_provider() -> EmbeddingProvider:
    """Return the configured embedding provider (cached)."""
    global _provider
    if _provider is None:
        with _PROVIDER_LOCK:
            if _provider is None:
                key = (settings.embedding_provider or "ollama").strip().lower()
                provider_cls = _PROVIDERS.get(key)
                if provider_cls is None:
                    raise ValueError(
                        f"Unknown EMBEDDING_PROVIDER: {key}. Supported: {', '.join(_PROVIDERS)}."
                    )
                logger.info("embedding_provider_selected", extra={"provider": key})
                _provider = provider_cls()
    return _provider


def _embed_batch(provider: EmbeddingProvider, texts: list[str]) -> list[list[float]]:
    """Embed one batch with retry and exponential backoff."""
    attempts = settings.embedding_max_retries
    delay = settings.embedding_retry_delay_seconds

    for attempt in range(1, attempts + 1):
        try:
            result = provider.embed_texts(texts)
            add_timing_count("embedding_calls", 1)
            increment_embedding_call(1)
            return result
        except Exception as exc:
            logger.warning(
                "embedding_batch_failed",
                extra={
                    "provider": getattr(provider, "name", "unknown"),
                    "attempt": attempt,
                    "batch_size": len(texts),
                    "error": str(exc),
                },
            )
            if attempt >= attempts:
                raise
            time.sleep(delay * attempt)

    raise RuntimeError("Embedding batch failed.")  # pragma: no cover


def generate_embeddings(texts: list[str]) -> list[list[float]]:
    """Generate embeddings for a list of texts using caching and batched requests.

    Cached embeddings are served instantly. Uncached texts are split into
    batches of ``settings.embedding_batch_size`` and fetched together.
    Returns a list of embedding vectors in the exact same order as ``texts``.
    """
    if not texts:
        return []

    provider = get_embedding_provider()
    provider_name = getattr(provider, "name", settings.embedding_provider or "ollama")
    model_name = getattr(settings, "embedding_model", "")

    # Look up cached embeddings
    results: list[list[float] | None] = [None] * len(texts)
    uncached_indices: list[int] = []
    uncached_texts: list[str] = []

    with _CACHE_LOCK:
        for idx, text in enumerate(texts):
            cache_key = (f"{provider_name}:{model_name}", text)
            if cache_key in _EMBEDDING_CACHE:
                results[idx] = _EMBEDDING_CACHE[cache_key]
            else:
                uncached_indices.append(idx)
                uncached_texts.append(text)

    if uncached_texts:
        batch_size = settings.embedding_batch_size
        batches = [
            uncached_texts[start : start + batch_size]
            for start in range(0, len(uncached_texts), batch_size)
        ]
        fetched_embeddings: list[list[float]] = []

        if len(batches) == 1:
            logger.info(
                "embedding_batch",
                extra={"provider": provider_name, "start": 0, "count": len(batches[0]), "total": len(uncached_texts)},
            )
            fetched_embeddings.extend(_embed_batch(provider, batches[0]))
        else:
            logger.info(
                "embedding_batches_parallel",
                extra={"provider": provider_name, "batches": len(batches), "total": len(uncached_texts)},
            )
            with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
                for batch_result in pool.map(lambda b: _embed_batch(provider, b), batches):
                    fetched_embeddings.extend(batch_result)

        with _CACHE_LOCK:
            # Prevent unbounded growth
            if len(_EMBEDDING_CACHE) > _MAX_CACHE_SIZE:
                # Evict oldest half
                keys_to_remove = list(_EMBEDDING_CACHE.keys())[: _MAX_CACHE_SIZE // 2]
                for k in keys_to_remove:
                    _EMBEDDING_CACHE.pop(k, None)

            for original_idx, text, emb in zip(uncached_indices, uncached_texts, fetched_embeddings):
                cache_key = (f"{provider_name}:{model_name}", text)
                _EMBEDDING_CACHE[cache_key] = emb
                results[original_idx] = emb

        logger.info("embeddings_generated", extra={"count": len(uncached_texts), "cached": len(texts) - len(uncached_texts)})

    return [emb for emb in results if emb is not None]


def generate_embedding(text: str) -> list[float]:
    """Compatibility wrapper for single-text embedding requests."""
    result = generate_embeddings([text])
    return result[0]

