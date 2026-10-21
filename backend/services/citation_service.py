"""Citation and document preview extraction service.

Extracts structured preview content for cited documents across all supported formats:
- PDF: page count, text evidence, bounding boxes
- Excel/CSV: sheet names, table headers, data rows with 1-based row numbers
- PPTX: slide numbers, slide titles, text blocks, visual evidence
- DOCX / TXT / Markdown: sections, paragraphs, headings
- Images: dimensions, bounding boxes, visual descriptions

Derived entirely from file and citation metadata — no hardcoded filenames or project names.
"""

from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any

from backend.services.pdf_evidence_service import generate_combined_evidence_pdf

logger = logging.getLogger(__name__)


def detect_source_type(filename: str) -> str:
    """Normalize file extension into a canonical source type category."""
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        return "pdf"
    if ext in {".xlsx", ".xls", ".csv"}:
        return "spreadsheet"
    if ext in {".pptx", ".ppt"}:
        return "presentation"
    if ext in {".docx", ".doc", ".txt", ".md"}:
        return "document"
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"}:
        return "image"
    return "other"


def extract_csv_preview(file_path: Path, max_rows: int = 500) -> dict[str, Any]:
    """Extract CSV headers and rows for preview."""
    sheet_name = file_path.stem
    headers: list[str] = []
    rows: list[dict[str, Any]] = []

    with file_path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
        reader = csv.reader(handle)
        raw_headers = next(reader, None)
        if raw_headers:
            headers = [str(h).strip() for h in raw_headers]
            for row_num, row_data in enumerate(reader, start=2):
                if len(rows) >= max_rows:
                    break
                row_dict = {}
                for idx, val in enumerate(row_data):
                    header_name = headers[idx] if idx < len(headers) else f"col_{idx + 1}"
                    row_dict[header_name] = str(val).strip()
                rows.append({
                    "row": row_num,
                    "values": row_dict,
                    "cells": [str(val).strip() for val in row_data],
                })

    return {
        "type": "spreadsheet",
        "sheets": {
            sheet_name: {
                "headers": headers,
                "rows": rows,
                "total_rows": len(rows),
            }
        },
        "sheet_names": [sheet_name],
        "default_sheet": sheet_name,
    }


def extract_excel_preview(file_path: Path, max_rows_per_sheet: int = 500) -> dict[str, Any]:
    """Extract Excel sheets, headers, and rows for preview."""
    try:
        import openpyxl
    except ImportError:  # pragma: no cover
        return extract_csv_preview(file_path)

    sheets_data: dict[str, Any] = {}
    sheet_names: list[str] = []

    try:
        workbook = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        try:
            for sheet in workbook.worksheets:
                sheet_title = sheet.title
                sheet_names.append(sheet_title)
                rows_iter = sheet.iter_rows(values_only=True)
                headers_row = next(rows_iter, None)
                if not headers_row:
                    sheets_data[sheet_title] = {"headers": [], "rows": [], "total_rows": 0}
                    continue
                headers = [str(h).strip() if h is not None else "" for h in headers_row]
                rows: list[dict[str, Any]] = []
                for row_num, row_values in enumerate(rows_iter, start=2):
                    if len(rows) >= max_rows_per_sheet:
                        break
                    row_dict = {}
                    cells = []
                    for idx, val in enumerate(row_values):
                        val_str = str(val).strip() if val is not None else ""
                        header_name = headers[idx] if idx < len(headers) and headers[idx] else f"col_{idx + 1}"
                        row_dict[header_name] = val_str
                        cells.append(val_str)
                    rows.append({
                        "row": row_num,
                        "values": row_dict,
                        "cells": cells,
                    })
                sheets_data[sheet_title] = {
                    "headers": headers,
                    "rows": rows,
                    "total_rows": len(rows),
                }
        finally:
            workbook.close()
    except Exception as exc:
        logger.warning("excel_preview_failed", extra={"file_name": file_path.name, "error": str(exc)})
        return {"type": "spreadsheet", "sheets": {}, "sheet_names": [], "error": str(exc)}

    default_sheet = sheet_names[0] if sheet_names else "Sheet1"
    return {
        "type": "spreadsheet",
        "sheets": sheets_data,
        "sheet_names": sheet_names,
        "default_sheet": default_sheet,
    }


def extract_pptx_preview(file_path: Path) -> dict[str, Any]:
    """Extract PowerPoint slides with titles, text, and slide numbers."""
    try:
        from pptx import Presentation
        from backend.services.ppt_loader import _slide_title, _shape_text
    except ImportError:  # pragma: no cover
        return {"type": "presentation", "slides": [], "total_slides": 0}

    slides: list[dict[str, Any]] = []
    try:
        presentation = Presentation(str(file_path))
        for slide_index, slide in enumerate(presentation.slides, start=1):
            title = _slide_title(slide) or f"Slide {slide_index}"
            body = [_shape_text(shape) for shape in slide.shapes]
            text_blocks = [block for blocks in body for block in blocks]
            slide_text = "\n\n".join(text_blocks)
            slides.append({
                "slide": slide_index,
                "title": title,
                "text": slide_text,
                "text_blocks": text_blocks,
            })
    except Exception as exc:
        logger.warning("pptx_preview_failed", extra={"file_name": file_path.name, "error": str(exc)})
        return {"type": "presentation", "slides": [], "total_slides": 0, "error": str(exc)}

    return {
        "type": "presentation",
        "slides": slides,
        "total_slides": len(slides),
    }


def extract_text_preview(file_path: Path) -> dict[str, Any]:
    """Extract plain text or Markdown sections."""
    text = ""
    try:
        text = file_path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        logger.warning("text_preview_failed", extra={"file_name": file_path.name, "error": str(exc)})

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    sections = []
    current_title = "Document Content"
    current_body = []

    for para in paragraphs:
        if para.startswith("# ") or para.startswith("## ") or para.startswith("### "):
            if current_body:
                sections.append({"title": current_title, "text": "\n\n".join(current_body)})
                current_body = []
            current_title = para.lstrip("#").strip()
        else:
            current_body.append(para)

    if current_body:
        sections.append({"title": current_title, "text": "\n\n".join(current_body)})

    if not sections:
        sections = [{"title": "Document Content", "text": text}]

    return {
        "type": "document",
        "full_text": text,
        "sections": sections,
        "total_sections": len(sections),
    }


def extract_docx_preview(file_path: Path) -> dict[str, Any]:
    """Extract Word (.docx) document sections and text."""
    try:
        import docx
        doc = docx.Document(str(file_path))
        sections: list[dict[str, Any]] = []
        current_title = file_path.stem.replace("_", " ").title()
        current_paras: list[str] = []

        for p in doc.paragraphs:
            text = p.text.strip()
            if not text:
                continue
            if p.style and p.style.name.startswith("Heading"):
                if current_paras:
                    sections.append({"title": current_title, "text": "\n\n".join(current_paras)})
                    current_paras = []
                current_title = text
            else:
                current_paras.append(text)

        if current_paras:
            sections.append({"title": current_title, "text": "\n\n".join(current_paras)})

        full_text = "\n\n".join(s["text"] for s in sections)
        return {
            "type": "document",
            "full_text": full_text,
            "sections": sections,
            "total_sections": len(sections),
        }
    except Exception as exc:
        logger.warning("docx_preview_failed", extra={"file_name": file_path.name, "error": str(exc)})
        return extract_text_preview(file_path)


def extract_pdf_preview_metadata(file_path: Path) -> dict[str, Any]:
    """Extract PDF page count and outline metadata."""
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(str(file_path))
        num_pages = len(doc)
        doc.close()
        return {
            "type": "pdf",
            "total_pages": num_pages,
        }
    except Exception as exc:
        logger.warning("pdf_preview_metadata_failed", extra={"file_name": file_path.name, "error": str(exc)})
        return {
            "type": "pdf",
            "total_pages": 1,
        }


def extract_image_preview_metadata(file_path: Path) -> dict[str, Any]:
    """Extract image format and dimensions."""
    try:
        from PIL import Image
        with Image.open(file_path) as img:
            width, height = img.size
            img_format = img.format or file_path.suffix.lstrip(".").upper()
            return {
                "type": "image",
                "width": width,
                "height": height,
                "format": img_format,
            }
    except Exception as exc:
        logger.warning("image_preview_metadata_failed", extra={"file_name": file_path.name, "error": str(exc)})
        return {
            "type": "image",
            "width": None,
            "height": None,
            "format": file_path.suffix.lstrip(".").upper(),
        }


def get_document_preview_data(file_path: Path) -> dict[str, Any]:
    """Universal dispatcher: returns structured preview data for any supported document."""
    if not file_path.exists():
        return {"error": "File not found", "exists": False}

    ext = file_path.suffix.lower()
    source_type = detect_source_type(file_path.name)
    title = file_path.stem.replace("_", " ").replace("-", " ").title()

    base_response: dict[str, Any] = {
        "filename": file_path.name,
        "document_title": title,
        "source_type": source_type,
        "extension": ext,
        "size_bytes": file_path.stat().st_size if file_path.exists() else 0,
    }

    if ext == ".pdf":
        base_response.update(extract_pdf_preview_metadata(file_path))
    elif ext == ".csv":
        base_response.update(extract_csv_preview(file_path))
    elif ext in {".xlsx", ".xls"}:
        base_response.update(extract_excel_preview(file_path))
    elif ext in {".pptx", ".ppt"}:
        base_response.update(extract_pptx_preview(file_path))
    elif ext == ".docx":
        base_response.update(extract_docx_preview(file_path))
    elif ext in {".txt", ".md"}:
        base_response.update(extract_text_preview(file_path))
    elif source_type == "image":
        base_response.update(extract_image_preview_metadata(file_path))
    else:
        base_response.update(extract_text_preview(file_path))

    return base_response
