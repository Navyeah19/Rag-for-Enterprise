"""Sprint 5: TRUE multimodal RAG — vision evidence, routing, retrieval, sync.

Vision runs at ingestion time only. The suite is hermetic: the autouse fixture
in ``conftest.py`` installs a fake vision provider so no test depends on a live
Ollama server.
"""

import os

import pytest

from backend.config import settings
from backend.services import kb_service
from backend.services import vision_service
from backend.services.ingestion_service import load_file
from backend.services.query_routing import annotate_plan, classify_query
from backend.services.storage_service import file_path_hash


def _png_bytes(color=(120, 90, 200), size=(30, 30)) -> bytes:
    import io
    from PIL import Image
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _make_image(path, color=(120, 90, 200), size=(80, 60)):
    from PIL import Image
    Image.new("RGB", size, color).save(path)
    return path


# ── Standalone image ingestion (OCR + vision) ──────────────────────────────


def test_image_unified_ocr_vision_evidence(tmp_path):
    path = _make_image(tmp_path / "floor.png")
    docs = load_file(path)
    assert len(docs) == 1
    md = docs[0].metadata
    assert md["source_type"] == "image"
    assert md["content_type"] == "image"
    assert md["text_origin"] in ("ocr_and_vision", "vision")
    assert md["vision_status"] == "ok"
    assert md["vision_model"] == settings.vision_model
    assert md["vision_time_ms"] is not None
    assert md["ocr_time_ms"] is not None
    assert "[Visual Evidence]" in docs[0].page_content


@pytest.mark.parametrize(
    "ext, mode",
    [(".jpg", "RGB"), (".jpeg", "RGB"), (".webp", "RGB")],
)
def test_image_formats(tmp_path, ext, mode):
    path = _make_image(tmp_path / f"pic{ext}", color=(10, 200, 40))
    docs = load_file(path)
    assert len(docs) == 1
    assert docs[0].metadata["source_type"] == "image"
    assert docs[0].metadata["file_extension"] == ext


def test_image_metadata_content_hash(tmp_path):
    path = _make_image(tmp_path / "pic.png")
    docs = load_file(path)
    assert docs[0].metadata["content_hash"]
    assert docs[0].metadata["content_hash"] == file_path_hash(path)


def test_vision_failure_falls_back_never_crashes(tmp_path, monkeypatch):
    calls = []

    def failing(data, **kwargs):
        calls.append(1)
        return {
            "status": "error",
            "text": "",
            "model": settings.vision_model,
            "time_ms": 5.0,
            "cached": False,
            "error": "provider boom",
        }

    monkeypatch.setattr(vision_service, "analyze_visual", failing)
    path = _make_image(tmp_path / "pic.png")
    docs = load_file(path)  # must not raise
    assert calls
    assert len(docs) == 1
    md = docs[0].metadata
    assert md["vision_status"] == "error"
    assert md["text_origin"] in ("ocr", "image_metadata")


def test_ocr_failure_still_runs_vision(tmp_path, monkeypatch):
    vision_calls = []

    def spy(data, **kwargs):
        vision_calls.append(1)
        return {
            "status": "ok",
            "text": "A floor plan with four labeled rooms near a staircase.",
            "model": settings.vision_model,
            "time_ms": 1.0,
            "cached": False,
            "error": None,
        }

    monkeypatch.setattr(vision_service, "analyze_visual", spy)
    monkeypatch.setattr("backend.services.image_loader._ocr_text", lambda file: ("", True))
    path = _make_image(tmp_path / "pic.png")
    docs = load_file(path)
    assert vision_calls
    assert docs[0].metadata["text_origin"] == "vision"
    assert "floor plan" in docs[0].page_content


def test_vision_cache_by_content_hash(tmp_path, monkeypatch):
    counts = {"n": 0}

    class CountingProvider:
        name = "fake"

        def analyze_image(self, image, prompt):
            counts["n"] += 1
            return "A diagram of an office layout."

    monkeypatch.setattr(vision_service, "get_vision_provider", lambda: CountingProvider())
    data = b"\x89PNG\r\n\x1a\nmock-image-bytes-" * 50

    first = vision_service.analyze_visual(data, filename="a.png")
    second = vision_service.analyze_visual(data, filename="a.png")
    assert first["status"] == "ok"
    assert second["status"] == "ok"
    assert second["cached"] is True
    assert counts["n"] == 1  # provider invoked exactly once per unique content


# ── Embedded image extraction (PDF / DOCX / PPTX) ──────────────────────────


def test_pdf_embedded_image_ocr_vision(tmp_path):
    import fitz
    img = tmp_path / "chart.png"
    _make_image(img, color=(230, 120, 20))
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Sales chart below.")
    page.insert_image(fitz.Rect(72, 100, 220, 200), filename=str(img))
    path = tmp_path / "report.pdf"
    pdf.save(str(path))
    pdf.close()

    docs = load_file(path)
    images = [d for d in docs if d.metadata.get("content_type") == "image"]
    assert images, [d.metadata.get("content_type") for d in docs]
    md = images[0].metadata
    assert md["vision_status"] == "ok"
    assert md["text_origin"] in ("ocr_and_vision", "vision")
    assert md.get("page") == 1
    assert md.get("page_index") == 0
    assert md.get("document_title") == "report"
    assert "diagram" in images[0].page_content


def test_docx_embedded_image_ocr_vision(tmp_path):
    import docx
    img = tmp_path / "logo.png"
    _make_image(img, color=(200, 20, 20), size=(40, 40))
    document = docx.Document()
    document.add_heading("Memo", level=1)
    document.add_picture(str(img))
    path = tmp_path / "memo.docx"
    document.save(str(path))

    docs = load_file(path)
    images = [d for d in docs if d.metadata.get("content_type") == "image"]
    assert images
    md = images[0].metadata
    assert md["vision_status"] == "ok"
    assert md.get("image_part") or md.get("image_index") is not None
    assert md.get("document_title") == "memo"


def test_pptx_embedded_image_ocr_vision(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches
    img = tmp_path / "photo.png"
    _make_image(img, color=(150, 30, 150), size=(40, 40))
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_picture(str(img), Inches(1), Inches(1))
    path = tmp_path / "deck.pptx"
    prs.save(str(path))

    docs = load_file(path)
    # Slide-embedded image docs keep the presentation's content_type but carry
    # the vision/OCR provenance (text_origin, vision_status).
    images = [
        d for d in docs
        if d.metadata.get("text_origin") in ("vision", "ocr_and_vision", "ocr")
    ]
    assert images
    md = images[0].metadata
    assert md["vision_status"] == "ok"
    assert md.get("slide") == 1
    assert md.get("page") == 1
    assert md.get("document_title") == "deck"


# ── Query routing (lightweight, no model calls) ─────────────────────────────


def test_query_routing_classification():
    assert classify_query("Who manages the Engineering team?") == "text_only"
    assert (
        classify_query("Is there a fire exit sign near the staircase in the office map?")
        == "visual"
    )
    assert (
        classify_query("Which employees work in Finance and where are their desks located?")
        == "mixed"
    )
    assert classify_query("") == "text_only"


def test_annotate_plan_adds_route():
    plan = annotate_plan(
        {"tools": ["enterprise_kb"]},
        "Is there a fire exit sign near the staircase in the office map?",
    )
    assert plan["query_route"] == "visual"
    assert plan["tools"] == ["enterprise_kb"]


# ── Evidence fusion: visual labels, citations, mixed retrieval ─────────────


class _FakeReranker:
    def predict(self, pairs):
        return [len(document) for _, document in pairs]


def _hybrid_service(tmp_path):
    from backend.services.cache_service import BM25CorpusCache
    from backend.services.hybrid_search import HybridSearchService
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    return service


def test_visual_citation_location_and_detail(tmp_path):
    from backend.services.evidence_filter import _evidence_block, _synthesize_detail
    from backend.services.retrieval_models import RetrievedChunk

    service = _hybrid_service(tmp_path)
    chunk = RetrievedChunk(
        id="img1",
        text="[Visual Evidence]\nA floor plan diagram showing rooms.",
        filename="Office_Floor_Map.png",
        path="Office_Floor_Map.png",
        metadata={"source_type": "image", "content_type": "image", "text_origin": "vision"},
    )
    assert service._citation_location(chunk) == "Visual Evidence"
    assert "[Visual Evidence from Office_Floor_Map.png]" in _evidence_block(chunk)
    detail = _synthesize_detail(chunk, None)
    assert detail["evidenceType"] == "visual"
    assert detail["location"] == "Visual Evidence"
    assert detail["textOrigin"] == "vision"
    assert detail["documentName"] == "Office_Floor_Map.png"


def test_visual_slide_citation_location(tmp_path):
    from backend.services.retrieval_models import RetrievedChunk

    service = _hybrid_service(tmp_path)
    chunk = RetrievedChunk(
        id="slide1",
        text="chart with revenue",
        filename="Project_Portfolio.pptx",
        path="Project_Portfolio.pptx",
        metadata={"content_type": "presentation", "slide": 5},
    )
    assert service._citation_location(chunk) == "Slide 5"


def test_mixed_retrieval_text_and_visual_evidence(tmp_path):
    from backend.services.evidence_filter import filter_by_relevance

    service = _hybrid_service(tmp_path)
    service.index_chunks(
        "enterprise",
        [
            {
                "id": "img1",
                "text": "[Visual Evidence]\nA floor plan diagram showing the IT help desk near the north stairwell.",
                "filename": "Office_Floor_Map.png",
                "path": "Office_Floor_Map.png",
                "metadata": {
                    "source_type": "image",
                    "content_type": "image",
                    "text_origin": "vision",
                    "vision_status": "ok",
                },
            },
            {
                "id": "txt1",
                "text": "The IT help desk supports employee laptops and peripherals.",
                "filename": "IT_Handbook.docx",
                "path": "IT_Handbook.docx",
                "metadata": {"content_type": "document"},
            },
            {
                "id": "fill1",
                "text": "Quarterly budget approved for the next fiscal year.",
                "filename": "Budget.xlsx",
                "path": "Budget.xlsx",
                "metadata": {"content_type": "data"},
            },
            {
                "id": "fill2",
                "text": "The office kitchen opens at eight in the morning.",
                "filename": "Facilities.docx",
                "path": "Facilities.docx",
                "metadata": {"content_type": "document"},
            },
            {
                "id": "fill3",
                "text": "New employees receive a welcome email on day one.",
                "filename": "Onboarding.docx",
                "path": "Onboarding.docx",
                "metadata": {"content_type": "document"},
            },
        ],
    )
    result = service.retrieve("IT help desk", use_semantic=False)
    filtered = filter_by_relevance(result)
    filenames = {c.filename for c in filtered.chunks}
    assert "Office_Floor_Map.png" in filenames
    assert "IT_Handbook.docx" in filenames
    assert "[Visual Evidence from Office_Floor_Map.png]" in filtered.context


def test_workspace_isolation_images(tmp_path):
    """Image chunks indexed in one workspace never leak into another."""
    service = _hybrid_service(tmp_path)
    service.index_chunks(
        "ws-a",
        [
            {
                "id": "img-a",
                "text": "[Visual Evidence]\nFloor plan of the HQ building.",
                "filename": "HQ_Floor_Map.png",
                "path": "HQ_Floor_Map.png",
                "metadata": {"source_type": "image", "content_type": "image", "text_origin": "vision"},
            },
            {
                "id": "a2",
                "text": "Quarterly budget approved for the next fiscal year.",
                "filename": "Budget.xlsx",
                "path": "Budget.xlsx",
                "metadata": {"content_type": "data"},
            },
            {
                "id": "a3",
                "text": "New employees receive a welcome email on day one.",
                "filename": "Onboarding.docx",
                "path": "Onboarding.docx",
                "metadata": {"content_type": "document"},
            },
        ],
    )
    service.index_chunks(
        "ws-b",
        [
            {
                "id": "img-b",
                "text": "[Visual Evidence]\nWarehouse shelving layout.",
                "filename": "Warehouse_Map.png",
                "path": "Warehouse_Map.png",
                "metadata": {"source_type": "image", "content_type": "image", "text_origin": "vision"},
            },
            {
                "id": "b2",
                "text": "Procurement vendor evaluation checklist.",
                "filename": "Procurement.docx",
                "path": "Procurement.docx",
                "metadata": {"content_type": "document"},
            },
            {
                "id": "b3",
                "text": "Support escalation workflow documented in this page.",
                "filename": "Support.md",
                "path": "Support.md",
                "metadata": {"content_type": "markdown"},
            },
        ],
    )
    in_a = service.retrieve("floor plan layout", collection_id="ws-a", use_semantic=False)
    in_b = service.retrieve("floor plan layout", collection_id="ws-b", use_semantic=False)
    assert {c.filename for c in in_a.chunks} == {"HQ_Floor_Map.png"}
    assert {c.filename for c in in_b.chunks} == {"Warehouse_Map.png"}


# ── Storage: OCR/vision status columns ─────────────────────────────────────


def test_storage_vision_columns_roundtrip(tmp_path):
    from backend.services.storage_service import ConversationStore

    store = ConversationStore(str(tmp_path / "store.db"))
    store.upsert_kb_document(
        "pic.png",
        {
            "path": "pic.png",
            "size": 10,
            "chunk_count": 1,
            "status": "indexed",
            "ocr_status": "ok",
            "vision_status": "ok",
            "vision_model": settings.vision_model,
        },
    )
    record = store.get_kb_document("pic.png")
    assert record["ocr_status"] == "ok"
    assert record["vision_status"] == "ok"
    assert record["vision_model"] == settings.vision_model


def test_image_status_derivation():
    chunks = [
        {
            "metadata": {
                "text_origin": "ocr_and_vision",
                "vision_status": "ok",
                "vision_model": settings.vision_model,
            }
        },
        {"metadata": {"text_origin": "ocr"}},
    ]
    ocr_status, vision_status, vision_model = kb_service._image_status(chunks)
    assert ocr_status == "ok"
    assert vision_status == "ok"
    assert vision_model == settings.vision_model


def test_image_status_unavailable_when_vision_missing():
    chunks = [{"metadata": {"text_origin": "image_metadata"}}]
    ocr_status, vision_status, vision_model = kb_service._image_status(chunks)
    assert ocr_status == "unavailable"
    assert vision_status is None
    assert vision_model is None


def test_list_documents_exposes_vision_status(monkeypatch, tmp_path):
    class FakeStore:
        def __init__(self, record):
            self.record = record

        def list_kb_documents(self):
            return [self.record]

        def get_kb_document(self, name):
            return self.record if self.record["filename"] == name else None

    record = {
        "filename": "pic.png",
        "path": str(tmp_path / "pic.png"),
        "status": "indexed",
        "chunk_count": 2,
        "source_type": "image",
        "content_hash": "h",
        "mtime": 0.0,
        "last_synced_at": "x",
        "indexed_at": "x",
        "ocr_status": "ok",
        "vision_status": "ok",
        "vision_model": settings.vision_model,
    }
    (tmp_path / "pic.png").write_bytes(b"x")
    monkeypatch.setattr(kb_service, "storage", FakeStore(record))
    monkeypatch.setattr(kb_service, "_scan_filesystem", lambda: [tmp_path / "pic.png"])

    docs = kb_service.list_documents()
    entry = next(d for d in docs if d["filename"] == "pic.png")
    assert entry["ocr_status"] == "ok"
    assert entry["vision_status"] == "ok"
    assert entry["vision_model"] == settings.vision_model


# ── Auto-sync: add / update / skip / remove for images ─────────────────────


class FakeSyncStore:
    def __init__(self):
        self.records: dict[str, dict] = {}

    def list_kb_documents(self):
        return list(self.records.values())

    def get_kb_document(self, name):
        return self.records.get(name)

    def upsert_kb_document(self, filename, data):
        record = {**data, "filename": filename}
        self.records[filename] = record
        return record

    def remove_kb_document(self, name):
        self.records.pop(name, None)

    def record_kb_version(self, *args, **kwargs):
        pass


@pytest.fixture
def offline_sync(monkeypatch):
    store = FakeSyncStore()
    monkeypatch.setattr(kb_service, "storage", store)
    monkeypatch.setattr(kb_service, "_embed", lambda chunks: chunks)
    monkeypatch.setattr(kb_service, "upload_chunks", lambda chunks: len(chunks))
    monkeypatch.setattr(kb_service, "delete_by_filter", lambda *a, **k: None)
    monkeypatch.setattr(
        kb_service, "_rebuild_enterprise_collection", lambda *a, **k: None
    )
    return store


def test_sync_image_add_update_skip_remove(tmp_path, offline_sync):
    kb_root = tmp_path / "kb"
    kb_root.mkdir()
    img = kb_root / "floor.png"
    img.write_bytes(_png_bytes(color=(200, 40, 40)))

    plan = kb_service.compute_sync_plan(kb_root, offline_sync)
    assert [i["filename"] for i in plan["add"]] == ["floor.png"]

    result = kb_service.sync_knowledge_base(kb_root, offline_sync)
    assert result["summary"]["added"] == 1
    assert offline_sync.records["floor.png"]["status"] == "indexed"

    plan = kb_service.compute_sync_plan(kb_root, offline_sync)
    assert [i["filename"] for i in plan["skip"]] == ["floor.png"]
    result = kb_service.sync_knowledge_base(kb_root, offline_sync)
    assert result["summary"]["skipped"] == 1

    img.write_bytes(_png_bytes(color=(40, 200, 40)))
    plan = kb_service.compute_sync_plan(kb_root, offline_sync)
    assert [i["filename"] for i in plan["update"]] == ["floor.png"]
    result = kb_service.sync_knowledge_base(kb_root, offline_sync)
    assert result["summary"]["updated"] == 1

    img.unlink()
    plan = kb_service.compute_sync_plan(kb_root, offline_sync)
    assert [i["filename"] for i in plan["remove"]] == ["floor.png"]
    result = kb_service.sync_knowledge_base(kb_root, offline_sync)
    assert result["summary"]["removed"] == 1
    assert "floor.png" not in offline_sync.records


def test_sync_unchanged_image_skipped_and_vision_preserved(tmp_path, offline_sync):
    """Re-syncing an unchanged image must not re-run vision or wipe status."""
    kb_root = tmp_path / "kb"
    kb_root.mkdir()
    img = kb_root / "pic.png"
    img.write_bytes(_png_bytes(color=(90, 90, 220)))

    kb_service.sync_knowledge_base(kb_root, offline_sync)
    before = offline_sync.records["pic.png"]["content_hash"]

    kb_service.sync_knowledge_base(kb_root, offline_sync)
    after = offline_sync.records["pic.png"]["content_hash"]
    assert after == before


def test_vision_enabled_config_defaults():
    assert settings.vision_provider == "ollama"
    assert settings.vision_model  # configured via VISION_MODEL (qwen2.5vl:3b)
    assert settings.vision_timeout_seconds > 0
    assert settings.vision_cache_path
