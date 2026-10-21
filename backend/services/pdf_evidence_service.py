"""PDF Evidence Service.

Generates full-page PDF evidence documents with pale-pink evidence highlighting,
multi-source page combination, traceability headers, and compact evidence index.
Derived generically from retrieved citations and document metadata.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF

from backend.services.upload_workspace_service import UPLOADS_ROOT

logger = logging.getLogger(__name__)

def is_pdf_source(filename: str) -> bool:
    """Check if filename represents a PDF document."""
    return Path(str(filename)).suffix.lower() == ".pdf"

# Pale-pink color specification (#F8DDE6)
# R: 248/255 = 0.9725, G: 221/255 = 0.8667, B: 230/255 = 0.9020
PALE_PINK_FILL = (248 / 255.0, 221 / 255.0, 230 / 255.0)
PALE_PINK_STROKE = (244 / 255.0, 167 / 255.0, 187 / 255.0)
PALE_PINK_OPACITY = 0.55


def normalize_citation_filename(citation: dict[str, Any]) -> str:
    """Extract clean filename from citation metadata."""
    name = (
        citation.get("documentName")
        or citation.get("document_name")
        or citation.get("filename")
        or citation.get("source_file")
        or citation.get("path")
        or ""
    )
    parts = re.split(r"[/\\]", str(name).strip())
    return parts[-1] if parts else ""


def normalize_citation_page(citation: dict[str, Any]) -> int:
    """Extract 1-based page number from citation metadata."""
    page = (
        citation.get("pageNumber")
        or citation.get("page")
        or citation.get("page_number")
        or (citation.get("metadata") or {}).get("page")
        or (citation.get("metadata") or {}).get("page_number")
    )
    try:
        val = int(page)
        return max(1, val)
    except (TypeError, ValueError):
        return 1


def extract_evidence_snippets(citation: dict[str, Any]) -> list[str]:
    """Collect candidate supporting text snippets from citation."""
    snippets: list[str] = []
    
    # 1. Explicit highlight spans
    spans = citation.get("highlight_spans") or (citation.get("metadata") or {}).get("highlight_spans")
    if isinstance(spans, list):
        for s in spans:
            if isinstance(s, str) and len(s.strip()) > 3:
                snippets.append(s.strip())
            elif isinstance(s, dict) and s.get("text"):
                snippets.append(str(s["text"]).strip())

    # 2. Specific evidence sentence/passage
    evidence = citation.get("evidence") or citation.get("preview")
    if evidence and isinstance(evidence, str) and len(evidence.strip()) > 5:
        snippets.append(evidence.strip())

    # 3. Full chunk text
    chunk_text = citation.get("chunk_text") or citation.get("text")
    if chunk_text and isinstance(chunk_text, str) and len(chunk_text.strip()) > 5:
        snippets.append(chunk_text.strip())

    return snippets


def extract_evidence_summary(citation: dict[str, Any], max_len: int = 85) -> str:
    """Derive a concise, human-readable summary of why this citation supports the answer."""
    # Check for explicit section or preview
    section = citation.get("section") or (citation.get("metadata") or {}).get("section")
    if section and str(section).strip():
        sec_clean = re.sub(r"^#+\s*", "", str(section)).strip()
        if len(sec_clean) <= max_len:
            return sec_clean

    text = citation.get("preview") or citation.get("evidence") or citation.get("chunk_text") or ""
    text_clean = " ".join(re.sub(r"[#*_`|]", " ", str(text)).split())
    
    # Try getting the first clean sentence
    sentences = re.split(r"(?<=[.!?])\s+", text_clean)
    if sentences and len(sentences[0].strip()) > 8:
        first = sentences[0].strip()
        if len(first) <= max_len:
            return first
        return first[:max_len - 3].rsplit(" ", 1)[0] + "..."

    if text_clean:
        if len(text_clean) <= max_len:
            return text_clean
        return text_clean[:max_len - 3].rsplit(" ", 1)[0] + "..."

    doc_name = normalize_citation_filename(citation)
    clean_stem = Path(doc_name).stem.replace("_", " ").replace("-", " ").title()
    return f"{clean_stem} reference"


def search_text_on_page(page: fitz.Page, query_text: str) -> list[fitz.Rect]:
    """Robustly locate text on a PDF page, accounting for line breaks and whitespace."""
    clean = " ".join(query_text.split())
    if not clean or len(clean) < 3:
        return []

    # 1. Direct search
    try:
        rects = page.search_for(clean)
        if rects:
            return rects
    except Exception:
        pass

    # 2. Case-insensitive search if available
    try:
        rects = page.search_for(clean, flags=fitz.TEXT_CASEFOLD)
        if rects:
            return rects
    except Exception:
        pass

    # 3. Sentence or clause splitting for multi-line passages
    clauses = [
        c.strip()
        for c in re.split(r"[,;:\n\r—]+", clean)
        if len(c.strip()) >= 8
    ]
    matched: list[fitz.Rect] = []
    for clause in clauses:
        try:
            r = page.search_for(clause)
            if r:
                matched.extend(r)
        except Exception:
            continue
    if matched:
        return deduplicate_rects(matched)

    # 4. Rolling word-window fallback (5 words)
    words = clean.split()
    if len(words) >= 5:
        for i in range(0, min(len(words) - 4, 25), 3):
            phrase = " ".join(words[i : i + 5])
            try:
                r = page.search_for(phrase)
                if r:
                    matched.extend(r)
            except Exception:
                continue

    return deduplicate_rects(matched)


def deduplicate_rects(rects: list[fitz.Rect]) -> list[fitz.Rect]:
    """Merge overlapping bounding boxes for clean highlighting."""
    if not rects:
        return []
    merged: list[fitz.Rect] = []
    for r in rects:
        expanded = False
        for i, m in enumerate(merged):
            # Check if boxes intersect or are on the same line and very close horizontally
            if m.intersects(r) or (abs(m.y0 - r.y0) < 3 and abs(m.y1 - r.y1) < 3 and (m.x1 >= r.x0 - 4 and r.x1 >= m.x0 - 4)):
                merged[i] = m | r
                expanded = True
                break
        if not expanded:
            merged.append(r)
    return merged


def apply_pale_pink_highlights(page: fitz.Page, rects: list[fitz.Rect]) -> None:
    """Apply soft pale-pink highlight overlays and PDF annotations."""
    if not rects:
        return

    # Draw translucent rectangle directly onto PDF canvas (visible in all viewers)
    try:
        shape = page.new_shape()
        for r in rects:
            shape.draw_rect(r)
        shape.finish(
            color=PALE_PINK_STROKE,
            fill=PALE_PINK_FILL,
            fill_opacity=PALE_PINK_OPACITY,
            width=0.5,
        )
        shape.commit(overlay=True)
    except Exception as exc:
        logger.warning("draw_highlight_shape_failed", extra={"error": str(exc)})

    # Also add standard PDF text highlight annotation for annotation-aware viewers
    for r in rects:
        try:
            annot = page.add_highlight_annot(r)
            annot.set_colors(stroke=PALE_PINK_FILL)
            annot.set_opacity(PALE_PINK_OPACITY)
            annot.update()
        except Exception:
            pass


def add_traceability_header(
    page: fitz.Page,
    combined_page_num: int,
    total_pages: int,
    source_filename: str,
    original_page_num: int,
    is_scanned: bool = False,
) -> None:
    """Add a sleek, non-obstructive traceability label at the top of an evidence page."""
    w = page.rect.width
    header_rect = fitz.Rect(16, 6, w - 16, 22)

    try:
        shape = page.new_shape()
        # Soft pill banner
        shape.draw_rect(header_rect)
        shape.finish(
            color=(0.82, 0.85, 0.90),
            fill=(0.96, 0.97, 0.99),
            fill_opacity=0.92,
            width=0.5,
        )
        shape.commit(overlay=True)
    except Exception:
        pass

    note = "  [Scanned PDF: text highlighting unavailable]" if is_scanned else ""
    label = (
        f"Combined page {combined_page_num} of {total_pages} | "
        f"Source: {source_filename} | Original PDF page {original_page_num}{note}"
    )

    try:
        page.insert_text(
            fitz.Point(24, 17),
            label,
            fontsize=8,
            color=(0.20, 0.26, 0.36),
            fontname="helv",
        )
    except Exception:
        pass


def build_evidence_index_page(
    doc: fitz.Document,
    index_entries: list[dict[str, Any]],
    question: str = "",
    answer_title: str = "",
    non_pdf_sources: list[str] | None = None,
) -> None:
    """Generate the compact Evidence Index page as Page 1 of the combined PDF."""
    page_w, page_h = 595, 842  # Standard A4
    margin = 45
    page = doc.new_page(0, width=page_w, height=page_h)
    y = margin

    # 1. Top Decorative Brand Bar
    page.draw_rect(
        fitz.Rect(margin, y, page_w - margin, y + 4),
        color=(0.14, 0.28, 0.52),
        fill=(0.14, 0.28, 0.52),
    )
    y += 24

    # 2. Main Title
    title = "Evidence Verification Index"
    page.insert_text(
        fitz.Point(margin, y),
        title,
        fontsize=16,
        fontname="helv",
        color=(0.10, 0.18, 0.36),
    )
    y += 16

    # 3. Subtitle / Traceability notice
    subtitle = "RAG1 Enterprise Assistant  |  Verified Multi-Source Evidence Document"
    page.insert_text(
        fitz.Point(margin, y),
        subtitle,
        fontsize=8.5,
        fontname="helv",
        color=(0.45, 0.48, 0.55),
    )
    y += 18

    # 4. Question / Query Box
    display_q = (question or answer_title or "Enterprise Knowledge Verification").strip()
    if display_q:
        q_box = fitz.Rect(margin, y, page_w - margin, y + 36)
        page.draw_rect(
            q_box,
            color=(0.86, 0.89, 0.94),
            fill=(0.96, 0.97, 0.99),
            width=0.75,
        )
        page.insert_text(
            fitz.Point(margin + 10, y + 14),
            "VERIFIED QUERY / TOPIC",
            fontsize=7.5,
            fontname="helv",
            color=(0.18, 0.34, 0.62),
        )
        truncated_q = display_q if len(display_q) <= 100 else display_q[:97] + "..."
        page.insert_text(
            fitz.Point(margin + 10, y + 27),
            truncated_q,
            fontsize=9.5,
            fontname="helv",
            color=(0.15, 0.18, 0.24),
        )
        y += 48

    # 5. Evidence Index Table
    col_w = [90, 180, 85, 150]  # Combined Page, Original Source, Original Page, Evidence
    x_coords = [margin]
    for w in col_w:
        x_coords.append(x_coords[-1] + w)

    table_top = y
    row_height = 24

    # Header Row
    page.draw_rect(
        fitz.Rect(margin, y, page_w - margin, y + row_height),
        color=(0.14, 0.24, 0.44),
        fill=(0.14, 0.24, 0.44),
    )
    headers = ["Combined page", "Original source", "Original page", "Evidence"]
    for i, h in enumerate(headers):
        page.insert_text(
            fitz.Point(x_coords[i] + 8, y + 16),
            h,
            fontsize=8.5,
            fontname="helv",
            color=(1.0, 1.0, 1.0),
        )
    y += row_height

    # Data Rows
    for r_idx, entry in enumerate(index_entries):
        if y > page_h - margin - 60:
            break  # Fit on index page
        bg_color = (0.98, 0.99, 1.0) if r_idx % 2 == 0 else (1.0, 1.0, 1.0)
        page.draw_rect(
            fitz.Rect(margin, y, page_w - margin, y + row_height),
            color=(0.88, 0.90, 0.94),
            fill=bg_color,
            width=0.5,
        )
        comb_str = str(entry.get("combined_page", ""))
        src_str = str(entry.get("source_filename", ""))
        orig_str = str(entry.get("original_page", ""))
        ev_str = str(entry.get("evidence_summary", ""))

        # Truncate source filename and evidence to fit
        if len(src_str) > 28:
            src_str = src_str[:25] + "..."
        if len(ev_str) > 26:
            ev_str = ev_str[:23] + "..."

        page.insert_text(fitz.Point(x_coords[0] + 8, y + 16), comb_str, fontsize=8.5, fontname="helv", color=(0.15, 0.20, 0.30))
        page.insert_text(fitz.Point(x_coords[1] + 8, y + 16), src_str, fontsize=8.5, fontname="helv", color=(0.15, 0.20, 0.30))
        page.insert_text(fitz.Point(x_coords[2] + 8, y + 16), orig_str, fontsize=8.5, fontname="helv", color=(0.15, 0.20, 0.30))
        page.insert_text(fitz.Point(x_coords[3] + 8, y + 16), ev_str, fontsize=8.5, fontname="helv", color=(0.25, 0.30, 0.40))
        y += row_height

    # Outer table border
    page.draw_rect(
        fitz.Rect(margin, table_top, page_w - margin, y),
        color=(0.80, 0.83, 0.88),
        width=0.75,
    )

    y += 24

    # 6. Non-PDF Citations Note (if applicable)
    if non_pdf_sources:
        unique_non_pdf = list(dict.fromkeys(non_pdf_sources))
        note_str = "• Non-PDF Cited Sources: " + ", ".join(unique_non_pdf) + " (previewed via dedicated tabular/data viewers)"
        page.insert_text(
            fitz.Point(margin, y),
            note_str[:120],
            fontsize=7.5,
            fontname="helv",
            color=(0.45, 0.50, 0.60),
        )
        y += 14

    # 7. Highlighting Legend
    legend_box = fitz.Rect(margin, y, margin + 14, y + 10)
    page.draw_rect(
        legend_box,
        color=PALE_PINK_STROKE,
        fill=PALE_PINK_FILL,
        width=0.5,
    )
    page.insert_text(
        fitz.Point(margin + 20, y + 8),
        "Pale-pink highlights indicate verified passages and keywords supporting the answer.",
        fontsize=8,
        fontname="helv",
        color=(0.35, 0.38, 0.45),
    )

    # 8. Bottom Footer
    footer_text = f"Combined page 1 | Evidence Verification Index | RAG1 Enterprise"
    page.insert_text(
        fitz.Point(margin, page_h - 25),
        footer_text,
        fontsize=8,
        fontname="helv",
        color=(0.50, 0.55, 0.65),
    )


def resolve_pdf_source(
    filename: str,
    workspace: str = "enterprise",
    conversation_id: str | None = None,
) -> tuple[Path | None, str]:
    """Safely resolve a cited PDF file without path traversal."""
    safe_name = Path(filename).name
    if not safe_name:
        return None, "Empty filename"

    if workspace == "upload":
        if not conversation_id:
            return None, "Conversation ID required for uploaded documents"
        candidate = UPLOADS_ROOT / conversation_id / safe_name
        if not candidate.exists() or not candidate.is_file():
            return None, f"Uploaded file '{safe_name}' not found"
        return candidate, ""

    # Enterprise workspace lookup
    from backend.services import kb_service
    candidate, reason = kb_service.resolve_source_file(safe_name)
    if candidate is None or not candidate.is_file():
        return None, kb_service.source_unavailable_message(safe_name, reason)
    return candidate, ""


def generate_combined_evidence_pdf(
    citations: list[dict[str, Any]],
    question: str = "",
    answer_title: str = "",
    workspace: str = "enterprise",
    conversation_id: str | None = None,
) -> tuple[bytes, list[dict[str, Any]]]:
    """Generate a single combined evidence PDF from cited documents.

    - Page 1: Compact Evidence Index table mapping combined pages to original sources.
    - Pages 2..N: Original PDF pages with pale-pink (#F8DDE6) highlights.
    - Preserves original page layout, dimensions, images, formatting.
    - Deduplicates repeated references to the same source page.
    - Adds non-obstructive traceability labels at page tops.
    """
    # 1. Filter citations by format
    pdf_citations: list[dict[str, Any]] = []
    non_pdf_sources: list[str] = []

    for cite in citations or []:
        doc_name = normalize_citation_filename(cite)
        stype = cite.get("source_type") or cite.get("sourceType") or ("pdf" if is_pdf_source(doc_name) else "other")
        if stype == "pdf":
            pdf_citations.append(cite)
        elif doc_name:
            non_pdf_sources.append(doc_name)

    if not pdf_citations:
        # If no PDF citations are present, return an index-only document noting the non-PDF sources
        empty_doc = fitz.open()
        build_evidence_index_page(
            empty_doc,
            index_entries=[],
            question=question,
            answer_title=answer_title,
            non_pdf_sources=non_pdf_sources,
        )
        return empty_doc.tobytes(), []

    # 2. Group citations by (filename, original_page) to eliminate duplicate pages
    grouped_pages: dict[tuple[str, int], dict[str, Any]] = {}

    for cite in pdf_citations:
        fname = normalize_citation_filename(cite)
        if not fname:
            continue
        page_num = normalize_citation_page(cite)
        key = (fname.casefold(), page_num)

        if key not in grouped_pages:
            grouped_pages[key] = {
                "source_filename": fname,
                "original_page": page_num,
                "evidence_snippets": [],
                "evidence_summary": extract_evidence_summary(cite),
                "citation": cite,
            }

        snippets = extract_evidence_snippets(cite)
        for s in snippets:
            if s not in grouped_pages[key]["evidence_snippets"]:
                grouped_pages[key]["evidence_snippets"].append(s)

    # 3. Create combined document
    combined_doc = fitz.open()

    # Reserve Page 0 for the Evidence Index (will be built after pages are assembled)
    # We will insert original pages first to calculate total pages accurately
    page_mapping: list[dict[str, Any]] = []

    for key, page_info in grouped_pages.items():
        fname = page_info["source_filename"]
        orig_page = page_info["original_page"]
        snippets = page_info["evidence_snippets"]

        candidate, error_msg = resolve_pdf_source(fname, workspace, conversation_id)
        if not candidate:
            logger.warning("evidence_source_unresolved: %s (error: %s)", fname, error_msg)
            continue

        try:
            src_doc = fitz.open(str(candidate))
        except Exception as exc:
            logger.warning("open_source_pdf_failed for %s: %s", fname, str(exc))
            continue

        if src_doc.is_encrypted:
            try:
                src_doc.authenticate("")
            except Exception:
                pass
            if src_doc.is_encrypted:
                logger.warning("source_pdf_encrypted: %s", fname)
                src_doc.close()
                continue

        total_src_pages = len(src_doc)
        if orig_page < 1 or orig_page > total_src_pages:
            logger.warning("citation_page_out_of_bounds: %s page %s (total: %s)", fname, orig_page, total_src_pages)
            src_doc.close()
            continue

        # Zero-based page index in source
        src_page_idx = orig_page - 1

        # Copy original page into combined doc
        combined_doc.insert_pdf(src_doc, from_page=src_page_idx, to_page=src_page_idx)
        dest_page_idx = len(combined_doc) - 1
        dest_page = combined_doc[dest_page_idx]

        # Check for scanned PDF
        page_text = dest_page.get_text().strip()
        is_scanned = len(page_text) == 0

        # Locate evidence and apply pale-pink highlighting
        applied = False
        if not is_scanned and snippets:
            all_rects: list[fitz.Rect] = []
            for snip in snippets:
                # Split snippet into sentences to avoid highlighting entire blocks unnecessarily
                sentences = re.split(r"(?<=[.!?])\s+", snip)
                for sent in sentences:
                    if len(sent.strip()) >= 6:
                        rects = search_text_on_page(dest_page, sent)
                        all_rects.extend(rects)

            deduped = deduplicate_rects(all_rects)
            if deduped:
                apply_pale_pink_highlights(dest_page, deduped)
                applied = True

        src_doc.close()

        # Combined page number will be (dest_page_idx + 2) because Index page will be Page 1
        comb_page_num = dest_page_idx + 2
        page_mapping.append({
            "combined_page": comb_page_num,
            "source_filename": fname,
            "original_page": orig_page,
            "evidence_summary": page_info["evidence_summary"],
            "dest_page_idx": dest_page_idx,
            "is_scanned": is_scanned,
            "highlights_applied": applied,
        })

    # Total pages including the index page
    total_combined_pages = len(combined_doc) + 1

    # Add traceability headers to each inserted evidence page
    for item in page_mapping:
        dest_page = combined_doc[item["dest_page_idx"]]
        add_traceability_header(
            dest_page,
            combined_page_num=item["combined_page"],
            total_pages=total_combined_pages,
            source_filename=item["source_filename"],
            original_page_num=item["original_page"],
            is_scanned=item["is_scanned"],
        )

    # 4. Insert the Evidence Index as Page 1 (index 0)
    build_evidence_index_page(
        combined_doc,
        index_entries=page_mapping,
        question=question,
        answer_title=answer_title,
        non_pdf_sources=non_pdf_sources,
    )

    pdf_bytes = combined_doc.tobytes()
    combined_doc.close()

    # Index entry for Page 1 itself
    final_mapping = [
        {
            "combined_page": 1,
            "source_filename": "Evidence Index",
            "original_page": 1,
            "evidence_summary": "Evidence Verification Index",
            "highlights_applied": False,
            "is_scanned": False,
        }
    ] + [
        {
            "combined_page": m["combined_page"],
            "source_filename": m["source_filename"],
            "original_page": m["original_page"],
            "evidence_summary": m["evidence_summary"],
            "highlights_applied": m["highlights_applied"],
            "is_scanned": m["is_scanned"],
        }
        for m in page_mapping
    ]

    return pdf_bytes, final_mapping
