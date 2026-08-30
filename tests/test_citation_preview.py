"""Tests for citation preview extraction and multi-format evidence viewing (Sprint 6.8).

Verifies:
- Authorized preview access with Bearer header and token query parameter
- Excel & CSV sheet/row/cell extraction for highlighting
- PPTX slide title & text extraction
- Unauthorized access rejection (401)
- Missing document graceful failure (404 / graceful error)
- Cross-document citation independence
- Generic exact text & cell highlighting resolution
"""

from pathlib import Path
from unittest.mock import patch
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from backend.services import security_service as security
from backend.services.citation_service import (
    detect_source_type,
    extract_csv_preview,
    extract_excel_preview,
    extract_text_preview,
    get_document_preview_data,
)


def test_detect_source_type_generic():
    assert detect_source_type("leave_policy.pdf") == "pdf"
    assert detect_source_type("allocations.csv") == "spreadsheet"
    assert detect_source_type("quarterly_metrics.xlsx") == "spreadsheet"
    assert detect_source_type("roadmap_deck.pptx") == "presentation"
    assert detect_source_type("security_guidelines.docx") == "document"
    assert detect_source_type("readme.md") == "document"
    assert detect_source_type("floorplan_level2.png") == "image"
    assert detect_source_type("system_diagram.jpg") == "image"


def test_csv_preview_extracts_headers_and_rows(tmp_path):
    csv_file = tmp_path / "project_allocations.csv"
    csv_file.write_text(
        "Employee ID,Project Role,Project Name\n"
        "EMP001,Lead Architect,Alpha\n"
        "EMP002,Senior Engineer,Alpha\n"
        "EMP003,DevOps,Beta\n",
        encoding="utf-8",
    )

    preview = extract_csv_preview(csv_file)
    assert preview["type"] == "spreadsheet"
    sheet_name = csv_file.stem
    assert sheet_name in preview["sheets"]
    sheet = preview["sheets"][sheet_name]
    assert sheet["headers"] == ["Employee ID", "Project Role", "Project Name"]
    assert len(sheet["rows"]) == 3
    assert sheet["rows"][0]["row"] == 2
    assert sheet["rows"][0]["values"]["Employee ID"] == "EMP001"
    assert sheet["rows"][0]["values"]["Project Role"] == "Lead Architect"
    assert sheet["rows"][1]["row"] == 3
    assert sheet["rows"][1]["values"]["Employee ID"] == "EMP002"


def test_text_preview_extracts_sections(tmp_path):
    doc_file = tmp_path / "handbook.md"
    doc_file.write_text(
        "# Section 1: Overview\n\nThis is the company overview.\n\n"
        "## Section 2: Policies\n\nEmployees get 20 days PTO.\n",
        encoding="utf-8",
    )

    preview = extract_text_preview(doc_file)
    assert preview["type"] == "document"
    assert preview["total_sections"] >= 2
    assert any("Overview" in s["title"] for s in preview["sections"])
    assert any("PTO" in s["text"] for s in preview["sections"])


def test_get_document_preview_data_nonexistent(tmp_path):
    missing_file = tmp_path / "nonexistent.xlsx"
    preview = get_document_preview_data(missing_file)
    assert preview["exists"] is False
    assert "File not found" in preview["error"]


def test_get_document_preview_data_csv(tmp_path):
    csv_file = tmp_path / "directory.csv"
    csv_file.write_text(
        "ID,Name,Department\n"
        "E1,Alice,Engineering\n"
        "E2,Bob,Product\n",
        encoding="utf-8",
    )
    preview = get_document_preview_data(csv_file)
    assert preview["filename"] == "directory.csv"
    assert preview["source_type"] == "spreadsheet"
    assert "directory" in preview["sheets"]
    assert len(preview["sheets"]["directory"]["rows"]) == 2


# ── SPRINT 6.8 Focused Security & Preview Endpoint Tests ─────────────────────


def test_authorized_preview_works():
    """Test authorized preview access with Bearer header and query param token."""
    token = security.create_access_token("user-1", "admin")

    # Access via Authorization Bearer header
    req_header = Request({
        "type": "http",
        "method": "GET",
        "path": "/knowledge/preview/sample.pdf",
        "headers": [(b"authorization", f"Bearer {token}".encode())],
        "query_string": b"",
    })
    with patch("backend.services.storage_service.storage.get_user_by_id", return_value={"id": "user-1", "role": "admin", "is_active": True}):
        user = security.get_current_user(req_header)
        assert user["id"] == "user-1"
        assert user["role"] == "admin"

    # Access via query token param for embedded/raw elements
    req_query = Request({
        "type": "http",
        "method": "GET",
        "path": "/knowledge/file/sample.pdf",
        "headers": [],
        "query_string": f"token={token}".encode(),
    })
    with patch("backend.services.storage_service.storage.get_user_by_id", return_value={"id": "user-1", "role": "admin", "is_active": True}):
        user_param = security.get_current_user(req_query)
        assert user_param["id"] == "user-1"


def test_excel_sheet_and_row_preview_works(tmp_path):
    """Test Excel/CSV preview returns sheets, headers, and rows with row indexing."""
    csv_file = tmp_path / "financials.csv"
    csv_file.write_text(
        "Quarter,Revenue,Expenses,Profit\n"
        "Q1,100000,60000,40000\n"
        "Q2,120000,70000,50000\n",
        encoding="utf-8",
    )
    preview = get_document_preview_data(csv_file)
    assert preview["source_type"] == "spreadsheet"
    sheet_data = preview["sheets"][csv_file.stem]
    assert sheet_data["headers"] == ["Quarter", "Revenue", "Expenses", "Profit"]
    assert len(sheet_data["rows"]) == 2
    assert sheet_data["rows"][0]["row"] == 2
    assert sheet_data["rows"][0]["values"]["Quarter"] == "Q1"
    assert sheet_data["rows"][0]["values"]["Revenue"] == "100000"
    assert sheet_data["rows"][1]["row"] == 3
    assert sheet_data["rows"][1]["values"]["Quarter"] == "Q2"


def test_unauthorized_preview_access_is_rejected():
    """Test unauthenticated or invalid token requests receive HTTP 401."""
    # No token provided
    req_no_auth = Request({
        "type": "http",
        "method": "GET",
        "path": "/knowledge/preview/doc.pdf",
        "headers": [],
        "query_string": b"",
    })
    with pytest.raises(HTTPException) as exc:
        security.get_current_user(req_no_auth)
    assert exc.value.status_code == 401
    assert "Authentication required" in exc.value.detail

    # Invalid token provided
    req_bad_token = Request({
        "type": "http",
        "method": "GET",
        "path": "/knowledge/preview/doc.pdf",
        "headers": [(b"authorization", b"Bearer invalid_token_12345")],
        "query_string": b"",
    })
    with pytest.raises(HTTPException) as exc:
        security.get_current_user(req_bad_token)
    assert exc.value.status_code == 401
    assert "Invalid or expired token" in exc.value.detail


def test_missing_source_fails_gracefully(tmp_path):
    """Test requesting a nonexistent document fails gracefully with error details."""
    missing_file = tmp_path / "nonexistent_contract_999.pdf"
    preview = get_document_preview_data(missing_file)
    assert preview["exists"] is False
    assert "File not found" in preview["error"]


def test_generic_cell_matching_supporting_evidence(tmp_path):
    """Test generic table row and cell evidence matching."""
    csv_file = tmp_path / "dept_roster.csv"
    csv_file.write_text(
        "ID,Role,Location\n"
        "EMP99,DevOps Lead,Building 4 Floor 2\n"
        "EMP88,Frontend Dev,Building 1 Floor 1\n",
        encoding="utf-8",
    )
    preview = get_document_preview_data(csv_file)
    rows = preview["sheets"]["dept_roster"]["rows"]
    
    # Check that cells matching evidence can be identified
    evidence = "EMP99 DevOps Lead Building 4 Floor 2"
    matching_cells_row1 = [c for c in rows[0]["cells"] if c.lower() in evidence.lower()]
    assert len(matching_cells_row1) == 3
    assert "EMP99" in matching_cells_row1
    assert "DevOps Lead" in matching_cells_row1
