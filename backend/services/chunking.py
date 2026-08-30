"""Metadata-preserving document chunking.

Splits documents into chunks while carrying forward every piece of evidence
metadata (page, page_index, section, bbox, preview, document title, etc.) so
the retrieval and citation layers can generate dynamic, location-aware
citations without any hardcoding.
"""

import hashlib

from langchain_text_splitters import RecursiveCharacterTextSplitter

from backend.config import settings

text_splitter = RecursiveCharacterTextSplitter(
    chunk_size=settings.chunk_size,
    chunk_overlap=settings.chunk_overlap,
)


def _preview(text: str, limit: int = 220) -> str:
    """Short, whitespace-normalised preview of a chunk."""
    normalized = " ".join(text.split())
    if len(normalized) <= limit:
        return normalized
    return normalized[:limit].rstrip() + "…"


def _safe_metadata(metadata: dict) -> dict:
    """Keep only JSON-friendly metadata values for storage."""
    return {
        key: value
        for key, value in metadata.items()
        if isinstance(value, (str, int, float, bool, list))
    }


def chunk_documents(documents):
    """Chunk documents preserving evidence metadata in every chunk."""
    chunks = []

    for document in documents:
        source = document.metadata.get("source", "Unknown")
        filename = document.metadata.get("filename", source)
        path = document.metadata.get("path", source)
        page = document.metadata.get("page")
        page_index = document.metadata.get("page_index")
        section = document.metadata.get("section")
        document_title = document.metadata.get("document_title")
        bbox = document.metadata.get("bbox")

        split_texts = text_splitter.split_text(document.page_content)

        for index, chunk in enumerate(split_texts):
            stable_key = f"{source}|{page}|{index}|{chunk}"
            chunks.append({
                "id": hashlib.sha256(stable_key.encode("utf-8")).hexdigest(),
                "filename": filename,
                "path": path,
                "page": page,
                "page_index": page_index,
                "chunk_id": index,
                "chunk_index": len(chunks),
                "section": section,
                "document_title": document_title,
                "text": chunk,
                "preview": _preview(chunk),
                "bbox": bbox,
                "metadata": _safe_metadata(document.metadata),
            })

    return chunks
