"""Enterprise knowledge base management.

Multi-source ingestion: files of every supported category (PDF, DOCX, XLSX,
PPTX, CSV, TXT, Markdown, source code, PNG/JPG/WEBP) are routed through the
central ``ingestion_service`` dispatcher, normalized into the shared document
representation, chunked with the existing pipeline, embedded, and indexed into
the ``enterprise`` collection (default Pinecone namespace). Uploaded-document
namespaces are never touched.

Every document is indexed on its own through one shared pipeline, so a parser,
vision, embedding or provider failure is recorded against that document with
its failing stage instead of aborting the whole run. A document is only marked
indexed after its vectors, keyword entries and registry row have all been
written, and re-running the same content reuses the same deterministic chunk
ids instead of creating duplicates. Stale vectors are pruned by exact id, so a
re-index never has to wipe the namespace and can never touch another
namespace's data.

Automatic synchronization: a content-hash based plan detects new, modified,
unchanged and deleted files and reconciles vectors, BM25 cache, and the SQLite
registry without re-embedding unchanged content.

Every operation is generic and data-driven — no document names are hardcoded.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any

from backend.services.chunking import chunk_documents
from backend.services.document_loader import KNOWLEDGE_BASE
from backend.services.embedding_service import generate_embeddings
from backend.services.hybrid_search import hybrid_search_service
from backend.services.ingestion_service import (
    SUPPORTED_EXTENSIONS,
    is_supported,
    load_file,
    source_type_of,
)
from backend.services.pinecone_service import (
    count_vectors,
    delete_by_filter,
    delete_by_ids,
    upload_chunks,
)
from backend.services.storage_service import file_content_hash, file_path_hash, storage
from backend.services.semantic_cache import semantic_cache

logger = logging.getLogger(__name__)

ENTERPRISE_COLLECTION = "enterprise"

STAGE_LOAD = "load"
STAGE_CHUNK = "chunk"
STAGE_EMBED = "embed"
STAGE_VECTOR_WRITE = "vector_write"
STAGE_KEYWORD_WRITE = "keyword_write"
STAGE_RECORD = "record"

# How many documents share one enterprise keyword-collection rebuild. Rebuilding
# per document would re-tokenize the whole collection hundreds of times per run;
# one rebuild for the whole run would delay the "indexed" record for every
# document. Grouped commits keep both costs bounded.
_KEYWORD_COMMIT_SIZE = 20

# Failed documents are reported in full; the job snapshot only carries this many
# error entries so the polled payload stays small on a large knowledge base.
_ERROR_LIMIT = 50

# Only one indexing run may be in flight: concurrent runs would interleave their
# per-document replacements and report progress that never matches reality.
_RUN_LOCK = threading.Lock()
# Guards the shared job snapshot against torn reads while a run updates it.
_JOB_LOCK = threading.Lock()
_JOB: dict[str, Any] = {
    "status": "idle",
    "started_at": None,
    "finished_at": None,
    "total": 0,
    "processed": 0,
    "indexed": 0,
    "skipped": 0,
    "failed": 0,
    "chunks": 0,
    "current_document": None,
    "errors": [],
    "message": None,
}


def _job_update(**updates) -> dict:
    with _JOB_LOCK:
        _JOB.update(updates)
        snapshot = dict(_JOB)
        snapshot["errors"] = list(_JOB["errors"])
        return snapshot


def get_index_job() -> dict:
    """The live state of the last (or running) full-corpus indexing job."""
    with _JOB_LOCK:
        snapshot = dict(_JOB)
        snapshot["errors"] = list(_JOB["errors"])
    total = snapshot.get("total") or 0
    processed = snapshot.get("processed") or 0
    snapshot["progress"] = round(processed / total, 4) if total else 0.0
    return snapshot


def _scan(base: Path) -> list[Path]:
    from backend.services.evaluation_service import is_evaluation_artifact

    if not base.exists():
        return []
    return sorted(
        file
        for file in base.rglob("*")
        if file.is_file() and is_supported(file) and not is_evaluation_artifact(file)
    )


def _scan_filesystem() -> list[Path]:
    return _scan(KNOWLEDGE_BASE)


def list_image_files() -> list[Path]:
    """Image files that physically live in the knowledge base.

    Registry rows can name images that were deleted from disk, and a chat answer
    must never promise a picture that is no longer there, so visual selection
    works from the files themselves.
    """
    from backend.services.image_loader import IMAGE_EXTENSIONS

    return [file for file in _scan_filesystem() if file.suffix.lower() in IMAGE_EXTENSIONS]


def _safe_name(filename: str) -> str:
    return Path(filename).name


# ── Citation source resolution ──────────────────────────────────────────────

# Why a cited source could not be opened. "" means it can be.
SOURCE_OUTSIDE = "outside"
SOURCE_UNREADABLE = "unreadable"
SOURCE_OFF_DISK = "off_disk"
SOURCE_NOT_INDEXED = "not_indexed"
# A candidate that simply is not there: another candidate for the same document
# may still exist, so it is never the reported reason.
_ABSENT = "absent"


def _name_of(value: Any) -> str:
    """The last segment of a path, whatever separator it was written with."""
    parts = [part for part in re.split(r"[/\\]", str(value or "").strip()) if part]
    return parts[-1] if parts else ""


def _inside_knowledge_base(candidate: Path, base: Path) -> bool:
    """True when a candidate resolves to the knowledge base directory or below it.

    The check runs on resolved paths, so a recorded or requested path that walks
    out of the corpus with ``..`` segments cannot be served.
    """
    try:
        target = os.path.normcase(str(candidate.resolve()))
        root = os.path.normcase(str(base.resolve()))
    except OSError:
        return False
    return target == root or target.startswith(root + os.sep)


def _registry_paths(name: str, base: Path) -> list[Path]:
    """Where the document registry says the cited document lives.

    The registry keeps the path as it was seen at indexing time: absolute when the
    corpus was indexed from an absolute directory, otherwise relative to the
    server's working directory. A corpus indexed on Windows carries backslashes,
    which another platform's path parser does not read as separators, so both forms
    are resolved against the working directory and the corpus root.
    """
    wanted = name.casefold()
    found: list[Path] = []
    for record in storage.list_kb_documents():
        if wanted not in {_name_of(record.get("filename")).casefold(), _name_of(record.get("path")).casefold()}:
            continue
        recorded = str(record.get("path") or "").strip()
        if not recorded:
            continue
        if Path(recorded).is_absolute():
            found.append(Path(recorded))
            continue
        relative = Path(recorded.replace("\\", "/"))
        found.append(Path.cwd() / relative)
        found.append(base / relative)
        if len(relative.parts) > 1:
            found.append(base / Path(*relative.parts[1:]))
    return found


def _files_named(name: str, base: Path) -> list[Path]:
    """Every indexed knowledge base file with this name, newest first.

    The last authority on where a cited name lives when the registry points at a
    directory that has since moved.
    """
    wanted = name.casefold()
    matches = [file for file in _scan(base) if _name_of(file.name).casefold() == wanted]
    return sorted(matches, key=lambda file: file.stat().st_mtime, reverse=True)


def _unusable_reason(candidate: Path, base: Path) -> str:
    """Why this candidate cannot serve the citation, or "" when it can."""
    try:
        if not candidate.is_file():
            return _ABSENT
    except OSError:
        return _ABSENT
    if not _inside_knowledge_base(candidate, base):
        return SOURCE_OUTSIDE
    if not os.access(candidate, os.R_OK):
        return SOURCE_UNREADABLE
    return ""


def resolve_source_file(filename: str, root: Path | None = None) -> tuple[Path | None, str]:
    """Locate the original document a citation names inside the knowledge base.

    A citation carries a document name, and the name alone is not a location: a
    corpus document is indexed wherever it sits under the knowledge base, so a
    name-only lookup at the corpus root cannot find a nested one. Candidates are
    taken in order of certainty — the name at the root, the path exactly as the
    citation gave it, the path the registry recorded for that document, then any
    indexed file of that name — and each one has to resolve inside the knowledge
    base, so a citation can never name a file outside it. Nothing here is keyed on
    a particular document, directory, or row.

    Returns ``(path, "")`` when the source can be served, otherwise
    ``(None, reason)`` so the caller can report why instead of a generic failure.
    """
    base = Path(root) if root is not None else KNOWLEDGE_BASE
    name = _name_of(filename)
    if not name or not base.is_dir():
        return None, SOURCE_NOT_INDEXED

    blocked = ""
    requested = Path(str(filename or "").strip())

    def search(candidates) -> Path | None:
        nonlocal blocked
        for candidate in candidates:
            reason = _unusable_reason(candidate, base)
            if reason == _ABSENT:
                continue
            if reason:
                blocked = blocked or reason
                continue
            return candidate
        return None

    direct = [base / name]
    if requested.is_absolute():
        direct.append(requested)
    elif len(requested.parts) > 1:
        direct.extend([base / requested, Path.cwd() / requested])

    found = search(direct)
    if found is not None:
        return found, ""

    recorded: list[Path] = []
    try:
        recorded = _registry_paths(name, base)
    except Exception as error:  # a registry hiccup must not lose a file on disk
        logger.warning("kb_registry_lookup_failed", extra={"error": str(error)[:200]})
    found = search(recorded) or search(_files_named(name, base))
    if found is not None:
        return found, ""
    if blocked:
        return None, blocked
    return None, (SOURCE_OFF_DISK if recorded else SOURCE_NOT_INDEXED)


def source_unavailable_message(filename: str, reason: str) -> str:
    """Accurate, generic wording for a cited source that cannot be opened."""
    name = _name_of(filename) or "This source"
    return {
        SOURCE_OUTSIDE: f"'{name}' resolves outside the knowledge base, so it cannot be previewed",
        SOURCE_UNREADABLE: f"'{name}' is present but cannot be read",
        SOURCE_OFF_DISK: f"'{name}' is indexed but its file is no longer in the knowledge base",
    }.get(reason, f"'{name}' is not in the knowledge base")


def _embed(chunks: list[dict]) -> list[dict]:
    if not chunks:
        return chunks
    texts = [chunk["text"] for chunk in chunks]
    embeddings = generate_embeddings(texts)
    for index, chunk in enumerate(chunks):
        chunk["embedding"] = embeddings[index]
    return chunks


def _record_key(record: dict) -> str:
    """The registered document a stored keyword record belongs to."""
    metadata = record.get("metadata") or {}
    return metadata.get("document_key") or _safe_name(str(record.get("filename", "")))


def _record_belongs_to(record: dict, filename: str) -> bool:
    """True when a persisted keyword record came from this registered document.

    Archive members carry their own file names, so the registered document is
    matched primarily by the ``document_key`` stamped at ingestion and, for
    records written before that field existed, by their own name, path or the
    archive they came from.
    """
    name = _safe_name(filename)
    metadata = record.get("metadata") or {}
    if metadata.get("document_key"):
        return metadata["document_key"] == name
    values = {
        _safe_name(str(record.get("filename") or "")),
        _safe_name(str(metadata.get("original_path") or "")),
        _safe_name(str(record.get("path") or "")),
        _safe_name(str(metadata.get("source_archive") or "")),
        _safe_name(str(metadata.get("archive_name") or "")),
        _safe_name(str(metadata.get("source_name") or "")),
    }
    return name in values


def _enterprise_records() -> list[dict]:
    return list(hybrid_search_service._cache.get_collection(ENTERPRISE_COLLECTION))


def _kept_records(records: list[dict], replace: set[str]) -> list[dict]:
    """Every record that does not belong to one of the documents being replaced."""
    if not replace:
        return list(records)
    return [
        record
        for record in records
        if _record_key(record) not in replace
        and not any(_record_belongs_to(record, name) for name in replace)
    ]


def _rebuild_enterprise_collection(extra_records: list[dict] | None = None, exclude: str | None = None) -> None:
    """Write one registered document's keyword entries into the enterprise collection.

    ``extra_records`` are the document's fresh chunks; ``exclude`` is the
    document whose stale entries must be dropped. Records belonging to every
    other document are preserved untouched.
    """
    records = _kept_records(_enterprise_records(), {exclude} if exclude else set())
    _replace_records(ENTERPRISE_COLLECTION, records + list(extra_records or []))


def _commit_keyword_records(records: list[dict], replace: set[str]) -> None:
    """Replace several documents' keyword entries in a single collection write."""
    _replace_records(ENTERPRISE_COLLECTION, _kept_records(_enterprise_records(), replace) + list(records))


def _replace_records(collection: str, records: list[dict]) -> None:
    hybrid_search_service.index_chunks(collection, records)


def _stored_ids(replace: set[str]) -> set[str]:
    """Chunk ids currently stored for these documents, used for exact-id pruning."""
    if not replace:
        return set()
    return {
        str(record.get("id"))
        for record in _enterprise_records()
        if _record_key(record) in replace or any(_record_belongs_to(record, name) for name in replace)
    }


def _stored_chunk_counts() -> dict[str, int]:
    """Chunk counts taken from what is actually stored, not from estimates."""
    counts: dict[str, int] = {}
    for record in _enterprise_records():
        key = _record_key(record)
        if key:
            counts[key] = counts.get(key, 0) + 1
    return counts


def get_document_chunks(filename: str, limit: int = 100) -> dict:
    """Return persisted keyword/index chunks for a knowledge-base document (read-only)."""
    safe_name = _safe_name(filename)
    matched = [
        record
        for record in _enterprise_records()
        if _record_key(record) == safe_name or _record_belongs_to(record, safe_name)
    ]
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
                "source_type": metadata.get("source_type"),
                "text_origin": metadata.get("text_origin"),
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


def _record_document(
    file: Path,
    chunks: list[dict] | None = None,
    *,
    chunk_count: int | None = None,
    status: str = "indexed",
    content_hash: str | None = None,
    action: str | None = None,
    ocr_status: str | None = None,
    vision_status: str | None = None,
    vision_model: str | None = None,
    error: str | None = None,
    failed_stage: str | None = None,
) -> dict:
    """Persist a KB document record plus an optional version history entry."""
    name = file.name
    now = storage_iso_now()
    count = chunk_count if chunk_count is not None else (len(chunks) if chunks else 0)
    record = storage.upsert_kb_document(
        name,
        {
            "path": str(file),
            "size": file.stat().st_size,
            "chunk_count": count,
            "status": status,
            "indexed_at": now if status == "indexed" else None,
            "content_hash": content_hash or file_path_hash(file),
            "mtime": file.stat().st_mtime,
            "source_type": source_type_of(file),
            "last_synced_at": now if status == "indexed" else None,
            "ocr_status": ocr_status,
            "vision_status": vision_status,
            "vision_model": vision_model,
            "error": error,
            "failed_stage": failed_stage,
        },
    )
    if action:
        _record_version(action, name, file.stat().st_size, count)
    return record


def _image_status(chunks: list[dict]) -> tuple[str | None, str | None, str | None]:
    """Derive OCR/vision status from chunk metadata (generic, image-aware)."""
    ocr_status: str | None = None
    vision_status: str | None = None
    vision_model: str | None = None
    for chunk in chunks:
        metadata = chunk.get("metadata") or {}
        if vision_status is None and metadata.get("vision_status"):
            vision_status = metadata["vision_status"]
        if vision_model is None and metadata.get("vision_model"):
            vision_model = metadata["vision_model"]
        origin = metadata.get("text_origin")
        if origin in ("ocr", "ocr_and_vision") and ocr_status is None:
            ocr_status = "ok"
        elif origin == "image_metadata" and ocr_status is None:
            ocr_status = "unavailable"
    if ocr_status is None:
        ocr_status = "unavailable"
    return ocr_status, vision_status, vision_model


def _prepare_document(file: Path, *, content_hash: str | None = None) -> tuple[dict, list[dict]]:
    """Load, chunk, embed and vector-write one document.

    Returns ``(result, chunks)``. ``result["status"]`` is ``indexed`` only after
    the vectors are stored; ``skipped`` means the document legitimately has no
    indexable content and its previously stored evidence is removed; ``failed``
    means the registry now carries the failing stage and message. The keyword
    write is left to the caller so a batch can commit many documents at once.
    """
    name = file.name
    result: dict[str, Any] = {
        "filename": name,
        "status": "failed",
        "chunks": 0,
        "error": None,
        "failed_stage": None,
        "reason": None,
        "content_hash": None,
    }

    stage = STAGE_LOAD
    try:
        hash_value = content_hash or file_content_hash(file.read_bytes())
        result["content_hash"] = hash_value
        if file.stat().st_size == 0:
            _drop_stored_content(name)
            result.update(status="skipped", reason="the file is empty")
            _record_skip(file, reason="the file is empty", content_hash=hash_value)
            return result, []
        documents = load_file(
            file, base_dir=KNOWLEDGE_BASE, workspace=ENTERPRISE_COLLECTION, content_hash=hash_value
        )
    except Exception as exc:
        return _record_failure(file, stage, exc, result["content_hash"]), []

    stage = STAGE_CHUNK
    try:
        chunks = chunk_documents(documents)
    except Exception as exc:
        return _record_failure(file, stage, exc, hash_value), []

    if not chunks:
        _drop_stored_content(name)
        total_text = "".join(doc.page_content for doc in documents).strip()
        if not total_text:
            reason = "the file contains only whitespace"
        else:
            reason = "no text chunks could be produced from this file"
        result.update(status="skipped", reason=reason)
        _record_skip(file, reason=reason, content_hash=hash_value)
        return result, []

    for chunk in chunks:
        # The registry key is what ties a chunk back to its registered document;
        # archive members keep their own names, so this is the stable identity.
        chunk.setdefault("metadata", {})["document_key"] = name

    stage = STAGE_EMBED
    try:
        _embed(chunks)
    except Exception as exc:
        return _record_failure(file, stage, exc, hash_value), []

    stage = STAGE_VECTOR_WRITE
    try:
        result["vectors"] = upload_chunks(chunks)
    except Exception as exc:
        return _record_failure(file, stage, exc, hash_value), []

    result.update(status="indexed", chunks=len(chunks))
    return result, chunks


def _drop_stored_content(name: str) -> None:
    """Remove a document's stored evidence when it legitimately yields no chunks."""
    previous = _stored_ids({name})
    _rebuild_enterprise_collection(exclude=name)
    delete_by_filter(None, {"$or": [{"filename": name}, {"document_key": name}]})
    if previous:
        delete_by_ids(sorted(previous), namespace=None)


def _record_skip(file: Path, *, reason: str, content_hash: str) -> None:
    """Record that a document deliberately has no chunks, and why.

    The reason lives in the same ``error`` column the failures use: it is the
    answer to "why is this document not indexed", which is what the dashboard
    needs to show for skipped documents too.
    """
    _record_document(
        file, chunk_count=0, status="skipped", content_hash=content_hash,
        ocr_status=None, vision_status=None, vision_model=None,
        error=reason, failed_stage=None, action="skipped",
    )


def _finalize_document(
    file: Path, chunks: list[dict], *, content_hash: str, action: str, result: dict
) -> dict:
    """Record a document as indexed, after its keyword entries are stored."""
    stage = STAGE_RECORD
    try:
        ocr_status, vision_status, vision_model = _image_status(chunks)
        _record_document(
            file, chunks, content_hash=content_hash, action=action,
            ocr_status=ocr_status, vision_status=vision_status, vision_model=vision_model,
        )
    except Exception as exc:
        return _record_failure(file, stage, exc, content_hash)
    result.update(status="indexed", chunks=len(chunks))
    return result


def _index_document(
    file: Path,
    *,
    content_hash: str | None = None,
    action: str = "indexed",
) -> dict:
    """Load, chunk, embed and index exactly one registered document.

    This is the single pipeline every KB write path goes through, so a PDF,
    spreadsheet, image, source file or archive is processed the same way whether
    it arrives from "Re-index All", auto-sync or a single-document request.
    Re-running it is idempotent: chunk ids are content-deterministic, so the
    same content rewrites the same vectors, and vectors from a previous
    generation of this document are pruned by exact id.
    """
    result, chunks = _prepare_document(file, content_hash=content_hash)
    if result["status"] != "indexed":
        return result

    name = file.name
    previous_ids = _stored_ids({name})
    stage = STAGE_KEYWORD_WRITE
    try:
        _rebuild_enterprise_collection(extra_records=chunks, exclude=name)
        stale = sorted(previous_ids - {str(chunk["id"]) for chunk in chunks})
        if stale:
            delete_by_ids(stale, namespace=None)
    except Exception as exc:
        return _record_failure(file, stage, exc, result["content_hash"])

    return _finalize_document(
        file, chunks, content_hash=result["content_hash"], action=action, result=result
    )


def _record_failure(file: Path, stage: str, exc: Exception, content_hash: str) -> dict:
    """Record the failing stage and message instead of losing the document silently."""
    message = f"{type(exc).__name__}: {exc}"
    logger.error("kb_document_failed", extra={"document": file.name, "stage": stage, "error": message})
    try:
        existing = storage.get_kb_document(file.name) or {}
        _record_document(
            file,
            chunk_count=existing.get("chunk_count", 0),
            status="failed",
            content_hash=content_hash or existing.get("content_hash"),
            ocr_status=existing.get("ocr_status"),
            vision_status=existing.get("vision_status"),
            vision_model=existing.get("vision_model"),
            error=message[:1000],
            failed_stage=stage,
            action="failed",
        )
    except Exception:  # pragma: no cover - the failure must never mask itself
        logger.exception("kb_document_failure_record_failed", extra={"document": file.name})
    return {"filename": file.name, "status": "failed", "chunks": 0, "error": message[:1000], "failed_stage": stage, "reason": None}


def sync_status() -> dict:
    """Reconcile the registry with the filesystem and the stored keyword records.

    Cheap: no hashing, embedding or network writes. Statuses are never promoted
    here — a document only becomes "indexed" by finishing the indexing
    pipeline. What this does is honest drift detection: a row that claims to be
    indexed but has no stored chunks is moved back to pending, and rows that
    failed or were skipped keep their recorded reason so the dashboard can show
    it.
    """
    stored = _stored_chunk_counts()
    on_disk = _scan_filesystem()
    disk_names = set()
    synced = 0

    for file in on_disk:
        name = file.name
        disk_names.add(name)
        existing = storage.get_kb_document(name) or {}
        status = existing.get("status") or "pending"
        chunk_count = stored.get(name, 0)
        error = existing.get("error")
        failed_stage = existing.get("failed_stage")
        if status == "indexed" and chunk_count == 0:
            # Claimed indexed but nothing is stored: that is pending, not indexed.
            status, error, failed_stage = "pending", None, None
        elif status == "indexed":
            error, failed_stage = None, None
        storage.upsert_kb_document(
            name,
            {
                "path": str(file),
                "size": file.stat().st_size,
                "chunk_count": chunk_count,
                "status": status,
                "indexed_at": existing.get("indexed_at"),
                "content_hash": existing.get("content_hash") or file_path_hash(file),
                "mtime": file.stat().st_mtime,
                "source_type": source_type_of(file),
                "last_synced_at": existing.get("last_synced_at"),
                "ocr_status": existing.get("ocr_status"),
                "vision_status": existing.get("vision_status"),
                "vision_model": existing.get("vision_model"),
                "error": error,
                "failed_stage": failed_stage,
            },
        )
        synced += 1

    for record in storage.list_kb_documents():
        name = record.get("filename")
        if name in disk_names:
            continue
        if record.get("status") != "missing":
            storage.upsert_kb_document(name, {**record, "status": "missing", "chunk_count": 0})

    counts = _status_counts()
    return {"synced": synced, **counts}


def _status_counts() -> dict[str, int]:
    counts = {"indexed": 0, "pending": 0, "failed": 0, "skipped": 0, "missing": 0}
    for doc in storage.list_kb_documents():
        status = doc.get("status") or "pending"
        counts[status] = counts.get(status, 0) + 1
    counts["registered"] = len(storage.list_kb_documents())
    return counts


def list_documents() -> list[dict]:
    """Filesystem scan merged with persisted index status and source metadata."""
    indexed = {doc["filename"]: doc for doc in storage.list_kb_documents()}
    documents = []
    for file in _scan_filesystem():
        record = indexed.get(file.name) or {}
        documents.append(
            {
                "filename": file.name,
                "path": str(file),
                "size": file.stat().st_size,
                "status": record.get("status", "pending"),
                "chunk_count": record.get("chunk_count", 0),
                "indexed_at": record.get("indexed_at"),
                "source_type": record.get("source_type") or source_type_of(file),
                "content_hash": record.get("content_hash"),
                "mtime": record.get("mtime", file.stat().st_mtime),
                "last_synced_at": record.get("last_synced_at"),
                "ocr_status": record.get("ocr_status"),
                "vision_status": record.get("vision_status"),
                "vision_model": record.get("vision_model"),
                "error": record.get("error"),
                "failed_stage": record.get("failed_stage"),
                "category": _category_of(record.get("source_type") or source_type_of(file)),
            }
        )
    # Documents that were indexed but are no longer on disk.
    on_disk = {file.name for file in _scan_filesystem()}
    for name, record in indexed.items():
        if name not in on_disk:
            documents.append(
                {
                    **record,
                    "status": "missing",
                    "category": _category_of(record.get("source_type") or ""),
                }
            )
    return documents


def _category_of(source_type: str | None) -> str:
    from backend.services.ingestion_service import display_category
    return display_category(source_type or "unknown")


def get_stats() -> dict[str, Any]:
    sync_status()
    files = _scan_filesystem()
    records = storage.list_kb_documents()
    counts = _status_counts()
    stored_chunks = len(_enterprise_records())
    total_size = sum(file.stat().st_size for file in files)
    return {
        "total_documents": len(files),
        "indexed_documents": counts["indexed"],
        "pending_documents": counts["pending"],
        "failed_documents": counts["failed"],
        "skipped_documents": counts["skipped"],
        "missing_documents": counts["missing"],
        "registered_documents": counts["registered"],
        # Chunk counts reflect what is actually stored, not what a row claims.
        "total_chunks": stored_chunks,
        "recorded_chunks": sum(doc.get("chunk_count", 0) for doc in records),
        "total_size": total_size,
        "storage_used": total_size,
        "last_updated": max((doc.get("updated_at", "") for doc in records), default=None),
        "index_job": get_index_job(),
    }


def index_all() -> dict:
    """Index every registered document, running the job to completion here.

    Nothing is wiped: each document's own chunks are replaced, keyword records
    for every other document are preserved, and vectors from a previous
    generation are pruned by exact id.
    """
    files = _scan_filesystem()
    if not _RUN_LOCK.acquire(blocking=False):
        return _busy_response(files)
    try:
        return _run_index(files)
    finally:
        _RUN_LOCK.release()


def start_index_job() -> dict:
    """Run the full-corpus indexing job on a background thread and return at once.

    A second request while a job is running is rejected instead of starting a
    concurrent rebuild; the caller polls :func:`get_index_job` for real progress.
    """
    files = _scan_filesystem()
    if not _RUN_LOCK.acquire(blocking=False):
        return _busy_response(files)
    _job_update(
        status="running", started_at=storage_iso_now(), finished_at=None, total=len(files),
        processed=0, indexed=0, skipped=0, failed=0, chunks=0, current_document=None,
        errors=[], message=None,
    )
    threading.Thread(target=_index_job_worker, args=(files,), daemon=True, name="kb-index-job").start()
    return {
        "accepted": True,
        "status": "running",
        "message": f"Indexing {len(files)} documents.",
        "documents": len(files),
        "job": get_index_job(),
    }


def _index_job_worker(files: list[Path]) -> None:
    try:
        _run_index(files, initialize=False)
    finally:
        _RUN_LOCK.release()


def _busy_response(files: list[Path]) -> dict:
    """Refuse a second run while one holds the lock, without pretending success."""
    job = get_index_job()
    return {
        "accepted": False,
        # The run lock is held, so a job is in flight whatever the last finished
        # job snapshot says; reporting that stale status would be misleading.
        "status": "running",
        "message": "An indexing job is already running; this request was not started.",
        "documents": len(files),
        "processed": 0,
        "indexed": 0,
        "skipped": 0,
        "failed": 0,
        "chunks": 0,
        "errors": [],
        "job": job,
    }


def _run_index(files: list[Path], *, initialize: bool = True) -> dict:
    """Process every document through the shared pipeline, one document at a time.

    Keyword records are committed in small groups so the enterprise collection
    is rebuilt a handful of times rather than once per document, while a document
    is still only marked indexed after its keyword entries are stored. A document
    whose own pipeline fails is recorded with its failing stage and the run
    continues, so one bad file cannot abandon the rest of the knowledge base.
    """
    total = len(files)
    if initialize:
        _job_update(
            status="running", started_at=storage_iso_now(), finished_at=None, total=total,
            processed=0, indexed=0, skipped=0, failed=0, chunks=0, current_document=None,
            errors=[], message=None,
        )

    tally = {"processed": 0, "indexed": 0, "skipped": 0, "failed": 0, "chunks": 0}
    errors: list[dict] = []
    group: list[tuple[Path, list[dict], dict]] = []

    def record_result(result: dict) -> None:
        tally["processed"] += 1
        status = result.get("status")
        if status == "indexed":
            tally["indexed"] += 1
            tally["chunks"] += int(result.get("chunks") or 0)
        elif status == "skipped":
            tally["skipped"] += 1
        else:
            tally["failed"] += 1
            errors.append(
                {
                    "filename": result.get("filename"),
                    "stage": result.get("failed_stage"),
                    "error": result.get("error"),
                }
            )
        _job_update(
            processed=tally["processed"], indexed=tally["indexed"], skipped=tally["skipped"],
            failed=tally["failed"], chunks=tally["chunks"], errors=errors[:_ERROR_LIMIT],
        )

    def commit_group() -> None:
        if not group:
            return
        current = list(group)
        del group[:]
        names = {file.name for file, _, _ in current}
        records = [chunk for _, chunks, _ in current for chunk in chunks]
        try:
            _commit_keyword_records(records, names)
        except Exception as exc:
            for file, _, result in current:
                record_result(
                    _record_failure(file, STAGE_KEYWORD_WRITE, exc, result.get("content_hash"))
                )
            return
        for file, chunks, result in current:
            record_result(
                _finalize_document(
                    file, chunks, content_hash=result["content_hash"], action="indexed", result=result
                )
            )

    try:
        previous_ids = {str(record.get("id")) for record in _enterprise_records()}

        for file in files:
            _job_update(current_document=file.name)
            result, chunks = _prepare_document(file)
            if result["status"] == "indexed":
                group.append((file, chunks, result))
                if len(group) >= _KEYWORD_COMMIT_SIZE:
                    commit_group()
            else:
                record_result(result)
        commit_group()

        # Prune by exact id: only chunks this run no longer produces are deleted,
        # so nothing belonging to another namespace can be touched.
        pruned = 0
        prune_error = None
        try:
            current_ids = {str(record.get("id")) for record in _enterprise_records()}
            stale = sorted(previous_ids - current_ids)
            if stale:
                pruned = delete_by_ids(stale, namespace=None)
        except Exception as exc:
            prune_error = f"{type(exc).__name__}: {exc}"
            logger.error("kb_stale_vector_prune_failed", extra={"error": prune_error})

        vectors = None
        try:
            vectors = count_vectors(None)
        except Exception:  # pragma: no cover - reporting only
            vectors = None

        if tally["failed"] == 0 and not prune_error:
            status = "success"
            message = f"Indexed {tally['indexed']} documents, {tally['skipped']} skipped."
        elif tally["indexed"] or tally["skipped"]:
            status = "partial"
            message = f"{tally['failed']} of {tally['processed']} documents failed." + (
                f" Stale vector pruning failed: {prune_error}" if prune_error else ""
            )
        else:
            status = "failed"
            message = f"No documents were indexed ({tally['failed']} failed)."
    except Exception as exc:  # pragma: no cover - the run must always terminate
        logger.exception("kb_index_job_crashed")
        status = "failed"
        message = f"Indexing stopped unexpectedly: {type(exc).__name__}: {exc}"
        errors.append({"filename": None, "stage": "job", "error": message[:1000]})
        tally["processed"] += 1
        tally["failed"] += 1
        pruned = 0
        prune_error = message
        vectors = None
        current_ids = set()

    summary = {
        "accepted": True,
        "status": status,
        "message": message,
        "documents": total,
        "processed": tally["processed"],
        "indexed": tally["indexed"],
        "skipped": tally["skipped"],
        "failed": tally["failed"],
        "chunks": tally["chunks"],
        "stored_chunks": len(current_ids),
        "vectors": vectors,
        "vectors_pruned": pruned,
        "prune_error": prune_error,
        "errors": errors[:_ERROR_LIMIT],
    }
    _job_update(
        status=status, message=message, finished_at=storage_iso_now(), current_document=None,
        processed=tally["processed"], indexed=tally["indexed"], skipped=tally["skipped"],
        failed=tally["failed"], chunks=tally["chunks"], errors=errors[:_ERROR_LIMIT],
    )
    return summary


def _document_response(name: str, result: dict, verb: str) -> dict:
    """Turn a pipeline result into the shape the document endpoints return."""
    status = result.get("status")
    if status == "indexed":
        return {
            "status": "indexed",
            "message": f"{name} {verb} and indexed.",
            "chunk_count": result.get("chunks", 0),
        }
    if status == "skipped":
        return {
            "status": "skipped",
            "message": f"{name} {verb}, but nothing was indexed: {result.get('reason')}",
            "chunk_count": 0,
            "reason": result.get("reason"),
        }
    return {
        "status": "failed",
        "message": f"{name} {verb} but indexing failed during '{result.get('failed_stage')}': {result.get('error')}",
        "chunk_count": 0,
        "error": result.get("error"),
        "failed_stage": result.get("failed_stage"),
    }


def add_document(filename: str, content: bytes) -> dict:
    name = _safe_name(filename)
    dummy_path = Path(name)
    if not is_supported(dummy_path):
        return {"status": "error", "message": f"Unsupported file '{name}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"}

    target = KNOWLEDGE_BASE / name
    if target.exists():
        return {"status": "error", "message": f"A document named {name} already exists. Use replace to overwrite it."}

    target.write_bytes(content)
    semantic_cache.clear()
    return _document_response(name, _index_document(target, content_hash=file_content_hash(content), action="added"), "added")


def remove_document(filename: str) -> dict:
    name = _safe_name(filename)
    target = KNOWLEDGE_BASE / name
    if not target.exists():
        return {"status": "error", "message": f"Document {name} not found in the knowledge base."}

    try:
        target.unlink()
    except OSError as exc:
        return {"status": "error", "message": f"Failed to remove {name}: {exc}"}

    _drop_stored_content(name)
    _record_version("removed", name, 0, 0)
    storage.remove_kb_document(name)
    semantic_cache.clear()
    return {"status": "removed", "message": f"{name} removed from the knowledge base."}


def replace_document(filename: str, content: bytes) -> dict:
    name = _safe_name(filename)
    dummy_path = Path(name)
    if not is_supported(dummy_path):
        return {"status": "error", "message": f"Unsupported file '{name}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"}

    target = KNOWLEDGE_BASE / name
    target.write_bytes(content)
    _record_version("replaced", name, len(content))
    result = _index_document(target, content_hash=file_content_hash(content), action="replaced")
    semantic_cache.clear()
    return _document_response(name, result, "replaced")


def reindex_document(filename: str) -> dict:
    name = _safe_name(filename)
    target = KNOWLEDGE_BASE / name
    if not target.exists():
        return {"status": "error", "message": f"Document {name} not found in the knowledge base."}

    result = _index_document(target, action="reindexed")
    semantic_cache.clear()
    return _document_response(name, result, "re-indexed")


# ── Automatic synchronization ───────────────────────────────────────────────


def get_sync_status() -> dict:
    """Cheap reconciliation report based on registry + filesystem stat.

    Does not hash or re-embed anything. ``modified`` includes files whose size
    or mtime changed since their last sync, plus registered records that never
    recorded a content hash.
    """
    records = {doc["filename"]: doc for doc in storage.list_kb_documents()}
    disk_files = _scan_filesystem()
    disk_names = {file.name for file in disk_files}

    added = [file.name for file in disk_files if file.name not in records]
    deleted = [
        name for name, record in records.items()
        if name not in disk_names and record.get("status") != "missing"
    ]
    modified: list[str] = []
    for file in disk_files:
        record = records.get(file.name)
        if not record:
            continue
        if record.get("status") == "failed":
            modified.append(file.name)
            continue
        if not record.get("content_hash") or record.get("status") == "missing":
            modified.append(file.name)
            continue
        if record.get("size") != file.stat().st_size or record.get("mtime") != file.stat().st_mtime:
            modified.append(file.name)

    return {
        "on_disk": len(disk_names),
        "registered": len(records),
        "added": sorted(added),
        "modified": sorted(modified),
        "deleted": sorted(deleted),
        "needs_sync": bool(added or modified or deleted),
        "last_check_at": storage_iso_now(),
    }


def compute_sync_plan(kb_root: Path | None = None, store=None) -> dict:
    """Compare the filesystem with the registry using content hashes.

    Pure planning — no embedding, indexing, or network calls. Returns a plan:
        {"add": [...], "update": [...], "skip": [...], "remove": [...]}
    """
    root = Path(kb_root) if kb_root is not None else KNOWLEDGE_BASE
    store = store or storage
    from backend.services.evaluation_service import is_evaluation_artifact
    disk_files = sorted(
        file
        for file in root.rglob("*")
        if file.is_file() and is_supported(file) and not is_evaluation_artifact(file)
    ) if root.exists() else []

    by_name: dict[str, dict] = {}
    for file in disk_files:
        by_name[file.name] = {
            "path": str(file),
            "size": file.stat().st_size,
            "mtime": file.stat().st_mtime,
            "content_hash": file_path_hash(file),
        }

    records = {doc["filename"]: doc for doc in store.list_kb_documents()}

    plan: dict[str, list[dict]] = {"add": [], "update": [], "skip": [], "remove": []}
    for name, info in by_name.items():
        record = records.get(name)
        if not record or record.get("status") == "missing":
            plan["add"].append({"filename": name, **info})
        elif record.get("status") == "failed":
            # A corrected loader or dependency must be able to retry unchanged
            # bytes; a previous load/embed/index failure is not a successful
            # content-hash match.
            plan["update"].append({"filename": name, **info, "retry": True})
        elif record.get("content_hash") and record["content_hash"] == info["content_hash"]:
            plan["skip"].append({"filename": name, **info, "reason": "unchanged"})
        else:
            plan["update"].append({"filename": name, **info})

    disk_names = set(by_name)
    for name, record in records.items():
        if name not in disk_names and record.get("status") != "missing":
            plan["remove"].append({"filename": name, "path": record.get("path", "")})

    return plan


def sync_knowledge_base(kb_root: Path | None = None, store=None) -> dict:
    """Execute the auto-sync plan for new, modified, deleted, and unchanged files."""
    root = Path(kb_root) if kb_root is not None else KNOWLEDGE_BASE
    store = store or storage
    plan = compute_sync_plan(root, store)

    summary: dict[str, int] = {"added": 0, "updated": 0, "skipped": 0, "removed": 0, "failed": 0, "no_content": 0}
    per_file: list[dict] = []

    for item in plan["remove"]:
        name = item["filename"]
        try:
            _drop_stored_content(name)
            store.remove_kb_document(name)
            _record_version("removed", name, 0, 0)
            summary["removed"] += 1
            per_file.append({"filename": name, "action": "removed", "status": "ok"})
        except Exception as exc:  # pragma: no cover - infra failure
            logger.error("sync_remove_failed", extra={"document": name, "error": str(exc)})
            summary["failed"] += 1
            per_file.append({"filename": name, "action": "removed", "status": "failed", "error": str(exc)})

    for item in plan["add"] + plan["update"]:
        name = item["filename"]
        target = Path(item["path"])
        action = "added" if item in plan["add"] else "updated"
        result = _index_document(target, content_hash=item["content_hash"], action=action)
        status = result["status"]
        if status == "indexed":
            summary[action] += 1
            per_file.append({"filename": name, "action": action, "status": "ok", "chunks": result["chunks"]})
        elif status == "skipped":
            summary["no_content"] += 1
            per_file.append({"filename": name, "action": action, "status": "skipped", "reason": result["reason"]})
        else:
            summary["failed"] += 1
            per_file.append(
                {
                    "filename": name,
                    "action": action,
                    "status": "failed",
                    "failed_stage": result["failed_stage"],
                    "error": result["error"],
                }
            )

    summary["skipped"] = len(plan["skip"])
    overall = "success" if summary["failed"] == 0 else ("partial" if summary["added"] or summary["updated"] or summary["no_content"] else "failed")
    return {
        "status": overall,
        "plan": {
            "add": len(plan["add"]),
            "update": len(plan["update"]),
            "skip": len(plan["skip"]),
            "remove": len(plan["remove"]),
        },
        "summary": summary,
        "files": per_file,
    }


def storage_iso_now() -> str:
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _record_version(action: str, name: str, size: int = 0, chunk_count: int = 0) -> None:
    try:
        storage.record_kb_version(name, action, size=size, chunk_count=chunk_count)
    except Exception:  # pragma: no cover - history must never break an operation
        pass


def get_health() -> dict:
    """Health of the enterprise knowledge base pipeline (no re-embedding)."""
    sync_status()
    try:
        vector_count = count_vectors(None)
        pinecone_status = "ok"
    except Exception as exc:  # pragma: no cover - provider outage
        vector_count = 0
        pinecone_status = f"error: {exc}"
    try:
        bm25_entries = len(hybrid_search_service._cache.get_collection(ENTERPRISE_COLLECTION))
        bm25_status = "ok"
    except Exception as exc:  # pragma: no cover
        bm25_entries = 0
        bm25_status = f"error: {exc}"
    counts = _status_counts()
    return {
        "pinecone": pinecone_status,
        "pinecone_vectors": vector_count,
        "bm25": bm25_status,
        "bm25_entries": bm25_entries,
        "documents": len(_scan_filesystem()),
        "indexed_documents": counts["indexed"],
        "failed_documents": counts["failed"],
        "skipped_documents": counts["skipped"],
        "pending_documents": counts["pending"],
        # True when the keyword store holds exactly the chunks the registry claims.
        "chunks_consistent": bm25_entries == sum(doc.get("chunk_count", 0) for doc in storage.list_kb_documents()),
        "storage": "ok",
    }
