"""PDF Report Generation Service.

Generates clean, structured PDF reports from verified RAG answers, tables,
and source citations using PyMuPDF (fitz).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

import fitz


def derive_report_title(question: str, content: str = "") -> str:
    """Derive a concise, descriptive report title dynamically without hardcoding."""
    # 1. If content contains a markdown heading like '### Project Orion Team', use that
    heading_match = re.search(r"^#{1,3}\s+(.+)$", content, re.MULTILINE)
    if heading_match:
        heading = re.sub(r"[\*_`#]", "", heading_match.group(1)).strip()
        if heading.lower().endswith("report"):
            return heading
        return f"{heading} Report"

    # 2. Derive from the question / query
    q = (question or "").strip()
    # Strip email and command prefixes
    q = re.sub(r"(?i)\b(send|email|mail|generate|give me a|give me|prepare|create)\b", "", q)
    q = re.sub(r"(?i)\b(report (on|about|for)|report|this to|to)\s+[\w.+-]+@[\w.-]+\.\w+", "", q)
    q = re.sub(r"(?i)\b(send this to|email to|mail to|send to)\b.*$", "", q)
    q = re.sub(r"(?i)\b(report on|report for|report about|information on|details on)\b", "", q)
    q = re.sub(r"[?!.:;]+", "", q).strip()

    words = [w.capitalize() for w in q.split() if w.lower() not in ("what", "is", "the", "are", "their", "and", "who", "where", "how", "many", "all", "of", "a", "an", "in", "on", "for", "with")]
    if words:
        base_title = " ".join(words[:6])
        if not base_title.lower().endswith("report"):
            return f"{base_title} Report"
        return base_title

    return "Enterprise Intelligence Report"


def sanitize_filename(title: str) -> str:
    """Convert report title into a safe, valid PDF filename."""
    t = (title or "").strip()
    if t.lower().endswith(".pdf"):
        t = t[:-4]
    clean = re.sub(r"[^\w\s-]", "", t).strip()
    clean = re.sub(r"[-\s]+", "_", clean)
    if not clean:
        clean = "Report"
    return f"{clean}.pdf"


def generate_pdf_report(
    title: str,
    content: str,
    citations: list[str] | None = None,
    citation_details: list[dict[str, Any]] | None = None,
    metadata: dict[str, Any] | None = None,
) -> bytes:
    """Generate a clean, structured PDF report from verified RAG content."""
    doc = fitz.open()
    page_w, page_h = 595, 842  # Standard A4
    margin = 50

    def add_page():
        return doc.new_page(width=page_w, height=page_h)

    page = add_page()
    y = margin

    # Decorative header bar
    page.draw_rect(
        fitz.Rect(margin, y, page_w - margin, y + 4),
        color=(0.12, 0.30, 0.58),
        fill=(0.12, 0.30, 0.58),
    )
    y += 22

    # Title
    display_title = title[:75]
    page.insert_text(
        fitz.Point(margin, y),
        display_title,
        fontsize=16,
        color=(0.1, 0.18, 0.36),
    )
    y += 16

    # Subtitle / Generation timestamp
    gen_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    subtitle = f"Generated: {gen_time} | Enterprise Knowledge Base Intelligence"
    page.insert_text(
        fitz.Point(margin, y),
        subtitle,
        fontsize=8.5,
        color=(0.45, 0.45, 0.45),
    )
    y += 16

    # Divider line
    page.draw_line(
        fitz.Point(margin, y),
        fitz.Point(page_w - margin, y),
        color=(0.8, 0.82, 0.86),
        width=0.75,
    )
    y += 18

    # Content body
    lines = content.splitlines()
    for line in lines:
        st = line.strip()
        if not st:
            y += 6
            continue

        # Check for page boundary
        if y > page_h - margin - 40:
            page = add_page()
            y = margin

        if st.startswith("###") or st.startswith("##") or st.startswith("#"):
            h_text = st.lstrip("#").strip()
            y += 6
            if y > page_h - margin - 35:
                page = add_page()
                y = margin
            page.insert_text(
                fitz.Point(margin, y),
                h_text,
                fontsize=12,
                color=(0.12, 0.25, 0.48),
            )
            y += 16
        elif st.startswith("|"):
            # Table row or separator
            if "---" in st:
                page.draw_line(
                    fitz.Point(margin, y - 2),
                    fitz.Point(page_w - margin, y - 2),
                    color=(0.75, 0.75, 0.75),
                    width=0.5,
                )
                y += 8
            else:
                page.insert_text(
                    fitz.Point(margin + 5, y),
                    st,
                    fontsize=8.5,
                    color=(0.2, 0.2, 0.2),
                )
                y += 13
        elif st.startswith("- ") or st.startswith("* "):
            b_text = st[2:]
            page.draw_circle(
                fitz.Point(margin + 6, y - 3),
                1.5,
                fill=(0.18, 0.38, 0.68),
                color=(0.18, 0.38, 0.68),
            )
            rect = fitz.Rect(margin + 16, y - 9, page_w - margin, y + 25)
            page.insert_textbox(
                rect,
                b_text,
                fontsize=9.5,
                color=(0.2, 0.2, 0.2),
            )
            y += 16
        else:
            rect = fitz.Rect(margin, y - 9, page_w - margin, y + 60)
            page.insert_textbox(
                rect,
                st,
                fontsize=9.5,
                color=(0.2, 0.2, 0.2),
            )
            y += 16

    # Sources & Citations Section
    all_citations = list(citations or [])
    if not all_citations and citation_details:
        for cd in citation_details:
            doc_name = cd.get("documentName") or cd.get("document_name") or cd.get("filename") or cd.get("title")
            loc = cd.get("location")
            if doc_name:
                cite_str = f"{doc_name} ({loc})" if loc else doc_name
                if cite_str not in all_citations:
                    all_citations.append(cite_str)

    all_citations = list(dict.fromkeys(all_citations))

    if all_citations:
        y += 15
        if y > page_h - margin - 55:
            page = add_page()
            y = margin
        page.draw_line(
            fitz.Point(margin, y),
            fitz.Point(page_w - margin, y),
            color=(0.8, 0.82, 0.86),
            width=0.75,
        )
        y += 16
        page.insert_text(
            fitz.Point(margin, y),
            "Sources & Verified References",
            fontsize=11,
            color=(0.12, 0.25, 0.48),
        )
        y += 14
        for cite in all_citations:
            if y > page_h - margin - 20:
                page = add_page()
                y = margin
            page.insert_text(
                fitz.Point(margin + 10, y),
                f"•  {cite}",
                fontsize=8.5,
                color=(0.4, 0.4, 0.4),
            )
            y += 12

    return doc.tobytes()
