"""Per-conversation upload workspace.

Each conversation in the "upload" workspace gets its own filesystem folder
(``uploads/{conversation_id}/``), its own Pinecone namespace and its own BM25
collection (``upload-{conversation_id}``). Uploaded files are therefore fully
isolated: the enterprise workspace never searches them and the upload workspace
never searches the enterprise index.

Supported file types: PDF, DOCX, TXT, CSV, XLSX. Uploads are indexed
automatically, deduplicated by content hash, and can be removed or re-indexed.
No file names are hardcoded anywhere.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

from langchain_core.documents import Document
from langchain_community.document_loaders import Docx2txtLoader, TextLoader

from backend.config import settings
from backend.services.chunking import chunk_documents
from backend.services.embedding_service import generate_embeddings
from backend.services.evidence_filter import filter_by_grounding, filter_by_relevance
from backend.services.evaluation_timing import capture_stage_timings, timing_span
from backend.services.hybrid_search import hybrid_search_service
from backend.services.pdf_loader import extract_pdf_pages
from backend.services.pinecone_service import delete_by_filter, upload_chunks
from backend.services.storage_service import file_content_hash, storage
from backend.services.structured_loader import load_structured_table
from backend.services.chat_service import generate_workspace_answer

logger = logging.getLogger(__name__)

UPLOADS_ROOT = Path("uploads")
UPLOADS_ROOT.mkdir(parents=True, exist_ok=True)

SUPPORTED_UPLOADS = {".pdf", ".docx", ".txt", ".csv", ".xlsx"}


def _conversation_dir(conversation_id: str) -> Path:
    folder = UPLOADS_ROOT / conversation_id
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _collection_id(conversation_id: str) -> str:
    return f"{settings.upload_namespace_prefix}{conversation_id}"


def _load_uploaded_pdf(file: Path) -> list[Document]:
    documents = []
    for page_evidence in extract_pdf_pages(file):
        documents.append(
            Document(
                page_content=page_evidence.get("text", ""),
                metadata={
                    "source": str(file),
                    "filename": page_evidence.get("filename"),
                    "path": page_evidence.get("path"),
                    "page": page_evidence.get("page"),
                    "page_index": page_evidence.get("page_index"),
                    "document_title": page_evidence.get("document_title"),
                    "section": page_evidence.get("section"),
                    "bbox": page_evidence.get("bbox"),
                    "page_width": page_evidence.get("page_width"),
                    "page_height": page_evidence.get("page_height"),
                    "image_count": page_evidence.get("image_count", 0),
                },
            )
        )
    return documents


def _load_uploaded_file(file: Path) -> list[Document]:
    suffix = file.suffix.lower()
    if suffix == ".pdf":
        return _load_uploaded_pdf(file)
    if suffix == ".docx":
        return Docx2txtLoader(str(file)).load()
    if suffix == ".txt":
        return TextLoader(str(file), encoding="utf-8").load()
    if suffix in {".csv", ".xlsx"}:
        return load_structured_table(file)
    return []


def _file_chunks(file: Path) -> list[dict]:
    documents = _load_uploaded_file(file)
    return chunk_documents(documents)


def _embed_chunks(chunks: list[dict]) -> list[dict]:
    if not chunks:
        return chunks
    texts = [chunk["text"] for chunk in chunks]
    embeddings = generate_embeddings(texts)
    for index, chunk in enumerate(chunks):
        chunk["embedding"] = embeddings[index]
    return chunks


def _index_chunks(conversation_id: str, chunks: list[dict]) -> None:
    collection_id = _collection_id(conversation_id)
    upload_chunks(chunks, namespace=collection_id)
    hybrid_search_service.index_chunks(collection_id, chunks)


def index_conversation_files(conversation_id: str) -> dict:
    """Re-index every file currently attached to a conversation."""
    files = storage.list_conversation_files(conversation_id)
    active = [f for f in files if f.get("status") == "indexed"]
    all_chunks: list[dict] = []
    indexed = 0
    for record in active:
        file_path = Path(record["file_path"])
        if not file_path.exists():
            continue
        chunks = _embed_chunks(_file_chunks(file_path))
        all_chunks.extend(chunks)
        indexed += 1
    collection_id = _collection_id(conversation_id)
    if all_chunks:
        upload_chunks(all_chunks, namespace=collection_id, replace_namespace=True)
    else:
        delete_by_filter(collection_id, {"conversation_id": conversation_id})
    hybrid_search_service.index_chunks(collection_id, all_chunks)
    return {"conversation_id": conversation_id, "files_indexed": indexed, "chunks_indexed": len(all_chunks)}


def upload_file(conversation_id: str, filename: str, content: bytes) -> dict:
    """Save, dedupe, record and automatically index an uploaded file."""
    if not conversation_id or not filename or not content:
        return {"status": "error", "message": "Missing conversation, filename, or content."}

    safe_name = Path(filename).name
    suffix = Path(safe_name).suffix.lower()
    if suffix not in SUPPORTED_UPLOADS:
        return {
            "status": "error",
            "message": f"Unsupported file type '{suffix}'. Supported: {', '.join(sorted(SUPPORTED_UPLOADS))}",
        }

    content_hash = file_content_hash(content)
    existing = storage.find_file_by_hash(conversation_id, content_hash)
    if existing:
        return {
            "status": "duplicate",
            "message": f"{safe_name} is a duplicate of an already-uploaded file.",
            "file": existing,
        }

    folder = _conversation_dir(conversation_id)
    file_path = folder / safe_name
    file_path.write_bytes(content)

    # Same filename with different content replaces the old copy.
    prior = storage.find_file_by_name(conversation_id, safe_name)
    if prior:
        previous_path = Path(prior["file_path"])
        if previous_path.exists() and previous_path != file_path:
            try:
                previous_path.unlink()
            except OSError:
                pass
        storage.remove_conversation_file(prior["id"])
        delete_by_filter(_collection_id(conversation_id), {"filename": safe_name})

    record = storage.add_conversation_file(
        conversation_id=conversation_id,
        filename=safe_name,
        file_path=str(file_path),
        size=len(content),
        content_hash=content_hash,
        metadata={"source": "upload", "workspace": "upload"},
    )

    try:
        chunks = _embed_chunks(_file_chunks(file_path))
        _index_chunks(conversation_id, chunks)
        storage.set_file_status(record["id"], "indexed")
        storage.set_conversation_metadata(conversation_id, "file_count", len(storage.list_conversation_files(conversation_id)))
        return {
            "status": "indexed",
            "message": f"{safe_name} uploaded and indexed.",
            "file": storage.get_conversation_file(record["id"]),
            "chunks_indexed": len(chunks),
        }
    except Exception as exc:  # pragma: no cover - infrastructure failure
        logger.error("upload_index_failed", extra={"filename": safe_name, "error": str(exc)})
        storage.set_file_status(record["id"], "failed")
        return {"status": "error", "message": f"Upload saved but indexing failed: {exc}", "file": storage.get_conversation_file(record["id"])}


def remove_file(conversation_id: str, filename: str) -> bool:
    record = storage.find_file_by_name(conversation_id, filename)
    if not record:
        return False
    file_path = Path(record["file_path"])
    try:
        if file_path.exists():
            file_path.unlink()
    except OSError:
        pass
    storage.remove_conversation_file(record["id"])
    delete_by_filter(_collection_id(conversation_id), {"filename": filename})
    index_conversation_files(conversation_id)
    return True


def reindex_file(conversation_id: str, filename: str) -> dict:
    record = storage.find_file_by_name(conversation_id, filename)
    if not record:
        return {"status": "error", "message": "File not found in this conversation."}
    file_path = Path(record["file_path"])
    if not file_path.exists():
        return {"status": "error", "message": "File missing on disk."}
    delete_by_filter(_collection_id(conversation_id), {"filename": filename})
    chunks = _embed_chunks(_file_chunks(file_path))
    _index_chunks(conversation_id, chunks)
    storage.set_file_status(record["id"], "indexed")
    return {"status": "indexed", "filename": filename, "chunks_indexed": len(chunks)}


def list_files(conversation_id: str) -> list[dict]:
    return storage.list_conversation_files(conversation_id)


def conversation_file_names(conversation_id: str) -> list[str]:
    return [record["filename"] for record in storage.list_conversation_files(conversation_id) if record.get("status") == "indexed"]


@capture_stage_timings
def chat_with_conversation_files(
    conversation_id: str,
    question: str,
    memory_context: str = "",
) -> dict:
    collection_id = _collection_id(conversation_id)
    with timing_span("retrieval_time"):
        retrieval = hybrid_search_service.retrieve(
            question,
            collection_id=collection_id,
            semantic_namespace=collection_id,
        )
        retrieval = filter_by_relevance(retrieval)
    prompt_context = retrieval.context
    prompt_contexts = list(retrieval.citation_details or [])
    with timing_span("generation_time"):
        answer = generate_workspace_answer(
            question,
            prompt_context,
            memory_context=memory_context,
            workspace="upload",
            uploaded_files=conversation_file_names(conversation_id),
        )
    retrieval = filter_by_grounding(retrieval, answer)
    return {
        "question": question,
        "answer": answer,
        "citations": retrieval.citations,
        "citation_details": retrieval.citation_details,
        "retrieved_contexts": prompt_contexts,
        "retrieval_context_text": prompt_context,
        "workspace": "upload",
        "timings": {},
    }


def cleanup_conversation(conversation_id: str) -> None:
    """Remove a conversation's files, vectors and BM25 collection."""
    folder = UPLOADS_ROOT / conversation_id
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)
    storage.delete_conversation_files(conversation_id)
    collection_id = _collection_id(conversation_id)
    try:
        delete_by_filter(collection_id, {"conversation_id": conversation_id})
    except Exception:  # pragma: no cover
        pass
    hybrid_search_service.remove_collection(collection_id)


def get_storage_used(conversation_id: str) -> int:
    return sum(record.get("size", 0) for record in storage.list_conversation_files(conversation_id))
