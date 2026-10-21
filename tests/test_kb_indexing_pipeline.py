"""Knowledge base indexing pipeline: formats, provenance, sync, retries, failures.

Everything runs against a temp knowledge base, a temp SQLite registry and a temp
BM25 cache. Vector writes are captured by ``FakeVectors`` so no test can touch a
real Pinecone index or namespace.
"""

from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import pytest

from backend.config import settings
from backend.services import kb_service
from backend.services import pinecone_service
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.storage_service import ConversationStore


class FakeVectors:
    """Stands in for the Pinecone-backed helpers imported by kb_service."""

    def __init__(self):
        self.stored: dict[str, dict] = {}
        self.upload_calls: list[int] = []
        self.deleted_ids: list[str] = []
        self.deleted_filters: list[dict] = []
        self.fail_upload_for: set[str] = set()

    def upload_chunks(self, chunks, namespace=None, replace_namespace=False):
        self.upload_calls.append(len(chunks))
        for chunk in chunks:
            vector = chunk.get("embedding") or []
            assert len(vector) == settings.embedding_dimensions
            self.stored[str(chunk["id"])] = {
                "namespace": namespace,
                "metadata": chunk.get("metadata", {}),
                "filename": chunk.get("filename"),
            }
        return len(chunks)

    def delete_by_ids(self, ids, namespace=None):
        self.deleted_ids.extend(ids)
        for vector_id in ids:
            self.stored.pop(vector_id, None)
        return len(ids)

    def delete_by_filter(self, namespace, metadata_filter):
        self.deleted_filters.append({"namespace": namespace, "filter": metadata_filter})
        return 0

    def count_vectors(self, namespace=None):
        return sum(1 for item in self.stored.values() if item["namespace"] == namespace)


def _fake_embeddings(texts):
    return [[(index % 100) / 100.0 for _ in range(settings.embedding_dimensions)] for index in range(len(texts))]


@pytest.fixture
def env(tmp_path, monkeypatch):
    kb_root = tmp_path / "knowledge_base"
    kb_root.mkdir()
    store = ConversationStore(str(tmp_path / "registry.db"))
    vectors = FakeVectors()
    search = HybridSearchService(corpus_cache=BM25CorpusCache(path=str(tmp_path / "bm25.json")))

    monkeypatch.setattr(kb_service, "KNOWLEDGE_BASE", kb_root)
    monkeypatch.setattr(kb_service, "storage", store)
    monkeypatch.setattr(kb_service, "hybrid_search_service", search)
    monkeypatch.setattr(kb_service, "upload_chunks", vectors.upload_chunks)
    monkeypatch.setattr(kb_service, "delete_by_ids", vectors.delete_by_ids)
    monkeypatch.setattr(kb_service, "delete_by_filter", vectors.delete_by_filter)
    monkeypatch.setattr(kb_service, "count_vectors", vectors.count_vectors)
    monkeypatch.setattr(kb_service, "generate_embeddings", _fake_embeddings)
    # Every document is written straight into the temp knowledge base.
    monkeypatch.setattr(kb_service, "_scan_filesystem", lambda: sorted(
        file for file in kb_root.rglob("*")
        if file.is_file() and kb_service.is_supported(file)
    ))

    return SimpleNamespace(kb=kb_root, store=store, vectors=vectors, search=search)


def _enterprise_records(env):
    return env.search._cache.get_collection(kb_service.ENTERPRISE_COLLECTION)


def _statuses(env):
    return {doc["filename"]: doc for doc in env.store.list_kb_documents()}


# ── Per-format ingestion ────────────────────────────────────────────────────


def test_text_and_markdown_chunks_keep_heading_provenance(env):
    (env.kb / "notes.md").write_text("# Deployment\n\nShip the release Friday.\n\n## Rollback\n\nRevert the tag.\n", encoding="utf-8")
    (env.kb / "plain.txt").write_text("Nothing unusual here.\n", encoding="utf-8")

    summary = kb_service.index_all()

    assert summary["status"] == "success"
    assert summary["indexed"] == 2
    records = {r["filename"]: r for r in _enterprise_records(env)}
    markdown = [r for r in _enterprise_records(env) if r["filename"] == "notes.md"]
    assert markdown and all(chunk["text"].strip() for chunk in markdown)
    assert records["plain.txt"]["metadata"]["source_type"] == "text"
    # Registry counts come from stored chunks, not from an estimate.
    stats = kb_service.get_stats()
    assert stats["total_chunks"] == len(_enterprise_records(env))


def test_pdf_docx_xlsx_csv_pptx_each_index(env, monkeypatch):
    import docx
    import fitz
    from pptx import Presentation
    from pptx.util import Inches
    from openpyxl import Workbook

    pdf = fitz.open()
    pdf.new_page().insert_text((50, 80), "Quarterly revenue rose twelve percent.")
    pdf.new_page().insert_text((50, 80), "Operating costs were flat this quarter.")
    pdf.save(str(env.kb / "memo.pdf"))
    pdf.close()

    document = docx.Document()
    document.add_heading("Access Policy", level=1)
    document.add_paragraph("Only managers may rotate credentials.")
    document.save(str(env.kb / "policy.docx"))

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Roster"
    sheet.append(["name", "role"])
    sheet.append(["Ada", "engineer"])
    sheet.append(["Grace", "admiral"])
    workbook.save(str(env.kb / "roster.xlsx"))

    (env.kb / "sales.csv").write_text("region,amount\nwest,10\neast,20\n", encoding="utf-8")

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[0])
    slide.shapes.title.text = "Roadmap"
    slide.placeholders[1].text = "Q3: hybrid retrieval"
    deck.save(str(env.kb / "roadmap.pptx"))

    summary = kb_service.index_all()

    assert summary["failed"] == 0, summary["errors"]
    assert summary["indexed"] == 5
    assert _statuses(env)["memo.pdf"]["status"] == "indexed"
    by_file: dict[str, list[dict]] = {}
    for record in _enterprise_records(env):
        by_file.setdefault(record["filename"], []).append(record)
    assert set(by_file) >= {"memo.pdf", "policy.docx", "roster.xlsx", "sales.csv", "roadmap.pptx"}
    # Page numbers survive into chunk metadata so citations can name a page.
    assert any(chunk.get("page") for chunk in by_file["memo.pdf"])


def test_code_document_chunks_carry_path_and_line_numbers(env):
    (env.kb / "service.py").write_text(
        "import os\n\n\ndef connect(host):\n"
        "    return os.environ.get('TOKEN'), host\n\n\n"
        "def disconnect():\n    return None\n",
        encoding="utf-8",
    )

    result = kb_service.index_all()

    assert result["indexed"] == 1
    chunks = [r for r in _enterprise_records(env) if r["filename"] == "service.py"]
    assert chunks
    metadata = chunks[0]["metadata"]
    assert metadata["code_file"] is True
    assert metadata["file_path"].endswith("service.py")
    assert metadata["start_line"] <= metadata["end_line"]
    assert metadata["line_start"] == metadata["start_line"]
    assert metadata["content_hash"] == chunks[0]["id"]
    # The registered document is the identity the registry keys on.
    assert metadata["document_key"] == "service.py"


def test_image_without_extractable_text_is_reported_not_silently_indexed(env, monkeypatch):
    from backend.services import ingestion_service

    def fake_load_image(file):
        from langchain_core.documents import Document

        return [Document(page_content="Image: photo.jpg (no text extracted)",
                         metadata={"source": str(file), "filename": file.name, "text_origin": "image_metadata"})]

    monkeypatch.setattr(ingestion_service, "load_image", fake_load_image)
    (env.kb / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0not a real jpeg")

    summary = kb_service.index_all()

    assert summary["indexed"] == 1
    record = _statuses(env)["photo.jpg"]
    assert record["ocr_status"] == "unavailable"
    assert record["vision_status"] is None
    # The UI can show that nothing was understood rather than pretending it was.
    listed = next(doc for doc in kb_service.list_documents() if doc["filename"] == "photo.jpg")
    assert listed["ocr_status"] == "unavailable"


def test_zip_is_expanded_and_each_member_indexed_separately(env):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("proj/app.py", "def handler():\n    return 1\n")
        archive.writestr("proj/util.py", "def helper():\n    return 2\n")
        archive.writestr("proj/README.md", "# Project\n\nA small project.\n")
    (env.kb / "proj.zip").write_bytes(buffer.getvalue())

    summary = kb_service.index_all()

    assert summary["status"] == "success"
    chunks = [r for r in _enterprise_records(env) if r["metadata"].get("document_key") == "proj.zip"]
    assert len(chunks) >= 3
    member_names = {chunk["filename"] for chunk in chunks}
    assert member_names == {"app.py", "util.py", "README.md"}
    # Never the whole archive as one document: no chunk holds the ZIP payload.
    assert all(len(chunk["text"]) < 5000 for chunk in chunks)
    assert all(chunk["text"].strip() for chunk in chunks)
    assert all("PK\x03\x04" not in chunk["text"] for chunk in chunks)


def test_empty_file_is_skipped_with_a_reason_not_marked_indexed(env):
    (env.kb / "blank.txt").write_bytes(b"")
    (env.kb / "real.txt").write_text("Some content here.\n", encoding="utf-8")

    summary = kb_service.index_all()

    assert summary["indexed"] == 1
    assert summary["skipped"] == 1
    record = _statuses(env)["blank.txt"]
    assert record["status"] == "skipped"
    assert record["chunk_count"] == 0
    assert "empty" in (record["error"] or "")
    stats = kb_service.get_stats()
    assert stats["skipped_documents"] == 1
    assert stats["indexed_documents"] == 1


# ── Failure handling, retries and consistency ───────────────────────────────


def test_embedding_failure_records_stage_and_leaves_document_pending_or_failed(env, monkeypatch):
    (env.kb / "broken.txt").write_text("Some text that cannot be embedded.\n", encoding="utf-8")

    def boom(texts):
        raise RuntimeError("embedding backend is down")

    monkeypatch.setattr(kb_service, "generate_embeddings", boom)
    summary = kb_service.index_all()

    assert summary["status"] == "failed"
    assert summary["failed"] == 1
    record = _statuses(env)["broken.txt"]
    assert record["status"] == "failed"
    assert record["failed_stage"] == "embed"
    assert "embedding backend is down" in record["error"]
    assert env.vectors.stored == {}
    assert _enterprise_records(env) == []


def test_one_failing_document_does_not_abandon_the_rest(env, monkeypatch):
    (env.kb / "good_a.txt").write_text("First document body.\n", encoding="utf-8")
    (env.kb / "bad.txt").write_text("This one fails.\n", encoding="utf-8")
    (env.kb / "good_b.txt").write_text("Third document body.\n", encoding="utf-8")

    real_upload = env.vectors.upload_chunks

    def flaky_upload(chunks, **kwargs):
        if any("This one fails" in chunk["text"] for chunk in chunks):
            raise RuntimeError("vector write rejected")
        return real_upload(chunks, **kwargs)

    monkeypatch.setattr(kb_service, "upload_chunks", flaky_upload)
    summary = kb_service.index_all()

    assert summary["status"] == "partial"
    assert summary["processed"] == 3
    assert summary["indexed"] == 2
    assert summary["failed"] == 1
    assert summary["errors"][0]["filename"] == "bad.txt"
    assert summary["errors"][0]["stage"] == "vector_write"
    statuses = _statuses(env)
    assert statuses["bad.txt"]["status"] == "failed"
    assert statuses["good_a.txt"]["status"] == "indexed"
    assert statuses["good_b.txt"]["status"] == "indexed"
    assert kb_service.get_stats()["failed_documents"] == 1


def test_reindex_is_idempotent_and_creates_no_duplicate_vectors(env):
    (env.kb / "notes.txt").write_text("Stable content for a repeat run.\n", encoding="utf-8")

    first = kb_service.index_all()
    ids_after_first = set(env.vectors.stored)
    records_after_first = len(_enterprise_records(env))

    second = kb_service.index_all()

    assert first["chunks"] == second["chunks"]
    assert set(env.vectors.stored) == ids_after_first
    assert len(_enterprise_records(env)) == records_after_first
    assert env.vectors.deleted_ids == []


def test_changed_content_prunes_only_that_documents_stale_vectors(env):
    (env.kb / "keep.txt").write_text("This document never changes.\n", encoding="utf-8")
    (env.kb / "edit.txt").write_text("Original body with the word alpha.\n", encoding="utf-8")
    kb_service.index_all()
    keep_ids = {vid for vid, item in env.vectors.stored.items() if item["filename"] == "keep.txt"}
    before_ids = set(env.vectors.stored)

    (env.kb / "edit.txt").write_text("Rewritten body with the word omega instead.\n", encoding="utf-8")
    kb_service.index_all()

    pruned = set(env.vectors.deleted_ids)
    assert pruned
    # Only this document's superseded chunks are removed...
    assert pruned <= before_ids
    surviving_ids = set(env.vectors.stored)
    assert keep_ids <= surviving_ids
    # ...and the new body is searchable exactly once.
    texts = [r["text"] for r in _enterprise_records(env) if r["filename"] == "edit.txt"]
    assert any("omega" in text for text in texts)
    assert not any("alpha" in text for text in texts)
    assert len(texts) == len(set(texts))


def test_unrelated_upload_collection_survives_a_full_reindex(env):
    (env.kb / "enterprise.txt").write_text("Enterprise policy text.\n", encoding="utf-8")
    env.search.index_chunks(
        "upload-conv-7",
        [{"id": "uploaded-chunk", "text": "Private uploaded evidence", "filename": "private.pdf",
          "path": "private.pdf", "metadata": {"document_key": "private.pdf"}}],
    )

    kb_service.index_all()

    assert env.search._cache.get_collection("upload-conv-7")
    assert all(item["namespace"] is None for item in env.vectors.stored.values())
    # No namespace wipe was ever attempted.
    assert env.vectors.deleted_filters == []


def test_concurrent_index_requests_are_refused_not_interleaved(env, monkeypatch):
    (env.kb / "one.txt").write_text("Body text.\n", encoding="utf-8")
    kb_service._RUN_LOCK.acquire()
    try:
        inline = kb_service.index_all()
        started = kb_service.start_index_job()
    finally:
        kb_service._RUN_LOCK.release()

    assert inline["accepted"] is False
    assert inline["status"] != "success"
    assert started["accepted"] is False
    assert "already running" in started["message"]


def test_index_job_reports_progress_and_finishes(env, monkeypatch):
    for index in range(3):
        (env.kb / f"doc{index}.txt").write_text(f"Body number {index}.\n", encoding="utf-8")

    started = kb_service.start_index_job()
    assert started["accepted"] is True

    for _ in range(200):
        job = kb_service.get_index_job()
        if job["status"] != "running":
            break
        import time

        time.sleep(0.05)

    assert job["status"] == "success", job
    assert job["processed"] == 3
    assert job["total"] == 3
    assert job["progress"] == 1.0
    assert job["current_document"] is None


# ── Batched vector writes (the original 413 failure) ─────────────────────────


class FakeIndex:
    def __init__(self, fail_times=0, error=None):
        self.calls: list[int] = []
        self.fail_times = fail_times
        self.error = error or RuntimeError("413 Payload Too Large")
        self.ids: set[str] = set()
        self.deleted: list[list[str]] = []

    def upsert(self, vectors, namespace=None):
        self.calls.append(len(vectors))
        if self.fail_times:
            self.fail_times -= 1
            raise self.error
        for vector in vectors:
            self.ids.add(vector["id"])
        return SimpleNamespace(upserted_count=len(vectors), has_errors=False, errors=[])

    def delete(self, ids=None, namespace=None, delete_all=False, filter=None):
        self.deleted.append(list(ids or []))
        return None


def _chunk(vector_id, dimensions=None):
    return {
        "id": vector_id,
        "text": "chunk body",
        "filename": "doc.txt",
        "path": "doc.txt",
        "metadata": {},
        "embedding": [0.1] * (dimensions or settings.embedding_dimensions),
    }


def test_large_corpus_is_written_in_bounded_batches(monkeypatch):
    fake = FakeIndex()
    monkeypatch.setattr(pinecone_service, "index", fake)
    chunks = [_chunk(f"id-{i}") for i in range(450)]

    written = pinecone_service.upload_chunks(chunks)

    assert written == 450
    assert fake.calls  # more than one request instead of one oversized body
    assert max(fake.calls) <= settings.pinecone_upsert_batch_size


def test_batch_is_retried_then_raises_instead_of_reporting_success(monkeypatch):
    fake = FakeIndex(fail_times=settings.pinecone_max_retries)
    monkeypatch.setattr(pinecone_service, "index", fake)
    monkeypatch.setattr(pinecone_service.time, "sleep", lambda _seconds: None)

    with pytest.raises(pinecone_service.PineconeWriteError):
        pinecone_service.upload_chunks([_chunk("id-1")])

    assert len(fake.calls) == settings.pinecone_max_retries


def test_transient_batch_failure_recovers(monkeypatch):
    fake = FakeIndex(fail_times=1)
    monkeypatch.setattr(pinecone_service, "index", fake)
    monkeypatch.setattr(pinecone_service.time, "sleep", lambda _seconds: None)

    assert pinecone_service.upload_chunks([_chunk("id-1"), _chunk("id-2")]) == 2


def test_wrong_embedding_dimension_is_rejected_before_any_write(monkeypatch):
    fake = FakeIndex()
    monkeypatch.setattr(pinecone_service, "index", fake)

    with pytest.raises(pinecone_service.PineconeWriteError, match="dimension mismatch"):
        pinecone_service.upload_chunks([_chunk("id-1", dimensions=17)])

    assert fake.calls == []


def test_delete_by_ids_batches_and_dedupes(monkeypatch):
    fake = FakeIndex()
    monkeypatch.setattr(pinecone_service, "index", fake)
    ids = [f"id-{i}" for i in range(1200)] + ["id-1"]

    deleted = pinecone_service.delete_by_ids(ids, namespace=None)

    assert deleted == 1200
    assert max(len(batch) for batch in fake.deleted) <= settings.pinecone_delete_batch_size


# ── Per-document-type chunk windows ─────────────────────────────────────────


def test_chunk_window_defaults_to_global_settings(monkeypatch):
    from backend.services import chunking

    monkeypatch.setattr(chunking, "settings", SimpleNamespace(
        chunk_size=800, chunk_overlap=150, chunk_size_overrides={},
    ))
    assert chunking.chunk_window("data") == (800, 150)
    assert chunking.splitter_for("data") is chunking.text_splitter


def test_chunk_window_uses_per_type_override(monkeypatch):
    from backend.services import chunking

    monkeypatch.setattr(chunking, "settings", SimpleNamespace(
        chunk_size=800, chunk_overlap=150, chunk_size_overrides={"data": (1600, 200)},
    ))
    assert chunking.chunk_window("data") == (1600, 200)
    assert chunking.chunk_window("document") == (800, 150)
    splitter = chunking.splitter_for("data")
    assert splitter is not chunking.text_splitter
    assert len(splitter.split_text("word " * 2000)) < len(chunking.text_splitter.split_text("word " * 2000))


def test_override_parser_accepts_type_size_overlap_pairs(monkeypatch):
    from backend.config import _chunk_overrides

    monkeypatch.setenv("CHUNK_SIZE_OVERRIDES", "data=1200:200, presentation=600, bogus, code=0:0, x=100:100")
    assert _chunk_overrides() == {"data": (1200, 200), "presentation": (600, settings.chunk_overlap)}


# ── Registry reconciliation must stay honest ────────────────────────────────


def test_sync_never_promotes_a_document_with_no_stored_chunks(env):
    (env.kb / "ghost.txt").write_text("Body.\n", encoding="utf-8")
    env.store.upsert_kb_document(
        "ghost.txt",
        {"path": str(env.kb / "ghost.txt"), "size": 5, "chunk_count": 99, "status": "indexed",
         "content_hash": "hash", "source_type": "text"},
    )

    kb_service.sync_status()

    record = _statuses(env)["ghost.txt"]
    assert record["status"] == "pending"
    assert record["chunk_count"] == 0
    stats = kb_service.get_stats()
    assert stats["indexed_documents"] == 0
    assert stats["total_chunks"] == 0


def test_sync_reports_missing_documents_without_deleting_records(env):
    env.store.upsert_kb_document(
        "gone.txt",
        {"path": str(env.kb / "gone.txt"), "size": 5, "chunk_count": 2, "status": "indexed",
         "content_hash": "hash", "source_type": "text"},
    )

    kb_service.sync_status()

    record = _statuses(env)["gone.txt"]
    assert record["status"] == "missing"
    assert env.store.get_kb_document("gone.txt") is not None


def test_single_document_reindex_and_remove_keep_stores_consistent(env):
    (env.kb / "solo.txt").write_text("Solo document body for a single reindex.\n", encoding="utf-8")
    result = kb_service.reindex_document("solo.txt")

    assert result["status"] == "indexed"
    assert result["chunk_count"] == len([r for r in _enterprise_records(env)])
    assert len(env.vectors.stored) == result["chunk_count"]

    removed = kb_service.remove_document("solo.txt")

    assert removed["status"] == "removed"
    assert _enterprise_records(env) == []
    assert env.vectors.stored == {}
    assert env.store.get_kb_document("solo.txt") is None


def test_add_document_reports_failure_instead_of_claiming_success(env, monkeypatch):
    def boom(chunks):
        raise RuntimeError("no embeddings available")

    monkeypatch.setattr(kb_service, "generate_embeddings", boom)

    result = kb_service.add_document("added.txt", b"A brand new document.\n")

    assert result["status"] == "failed"
    assert result["failed_stage"] == "embed"
    assert "no embeddings available" in result["error"]
    assert _statuses(env)["added.txt"]["status"] == "failed"
    assert env.vectors.stored == {}


def test_sync_retries_failed_unchanged_file_after_loader_or_runtime_recovers(env, monkeypatch):
    target = env.kb / "retry.txt"
    target.write_text("A valid document that first fails during embedding.\n", encoding="utf-8")

    def fail_embeddings(_texts):
        raise RuntimeError("temporary embedding outage")

    monkeypatch.setattr(kb_service, "generate_embeddings", fail_embeddings)
    initial = kb_service._index_document(target, action="added")
    assert initial["status"] == "failed"
    assert env.store.get_kb_document("retry.txt")["status"] == "failed"

    monkeypatch.setattr(kb_service, "generate_embeddings", _fake_embeddings)
    plan = kb_service.compute_sync_plan(env.kb, env.store)
    assert [item["filename"] for item in plan["update"]] == ["retry.txt"]
    assert plan["update"][0]["retry"] is True
    assert "retry.txt" in kb_service.get_sync_status()["modified"]

    result = kb_service.sync_knowledge_base(env.kb, env.store)
    assert result["status"] == "success"
    assert env.store.get_kb_document("retry.txt")["status"] == "indexed"
    assert len(env.vectors.stored) == env.store.get_kb_document("retry.txt")["chunk_count"]


def test_duplicate_source_rows_do_not_produce_duplicate_chunk_ids():
    """One document per row means the per-document counter cannot tell rows apart."""
    from backend.services.chunking import chunk_documents
    from langchain_core.documents import Document

    rows = [
        Document(page_content="Employee ID: EMP048\nName: Nandini", metadata={"source": "a.xlsx", "filename": "a.xlsx", "row": 49}),
        Document(page_content="Employee ID: EMP048\nName: Nandini", metadata={"source": "a.xlsx", "filename": "a.xlsx", "row": 51}),
        Document(page_content="Employee ID: EMP049\nName: Adarsh", metadata={"source": "a.xlsx", "filename": "a.xlsx", "row": 50}),
    ]

    chunks = chunk_documents(rows)

    ids = [chunk["id"] for chunk in chunks]
    assert len(ids) == len(set(ids)) == 3


def test_count_vectors_reads_the_default_namespace_label(monkeypatch):
    class _Summary:
        def __init__(self, count):
            self.vector_count = count

    class _Stats:
        namespaces = {"__default__": _Summary(2752), "upload-7": _Summary(54)}

    class _Index:
        def describe_index_stats(self):
            return _Stats()

    monkeypatch.setattr(pinecone_service, "index", _Index())

    assert pinecone_service.count_vectors(None) == 2752
    assert pinecone_service.count_vectors("upload-7") == 54
    assert pinecone_service.count_vectors("absent") == 0


def test_count_vectors_reports_zero_when_stats_fail(monkeypatch):
    class _Index:
        def describe_index_stats(self):
            raise RuntimeError("index unavailable")

    monkeypatch.setattr(pinecone_service, "index", _Index())

    assert pinecone_service.count_vectors(None) == 0


def test_identical_chunk_within_one_document_is_stored_once():
    """Two visually identical images on one slide are one piece of evidence."""
    from backend.services.chunking import chunk_documents
    from langchain_core.documents import Document

    slides = [
        Document(page_content="[Visual Evidence]\nA red bullet shape.", metadata={"source": "deck.pptx", "filename": "deck.pptx", "page": 7}),
        Document(page_content="[Visual Evidence]\nA red bullet shape.", metadata={"source": "deck.pptx", "filename": "deck.pptx", "page": 7}),
    ]

    chunks = chunk_documents(slides)

    assert len(chunks) == 1
    ids = [chunk["id"] for chunk in chunk_documents(slides + slides)]
    assert len(ids) == len(set(ids)) == 1
