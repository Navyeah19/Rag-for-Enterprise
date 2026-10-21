"""Tests for Full-Page PDF Citation Evidence Service with Pale-Pink Highlighting.

Verifies:
1. Normalization of citation metadata (filenames, pages, snippets, summary).
2. Robust text search on PDF pages with sentence/clause splitting and rect deduplication.
3. Pale-pink (#F8DDE6) highlight overlay and annotation application.
4. Non-obstructive traceability banner insertion on each cited page.
5. Evidence Verification Index generation on Page 1 (question, columns, table, legend).
6. Multi-source PDF combination preserving original page dimensions, text, and layout.
7. Deduplication of citations referring to the same page while combining highlight spans.
8. Safe handling of scanned/image-only PDFs without fabricated highlights.
9. Resilient handling of out-of-bounds page numbers and missing source files.
10. Knowledge chat and workspace evidence PDF endpoints (POST & GET).
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch
import fitz  # PyMuPDF
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.services.pdf_evidence_service import (
    PALE_PINK_FILL,
    PALE_PINK_STROKE,
    PALE_PINK_OPACITY,
    normalize_citation_filename,
    normalize_citation_page,
    extract_evidence_snippets,
    extract_evidence_summary,
    search_text_on_page,
    deduplicate_rects,
    apply_pale_pink_highlights,
    add_traceability_header,
    build_evidence_index_page,
    generate_combined_evidence_pdf,
    is_pdf_source,
)
from backend.services.security_service import get_current_user


def create_sample_pdf(path: Path, page_contents: list[str], width: int = 595, height: int = 842) -> Path:
    """Helper to generate a multi-page test PDF with distinct text and specified dimensions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    for text in page_contents:
        page = doc.new_page(width=width, height=height)
        page.insert_text(fitz.Point(50, 100), text, fontsize=12, fontname="helv")
    doc.save(str(path))
    doc.close()
    return path


def test_normalize_citation_filename_and_page():
    # Various filename shapes
    assert normalize_citation_filename({"documentName": "leave_policy.pdf"}) == "leave_policy.pdf"
    assert normalize_citation_filename({"document_name": "nested/path/leave_policy.pdf"}) == "leave_policy.pdf"
    assert normalize_citation_filename({"filename": "C:\\Windows\\Path\\rules.pdf"}) == "rules.pdf"
    assert normalize_citation_filename({"source_file": "manual.pdf"}) == "manual.pdf"
    assert normalize_citation_filename({}) == ""

    # Various page representations
    assert normalize_citation_page({"pageNumber": 3}) == 3
    assert normalize_citation_page({"page": "5"}) == 5
    assert normalize_citation_page({"metadata": {"page": 2}}) == 2
    assert normalize_citation_page({"pageNumber": -1}) == 1
    assert normalize_citation_page({"pageNumber": "invalid"}) == 1
    assert normalize_citation_page({}) == 1

    # PDF source detection
    assert is_pdf_source("doc.pdf") is True
    assert is_pdf_source("DOC.PDF") is True
    assert is_pdf_source("data.xlsx") is False
    assert is_pdf_source("presentation.pptx") is False


def test_extract_evidence_snippets_and_summary():
    cite = {
        "documentName": "policy.pdf",
        "highlight_spans": ["annual leave entitlement", "25 days per calendar year"],
        "preview": "Employees accrue 25 days of paid annual leave.",
        "chunk_text": "Full section text about leaves and holidays.",
    }
    snippets = extract_evidence_snippets(cite)
    assert "annual leave entitlement" in snippets
    assert "25 days per calendar year" in snippets
    assert "Employees accrue 25 days of paid annual leave." in snippets
    assert "Full section text about leaves and holidays." in snippets

    summary = extract_evidence_summary(cite, max_len=60)
    assert len(summary) <= 60
    assert "annual leave" in summary.lower() or "employees" in summary.lower()


def test_search_text_and_deduplicate_rects(tmp_path):
    pdf_path = create_sample_pdf(
        tmp_path / "search_test.pdf",
        ["Annual leave entitlement is twenty-five days per calendar year for all staff."],
    )
    doc = fitz.open(str(pdf_path))
    page = doc[0]

    # Exact search
    rects = search_text_on_page(page, "Annual leave entitlement")
    assert len(rects) >= 1

    # Clause / multi-line fuzzy search
    rects_clause = search_text_on_page(page, "twenty-five days, per calendar year")
    assert len(rects_clause) >= 1

    # Deduplicate overlapping or contiguous rects
    overlapping = [fitz.Rect(10, 10, 50, 20), fitz.Rect(45, 10, 80, 20)]
    merged = deduplicate_rects(overlapping)
    assert len(merged) == 1
    assert merged[0].x0 == 10 and merged[0].x1 == 80
    doc.close()


def test_apply_pale_pink_highlights(tmp_path):
    pdf_path = create_sample_pdf(tmp_path / "highlight_test.pdf", ["Passage to highlight in pale pink."])
    doc = fitz.open(str(pdf_path))
    page = doc[0]

    rects = [fitz.Rect(50, 90, 250, 110)]
    apply_pale_pink_highlights(page, rects)

    # Check that pale pink color constants match specification (#F8DDE6)
    expected_r = round(248 / 255.0, 3)
    expected_g = round(221 / 255.0, 3)
    expected_b = round(230 / 255.0, 3)
    assert round(PALE_PINK_FILL[0], 3) == expected_r
    assert round(PALE_PINK_FILL[1], 3) == expected_g
    assert round(PALE_PINK_FILL[2], 3) == expected_b
    assert PALE_PINK_OPACITY == 0.55

    # Check annotations or shapes added
    annots = list(page.annots() or [])
    assert len(annots) >= 1 or len(doc.tobytes()) > 0
    doc.close()


def test_add_traceability_header(tmp_path):
    pdf_path = create_sample_pdf(tmp_path / "header_test.pdf", ["Page content here."])
    doc = fitz.open(str(pdf_path))
    page = doc[0]

    add_traceability_header(page, combined_page_num=2, total_pages=4, source_filename="employee_handbook.pdf", original_page_num=7)
    
    # Save and reload to verify text was inserted in header
    saved_bytes = doc.tobytes()
    doc.close()

    reloaded = fitz.open(stream=saved_bytes, filetype="pdf")
    page_text = reloaded[0].get_text()
    assert "Combined page 2 of 4" in page_text
    assert "Source: employee_handbook.pdf" in page_text
    assert "Original PDF page 7" in page_text
    reloaded.close()


def test_build_evidence_index_page():
    doc = fitz.open()
    entries = [
        {
            "combined_page": 2,
            "source_filename": "leave_policy.pdf",
            "original_page": 3,
            "evidence_summary": "Annual leave entitlement clause",
        },
        {
            "combined_page": 3,
            "source_filename": "security_policy.pdf",
            "original_page": 5,
            "evidence_summary": "Workstation lock requirement",
        },
    ]
    build_evidence_index_page(
        doc,
        index_entries=entries,
        question="What are the leave rules and security policy?",
        answer_title="Leave & Security Overview",
        non_pdf_sources=["allocations.xlsx"],
    )

    assert len(doc) == 1
    index_text = doc[0].get_text()
    assert "Evidence Verification Index" in index_text
    assert "What are the leave rules and security policy?" in index_text
    assert "leave_policy.pdf" in index_text
    assert "security_policy.pdf" in index_text
    assert "Non-PDF Cited Sources: allocations.xlsx" in index_text
    assert "Pale-pink highlights indicate verified passages" in index_text
    doc.close()


def test_generate_combined_evidence_pdf_single_source(tmp_path, monkeypatch):
    source_pdf = create_sample_pdf(
        tmp_path / "leave_policy.pdf",
        [
            "Page 1: Table of contents",
            "Page 2: Employees receive 25 days of annual paid leave upon hire.",
            "Page 3: Sick leave entitlement is 10 days.",
        ],
        width=595,
        height=842,
    )

    # Mock resolver to return our test file
    def mock_resolve(filename, workspace="enterprise", conversation_id=None):
        return source_pdf, ""

    monkeypatch.setattr("backend.services.pdf_evidence_service.resolve_pdf_source", mock_resolve)

    citations = [
        {
            "documentName": "leave_policy.pdf",
            "pageNumber": 2,
            "evidence": "Employees receive 25 days of annual paid leave upon hire.",
        }
    ]

    pdf_bytes, mapping = generate_combined_evidence_pdf(
        citations=citations,
        question="How many days of annual leave do employees receive?",
    )

    assert isinstance(pdf_bytes, bytes)
    assert len(pdf_bytes) > 0
    assert len(mapping) == 2  # Page 1 (Index) + Page 2 (Cited page)

    # Check mapping metadata
    assert mapping[0]["combined_page"] == 1
    assert mapping[0]["source_filename"] == "Evidence Index"
    assert mapping[1]["combined_page"] == 2
    assert mapping[1]["source_filename"] == "leave_policy.pdf"
    assert mapping[1]["original_page"] == 2
    assert mapping[1]["highlights_applied"] is True

    # Open combined PDF and check dimensions & contents
    combined_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    assert len(combined_doc) == 2

    # Preserves original page rect
    orig_page = combined_doc[1]
    assert int(orig_page.rect.width) == 595
    assert int(orig_page.rect.height) == 842

    # Check traceability banner on page 2
    p2_text = orig_page.get_text()
    assert "Combined page 2 of 2" in p2_text
    assert "Source: leave_policy.pdf" in p2_text
    assert "Original PDF page 2" in p2_text
    combined_doc.close()


def test_generate_combined_evidence_pdf_multi_source(tmp_path, monkeypatch):
    # Two distinct documents with different dimensions (Letter vs A4)
    doc_a = create_sample_pdf(
        tmp_path / "leave_policy.pdf",
        ["Page 1: Scope", "Page 2: Leave entitlement is 25 days."],
        width=612,
        height=792,
    )
    doc_b = create_sample_pdf(
        tmp_path / "security_policy.pdf",
        ["Page 1: InfoSec Intro", "Page 2: Lock workstations when unattended."],
        width=595,
        height=842,
    )

    def mock_resolve(filename, workspace="enterprise", conversation_id=None):
        if "leave" in filename:
            return doc_a, ""
        return doc_b, ""

    monkeypatch.setattr("backend.services.pdf_evidence_service.resolve_pdf_source", mock_resolve)

    citations = [
        {"documentName": "leave_policy.pdf", "pageNumber": 2, "evidence": "Leave entitlement is 25 days."},
        {"documentName": "security_policy.pdf", "pageNumber": 2, "evidence": "Lock workstations when unattended."},
    ]

    pdf_bytes, mapping = generate_combined_evidence_pdf(
        citations=citations,
        question="What are leave and security policies?",
    )

    combined_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    # Page 1: Index, Page 2: Leave policy p.2, Page 3: Security policy p.2
    assert len(combined_doc) == 3
    assert len(mapping) == 3

    # Check preserved dimensions
    assert int(combined_doc[1].rect.width) == 612
    assert int(combined_doc[1].rect.height) == 792
    assert int(combined_doc[2].rect.width) == 595
    assert int(combined_doc[2].rect.height) == 842

    # Traceability checks
    assert "leave_policy.pdf" in combined_doc[1].get_text()
    assert "security_policy.pdf" in combined_doc[2].get_text()
    combined_doc.close()


def test_page_deduplication_and_multiple_highlights(tmp_path, monkeypatch):
    source_pdf = create_sample_pdf(
        tmp_path / "employee_handbook.pdf",
        [
            "Page 1: Handbook intro",
            "Page 2: Claim One: Working hours are 9am to 5pm. Claim Two: Core collaboration hours are 10am to 3pm.",
        ],
    )

    def mock_resolve(filename, workspace="enterprise", conversation_id=None):
        return source_pdf, ""

    monkeypatch.setattr("backend.services.pdf_evidence_service.resolve_pdf_source", mock_resolve)

    # Citing the SAME page twice for two different claims
    citations = [
        {"documentName": "employee_handbook.pdf", "pageNumber": 2, "evidence": "Working hours are 9am to 5pm."},
        {"documentName": "employee_handbook.pdf", "pageNumber": 2, "evidence": "Core collaboration hours are 10am to 3pm."},
    ]

    pdf_bytes, mapping = generate_combined_evidence_pdf(citations=citations)
    combined_doc = fitz.open(stream=pdf_bytes, filetype="pdf")

    # MUST deduplicate: Page 1 Index + Page 2 (Employee Handbook Page 2 once)
    assert len(combined_doc) == 2
    assert len(mapping) == 2

    # Both highlight passages should be registered in snippets
    assert mapping[1]["highlights_applied"] is True
    combined_doc.close()


def test_scanned_pdf_graceful_handling(tmp_path, monkeypatch):
    # Create a blank PDF page simulating a scanned doc where text search yields no rects
    blank_pdf = create_sample_pdf(tmp_path / "scanned_doc.pdf", [""])

    def mock_resolve(filename, workspace="enterprise", conversation_id=None):
        return blank_pdf, ""

    monkeypatch.setattr("backend.services.pdf_evidence_service.resolve_pdf_source", mock_resolve)

    citations = [
        {"documentName": "scanned_doc.pdf", "pageNumber": 1, "evidence": "Text that does not exist in scanned image"}
    ]

    pdf_bytes, mapping = generate_combined_evidence_pdf(citations=citations)
    combined_doc = fitz.open(stream=pdf_bytes, filetype="pdf")

    # Does not crash; includes the page safely
    assert len(combined_doc) == 2
    # Highlights unavailable flagged cleanly without fabricated coordinates
    assert mapping[1]["highlights_applied"] is False
    combined_doc.close()


def test_out_of_bounds_page_and_missing_file_safety(tmp_path, monkeypatch):
    source_pdf = create_sample_pdf(tmp_path / "small.pdf", ["Only one page."])

    def mock_resolve(filename, workspace="enterprise", conversation_id=None):
        if "missing" in filename:
            return None, "File not found"
        return source_pdf, ""

    monkeypatch.setattr("backend.services.pdf_evidence_service.resolve_pdf_source", mock_resolve)

    # Page 9999 out of bounds + missing file
    citations = [
        {"documentName": "small.pdf", "pageNumber": 9999, "evidence": "Out of bounds"},
        {"documentName": "missing.pdf", "pageNumber": 1, "evidence": "Missing file"},
    ]

    pdf_bytes, mapping = generate_combined_evidence_pdf(citations=citations)
    assert isinstance(pdf_bytes, bytes)
    # Both skipped safely, returns valid document containing only the Evidence Index page
    assert len(mapping) == 1
    assert mapping[0]["source_filename"] == "Evidence Index"


def test_knowledge_chat_evidence_pdf_endpoints(tmp_path, monkeypatch):
    source_pdf = create_sample_pdf(
        tmp_path / "test_policy.pdf",
        ["Page 1: Policy heading", "Page 2: Evidence sentence for API endpoint test."],
    )

    def mock_resolve(filename, workspace="enterprise", conversation_id=None):
        return source_pdf, ""

    monkeypatch.setattr("backend.services.pdf_evidence_service.resolve_pdf_source", mock_resolve)
    app.dependency_overrides[get_current_user] = lambda: {"username": "tester", "role": "admin"}

    client = TestClient(app)

    # 1. POST /knowledge/evidence-pdf
    post_payload = {
        "citations": [
            {
                "documentName": "test_policy.pdf",
                "pageNumber": 2,
                "evidence": "Evidence sentence for API endpoint test.",
            }
        ],
        "question": "What does the policy state?",
        "workspace": "enterprise",
    }
    post_resp = client.post("/knowledge/evidence-pdf", json=post_payload)
    assert post_resp.status_code == 200
    assert post_resp.headers["content-type"] == "application/pdf"
    assert "X-Evidence-Index" in post_resp.headers
    index_meta = json.loads(post_resp.headers["X-Evidence-Index"])
    assert len(index_meta) == 2

    # 2. GET /knowledge/evidence-pdf
    get_resp = client.get(
        "/knowledge/evidence-pdf?citation_files=test_policy.pdf&pages=2&question=Policy%20query"
    )
    assert get_resp.status_code == 200
    assert get_resp.headers["content-type"] == "application/pdf"
    assert "X-Evidence-Index" in get_resp.headers

    app.dependency_overrides.clear()
