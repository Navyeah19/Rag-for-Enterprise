"""Regression tests for citation source-path resolution.

A citation names a document; the document sits wherever it was indexed, so the
name alone is not a path. These tests cover the shared resolver and the preview,
file and PDF endpoints that use it: a nested document found through the document
registry, a path given as relative or absolute, a registry row whose directory has
since moved, a source that was never indexed, a source that is indexed but no
longer on disk, and a path that points outside the knowledge base. Spreadsheet
previews are asserted to keep their sheet names and 1-based row numbers, which is
what the evidence viewer navigates to.

No test names a production document or directory: the corpus and the registry are
both built in a temporary directory.
"""

import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from backend.app import app
from backend.services import kb_service, storage_service
from backend.services.security_service import get_current_user

HEADERS = ["Employee ID", "Project ID", "Project Name"]
ROWS = [["EMP101", "PRJ101", "Aurora"], ["EMP102", "PRJ102", "Bellatrix"]]


def _write_workbook(path: Path, sheet: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    page = book.active
    page.title = sheet
    page.append(HEADERS)
    for row in ROWS:
        page.append(row)
    book.save(path)
    return path


def _register(filename: str, path: Path | str, status: str = "indexed") -> None:
    storage_service.storage.upsert_kb_document(
        filename, {"path": str(path), "status": status, "source_type": "spreadsheet"}
    )


@pytest.fixture()
def corpus(tmp_path, monkeypatch):
    """A knowledge base root, an isolated document registry, and no real files yet."""
    root = tmp_path / "knowledge_base"
    (root / "datasets").mkdir(parents=True)
    monkeypatch.setattr(kb_service, "KNOWLEDGE_BASE", root)
    monkeypatch.setattr(storage_service.storage, "_path", tmp_path / "registry.db")
    storage_service.storage._local = threading.local()
    storage_service.storage._init_db()
    return root


@pytest.fixture()
def routes(corpus):
    app.dependency_overrides[get_current_user] = lambda: {
        "id": "preview-tester", "username": "preview-tester", "role": "user"}
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


# ── Resolver ────────────────────────────────────────────────────────────────


def test_nested_document_is_found_through_the_registry(corpus):
    workbook = _write_workbook(corpus / "datasets" / "allocations.xlsx", "Sheet1")
    _register("allocations.xlsx", "knowledge_base/datasets/allocations.xlsx")

    resolved, reason = kb_service.resolve_source_file("allocations.xlsx")

    assert reason == ""
    assert resolved == workbook


def test_registry_path_recorded_as_absolute(corpus):
    workbook = _write_workbook(corpus / "datasets" / "absolute.xlsx", "Sheet1")
    _register("absolute.xlsx", workbook)

    resolved, reason = kb_service.resolve_source_file("absolute.xlsx")

    assert (resolved, reason) == (workbook, "")


def test_source_given_as_a_relative_path(corpus):
    source = corpus / "datasets" / "relative.csv"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("Employee ID,Project Name\nEMP101,Aurora\n", encoding="utf-8")

    resolved, reason = kb_service.resolve_source_file("datasets/relative.csv")

    assert (resolved, reason) == (source, "")


def test_source_given_as_an_absolute_path(corpus):
    workbook = _write_workbook(corpus / "datasets" / "quoted.xlsx", "Sheet1")

    resolved, reason = kb_service.resolve_source_file(str(workbook))

    assert (resolved, reason) == (workbook, "")


def test_registry_row_for_a_moved_directory_still_opens_the_document(corpus):
    workbook = _write_workbook(corpus / "datasets" / "moved.xlsx", "Sheet1")
    # Indexed under a directory that no longer exists, as a re-organised corpus leaves it.
    _register("moved.xlsx", "knowledge_base/earlier/moved.xlsx", status="missing")

    resolved, reason = kb_service.resolve_source_file("moved.xlsx")

    assert (resolved, reason) == (workbook, "")


def test_flat_document_still_resolves(corpus):
    workbook = _write_workbook(corpus / "flat.xlsx", "Sheet1")
    _register("flat.xlsx", "knowledge_base/flat.xlsx")

    resolved, reason = kb_service.resolve_source_file("flat.xlsx")

    assert (resolved, reason) == (corpus / "flat.xlsx", "")


def test_unknown_source_is_reported_as_not_in_the_knowledge_base(corpus):
    resolved, reason = kb_service.resolve_source_file("never_indexed.xlsx")

    assert resolved is None
    assert reason == kb_service.SOURCE_NOT_INDEXED
    assert "not in the knowledge base" in kb_service.source_unavailable_message("never_indexed.xlsx", reason)


def test_indexed_source_that_left_the_disk_is_reported_as_off_disk(corpus):
    _register("deleted.xlsx", "knowledge_base/datasets/deleted.xlsx", status="missing")

    resolved, reason = kb_service.resolve_source_file("deleted.xlsx")

    assert resolved is None
    assert reason == kb_service.SOURCE_OFF_DISK
    assert "no longer in the knowledge base" in kb_service.source_unavailable_message("deleted.xlsx", reason)


def test_a_source_outside_the_knowledge_base_is_never_served(corpus, tmp_path):
    outside = tmp_path / "outside.xlsx"
    _write_workbook(outside, "Sheet1")
    _register("outside.xlsx", outside)

    resolved, reason = kb_service.resolve_source_file("outside.xlsx")

    assert resolved is None
    assert reason == kb_service.SOURCE_OUTSIDE


def test_a_path_that_walks_out_of_the_knowledge_base_is_never_served(corpus, tmp_path):
    _write_workbook(tmp_path / "escape.xlsx", "Sheet1")

    resolved, reason = kb_service.resolve_source_file("../escape.xlsx")

    assert resolved is None
    assert reason == kb_service.SOURCE_OUTSIDE


# ── Endpoints ───────────────────────────────────────────────────────────────


def test_preview_endpoint_opens_a_nested_spreadsheet_with_sheet_and_rows(routes, corpus):
    _write_workbook(corpus / "datasets" / "allocations.xlsx", "Sheet1")
    _register("allocations.xlsx", "knowledge_base/datasets/allocations.xlsx")

    response = routes.get("/knowledge/preview/allocations.xlsx")

    assert response.status_code == 200
    preview = response.json()
    assert preview["filename"] == "allocations.xlsx"
    assert preview["source_type"] == "spreadsheet"
    assert "Sheet1" in preview["sheet_names"]
    sheet = preview["sheets"]["Sheet1"]
    assert sheet["headers"] == HEADERS
    assert [row["row"] for row in sheet["rows"]] == [2, 3]
    assert sheet["rows"][1]["values"]["Employee ID"] == "EMP102"


def test_file_endpoint_serves_a_nested_document(routes, corpus):
    _write_workbook(corpus / "datasets" / "allocations.xlsx", "Sheet1")
    _register("allocations.xlsx", "knowledge_base/datasets/allocations.xlsx")

    response = routes.get("/knowledge/file/allocations.xlsx")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


def test_pdf_endpoint_serves_a_nested_pdf(routes, corpus):
    pdf = corpus / "datasets" / "report.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b"%PDF-1.4\n% citation preview test\n")
    _register("report.pdf", pdf)

    response = routes.get("/knowledge/pdf/report.pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"


def test_workspace_knowledge_file_endpoint_reaches_nested_documents(routes, corpus):
    _write_workbook(corpus / "datasets" / "allocations.xlsx", "Sheet1")
    _register("allocations.xlsx", "knowledge_base/datasets/allocations.xlsx")

    response = routes.get("/workspace/kb/file/allocations.xlsx")

    assert response.status_code == 200


def test_preview_endpoint_reports_an_accurate_error_for_a_missing_source(routes, corpus):
    _register("gone.xlsx", "knowledge_base/datasets/gone.xlsx", status="missing")

    response = routes.get("/knowledge/preview/gone.xlsx")

    assert response.status_code == 404
    assert "no longer in the knowledge base" in response.json()["detail"]


def test_preview_endpoint_refuses_a_source_registered_outside_the_knowledge_base(routes, corpus, tmp_path):
    outside = _write_workbook(tmp_path / "elsewhere.xlsx", "Sheet1")
    _register("elsewhere.xlsx", outside)

    response = routes.get("/knowledge/preview/elsewhere.xlsx")

    assert response.status_code == 404
    assert "outside the knowledge base" in response.json()["detail"]
