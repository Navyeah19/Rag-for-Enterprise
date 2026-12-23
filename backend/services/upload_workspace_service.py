"""Per-conversation upload workspace.

Each conversation in the "upload" workspace gets its own filesystem folder
(``uploads/{conversation_id}/``), its own Pinecone namespace and its own BM25
collection (``upload-{conversation_id}``). Uploaded files are therefore fully
isolated: the enterprise workspace never searches them and the upload workspace
never searches the enterprise index.

Supported types come from the shared ingestion dispatcher: documents, tables,
presentations, images, source code, configuration files and ZIP archives.
Uploads are indexed automatically, deduplicated by content hash, and can be
removed or re-indexed. Every chunk carries the conversation, upload and project
identity it belongs to, so replacing or deleting one upload cannot leave its
text retrievable and cannot touch another upload or the enterprise index.
No file names are hardcoded anywhere.
"""

from __future__ import annotations

import logging
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from langchain_core.documents import Document

from backend.config import settings
from backend.services.chunking import chunk_documents
from backend.services.embedding_service import generate_embeddings
from backend.services.evidence_filter import filter_by_grounding, filter_by_relevance
from backend.services.evaluation_timing import capture_stage_timings, timing_span
from backend.services.hybrid_search import hybrid_search_service
from backend.services.pinecone_service import delete_by_filter, upload_chunks
from backend.services.storage_service import file_content_hash, storage
from backend.services.chat_service import generate_workspace_answer
from backend.services.code_loader import is_secret_or_excluded_file
from backend.services.ingestion_service import SUPPORTED_EXTENSIONS, is_supported, load_file
from backend.services.zip_loader import extract_zip_archive, project_identity

logger = logging.getLogger(__name__)

UPLOADS_ROOT = Path("uploads")
UPLOADS_ROOT.mkdir(parents=True, exist_ok=True)

SUPPORTED_UPLOADS = SUPPORTED_EXTENSIONS


def _conversation_dir(conversation_id: str) -> Path:
    folder = UPLOADS_ROOT / conversation_id
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _collection_id(conversation_id: str) -> str:
    return f"{settings.upload_namespace_prefix}{conversation_id}"


def _load_uploaded_file(file: Path, content_hash: str | None = None) -> tuple[list[Document], dict | None]:
    """Load an upload through the shared dispatcher.

    A ZIP additionally returns an ingestion report describing every member that
    was indexed, skipped, excluded or failed, so nothing vanishes silently.
    """
    if file.suffix.lower() == ".zip":
        result = extract_zip_archive(file, workspace="upload")
        return result.documents, result.report
    return load_file(file, base_dir=file.parent, workspace="upload", content_hash=content_hash), None


def _file_chunks(file: Path, content_hash: str | None = None) -> tuple[list[dict], dict | None]:
    documents, report = _load_uploaded_file(file, content_hash)
    return chunk_documents(documents), report


def _stamp_upload_identity(
    chunks: list[dict],
    *,
    conversation_id: str,
    upload_id: str,
    filename: str,
) -> list[dict]:
    """Attach ownership to every chunk so scoped retrieval and deletion can see it.

    Vector and keyword deletion in this workspace filter on these fields; without
    them a replaced or removed upload would stay retrievable, and one project could
    not be searched without touching another upload or the enterprise index.
    """
    project_id, project_name = project_identity(filename)
    is_archive = Path(filename).suffix.lower() == ".zip"
    for chunk in chunks:
        metadata = chunk.setdefault("metadata", {})
        if not is_archive:
            # Single-file uploads have no meaningful directory tree to show in
            # citations or keyword records. Keep the user-facing path stable
            # even though the source file is stored under an internal UUID.
            metadata["original_path"] = metadata.get("filename") or filename
        metadata.update({
            "conversation_id": conversation_id,
            "upload_id": upload_id,
            "upload_filename": filename,
            "project_id": metadata.get("project_id") or project_id,
            "project_name": metadata.get("project_name") or project_name,
            "archive_name": metadata.get("archive_name") or (filename if is_archive else ""),
        })
    return chunks


def _identity_filters(filename: str, file_path: Any = None) -> list[dict]:
    """Filters that select every chunk produced by one uploaded file.

    Archive members carry their own ``filename``, so only the stable
    ``upload_filename`` reaches them. Chunks indexed before that field existed are
    matched by their own source path, which can never collide with a same-named
    file inside an archive.
    """
    filters = [{"upload_filename": filename}]
    if Path(filename).suffix.lower() != ".zip":
        source = str(file_path) if file_path else str(UPLOADS_ROOT / filename)
        filters.append({"filename": filename, "source_file": source})
    return filters


def _embed_chunks(chunks: list[dict]) -> list[dict]:
    if not chunks:
        return chunks
    texts = [chunk["text"] for chunk in chunks]
    embeddings = generate_embeddings(texts)
    for index, chunk in enumerate(chunks):
        chunk["embedding"] = embeddings[index]
    return chunks


def _index_chunks(
    conversation_id: str,
    chunks: list[dict],
    *,
    upload_id: str = "",
    filename: str = "",
    file_path: Any = None,
) -> None:
    if filename:
        _stamp_upload_identity(chunks, conversation_id=conversation_id, upload_id=upload_id, filename=filename)
    collection_id = _collection_id(conversation_id)
    upload_chunks(chunks, namespace=collection_id)
    if not filename:
        hybrid_search_service.index_chunks(collection_id, chunks)
        return
    # Replace only this upload's lexical entries; every other file stays searchable.
    hybrid_search_service.merge_chunks(
        collection_id, chunks, drop_metadata=_identity_filters(filename, file_path)
    )


def _delete_upload_chunks(conversation_id: str, filename: str, upload_id: str, file_path: Any = None) -> None:
    collection_id = _collection_id(conversation_id)
    filters = _identity_filters(filename, file_path)
    delete_by_filter(collection_id, {"upload_id": upload_id})
    for filter_ in filters:
        delete_by_filter(collection_id, filter_)
    hybrid_search_service.merge_chunks(collection_id, [], drop_metadata=filters)


def index_conversation_files(conversation_id: str) -> dict:
    """Re-index every file currently attached to a conversation."""
    files = storage.list_conversation_files(conversation_id)
    active = [f for f in files if f.get("status") == "indexed"]
    all_chunks: list[dict] = []
    reports: dict[str, dict] = {}
    indexed = 0
    for record in active:
        file_path = Path(record["file_path"])
        if not file_path.exists():
            continue
        chunks, report = _file_chunks(file_path, record.get("content_hash") or None)
        _stamp_upload_identity(
            chunks,
            conversation_id=conversation_id,
            upload_id=record["id"],
            filename=record["filename"],
        )
        _embed_chunks(chunks)
        all_chunks.extend(chunks)
        indexed += 1
        if report:
            reports[record["filename"]] = report
            storage.merge_file_metadata(record["id"], {"ingestion_report": report})
    collection_id = _collection_id(conversation_id)
    if all_chunks:
        upload_chunks(all_chunks, namespace=collection_id, replace_namespace=True)
    else:
        delete_by_filter(collection_id, {"conversation_id": conversation_id})
    hybrid_search_service.index_chunks(collection_id, all_chunks)
    result = {"conversation_id": conversation_id, "files_indexed": indexed, "chunks_indexed": len(all_chunks)}
    if reports:
        result["reports"] = reports
    return result


def _upload_summary(report: dict | None) -> str:
    if not report:
        return ""
    return (
        f" {report['discovered']} archive members: {report['indexed']} indexed,"
        f" {report['skipped']} skipped, {report['excluded']} excluded, {report['failed']} failed."
    )


def _discard_rejected_upload(conversation_id: str, record: dict, file_path: Path) -> None:
    """Remove an archive that failed validation so nothing half-indexed remains."""
    _delete_upload_chunks(conversation_id, record["filename"], record["id"], file_path)
    storage.remove_conversation_file(record["id"])
    try:
        file_path.unlink(missing_ok=True)
    except OSError:
        pass


def prepare_upload_file(conversation_id: str, filename: str, content: bytes) -> dict:
    """Persist a validated upload and return immediately with processing status."""
    if not conversation_id or not filename or not content:
        return {"status": "error", "message": "Missing conversation, filename, or content."}

    safe_name = Path(filename).name
    suffix = Path(safe_name).suffix.lower()
    candidate = Path(safe_name)
    if is_secret_or_excluded_file(candidate):
        return {"status": "error", "message": "Credential and secret files cannot be uploaded for indexing."}
    if not is_supported(candidate):
        return {
            "status": "error",
            "message": f"Unsupported file type '{suffix or safe_name}'. Upload a supported document, source file, configuration file, or ZIP archive.",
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
        _delete_upload_chunks(conversation_id, safe_name, prior["id"], file_path)

    record = storage.add_conversation_file(
        conversation_id=conversation_id,
        filename=safe_name,
        file_path=str(file_path),
        size=len(content),
        content_hash=content_hash,
        metadata={"source": "upload", "workspace": "upload"},
        status="processing",
    )
    storage.set_conversation_metadata(conversation_id, "file_count", len(storage.list_conversation_files(conversation_id)))
    return {"status": "processing", "message": f"{safe_name} uploaded; indexing in the background.", "file": record}


def process_prepared_upload(conversation_id: str, file_id: str) -> dict:
    """Parse, embed and index a persisted upload in a background worker."""
    record = storage.get_conversation_file(file_id)
    if not record or record.get("conversation_id") != conversation_id:
        return {"status": "error", "message": "Uploaded file record was not found."}
    if record.get("status") == "indexed":
        return {"status": "indexed", "file": record}
    safe_name = record["filename"]
    file_path = Path(record["file_path"])
    content_hash = record.get("content_hash") or None
    try:
        chunks, report = _file_chunks(file_path, content_hash)
    except ValueError as exc:
        logger.warning("upload_rejected", extra={"file_name": safe_name, "error": str(exc)})
        storage.set_file_status(record["id"], "failed")
        storage.merge_file_metadata(record["id"], {"ingestion_error": str(exc)})
        return {"status": "error", "message": str(exc), "file": storage.get_conversation_file(record["id"])}
    except Exception as exc:  # pragma: no cover - infrastructure failure
        logger.error("upload_parse_failed", extra={"file_name": safe_name, "error": str(exc)})
        storage.set_file_status(record["id"], "failed")
        storage.merge_file_metadata(record["id"], {"ingestion_error": str(exc)})
        return {"status": "error", "message": f"Upload saved but parsing failed: {exc}", "file": storage.get_conversation_file(record["id"])}

    try:
        _embed_chunks(chunks)
        _index_chunks(conversation_id, chunks, upload_id=record["id"], filename=safe_name, file_path=file_path)
        storage.set_file_status(record["id"], "indexed")
        extra_meta: dict[str, Any] = {"chunk_count": len(chunks)}
        if report:
            extra_meta["ingestion_report"] = report
        storage.merge_file_metadata(record["id"], extra_meta)
        storage.set_conversation_metadata(conversation_id, "file_count", len(storage.list_conversation_files(conversation_id)))
        return {
            "status": "indexed",
            "message": f"{safe_name} uploaded and indexed.{_upload_summary(report)}",
            "file": storage.get_conversation_file(record["id"]),
            "chunks_indexed": len(chunks),
            "ingestion_report": report,
        }
    except Exception as exc:  # pragma: no cover - infrastructure failure
        logger.error("upload_index_failed", extra={"file_name": safe_name, "error": str(exc)})
        storage.set_file_status(record["id"], "failed")
        storage.merge_file_metadata(record["id"], {"ingestion_error": str(exc)})
        return {"status": "error", "message": f"Upload saved but indexing failed: {exc}", "file": storage.get_conversation_file(record["id"])}


def process_prepared_upload_batch(conversation_id: str, file_ids: list[str]) -> dict:
    """Index a selection together to batch embedding, vector writes and BM25 rebuilds."""
    records = [
        record
        for file_id in file_ids
        if (record := storage.get_conversation_file(file_id)) and record.get("conversation_id") == conversation_id
    ]

    def _parse_record(record: dict):
        try:
            chunks, report = _file_chunks(Path(record["file_path"]), record.get("content_hash") or None)
            _stamp_upload_identity(
                chunks,
                conversation_id=conversation_id,
                upload_id=record["id"],
                filename=record["filename"],
            )
            return (record, chunks, report), None
        except Exception as exc:
            return None, (record, exc)

    if len(records) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(records))) as pool:
            parsed = list(pool.map(_parse_record, records))
    else:
        parsed = [_parse_record(record) for record in records]

    prepared: list[tuple[dict, list[dict], dict | None]] = []
    for item, err in parsed:
        if err is not None:
            record, exc = err
            logger.warning("upload_batch_parse_failed", extra={"file_name": record["filename"], "error": str(exc)})
            storage.set_file_status(record["id"], "failed")
            storage.merge_file_metadata(record["id"], {"ingestion_error": str(exc)})
        elif item is not None:
            prepared.append(item)

    all_chunks = [chunk for _, chunks, _ in prepared for chunk in chunks]
    try:
        if all_chunks:
            # One provider call sequence and one Pinecone upsert sequence for the
            # whole selection; each file retains its own metadata and citations.
            _embed_chunks(all_chunks)
        collection_id = _collection_id(conversation_id)
        if all_chunks:
            upload_chunks(all_chunks, namespace=collection_id)
        drop_filters = [
            filter_
            for record, _, _ in prepared
            for filter_ in _identity_filters(record["filename"], record["file_path"])
        ]
        hybrid_search_service.merge_chunks(collection_id, all_chunks, drop_metadata=drop_filters)
    except Exception as exc:
        logger.error("upload_batch_index_failed", extra={"conversation_id": conversation_id, "error": str(exc)})
        for record, _, _ in prepared:
            storage.set_file_status(record["id"], "failed")
            storage.merge_file_metadata(record["id"], {"ingestion_error": f"Batch indexing failed: {exc}"})
        return {"status": "error", "message": f"Batch indexing failed: {exc}"}

    for record, chunks, report in prepared:
        storage.set_file_status(record["id"], "indexed")
        extra_meta: dict[str, Any] = {"chunk_count": len(chunks)}
        if report:
            extra_meta["ingestion_report"] = report
        storage.merge_file_metadata(record["id"], extra_meta)
    storage.set_conversation_metadata(conversation_id, "file_count", len(storage.list_conversation_files(conversation_id)))
    return {"status": "indexed", "files_indexed": len(prepared), "chunks_indexed": len(all_chunks)}


def upload_file(conversation_id: str, filename: str, content: bytes) -> dict:
    """Save, dedupe, record and synchronously index a file (connector callers)."""
    result = prepare_upload_file(conversation_id, filename, content)
    if result.get("status") != "processing":
        return result
    return process_prepared_upload(conversation_id, result["file"]["id"])


def remove_file(conversation_id: str, filename: str) -> bool:
    record = storage.find_file_by_name(conversation_id, filename)
    if not record:
        return False
    file_path = Path(record["file_path"])
    _delete_upload_chunks(conversation_id, filename, record["id"], file_path)
    try:
        if file_path.exists():
            file_path.unlink()
    except OSError:
        pass
    storage.remove_conversation_file(record["id"])
    index_conversation_files(conversation_id)
    return True


def reindex_file(conversation_id: str, filename: str) -> dict:
    record = storage.find_file_by_name(conversation_id, filename)
    if not record:
        return {"status": "error", "message": "File not found in this conversation."}
    file_path = Path(record["file_path"])
    if not file_path.exists():
        return {"status": "error", "message": "File missing on disk."}
    _delete_upload_chunks(conversation_id, filename, record["id"], file_path)
    try:
        chunks, report = _file_chunks(file_path, record.get("content_hash") or None)
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    _embed_chunks(chunks)
    _index_chunks(conversation_id, chunks, upload_id=record["id"], filename=filename, file_path=file_path)
    storage.set_file_status(record["id"], "indexed")
    extra_meta: dict[str, Any] = {"chunk_count": len(chunks)}
    if report:
        extra_meta["ingestion_report"] = report
    storage.merge_file_metadata(record["id"], extra_meta)
    return {
        "status": "indexed",
        "filename": filename,
        "chunks_indexed": len(chunks),
        "ingestion_report": report,
    }


def _collection_records_for_file(conversation_id: str, filename: str) -> list[dict]:
    collection_id = _collection_id(conversation_id)
    try:
        records = hybrid_search_service._cache.get_collection(collection_id)
    except Exception:
        return []
    safe_name = Path(filename).name
    matched = []
    for record in records:
        metadata = record.get("metadata") or {}
        if (
            metadata.get("upload_filename") == safe_name
            or metadata.get("archive_name") == safe_name
            or metadata.get("filename") == safe_name
            or record.get("filename") == safe_name
        ):
            matched.append(record)
    return matched


def list_files(conversation_id: str) -> list[dict]:
    records = storage.list_conversation_files(conversation_id)
    counts: dict[str, int] = {}
    try:
        collection_records = hybrid_search_service._cache.get_collection(_collection_id(conversation_id))
    except Exception:
        collection_records = []
    for entry in collection_records:
        metadata = entry.get("metadata") or {}
        key = metadata.get("upload_filename") or metadata.get("archive_name") or metadata.get("filename") or entry.get("filename")
        if key:
            counts[key] = counts.get(key, 0) + 1
    enriched = []
    for record in records:
        metadata = record.get("metadata") or {}
        chunk_count = metadata.get("chunk_count")
        if chunk_count is None:
            chunk_count = counts.get(record["filename"], 0)
        enriched.append({**record, "chunk_count": int(chunk_count or 0)})
    return enriched


def get_file_chunks(conversation_id: str, filename: str, limit: int = 100) -> dict:
    """Return persisted index chunks for one uploaded conversation file (read-only)."""
    safe_name = Path(filename).name
    matched = _collection_records_for_file(conversation_id, safe_name)
    bounded = max(1, min(int(limit or 100), 250))
    chunks = []
    for idx, record in enumerate(matched[:bounded]):
        metadata = dict(record.get("metadata") or {})
        chunks.append(
            {
                "id": str(record.get("id") or f"{safe_name}-chunk-{idx + 1}"),
                "index": idx + 1,
                "text": str(record.get("text") or ""),
                "page": metadata.get("page") or metadata.get("page_number"),
                "slide": metadata.get("slide") or metadata.get("slide_number"),
                "sheet": metadata.get("sheet") or metadata.get("sheet_name"),
                "row": metadata.get("row") or metadata.get("row_number"),
                "section": metadata.get("section") or metadata.get("heading"),
                "original_path": metadata.get("original_path") or metadata.get("filename"),
                "metadata": metadata,
            }
        )
    return {
        "filename": safe_name,
        "total_chunks": len(matched),
        "returned_chunks": len(chunks),
        "truncated": len(matched) > bounded,
        "chunks": chunks,
    }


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
    retrieval = filter_by_grounding(retrieval, answer, query=question)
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
