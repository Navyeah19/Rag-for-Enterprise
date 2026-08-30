"""Sprint 4: multi-source ingestion dispatcher + automatic synchronization."""

import csv

import pytest

from backend.services import ingestion_service as ing
from backend.services import kb_service
from backend.services.ingestion_service import (
    SUPPORTED_EXTENSIONS,
    detect_source_type,
    format_summary,
    is_supported,
    load_file,
    load_files,
)
from backend.services.kb_service import compute_sync_plan
from backend.services.storage_service import file_content_hash


def _write_text(tmp_path, name, content, encoding="utf-8"):
    path = tmp_path / name
    path.write_text(content, encoding=encoding)
    return path


def test_supported_extensions_cover_all_categories():
    for ext in [".pdf", ".docx", ".xlsx", ".csv", ".pptx", ".txt", ".md", ".rst",
                ".py", ".js", ".png", ".jpg", ".jpeg", ".webp"]:
        assert ext in SUPPORTED_EXTENSIONS, ext


def test_detect_source_type_and_format_summary():
    assert detect_source_type(".pdf") == "document"
    assert detect_source_type(".xlsx") == "data"
    assert detect_source_type(".pptx") == "presentation"
    assert detect_source_type(".py") == "code"
    assert detect_source_type(".png") == "image"
    assert detect_source_type(".md") == "markdown"
    assert detect_source_type(".unknown") == "unknown"

    info = format_summary(".png")
    assert info["source_type"] == "image"
    assert info["category"] == "Images"
    assert info["supported"] is True
    assert format_summary(".xyz")["supported"] is False


def test_is_supported_file(tmp_path):
    path = _write_text(tmp_path, "notes.txt", "hello")
    assert is_supported(path) is True
    junk = tmp_path / "junk.xyz"
    junk.write_bytes(b"nope")
    assert is_supported(junk) is False


def test_load_text(tmp_path):
    path = _write_text(tmp_path, "plain.txt", "Just a plain text file.")
    docs = load_file(path)
    assert len(docs) == 1
    assert "plain text" in docs[0].page_content
    assert docs[0].metadata["source_type"] == "text"
    assert docs[0].metadata["content_type"] == "text"
    assert docs[0].metadata["workspace"] == "enterprise"
    assert docs[0].metadata["content_hash"]


def test_load_markdown_sections(tmp_path):
    path = _write_text(
        tmp_path, "guide.md",
        "# Overview\nIntro content.\n## Details\nDetailed content.\n```python\nx=1\n```\n",
    )
    docs = load_file(path)
    sections = {d.metadata.get("section") for d in docs}
    assert "Overview" in sections
    assert "Details" in sections
    assert all(d.metadata["source_type"] == "markdown" for d in docs)


def test_load_code(tmp_path):
    path = _write_text(tmp_path, "module.py", "def helper(x):\n    return x * 2\n")
    docs = load_file(path)
    assert len(docs) == 1
    assert docs[0].metadata["language"] == "python"
    assert docs[0].metadata["source_type"] == "code"
    assert "helper" in docs[0].page_content


def test_load_image_metadata_only(tmp_path, monkeypatch):
    from PIL import Image
    from backend.services import vision_service

    # Deterministic fallback: no OCR, no vision -> metadata-only ingestion.
    monkeypatch.setattr(
        vision_service, "analyze_visual",
        lambda *a, **k: {"status": "unavailable", "text": "", "model": "", "time_ms": 0.0, "cached": False, "error": "unavailable"},
    )
    monkeypatch.setattr("backend.services.image_loader._ocr_text", lambda file: ("", False))

    path = tmp_path / "pic.png"
    Image.new("RGB", (40, 30), color=(200, 30, 30)).save(path)
    docs = load_file(path)
    assert len(docs) == 1
    assert docs[0].metadata["source_type"] == "image"
    assert docs[0].metadata["content_type"] == "image"
    assert docs[0].metadata["text_origin"] == "image_metadata"
    assert docs[0].metadata["vision_status"] == "unavailable"


def test_load_pptx(tmp_path):
    from pptx import Presentation
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Quarterly Results"
    slide.placeholders[1].text = "Revenue grew strongly."
    prs.save(str(tmp_path / "deck.pptx"))
    docs = load_file(tmp_path / "deck.pptx")
    assert len(docs) >= 1
    assert docs[0].metadata["source_type"] == "presentation"
    assert docs[0].metadata["slide"] >= 1
    assert "Revenue" in docs[0].page_content


def test_load_csv_rows(tmp_path):
    path = tmp_path / "data.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["name", "role"])
        writer.writerow(["Ada", "engineer"])
        writer.writerow(["Grace", "analyst"])
    docs = load_file(path)
    assert len(docs) >= 2  # schema document + one row document per record
    assert all(d.metadata["source_type"] == "data" for d in docs)
    assert any("Ada" in d.page_content for d in docs)


def test_load_xlsx(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["name", "role"])
    ws.append(["Ada", "engineer"])
    ws.append(["Grace", "analyst"])
    path = tmp_path / "roster.xlsx"
    wb.save(str(path))
    docs = load_file(path)
    assert len(docs) >= 2  # schema document + one row document per record
    assert all(d.metadata["source_type"] == "data" for d in docs)


def test_load_docx(tmp_path):
    import docx
    document = docx.Document()
    document.add_heading("Quarterly Report", level=1)
    document.add_paragraph("Revenue grew by twenty percent.")
    path = tmp_path / "report.docx"
    document.save(str(path))
    docs = load_file(path)
    assert len(docs) == 1
    assert "twenty percent" in docs[0].page_content
    assert docs[0].metadata["source_type"] == "document"


def test_load_pdf(tmp_path):
    import fitz
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Budget approved for next year.")
    path = tmp_path / "memo.pdf"
    pdf.save(str(path))
    pdf.close()
    docs = load_file(path)
    assert len(docs) == 1
    assert "Budget approved" in docs[0].page_content
    assert docs[0].metadata["source_type"] == "document"
    assert docs[0].metadata["page"] == 1


def test_load_files_mixed(tmp_path):
    _write_text(tmp_path, "a.txt", "alpha")
    _write_text(tmp_path, "b.md", "# Beta\ncontent")
    paths = sorted(tmp_path.glob("*"))
    docs = load_files(paths, base_dir=tmp_path, workspace="enterprise")
    assert len(docs) == 2
    assert {d.metadata["source_type"] for d in docs} == {"text", "markdown"}


def test_unsupported_raises(tmp_path):
    junk = tmp_path / "junk.xyz"
    junk.write_bytes(b"nope")
    with pytest.raises(ValueError):
        load_file(junk)


class FakeStore:
    def __init__(self, records=None):
        self.records = records or []

    def list_kb_documents(self):
        return list(self.records)

    def remove_kb_document(self, name):
        self.records = [r for r in self.records if r["filename"] != name]


def _record(filename, content_hash, status="indexed", size=10, mtime=0.0):
    return {
        "filename": filename,
        "path": filename,
        "content_hash": content_hash,
        "size": size,
        "mtime": mtime,
        "status": status,
    }


def test_sync_plan_detects_add(tmp_path):
    path = _write_text(tmp_path, "new.txt", "brand new")
    plan = compute_sync_plan(tmp_path, FakeStore())
    assert [i["filename"] for i in plan["add"]] == ["new.txt"]
    assert plan["update"] == [] and plan["skip"] == [] and plan["remove"] == []


def test_sync_plan_skips_unchanged(tmp_path):
    path = _write_text(tmp_path, "same.txt", "same content")
    store = FakeStore([_record("same.txt", file_content_hash(b"same content"))])
    plan = compute_sync_plan(tmp_path, store)
    assert [i["filename"] for i in plan["skip"] if i["filename"] == "same.txt"]
    assert plan["add"] == []


def test_sync_plan_detects_update(tmp_path):
    path = _write_text(tmp_path, "doc.txt", "first version")
    old_hash = file_content_hash(b"first version")
    _write_text(tmp_path, "doc.txt", "second version, longer content")
    store = FakeStore([_record("doc.txt", old_hash)])
    plan = compute_sync_plan(tmp_path, store)
    assert [i["filename"] for i in plan["update"]] == ["doc.txt"]


def test_sync_plan_detects_remove(tmp_path):
    store = FakeStore([_record("gone.txt", "deadbeef")])
    plan = compute_sync_plan(tmp_path, store)
    assert [i["filename"] for i in plan["remove"]] == ["gone.txt"]


def test_sync_plan_skips_already_missing(tmp_path):
    store = FakeStore([_record("gone.txt", "deadbeef", status="missing")])
    plan = compute_sync_plan(tmp_path, store)
    assert plan["remove"] == []


def test_get_sync_status_flags(monkeypatch, tmp_path):
    records = {"doc.txt": _record("doc.txt", "old", size=5, mtime=1.0)}
    monkeypatch.setattr(kb_service, "_scan_filesystem", lambda: [tmp_path / "doc.txt"])
    monkeypatch.setattr(kb_service, "storage", FakeStore(list(records.values())))

    # Unchanged -> no change needed.
    (tmp_path / "doc.txt").write_bytes(b"old")
    # size matches record but mtime differs -> modified
    import os
    os.utime(tmp_path / "doc.txt", (999.0, 999.0))
    status = kb_service.get_sync_status()
    assert status["modified"] == ["doc.txt"]
    assert status["needs_sync"] is True
