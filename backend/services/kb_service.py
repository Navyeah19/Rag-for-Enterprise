"""Enterprise knowledge base management.

Multi-source ingestion: files of every supported category (PDF, DOCX, XLSX,
PPTX, CSV, TXT, Markdown, source code, PNG/JPG/WEBP) are routed through the
central ``ingestion_service`` dispatcher, normalized into the shared document
representation, chunked with the existing pipeline, embedded, and indexed into
the ``enterprise`` collection (default Pinecone namespace). Uploaded-document
namespaces are never touched.

Automatic synchronization: a content-hash based plan detects new, modified,
unchanged and deleted files and reconciles vectors, BM25 cache, and the SQLite
registry without re-embedding unchanged content.

Every operation is generic and data-driven — no document names are hardcoded.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

from backend.config import settings
from backend.services.chunking import chunk_documents
from backend.services.document_loader import KNOWLEDGE_BASE
from backend.services.embedding_service import generate_embeddings
from backend.services.hybrid_search import hybrid_search_service
from backend.services.ingestion_service import (
    SUPPORTED_EXTENSIONS,
    is_supported,
    load_file,
    load_files,
    source_type_of,
)
from backend.services.pinecone_service import clear_namespace, delete_by_filter, upload_chunks
from backend.services.storage_service import file_content_hash, file_path_hash, storage

logger = logging.getLogger(__name__)

ENTERPRISE_COLLECTION = "enterprise"


def _scan_filesystem() -> list[Path]:
    from backend.services.evaluation_service import is_evaluation_artifact

    if not KNOWLEDGE_BASE.exists():
        return []
    return sorted(
        file
        for file in KNOWLEDGE_BASE.rglob("*")
        if file.is_file() and is_supported(file) and not is_evaluation_artifact(file)
    )


def _safe_name(filename: str) -> str:
    return Path(filename).name


def _embed(chunks: list[dict]) -> list[dict]:
    if not chunks:
        return chunks
    texts = [chunk["text"] for chunk in chunks]
    embeddings = generate_embeddings(texts)
    for index, chunk in enumerate(chunks):
        chunk["embedding"] = embeddings[index]
    return chunks


def _chunks_for_path(file_path: Path, content_hash: str | None = None) -> list[dict]:
    """Chunk a single file through the central ingestion dispatcher."""
    documents = load_file(file_path, workspace=ENTERPRISE_COLLECTION, content_hash=content_hash)
    return chunk_documents(documents)


def _rebuild_enterprise_collection(extra_records: list[dict] | None = None, exclude: str | None = None) -> None:
    """Rebuild the enterprise BM25 collection from the persisted cache.

    ``extra_records`` are appended to the existing cache (add/replace flows);
    ``exclude`` removes every record for a filename (remove flows).
    """
    existing = hybrid_search_service._cache.get_collection(ENTERPRISE_COLLECTION)
    records = list(existing)
    if exclude:
        records = [r for r in records if Path(r.get("filename", "")).name != _safe_name(exclude)]
    if extra_records:
        records.extend(extra_records)
    hybrid_search_service.index_chunks(ENTERPRISE_COLLECTION, records)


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


def _ingest_and_index(file: Path, *, content_hash: str | None = None) -> list[dict]:
    """Embed + upload + cache one file's chunks (assumes vectors already cleared)."""
    chunks = _embed(_chunks_for_path(file, content_hash))
    if chunks:
        upload_chunks(chunks)
    _rebuild_enterprise_collection(extra_records=[c for c in chunks if "embedding" in c])
    return chunks


def sync_status() -> dict:
    """Reconcile persisted KB status with the filesystem and BM25 cache.

    Cheap: no re-embedding. Files already present in the persisted enterprise
    collection are marked indexed with their chunk counts.
    """
    records = hybrid_search_service._cache.get_collection(ENTERPRISE_COLLECTION)
    by_filename: dict[str, int] = {}
    for record in records:
        name = _safe_name(record.get("filename", ""))
        by_filename[name] = by_filename.get(name, 0) + 1

    now = storage_iso_now()
    synced = 0
    for file in _scan_filesystem():
        chunk_count = by_filename.get(file.name, 0)
        status = "indexed" if chunk_count > 0 else "pending"
        existing = storage.get_kb_document(file.name) or {}
        storage.upsert_kb_document(
            file.name,
            {
                "path": str(file),
                "size": file.stat().st_size,
                "chunk_count": chunk_count,
                "status": status,
                "indexed_at": now if chunk_count > 0 else None,
                "content_hash": existing.get("content_hash") or file_path_hash(file),
                "mtime": file.stat().st_mtime,
                "source_type": source_type_of(file),
                "last_synced_at": now if chunk_count > 0 else None,
                "ocr_status": existing.get("ocr_status"),
                "vision_status": existing.get("vision_status"),
                "vision_model": existing.get("vision_model"),
            },
        )
        synced += 1
    return {"synced": synced, "indexed": sum(1 for doc in storage.list_kb_documents() if doc.get("status") == "indexed")}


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
    indexed = storage.list_kb_documents()
    total_chunks = sum(doc.get("chunk_count", 0) for doc in indexed)
    total_size = sum(file.stat().st_size for file in files)
    indexed_count = sum(1 for doc in indexed if doc.get("status") == "indexed")
    return {
        "total_documents": len(files),
        "indexed_documents": indexed_count,
        "pending_documents": max(0, len(files) - indexed_count),
        "total_chunks": total_chunks,
        "total_size": total_size,
        "storage_used": total_size,
        "last_updated": max((doc.get("updated_at", "") for doc in indexed), default=None),
    }


def index_all() -> dict:
    """Full re-index: rebuild the entire enterprise collection from disk."""
    files = _scan_filesystem()
    documents = load_files(files, base_dir=KNOWLEDGE_BASE, workspace=ENTERPRISE_COLLECTION)
    chunks = _embed(chunk_documents(documents))

    # Replace the default namespace so removed documents no longer match.
    clear_namespace(None)
    uploaded = upload_chunks(chunks)

    hybrid_search_service.index_chunks(ENTERPRISE_COLLECTION, chunks)

    by_filename: dict[str, int] = {}
    for chunk in chunks:
        name = _safe_name(chunk.get("filename", ""))
        by_filename[name] = by_filename.get(name, 0) + 1
    for file in files:
        file_chunks = [c for c in chunks if _safe_name(c.get("filename", "")) == file.name]
        ocr_status, vision_status, vision_model = _image_status(file_chunks)
        _record_document(
            file,
            chunk_count=len(file_chunks),
            action="indexed",
            ocr_status=ocr_status,
            vision_status=vision_status,
            vision_model=vision_model,
        )

    return {
        "message": "Knowledge Base Indexed Successfully",
        "documents": len(files),
        "chunks_uploaded": uploaded,
    }


def add_document(filename: str, content: bytes) -> dict:
    name = _safe_name(filename)
    suffix = Path(name).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        return {"status": "error", "message": f"Unsupported file type '{suffix}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"}

    target = KNOWLEDGE_BASE / name
    if target.exists():
        return {"status": "error", "message": f"A document named {name} already exists. Use replace to overwrite it."}

    target.write_bytes(content)
    content_hash = file_content_hash(content)
    chunks = _embed(_chunks_for_path(target, content_hash))
    upload_chunks(chunks)
    _rebuild_enterprise_collection(extra_records=[chunk for chunk in chunks if "embedding" in chunk])
    ocr_status, vision_status, vision_model = _image_status(chunks)
    _record_document(
        target, chunks, content_hash=content_hash, action="added",
        ocr_status=ocr_status, vision_status=vision_status, vision_model=vision_model,
    )
    return {"status": "indexed", "message": f"{name} added and indexed.", "chunk_count": len(chunks)}


def remove_document(filename: str) -> dict:
    name = _safe_name(filename)
    target = KNOWLEDGE_BASE / name
    if not target.exists():
        return {"status": "error", "message": f"Document {name} not found in the knowledge base."}

    try:
        target.unlink()
    except OSError as exc:
        return {"status": "error", "message": f"Failed to remove {name}: {exc}"}

    delete_by_filter(None, {"filename": name})
    _rebuild_enterprise_collection(exclude=name)
    _record_version("removed", name, 0, 0)
    storage.remove_kb_document(name)
    return {"status": "removed", "message": f"{name} removed from the knowledge base."}


def replace_document(filename: str, content: bytes) -> dict:
    name = _safe_name(filename)
    target = KNOWLEDGE_BASE / name
    if target.exists():
        try:
            target.unlink()
        except OSError:
            pass
        delete_by_filter(None, {"filename": name})
        _rebuild_enterprise_collection(exclude=name)
        storage.remove_kb_document(name)
    _record_version("replaced", name)
    return add_document(name, content)


def reindex_document(filename: str) -> dict:
    name = _safe_name(filename)
    target = KNOWLEDGE_BASE / name
    if not target.exists():
        return {"status": "error", "message": f"Document {name} not found in the knowledge base."}

    delete_by_filter(None, {"filename": name})
    chunks = _embed(_chunks_for_path(target, file_path_hash(target)))
    upload_chunks(chunks)
    _rebuild_enterprise_collection(extra_records=[c for c in chunks if "embedding" in c], exclude=name)
    ocr_status, vision_status, vision_model = _image_status(chunks)
    _record_document(
        target, chunks, action="reindexed",
        ocr_status=ocr_status, vision_status=vision_status, vision_model=vision_model,
    )
    return {"status": "indexed", "message": f"{name} re-indexed.", "chunk_count": len(chunks)}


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
    disk_files = sorted(
        file
        for file in root.rglob("*")
        if file.is_file() and is_supported(file)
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

    summary: dict[str, int] = {"added": 0, "updated": 0, "skipped": 0, "removed": 0, "failed": 0}
    per_file: list[dict] = []

    for item in plan["remove"]:
        name = item["filename"]
        try:
            delete_by_filter(None, {"filename": name})
            _rebuild_enterprise_collection(exclude=name)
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
        try:
            delete_by_filter(None, {"filename": name})
            chunks = _embed(_chunks_for_path(target, item["content_hash"]))
            if chunks:
                upload_chunks(chunks)
            _rebuild_enterprise_collection(
                extra_records=[c for c in chunks if "embedding" in c],
                exclude=name,
            )
            ocr_status, vision_status, vision_model = _image_status(chunks)
            _record_document(
                target, chunks, content_hash=item["content_hash"], action=action,
                ocr_status=ocr_status, vision_status=vision_status, vision_model=vision_model,
            )
            summary["added" if action == "added" else "updated"] += 1
            per_file.append({"filename": name, "action": action, "status": "ok", "chunks": len(chunks)})
        except Exception as exc:  # pragma: no cover - infra failure
            logger.error("sync_index_failed", extra={"document": name, "error": str(exc)})
            summary["failed"] += 1
            per_file.append({"filename": name, "action": action, "status": "failed", "error": str(exc)})

    summary["skipped"] = len(plan["skip"])
    return {
        "status": "success",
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
    from backend.services.pinecone_service import count_vectors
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
    return {
        "pinecone": pinecone_status,
        "pinecone_vectors": vector_count,
        "bm25": bm25_status,
        "bm25_entries": bm25_entries,
        "documents": len(_scan_filesystem()),
        "indexed_documents": sum(1 for doc in storage.list_kb_documents() if doc.get("status") == "indexed"),
        "storage": "ok",
    }
