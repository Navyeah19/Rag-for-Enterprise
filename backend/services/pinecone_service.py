import json
import logging
import os
import time

from dotenv import load_dotenv
from pinecone import Pinecone

from backend.services.embedding_service import generate_embedding
from backend.services.evaluation_timing import add_timing_count, timing_span
from backend.config import settings

from threading import RLock

load_dotenv()

logger = logging.getLogger(__name__)

_pc_instance = None
_index_instance = None
_pinecone_lock = RLock()

# Pinecone reports vectors written without a namespace under this label.
DEFAULT_NAMESPACE_KEY = "__default__"


class PineconeWriteError(RuntimeError):
    """A vector write could not be completed, so the caller must not report success."""


def get_pinecone_index():
    """Return the thread-safe singleton Pinecone Index client."""
    global _pc_instance, _index_instance
    if _index_instance is None:
        with _pinecone_lock:
            if _index_instance is None:
                _pc_instance = Pinecone(api_key=settings.pinecone_api_key)
                _index_instance = _pc_instance.Index(settings.pinecone_index)
    return _index_instance


class _LazyPineconeIndex:
    """Keep the legacy ``index`` API without connecting during module import."""

    def __getattr__(self, name):
        return getattr(get_pinecone_index(), name)


# Export the backward-compatible module-level reference, but defer network
# access until a Pinecone operation is actually requested.
index = _LazyPineconeIndex()


def _sanitize_metadata(metadata: dict) -> dict:
    """Drop nulls and flatten complex values to Pinecone-compatible types.

    Pinecone metadata accepts strings, numbers, booleans and lists of
    strings. JSON-encode anything else (e.g. float bounding-box lists) so
    the citation evidence metadata is preserved for retrieval.
    """
    clean = {}
    for key, value in metadata.items():
        if value is None:
            continue
        if isinstance(value, (str, int, float, bool)):
            clean[key] = value
        elif isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
            clean[key] = list(value)
        else:
            clean[key] = json.dumps(value, ensure_ascii=False)
    return clean


def upload_chunks(chunks, namespace=None, replace_namespace=False):
    """Upsert chunk vectors in bounded batches.

    Pinecone rejects any single write request larger than 10 MB, so a whole
    corpus cannot be sent as one call. Every batch is retried with backoff, and
    a batch that still fails raises rather than reporting success, so no caller
    can mark a document indexed on a partial write.
    """
    if replace_namespace and namespace:
        try:
            index.delete(delete_all=True, namespace=namespace)
        except Exception:
            pass
    if not chunks:
        return 0

    vectors = []
    expected_dimensions = settings.embedding_dimensions

    for chunk in chunks:
        values = chunk.get("embedding") or []
        if len(values) != expected_dimensions:
            # Fail before any write: a wrong-dimension vector cannot be queried
            # by this index and would silently poison retrieval.
            raise PineconeWriteError(
                f"embedding dimension mismatch for chunk {chunk.get('id')}: "
                f"expected {expected_dimensions}, got {len(values)}"
            )
        # Store every evidence field as Pinecone metadata so the retrieval
        # layer can return rich, dynamic citations (page, bbox, preview, etc.).
        vectors.append({
            "id": chunk["id"],
            "values": values,
            "metadata": _sanitize_metadata({
                "filename": chunk.get("filename", "Unknown"),
                "path": chunk.get("path", chunk.get("filename", "Unknown")),
                "text": chunk.get("text", ""),
                "preview": chunk.get("preview", ""),
                "id": chunk["id"],
                "page": chunk.get("page"),
                "page_index": chunk.get("page_index"),
                "chunk_id": chunk.get("chunk_id"),
                "chunk_index": chunk.get("chunk_index"),
                "section": chunk.get("section"),
                "document_title": chunk.get("document_title"),
                "bbox": chunk.get("bbox"),
                **chunk.get("metadata", {}),
            })
        })

    return upsert_vectors(vectors, namespace=namespace)


def upsert_vectors(vectors, namespace=None, batch_size=None) -> int:
    """Upsert vectors in size-bounded batches with bounded retries.

    Returns the number of vectors written. Raises ``PineconeWriteError`` if any
    batch cannot be written after its retries, so partial writes are visible.
    """
    if not vectors:
        return 0
    size = max(1, int(batch_size or settings.pinecone_upsert_batch_size))
    written = 0
    for start in range(0, len(vectors), size):
        batch = vectors[start : start + size]
        written += _upsert_batch_with_retry(batch, namespace)
    return written


def _upsert_batch_with_retry(batch, namespace) -> int:
    attempts = max(1, settings.pinecone_max_retries)
    delay = settings.pinecone_retry_delay_seconds
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            response = index.upsert(vectors=batch, namespace=namespace)
        except Exception as exc:
            last_error = exc
            logger.warning(
                "pinecone_upsert_batch_failed",
                extra={"attempt": attempt, "batch_size": len(batch), "error": str(exc)[:300]},
            )
            if attempt >= attempts:
                raise PineconeWriteError(
                    f"Pinecone upsert failed for a batch of {len(batch)} vectors after {attempts} attempts: {last_error}"
                ) from exc
            time.sleep(delay * attempt)
            continue
        count = getattr(response, "upserted_count", None)
        if hasattr(response, "has_errors") and response.has_errors:
            raise PineconeWriteError(
                f"Pinecone rejected part of a batch of {len(batch)} vectors: {str(response.errors)[:300]}"
            )
        return int(count if count is not None else len(batch))
    raise PineconeWriteError("Pinecone upsert failed.")  # pragma: no cover


def delete_by_ids(ids, namespace=None) -> int:
    """Delete exact vector ids, in bounded batches, without touching anything else."""
    unique = [str(vector_id) for vector_id in dict.fromkeys(ids or [])]
    if not unique:
        return 0
    size = max(1, settings.pinecone_delete_batch_size)
    for start in range(0, len(unique), size):
        index.delete(ids=unique[start : start + size], namespace=namespace)
    return len(unique)


def search_chunks(query, top_k=None, metadata_filter=None, namespace=None, query_embedding=None):
    if query_embedding is not None:
        embedding = query_embedding
    else:
        with timing_span("embedding_time"):
            embedding = generate_embedding(query)

    with timing_span("pinecone_time"):
        result = index.query(
            vector=embedding,
            top_k=top_k or settings.semantic_top_k,
            include_metadata=True,
            filter=metadata_filter or None,
            namespace=namespace,
            timeout=settings.retrieval_timeout_seconds,
        )
        add_timing_count("pinecone_api_calls", 1)

    return result.matches


def clear_namespace(namespace: str) -> None:
    try:
        index.delete(delete_all=True, namespace=namespace)
    except Exception:
        # If the namespace is empty or does not exist yet, treat as successful no-op
        pass


def delete_by_filter(namespace: str | None, metadata_filter: dict) -> int:
    """Delete vectors matching a metadata filter within a namespace.

    Used by knowledge-base and upload management to remove a single document
    without touching anything else. Returns the number of vectors deleted.
    """
    try:
        result = index.delete(filter=metadata_filter or None, namespace=namespace)
    except Exception as exc:
        logger.warning(
            "pinecone_delete_by_filter_failed",
            extra={"error": str(exc)[:300], "namespace": namespace, "filter": metadata_filter},
        )
        return 0
    if isinstance(result, dict):
        return int(result.get("deleted", 0))
    return 0


def count_vectors(namespace: str | None = None) -> int:
    """Return the number of vectors in a namespace (0 when empty/unknown).

    ``describe_index_stats`` takes no namespace argument; it reports every
    namespace at once and labels the unset one ``__default__``.
    """
    try:
        stats = index.describe_index_stats()
    except Exception:
        return 0
    namespaces = getattr(stats, "namespaces", None)
    if namespaces is None and isinstance(stats, dict):
        namespaces = stats.get("namespaces", {})
    namespaces = namespaces or {}
    summary = namespaces.get(namespace or DEFAULT_NAMESPACE_KEY)
    if summary is None:
        return 0
    count = summary.get("vector_count", 0) if isinstance(summary, dict) else getattr(summary, "vector_count", 0)
    return int(count or 0)
