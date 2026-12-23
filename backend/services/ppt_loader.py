"""PowerPoint (.pptx) ingestion.

Extracts per-slide text, slide titles, and tables into the shared LangChain
``Document`` representation so the existing chunk → embed → hybrid-retrieval
pipeline can index presentations. Embedded images are detected and OCR'd when a
Tesseract binary is available; otherwise they are skipped without breaking text
extraction. Slide metadata (slide number, title) flows into citations so a
retrieved answer can point at an exact slide.

No presentation, slide, or company name is hardcoded anywhere.
"""

from __future__ import annotations

import logging
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from langchain_core.documents import Document

logger = logging.getLogger(__name__)

PPTX_EXTENSIONS = {".pptx"}
_PPTX_SLIDE_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
_PPTX_TEXT_TAG = "{http://schemas.openxmlformats.org/drawingml/2006/main}t"


def _shape_text(shape) -> str:
    """Collect text from a shape, including nested groups and tables."""
    texts: list[str] = []
    if getattr(shape, "has_text_frame", False) and shape.text_frame:
        text = shape.text_frame.text.strip()
        if text:
            texts.append(text)
    if getattr(shape, "has_table", False) and shape.has_table:
        table = shape.table
        rows = []
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            rows.append(" | ".join(cells))
        if rows:
            texts.append("\n".join(rows))
    if getattr(shape, "shape_type", None) is not None and str(getattr(shape, "shape_type", "")).endswith("GROUP"):
        for child in getattr(shape, "shapes", []):
            texts.extend(_shape_text(child))
    return [text for text in texts if text]


def _slide_title(slide) -> str | None:
    """Best-effort slide title: the title placeholder, else the first line."""
    try:
        if slide.shapes.title is not None:
            title = slide.shapes.title.text.strip()
            if title:
                return title
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame:
                text = shape.text_frame.text.strip()
                if text:
                    return text.splitlines()[0].strip()
    except Exception:  # pragma: no cover - title is best-effort
        return None
    return None


def _embedded_images(slide, filename: str) -> list[dict]:
    """OCR + vision for images embedded on a slide. Returns evidence info."""
    from backend.services.image_loader import extract_image_bytes_evidence

    ocr_docs: list[dict] = []
    for shape in slide.shapes:
        if not hasattr(shape, "image"):
            continue
        try:
            image = shape.image
            data = image.blob
            evidence = extract_image_bytes_evidence(data, filename)
        except Exception as exc:  # pragma: no cover
            logger.debug("pptx_image_read_failed", extra={"error": str(exc)})
            continue
        text = evidence.get("text") or ""
        if not text:
            continue
        ocr_docs.append(
            {
                "content": text,
                "text_origin": evidence.get("text_origin", "embedded_image_metadata"),
                "ocr_text": evidence.get("ocr_text", ""),
                "visual_analysis": evidence.get("visual_analysis", ""),
                "vision_status": evidence.get("vision_status", "unavailable"),
                "vision_model": evidence.get("vision_model"),
                "vision_cached": bool(evidence.get("vision_cached")),
                "vision_time_ms": evidence.get("vision_time_ms", 0.0),
                "ocr_time_ms": evidence.get("ocr_time_ms", 0.0),
            }
        )
    return ocr_docs


def load_pptx(file: Path) -> list[Document]:
    """Load every slide of a PPTX as Documents carrying slide metadata."""
    try:
        from pptx import Presentation
    except ImportError:  # Keep PPTX text ingestion available in minimal deployments.
        return _load_pptx_xml(file)

    file = Path(file)
    presentation = Presentation(str(file))
    documents: list[Document] = []
    title = file.stem

    for slide_index, slide in enumerate(presentation.slides, start=1):
        slide_title = _slide_title(slide)
        body = [_shape_text(shape) for shape in slide.shapes]
        text_blocks = [block for blocks in body for block in blocks]
        slide_text = "\n\n".join(text_blocks)
        ocr_docs = _embedded_images(slide, file.name)

        core_metadata = {
            "source": str(file),
            "filename": file.name,
            "path": str(file),
            "document_title": title,
            "content_type": "presentation",
            "source_type": "presentation",
            "file_extension": ".pptx",
            "slide": slide_index,
            "slide_index": slide_index - 1,
            "section": slide_title,
        }

        if slide_text:
            documents.append(
                Document(page_content=slide_text, metadata={**core_metadata, "text_origin": "slide_text"})
            )
        for ocr in ocr_docs:
            documents.append(
                Document(
                    page_content=ocr["content"],
                    metadata={
                        **core_metadata,
                        "text_origin": ocr["text_origin"],
                        "ocr_text": ocr["ocr_text"],
                        "visual_analysis": ocr["visual_analysis"],
                        "vision_status": ocr["vision_status"],
                        "vision_model": ocr["vision_model"],
                        "vision_cached": ocr["vision_cached"],
                        "vision_time_ms": ocr["vision_time_ms"],
                        "ocr_time_ms": ocr["ocr_time_ms"],
                        "page": slide_index,
                    },
                )
            )

    return documents


def _load_pptx_xml(file: Path) -> list[Document]:
    """Extract slide text with stdlib XML when python-pptx is unavailable.

    A .pptx file is an Open XML ZIP package. This fallback retains slide text,
    ordering, titles and citation metadata; image OCR remains available through
    the full python-pptx path when that optional package is installed.
    """
    file = Path(file)
    try:
        with zipfile.ZipFile(file) as archive:
            slide_parts = sorted(
                ((int(match.group(1)), name) for name in archive.namelist() if (match := _PPTX_SLIDE_RE.match(name))),
                key=lambda item: item[0],
            )
            title = file.stem
            documents: list[Document] = []
            for slide_index, part_name in slide_parts:
                root = ElementTree.fromstring(archive.read(part_name))
                text_blocks = [node.text or "" for node in root.iter(_PPTX_TEXT_TAG) if (node.text or "").strip()]
                slide_text = "\n".join(text_blocks).strip()
                if not slide_text:
                    continue
                slide_title = text_blocks[0].strip().splitlines()[0]
                documents.append(
                    Document(
                        page_content=slide_text,
                        metadata={
                            "source": str(file),
                            "filename": file.name,
                            "path": str(file),
                            "document_title": title,
                            "content_type": "presentation",
                            "source_type": "presentation",
                            "file_extension": ".pptx",
                            "slide": slide_index,
                            "slide_index": slide_index - 1,
                            "section": slide_title,
                            "text_origin": "pptx_xml",
                        },
                    )
                )
            return documents
    except (OSError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise ValueError(f"Could not read PowerPoint presentation: {exc}") from exc
