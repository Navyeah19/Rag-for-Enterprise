import json
import os

from dotenv import load_dotenv
from pinecone import Pinecone

from backend.services.embedding_service import generate_embedding
from backend.config import settings

load_dotenv()

pc = Pinecone(
    api_key=settings.pinecone_api_key
)

index = pc.Index(
    settings.pinecone_index
)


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
    if replace_namespace and namespace:
        index.delete(delete_all=True, namespace=namespace)
    if not chunks:
        return 0

    vectors = []

    for chunk in chunks:
        # Store every evidence field as Pinecone metadata so the retrieval
        # layer can return rich, dynamic citations (page, bbox, preview, etc.).
        vectors.append({
            "id": chunk["id"],
            "values": chunk["embedding"],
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

    index.upsert(vectors=vectors, namespace=namespace)

    return len(vectors)


def search_chunks(query, top_k=None, metadata_filter=None, namespace=None):

    embedding = generate_embedding(query)

    result = index.query(
        vector=embedding,
        top_k=top_k or settings.semantic_top_k,
        include_metadata=True,
        filter=metadata_filter or None,
        namespace=namespace,
    )

    return result.matches


def clear_namespace(namespace: str) -> None:
    index.delete(delete_all=True, namespace=namespace)


def delete_by_filter(namespace: str | None, metadata_filter: dict) -> int:
    """Delete vectors matching a metadata filter within a namespace.

    Used by knowledge-base and upload management to remove a single document
    without touching anything else. Returns the number of vectors deleted.
    """
    try:
        result = index.delete(filter=metadata_filter or None, namespace=namespace)
    except Exception:
        # Some Pinecone backends return None or raise on empty deletes; treat
        # a missing vector set as a successful no-op.
        return 0
    if isinstance(result, dict):
        return int(result.get("deleted", 0))
    return 0


def count_vectors(namespace: str | None = None) -> int:
    """Return the number of vectors in a namespace (0 when empty/unknown)."""
    try:
        stats = index.describe_index_stats(namespace=namespace)
    except Exception:
        return 0
    namespaces = stats.get("namespaces", {}) if isinstance(stats, dict) else {}
    return int(namespaces.get(namespace or "", {}).get("vector_count", 0))
