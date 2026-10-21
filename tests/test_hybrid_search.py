from backend.config import settings
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.retrieval_models import RetrievedChunk


class _FakeReranker:
    def predict(self, pairs):
        return [len(document) for _, document in pairs]


def _chunk(chunk_id, text, filename="handbook.pdf", department="HR"):
    return {
        "id": chunk_id,
        "text": text,
        "filename": filename,
        "path": filename,
        "metadata": {"department": department},
    }


def test_bm25_context_preserves_filter_and_citations(tmp_path):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    # Corpus large enough that BM25 idf is positive for the query terms, and
    # includes a non-HR chunk that matches the query so the metadata filter
    # is genuinely exercised.
    service.index_chunks(
        "enterprise",
        [
            _chunk("hr_leave", "The HR leave policy grants annual leave."),
            _chunk("eng_leave", "Engineering leave policy differs from the HR policy.", department="Engineering"),
            _chunk("three", "Finance quarterly revenue targets."),
            _chunk("four", "Sales onboarding checklist."),
            _chunk("five", "Support escalation workflow."),
            _chunk("six", "Procurement vendor evaluation."),
        ],
    )

    result = service.retrieve(
        "leave policy",
        metadata_filter={"department": "HR"},
        use_semantic=False,
    )

    assert [chunk.id for chunk in result.chunks] == ["hr_leave"]
    assert result.citations == ["handbook.pdf"]
    assert "leave policy" in result.context.lower()


def test_rrf_merges_channels_by_chunk_id(tmp_path):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    semantic = RetrievedChunk(id="shared", text="A", filename="a", path="a", semantic_rank=2)
    keyword = RetrievedChunk(id="shared", text="A", filename="a", path="a", keyword_rank=1)
    other = RetrievedChunk(id="other", text="B", filename="b", path="b", semantic_rank=1)

    fused = service._rrf([other, semantic], [keyword])

    assert len(fused) == 2
    assert fused[0].id == "shared"
    assert fused[0].semantic_rank == 2
    assert fused[0].keyword_rank == 1


def _table_chunk(chunk_id, text, sid, doc_type, score, filename="employees.xlsx"):
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename=filename,
        path=filename,
        metadata={"doc_type": doc_type, "structured_id": sid, "sheet": "Sheet", "row": 2},
        rerank_score=score,
    )


def test_table_boost_ranks_rows_from_retrieved_schema(tmp_path):
    """Rows sharing a schema's structured_id are boosted above unrelated rows."""
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    schema = _table_chunk("schema", "Employee Directory\nColumns\nName\nDepartment", "sid-emp", "table_schema", 0.9)
    employee_row = _table_chunk("row1", "Employee Name: John\nDepartment: HR", "sid-emp", "table_row", 0.5)
    unrelated = _table_chunk("pdf", "Leave policy grants annual leave.", "other", "text", 0.6)

    ranked = service._table_boost([unrelated, employee_row, schema])

    # The employee row should be boosted above the unrelated PDF.
    assert ranked[0].id == employee_row.id or ranked[1].id == employee_row.id
    assert ranked[0].rerank_score >= 0.5 + settings.structure_boost_weight - 0.001
    assert ranked.index(employee_row) < ranked.index(unrelated)


def _structured_chunk(chunk_id, text, doc_type, sid, filename="employees.xlsx", row=None):
    return {
        "id": chunk_id,
        "text": text,
        "filename": filename,
        "path": filename,
        "metadata": {"doc_type": doc_type, "structured_id": sid, "row": row},
    }


def test_retrieve_expands_rows_when_schema_hits(tmp_path):
    """A table-level query that matches the schema chunk gets the table's rows.

    The rows never match the keyword query on their own, so without the generic
    schema-driven expansion no row would reach the final context. This must work
    for any spreadsheet, not just a specific document.
    """
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    chunks = [
        _structured_chunk("schema", "Employee Directory\nColumns\nName\nDepartment", "table_schema", "sid"),
        _structured_chunk("pdf", "Finance quarterly revenue targets.", "text", "other", filename="finance.pdf"),
    ]
    for i in range(5):
        chunks.append(
            _structured_chunk(
                f"row{i}",
                f"Employee ID: EMP00{i}\nName: Person {i}\nDepartment: HR",
                "table_row",
                "sid",
                row=i + 2,
            )
        )
    service.index_chunks("enterprise", chunks)

    result = service.retrieve("directory", use_semantic=False)

    row_count = sum(1 for c in result.chunks if c.metadata.get("doc_type") == "table_row")
    schema_count = sum(1 for c in result.chunks if c.metadata.get("doc_type") == "table_schema")
    note_count = sum(1 for c in result.chunks if c.metadata.get("doc_type") == "table_count")
    assert row_count == 5
    assert schema_count == 1
    assert note_count == 1
    assert result.citations == ["employees.xlsx"]


def test_retrieve_leaves_non_table_corpus_unchanged(tmp_path):
    """Documents without structured metadata are untouched by the expansion."""
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks(
        "enterprise",
        [
            _chunk("a", "The HR leave policy grants annual leave."),
            _chunk("b", "Engineering leave policy differs from the HR policy."),
            _chunk("c", "Finance quarterly revenue targets."),
            _chunk("d", "Sales onboarding checklist."),
            _chunk("e", "Support escalation workflow."),
            _chunk("f", "Procurement vendor evaluation."),
        ],
    )
    result = service.retrieve("leave policy", use_semantic=False)
    assert result.chunks
    assert all(c.metadata.get("doc_type") is None for c in result.chunks)
    assert result.citations == ["handbook.pdf"]


def test_exact_code_symbol_uses_matching_indexed_code_and_keeps_provenance(tmp_path):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service.index_chunks(
        "enterprise",
        [
            {
                "id": "code-target", "text": "def _complete_structured_retrieval():\n    return True",
                "filename": "service.py", "path": "backend/service.py",
                "metadata": {"code_file": True, "source_type": "code", "file_path": "backend/service.py"},
            },
            _chunk("meeting", "The project meeting covered service reliability.", "Sprint_Meeting_Minutes.md"),
        ],
    )
    service._rerank = lambda query, chunks, **kwargs: chunks

    result = service.retrieve(
        "Explain _complete_structured_retrieval in backend/services/hybrid_search.py.",
        use_semantic=True,
    )

    assert [chunk.id for chunk in result.chunks] == ["code-target"]
    assert "_complete_structured_retrieval" in result.context
    assert result.citations == ["service.py"]


def test_missing_exact_code_symbol_does_not_send_unrelated_prose_to_generation(tmp_path):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service.index_chunks(
        "enterprise",
        [
            {
                "id": "other-code", "text": "def neighboring_target():\n    return True",
                "filename": "service.py", "path": "backend/service.py",
                "metadata": {"code_file": True, "source_type": "code", "file_path": "backend/service.py"},
            },
            _chunk("meeting", "The project meeting covered service reliability.", "Sprint_Meeting_Minutes.md"),
        ],
    )
    service._retrieve_ranked = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("an exact code target absent from the corpus must not fall back to semantic prose")
    )

    result = service.retrieve(
        "Explain _complete_structured_retrieval in backend/services/hybrid_search.py.",
        use_semantic=True,
    )

    assert result.context == ""
    assert result.citations == []


def test_code_function_flows_from_file_loader_through_chunks_to_isolated_search(tmp_path):
    from backend.services.chunking import chunk_documents
    from backend.services.ingestion_service import load_file
    from backend.services.retrieval_models import detail_from_chunk

    source_root = tmp_path / "code-analysis"
    source_root.mkdir()
    source_file = source_root / "worker.py"
    source_file.write_text(
        "def calculate_project_total(items):\n"
        "    \"\"\"Return the sum of project item amounts.\"\"\"\n"
        "    return sum(item.amount for item in items)\n",
        encoding="utf-8",
    )
    documents = load_file(source_file, base_dir=source_root, workspace="code-analysis")
    chunks = chunk_documents(documents)
    assert len(chunks) == 1
    assert chunks[0]["metadata"]["code_file"] is True
    assert chunks[0]["metadata"]["function_name"] == "calculate_project_total"

    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "isolated-bm25.json")))
    service.index_chunks("conn-code-analysis", chunks)
    service._rerank = lambda query, ranked, **kwargs: ranked
    result = service.retrieve(
        "Explain function calculate_project_total in worker.py",
        collection_id="conn-code-analysis",
        use_semantic=False,
    )

    assert len(result.chunks) == 1
    assert "calculate_project_total" in result.chunks[0].text
    detail = detail_from_chunk(result.chunks[0])
    assert detail["source_file"].endswith("worker.py")
    assert detail["metadata"]["line_start"] == 1
    assert detail["metadata"]["line_end"] == 3
    assert detail["location"] == "Lines 1-3"
