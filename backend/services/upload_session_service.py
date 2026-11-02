"""Session upload ingestion and hybrid retrieval."""

from pathlib import Path

from langchain_core.documents import Document

from backend.config import settings
from backend.services.chat_service import generate_answer
from backend.services.chunking import chunk_documents
from backend.services.embedding_service import generate_embeddings
from backend.services.evidence_filter import filter_by_grounding, filter_by_relevance
from backend.services.hybrid_search import hybrid_search_service
from backend.services.pdf_loader import extract_pdf_pages
from backend.services.pinecone_service import clear_namespace, upload_chunks
from backend.services.structured_loader import load_structured_table

UPLOAD_FOLDER = Path("uploads")
UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)
SUPPORTED_UPLOADS = {".pdf", ".csv", ".xlsx"}
_session_chunks: dict[str, list[dict]] = {}


def _get_upload_dir(user_id: str | None = None) -> Path:
    if user_id:
        user_dir = UPLOAD_FOLDER / str(user_id)
        user_dir.mkdir(parents=True, exist_ok=True)
        return user_dir
    return UPLOAD_FOLDER


def _collection_id(session_id: str) -> str:
    return f"{settings.upload_namespace_prefix}{session_id}"


def _uploaded_files(user_id: str | None = None) -> list[Path]:
    target_dir = _get_upload_dir(user_id)
    files = [file for file in target_dir.iterdir() if file.is_file() and file.suffix.lower() in SUPPORTED_UPLOADS]
    if not files and user_id and target_dir != UPLOAD_FOLDER:
        # Fallback to shared root folder if user folder is empty (preserves legacy uploads)
        files = [file for file in UPLOAD_FOLDER.iterdir() if file.is_file() and file.suffix.lower() in SUPPORTED_UPLOADS]
    return files


def _load_uploaded_pdf(file: Path) -> list[Document]:
    """Load a PDF via PyMuPDF, preserving evidence metadata per page."""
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
    if file.suffix.lower() == ".pdf":
        return _load_uploaded_pdf(file)
    if file.suffix.lower() in {".csv", ".xlsx"}:
        # Structured table ingestion preserves the full table structure
        # (workbook, sheet, headers, schema, row) and emits one schema
        # document per sheet plus contextualised row documents.
        return load_structured_table(file)
    return []


def list_uploaded_files(user_id: str | None = None) -> list[dict]:
    return sorted(
        [
            {"filename": file.name, "size": file.stat().st_size, "uploaded_at": file.stat().st_mtime}
            for file in _uploaded_files(user_id=user_id)
        ],
        key=lambda item: item["filename"],
    )


def index_uploads(session_id: str, user_id: str | None = None) -> dict:
    documents = []
    files = _uploaded_files(user_id=user_id)
    for file in files:
        try:
            documents.extend(_load_uploaded_file(file))
        except Exception as exc:
            print(f"Error loading {file.name}: {exc}")

    chunks = chunk_documents(documents)
    texts = [chunk["text"] for chunk in chunks]
    embeddings = generate_embeddings(texts)
    for idx, chunk in enumerate(chunks):
        chunk["embedding"] = embeddings[idx]

    collection_id = _collection_id(session_id)
    _session_chunks[session_id] = chunks
    upload_chunks(chunks, namespace=collection_id, replace_namespace=True)
    hybrid_search_service.index_chunks(collection_id, chunks)
    return {
        "session_id": session_id,
        "files_indexed": len(files),
        "chunks_indexed": len(chunks),
    }


def chat_with_uploads(session_id: str, question: str, top_k: int = 5) -> dict:
    if not _session_chunks.get(session_id):
        return {
            "question": question,
            "answer": "No uploaded documents are indexed yet. Please upload a PDF, CSV, or Excel file first.",
            "citations": [],
        }
    collection_id = _collection_id(session_id)
    retrieval = hybrid_search_service.retrieve(
        question,
        collection_id=collection_id,
        semantic_namespace=collection_id,
    )
    retrieval = filter_by_relevance(retrieval)
    answer = generate_answer(question, retrieval.context)
    retrieval = filter_by_grounding(retrieval, answer, query=question)
    return {
        "question": question,
        "answer": answer,
        "citations": retrieval.citations,
        "citation_details": retrieval.citation_details,
    }


def delete_upload(filename: str, session_id: str | None = None, user_id: str | None = None) -> bool:
    target_dir = _get_upload_dir(user_id)
    file_path = target_dir / filename
    if not file_path.exists():
        file_path = UPLOAD_FOLDER / filename
    if not file_path.exists():
        return False
    file_path.unlink()
    # The UI re-indexes after a deletion. Keep in-memory state consistent until then.
    if session_id in _session_chunks:
        _session_chunks[session_id] = [chunk for chunk in _session_chunks[session_id] if chunk["filename"] != filename]
    return True


def clear_uploads(session_id: str | None = None, user_id: str | None = None) -> dict:
    removed = 0
    for file in _uploaded_files(user_id=user_id):
        file.unlink()
        removed += 1
    if session_id:
        _session_chunks.pop(session_id, None)
        collection_id = _collection_id(session_id)
        clear_namespace(collection_id)
        hybrid_search_service.remove_collection(collection_id)
    return {"files_removed": removed, "session_cleared": session_id is not None}


def get_storage_used(user_id: str | None = None) -> int:
    return sum(file.stat().st_size for file in _uploaded_files(user_id=user_id))
