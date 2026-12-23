"""Central multi-source ingestion dispatcher.

Every supported file type flows through this single entry point: format
detection → loader routing → normalization into the shared LangChain
``Document`` representation. Callers (knowledge-base, connectors, uploads) then
send the resulting documents through the existing chunk → embed → Pinecone →
hybrid-retrieval pipeline — no second vector pipeline is introduced.

The dispatcher is generic and data-driven: supported extensions are declared by
mapping tables, no document, employee, company, workspace, or path is hardcoded.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from langchain_core.documents import Document

from backend.services.code_loader import CODE_EXTENSIONS, load_code_files
from backend.services.code_loader import is_code_path
from backend.services.image_loader import IMAGE_EXTENSIONS, load_image
from backend.services.markdown_loader import MARKDOWN_EXTENSIONS, load_markdown
from backend.services.ppt_loader import PPTX_EXTENSIONS, load_pptx
from backend.services.rtf_loader import RTF_EXTENSIONS, load_rtf
from backend.services.structured_loader import load_structured_table

logger = logging.getLogger(__name__)

# Source categories → display grouping used by the UI and API.
SOURCE_CATEGORIES = {
    "document": "Documents",
    "data": "Data",
    "presentation": "Presentations",
    "code": "Code",
    "image": "Images",
    "markdown": "Documents",
    "text": "Documents",
}

TEXT_EXTENSIONS = {".txt", ".rst", ".log"}
STRUCTURED_EXTENSIONS = {".csv", ".tsv", ".xlsx", ".parquet"}
DOCUMENT_EXTENSIONS = {".pdf", ".docx"} | RTF_EXTENSIONS

# Full supported set: documents, data, presentations, markdown, text, code, images.
SUPPORTED_EXTENSIONS = (
    DOCUMENT_EXTENSIONS
    | STRUCTURED_EXTENSIONS
    | PPTX_EXTENSIONS
    | MARKDOWN_EXTENSIONS
    | TEXT_EXTENSIONS
    | CODE_EXTENSIONS
    | IMAGE_EXTENSIONS
    | {".zip"}
)


def _extension(file: str | Path) -> str:
    return Path(file).suffix.lower()


def detect_source_type(ext: str) -> str:
    """Map an extension to its generic source category."""
    ext = (ext or "").lower()
    if not ext.startswith("."):
        ext = f".{ext}"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in PPTX_EXTENSIONS:
        return "presentation"
    if ext in STRUCTURED_EXTENSIONS:
        return "data"
    if ext in DOCUMENT_EXTENSIONS:
        return "document"
    if ext in MARKDOWN_EXTENSIONS:
        return "markdown"
    if ext in TEXT_EXTENSIONS:
        return "text"
    if ext in CODE_EXTENSIONS:
        return "code"
    if ext == ".zip":
        return "archive"
    return "unknown"


def display_category(source_type: str) -> str:
    return SOURCE_CATEGORIES.get(source_type, "Documents")


def is_supported(file: str | Path) -> bool:
    """True when the path has a supported extension and is not a temp/lock file.

    Office applications create ``~$``-prefixed lock files alongside real
    documents; those are never ingested.
    """
    path = Path(file)
    name = path.name
    if name.startswith("~$"):
        return False
    return _extension(path) in SUPPORTED_EXTENSIONS or is_code_path(path)


def format_summary(ext: str) -> dict:
    """Generic format descriptor used by upload UI and metadata endpoints."""
    ext = (ext or "").lower()
    if not ext.startswith("."):
        ext = f".{ext}"
    source_type = detect_source_type(ext)
    content_type = {
        "image": "image",
        "presentation": "presentation",
        "data": "spreadsheet",
        "markdown": "markdown",
        "text": "text",
        "code": "code",
        "document": "pdf" if ext == ".pdf" else "document",
    }.get(source_type, "unknown")
    return {
        "extension": ext,
        "source_type": source_type,
        "content_type": content_type,
        "category": display_category(source_type),
        "supported": ext in SUPPORTED_EXTENSIONS,
    }


def _normalize_metadata(
    metadata: dict,
    *,
    workspace: str,
    content_hash: str | None,
) -> dict:
    """Stamp every document with the generic unified fields."""
    normalized = dict(metadata or {})
    filename = str(normalized.get("filename") or metadata.get("source") or "Unknown")
    ext = Path(filename).suffix.lower()
    source_type = normalized.get("source_type") or detect_source_type(ext)
    # Loaders that do not name their file (TextLoader, CSV, ...) leave the source
    # path as the only identity, and that path would surface verbatim in every
    # citation. Chunk identity is always the file name; the path stays available
    # as ``source``/``path`` for internal use.
    normalized.setdefault("filename", Path(filename).name)
    normalized.setdefault("source_file", str(normalized.get("source") or filename))
    normalized.setdefault("source_type", source_type)
    normalized.setdefault("file_extension", ext)
    normalized.setdefault("content_type", source_type)
    normalized.setdefault("workspace", workspace)
    normalized.setdefault("ingested_at", datetime.now(timezone.utc).isoformat())
    if not content_hash:
        try:
            from backend.services.storage_service import file_path_hash

            content_hash = file_path_hash(str(normalized.get("source") or normalized.get("path") or ""))
        except Exception:  # pragma: no cover - non-file sources never reach here
            content_hash = None
    if content_hash:
        normalized["content_hash"] = content_hash
    return normalized


def _merge_metadata(document: Document, extra: dict) -> Document:
    metadata = dict(document.metadata or {})
    metadata.update(extra)
    return Document(page_content=document.page_content, metadata=metadata)


# ── Embedded-image OCR + vision (PDF / DOCX / PPTX) ────────────────────────


def _embedded_image_document(
    data: bytes,
    file: Path,
    *,
    metadata: dict,
    image_index: int,
    image_part: str | None = None,
) -> Document | None:
    """Build one unified OCR + vision Document for an embedded image.

    Returns None when neither signal produced any content, so text extraction
    of the host document is never polluted by empty image entries.
    """
    from backend.services.image_loader import extract_image_bytes_evidence

    evidence = extract_image_bytes_evidence(data, file.name)
    text = evidence.get("text") or ""
    # Only embed images that produced actual OCR/vision content. A pure
    # metadata fallback (no OCR, no vision) adds no signal to an embedded
    # image whose host document is already indexed.
    if not text or evidence.get("text_origin") == "image_metadata":
        return None

    merged = dict(metadata)
    merged.update(
        {
            "content_type": "image",
            "text_origin": evidence.get("text_origin", "embedded_image_metadata"),
            "ocr_text": evidence.get("ocr_text", ""),
            "visual_analysis": evidence.get("visual_analysis", ""),
            "vision_status": evidence.get("vision_status", "unavailable"),
            "vision_model": evidence.get("vision_model"),
            "vision_cached": bool(evidence.get("vision_cached")),
            "vision_time_ms": evidence.get("vision_time_ms", 0.0),
            "ocr_time_ms": evidence.get("ocr_time_ms", 0.0),
            "image_index": image_index,
        }
    )
    if image_part is not None:
        merged["image_part"] = image_part
    return Document(page_content=text, metadata=merged)


def _pdf_embedded_image_documents(file: Path, page_evidence: dict) -> list[Document]:
    """OCR + vision for images embedded on a single PDF page (never touches text extraction)."""
    file = Path(file)
    docs: list[Document] = []
    images = page_evidence.get("images") or []
    if not images:
        return docs
    try:
        import fitz
    except ImportError:  # pragma: no cover
        return docs
    try:
        doc = fitz.open(file)
        try:
            for index, info in enumerate(images):
                xref = info.get("xref")
                if xref is None:
                    continue
                try:
                    extracted = doc.extract_image(xref)
                    document = _embedded_image_document(
                        extracted.get("image"),
                        file,
                        metadata={
                            "source": str(file),
                            "filename": page_evidence.get("filename") or file.name,
                            "path": str(file),
                            "page": page_evidence.get("page"),
                            "page_index": page_evidence.get("page_index"),
                            "document_title": page_evidence.get("document_title") or file.stem,
                            "section": page_evidence.get("section"),
                        },
                        image_index=index,
                    )
                except Exception as exc:  # pragma: no cover
                    logger.debug("pdf_embedded_image_failed", extra={"error": str(exc)})
                    continue
                if document is not None:
                    docs.append(document)
        finally:
            doc.close()
    except Exception as exc:  # pragma: no cover
        logger.warning("pdf_embedded_ocr_failed", extra={"file_name": file.name, "error": str(exc)})
    return docs


def _docx_embedded_image_documents(file: Path) -> list[Document]:
    """OCR + vision for images embedded in a DOCX via python-docx related parts."""
    file = Path(file)
    docs: list[Document] = []
    try:
        import docx
    except ImportError:  # pragma: no cover
        return docs
    try:
        document = docx.Document(str(file))
        parts = getattr(document.part, "related_parts", {}) or {}
        for key, part in parts.items():
            if not getattr(part, "content_type", "").startswith("image/"):
                continue
            try:
                document = _embedded_image_document(
                    part.blob,
                    file,
                    metadata={
                        "source": str(file),
                        "filename": file.name,
                        "path": str(file),
                        "document_title": file.stem,
                    },
                    image_index=len(docs),
                    image_part=str(key),
                )
            except Exception as exc:  # pragma: no cover
                logger.debug("docx_embedded_image_failed", extra={"error": str(exc)})
                continue
            if document is not None:
                docs.append(document)
    except Exception as exc:  # pragma: no cover
        logger.warning("docx_embedded_ocr_failed", extra={"file_name": file.name, "error": str(exc)})
    return docs


# ── Dispatch ────────────────────────────────────────────────────────────────


def _load_documents(
    file: Path,
    base_dir: Path | None = None,
    workspace: str = "enterprise",
) -> list[Document]:
    """Route a single file to its format-specific loader."""
    suffix = file.suffix.lower()

    if suffix == ".pdf":
        from backend.services.pdf_loader import extract_pdf_pages

        docs: list[Document] = []
        for page_evidence in extract_pdf_pages(file):
            docs.append(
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
                        "content_type": "pdf",
                        "source_type": "document",
                        "file_extension": ".pdf",
                        **(
                            {"pdf_metadata": page_evidence["pdf_metadata"]}
                            if page_evidence.get("pdf_metadata")
                            else {}
                        ),
                    },
                )
            )
            docs.extend(_pdf_embedded_image_documents(file, page_evidence))
        return docs

    if suffix == ".docx":
        from backend.services.docx_loader import load_docx_documents

        docs = load_docx_documents(file)
        return docs + _docx_embedded_image_documents(file)

    if suffix in STRUCTURED_EXTENSIONS:
        docs = load_structured_table(file)
        return [_merge_metadata(doc, {"source_type": "data", "file_extension": suffix}) for doc in docs]

    if suffix in RTF_EXTENSIONS:
        return load_rtf(file)

    if suffix in PPTX_EXTENSIONS:
        return load_pptx(file)

    if suffix in MARKDOWN_EXTENSIONS:
        return load_markdown(file)

    if suffix in TEXT_EXTENSIONS:
        from langchain_community.document_loaders import TextLoader

        docs = TextLoader(str(file), encoding="utf-8").load()
        return [_merge_metadata(doc, {"content_type": "text", "source_type": "text", "file_extension": suffix}) for doc in docs]

    if suffix in IMAGE_EXTENSIONS:
        return load_image(file)

    if suffix == ".zip":
        from backend.services.zip_loader import load_zip_archive

        return load_zip_archive(file, workspace=workspace)

    if suffix in CODE_EXTENSIONS or is_code_path(file):
        from backend.services.code_loader import load_code_file
        doc = load_code_file(file, base_dir or file.parent)
        return [_merge_metadata(doc, {"file_extension": suffix or file.name})]

    raise ValueError(f"Unsupported file type '{suffix}'.")


def load_file(
    file: str | Path,
    *,
    base_dir: Path | None = None,
    workspace: str = "enterprise",
    content_hash: str | None = None,
) -> list[Document]:
    """Load one file through the dispatcher and normalize its metadata."""
    from backend.services.evaluation_service import raise_if_evaluation_artifact

    file = Path(file)
    raise_if_evaluation_artifact(file)
    documents = _load_documents(file, base_dir, workspace)
    return [
        _merge_metadata(
            doc,
            _normalize_metadata(
                doc.metadata,
                workspace=workspace,
                content_hash=content_hash,
            ),
        )
        for doc in documents
    ]


def load_files(
    files: list[Path],
    *,
    base_dir: Path | None = None,
    workspace: str = "enterprise",
    content_hash: str | None = None,
) -> list[Document]:
    """Load many files through the dispatcher, skipping failures per file."""
    documents: list[Document] = []
    for file in files:
        try:
            documents.extend(
                load_file(file, base_dir=base_dir, workspace=workspace, content_hash=content_hash)
            )
        except Exception as exc:  # one bad file must not abort the batch
            logger.warning("ingestion_file_failed", extra={"file_path": str(file), "error": str(exc)})
    return documents


def source_type_of(file: str | Path) -> str:
    """Convenience: source category for a path (used for records/status)."""
    return detect_source_type(_extension(file))
