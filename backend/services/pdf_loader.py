"""PyMuPDF-based evidence extraction pipeline.

Extracts rich per-page metadata from PDFs so the retrieval layer can return
dynamic citations with exact page numbers, section headings, preview text and
bounding boxes — without any hardcoding.

This is a pure extraction layer. It does NOT perform retrieval or ranking.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterator

import fitz  # PyMuPDF

# Heuristic: words matching these sizes are treated as section headings.
# PyMuPDF reports font sizes scaled to the page dimensions.
_HEADING_SIZES = (16.0, 18.0, 20.0, 22.0, 24.0, 28.0, 32.0, 36.0, 40.0, 48.0)

# A block is considered a heading if all its lines share a large font and it is
# short enough to be a title / section label.
_HEADING_MAX_CHARS = 120


def _normalise_whitespace(text: str) -> str:
    return " ".join(text.split())


def _extract_document_title(doc: fitz.Document, filepath: Path) -> str:
    """Best-effort document title from metadata, falling back to filename."""
    try:
        meta = doc.metadata or {}
    except Exception:
        meta = {}
    title = (meta.get("title") or "").strip()
    if title:
        return title
    # Fall back to the file stem (nice display name).
    return filepath.stem


def _extract_document_properties(doc: fitz.Document) -> dict[str, str]:
    """Document-level properties that the PDF actually declares.

    Only non-empty values are returned, so a missing author or date stays
    missing instead of being guessed from the filename.
    """
    try:
        meta = doc.metadata or {}
    except Exception:
        return {}
    fields = {
        "author": "author",
        "subject": "subject",
        "keywords": "keywords",
        "creator": "creator",
        "producer": "producer",
        "creationDate": "creationDate",
        "modDate": "modDate",
        "format": "format",
    }
    return {
        dest: str(meta.get(source) or "").strip()
        for source, dest in fields.items()
        if str(meta.get(source) or "").strip()
    }


def _heading_from_blocks(blocks: list[dict[str, Any]]) -> str | None:
    """Detect a section heading from the first large-font text block."""
    for block in blocks:
        if block.get("type") != 0:  # 0 = text block
            continue
        lines = block.get("lines") or []
        if not lines:
            continue
        text = _normalise_whitespace(block.get("text", ""))
        if not text or len(text) > _HEADING_MAX_CHARS:
            continue
        # Use the largest font on the block as a proxy for heading-ness.
        max_size = 0.0
        for line in lines:
            for span in line.get("spans") or []:
                max_size = max(max_size, span.get("size") or 0.0)
        for heading_size in _HEADING_SIZES:
            if abs(max_size - heading_size) < 1.5:
                return text
    return None


def _extract_page_evidence(
    page: fitz.Page,
    page_index: int,
    filepath: Path,
    doc_title: str,
    document_metadata: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Extract structured evidence for a single PDF page."""
    rect = page.rect
    blocks = page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]

    page_text = _normalise_whitespace(page.get_text("text"))
    # A heading is detected from the raw blocks (relative to this page).
    section = _heading_from_blocks(blocks)

    # Collect image count / bounding boxes if available.
    images = []
    try:
        for image_info in page.get_images(full=True):
            images.append(
                {
                    "xref": image_info[0],
                    "width": image_info[2],
                    "height": image_info[3],
                }
            )
    except Exception:
        images = []

    return {
        "page": page_index + 1,          # 1-based human page number
        "page_index": page_index,        # 0-based index
        "filename": filepath.name,
        "path": str(filepath),
        "document_title": doc_title,
        "pdf_metadata": dict(document_metadata or {}),
        "text": page_text,
        "section": section,
        "blocks": blocks,
        "image_count": len(images),
        "images": images,
        "page_width": float(rect.width),
        "page_height": float(rect.height),
        # Whole-page bounding box (points). Used as a fallback.
        "bbox": [0.0, 0.0, float(rect.width), float(rect.height)],
    }


def extract_pdf_pages(filepath: str | Path) -> list[dict[str, Any]]:
    """Extract per-page evidence from a PDF file.

    Returns a list of page dicts, each containing:
        page, page_index, filename, path, document_title, text, section,
        blocks, image_count, page_width, page_height, bbox
    """
    filepath = Path(filepath)
    if not filepath.exists():
        raise FileNotFoundError(f"PDF file not found: {filepath}")

    doc = fitz.open(filepath)
    try:
        doc_title = _extract_document_title(doc, filepath)
        document_metadata = _extract_document_properties(doc)
        pages: list[dict[str, Any]] = []
        for index in range(doc.page_count):
            page = doc.load_page(index)
            pages.append(
                _extract_page_evidence(page, index, filepath, doc_title, document_metadata)
            )
        return pages
    finally:
        doc.close()


def read_pdf(filepath: str | Path) -> str:
    """Backwards-compatible helper returning all page text concatenated."""
    pages = extract_pdf_pages(filepath)
    return "\n\n".join(page["text"] for page in pages if page["text"])


def iter_evidence_pages(filepath: str | Path) -> Iterator[dict[str, Any]]:
    """Yield page evidence dicts one at a time for streaming/lazy processing."""
    filepath = Path(filepath)
    doc = fitz.open(filepath)
    try:
        doc_title = _extract_document_title(doc, filepath)
        document_metadata = _extract_document_properties(doc)
        for index in range(doc.page_count):
            yield _extract_page_evidence(
                doc.load_page(index), index, filepath, doc_title, document_metadata
            )
    finally:
        doc.close()


def find_text_bbox(
    page: fitz.Page,
    needle: str,
) -> list[list[float]]:
    """Locate bounding boxes for a text snippet on a page (point coords).

    Used as a fallback when a chunk has no persisted bbox, so highlighting
    still works for any PDF.
    """
    if not needle:
        return []
    rects = page.search_for(needle)
    return [[float(r.x0), float(r.y0), float(r.x1), float(r.y1)] for r in rects]
