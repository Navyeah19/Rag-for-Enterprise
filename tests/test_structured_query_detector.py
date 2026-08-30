"""Generic tests for structured-data retrieval detection.

The detector and the complete-record retrieval pass are deliberately free of
domain vocabulary: no company, project, employee, filename, or specific
question is referenced by the implementation, so the fixtures here use the
same neutral, table-agnostic vocabulary.
"""

import pytest

from backend.config import settings
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.structured_query_detector import (
    detect_structured_intent,
    is_structured_query,
)


class _FakeReranker:
    def predict(self, pairs):
        return [len(document) for _, document in pairs]


# ── Detector unit tests ─────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "query",
    [
        "list all records where status is active",
        "show me every row in the table",
        "how many records match the condition",
        "count the entries in the table",
        "what is the total number of records",
        "sum the amounts of all matching rows",
        "what is the total value of the filtered items",
        "filter the records by region",
        "list the items that were updated",
        "which records have a pending state",
        "all entries matching the criteria",
        "give me a complete list of the results",
        "how many rows contain a null value",
        "where status equals active",
        "filtered by amount",
        "all employees in a project",
        "show me all employees in the project",
    ],
)
def test_detects_structured_retrieval_queries(query):
    intent = detect_structured_intent(query)
    assert intent.structured
    assert intent.operation in ("list", "count", "sum", "filter")
    assert intent.hints
    assert is_structured_query(query)


@pytest.mark.parametrize(
    "query",
    [
        "what is the leave policy",
        "summarize the handbook",
        "who is responsible for the report",
        "explain how the system works",
        "where is the office located",
        "list the steps to troubleshoot",
        "describe the floor plan",
        "what is the project overview",
        "give me an overview of the project",
    ],
)
def test_does_not_flag_document_queries(query):
    intent = detect_structured_intent(query)
    assert not intent.structured
    assert intent.operation == "none"
    assert not intent.hints
    assert not is_structured_query(query)


@pytest.mark.parametrize(
    ("query", "operation"),
    [
        ("how many records match the condition", "count"),
        ("count the entries in the table", "count"),
        ("sum the amounts of all matching rows", "sum"),
        ("what is the total value of the filtered items", "sum"),
        ("list all records where status is active", "list"),
        ("filter the records by region", "filter"),
    ],
)
def test_operation_priority(query, operation):
    assert detect_structured_intent(query).operation == operation


@pytest.mark.parametrize(
    "query",
    ["", "   ", None],
)
def test_empty_or_blank_queries_are_not_structured(query):
    assert not detect_structured_intent(query).structured


def test_intent_bool_reflects_detection():
    assert detect_structured_intent("count all records")
    assert not detect_structured_intent("summarize the handbook")


# ── Complete-record retrieval pass (integration) ────────────────────────────

def _structured_chunk(chunk_id, text, doc_type, sid, headers, row=None):
    metadata = {
        "doc_type": doc_type,
        "structured_id": sid,
        "headers": headers,
        "document_title": "Records",
        "sheet": "Sheet1",
    }
    if row is not None:
        metadata["row"] = row
    return {
        "id": chunk_id,
        "text": text,
        "filename": "records.csv",
        "path": "records.csv",
        "metadata": metadata,
    }


def _table_corpus():
    headers = ["Name", "Amount"]
    chunks = [
        _structured_chunk(
            "schema", "Records\nColumns\nName\nAmount", "table_schema", "sid", headers
        )
    ]
    for index, (name, amount) in enumerate(
        [("Alpha", 10), ("Beta", 20), ("Gamma", 30)], start=2
    ):
        chunks.append(
            _structured_chunk(
                f"row{index}",
                f"This record comes from the Records.\nName: {name}\nAmount: {amount}\nSheet: Sheet1",
                "table_row",
                "sid",
                headers,
                row=index,
            )
        )
    return chunks


def _service(tmp_path, chunks):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks("enterprise", chunks)
    return service


def test_structured_query_returns_every_record(tmp_path):
    """'List all' must not be answered from a top-k sample: all rows are present."""
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve("list all records", use_semantic=False)

    rows = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_row"]
    assert len(rows) == 3
    assert all(chunk.metadata.get("requirement") == "structured" for chunk in rows)


def test_count_query_emits_exact_aggregate_note(tmp_path):
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve("how many records", use_semantic=False)

    notes = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_count"]
    assert notes
    assert "contains 3 data rows" in notes[0].text
    rows = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_row"]
    assert len(rows) == 3


def test_sum_query_emits_aggregate_note(tmp_path):
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve("sum the amounts", use_semantic=False)

    notes = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_sum"]
    assert notes
    assert "total of the 'Amount' column across 3 matching rows" in notes[0].text
    assert "is 60" in notes[0].text


def test_filter_query_returns_full_record_set(tmp_path):
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve("filter the records by region", use_semantic=False)

    rows = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_row"]
    assert len(rows) == 3


def test_metadata_filter_narrows_structured_records(tmp_path):
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve(
        "count all records",
        use_semantic=False,
        metadata_filter={"Name": "Beta"},
    )

    notes = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_count"]
    assert notes and "contains 1 data rows" in notes[0].text


def test_non_structured_query_does_not_inject_table_rows(tmp_path):
    """Plain document questions keep normal retrieval; no structured pass."""
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve("summarize the handbook", use_semantic=False)

    assert not [c for c in result.chunks if c.metadata.get("doc_type") == "table_row"]


def test_structured_query_on_corpus_without_tables_is_noop(tmp_path):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks(
        "enterprise",
        [
            {
                "id": "pdf1",
                "text": "The leave policy grants annual leave.",
                "filename": "handbook.pdf",
                "path": "handbook.pdf",
                "metadata": {"doc_type": "text"},
            }
        ],
    )

    result = service.retrieve("count all records", use_semantic=False)

    assert result.chunks == []


def test_structured_pass_does_not_alter_top_k_retrieval(tmp_path):
    """Detector wiring leaves the normal ranked pipeline untouched for docs."""
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks(
        "enterprise",
        [
            {
                "id": "a",
                "text": "The HR leave policy grants annual leave.",
                "filename": "handbook.pdf",
                "path": "handbook.pdf",
                "metadata": {},
            },
            {
                "id": "b",
                "text": "Engineering leave policy differs from the HR policy.",
                "filename": "handbook.pdf",
                "path": "handbook.pdf",
                "metadata": {},
            },
            {
                "id": "c",
                "text": "Finance quarterly revenue targets.",
                "filename": "finance.pdf",
                "path": "finance.pdf",
                "metadata": {},
            },
            {
                "id": "d",
                "text": "Sales onboarding checklist.",
                "filename": "sales.pdf",
                "path": "sales.pdf",
                "metadata": {},
            },
            {
                "id": "e",
                "text": "Support escalation workflow.",
                "filename": "support.pdf",
                "path": "support.pdf",
                "metadata": {},
            },
            {
                "id": "f",
                "text": "Procurement vendor evaluation.",
                "filename": "procurement.pdf",
                "path": "procurement.pdf",
                "metadata": {},
            },
        ],
    )

    result = service.retrieve("leave policy", use_semantic=False)
    assert result.citations == ["handbook.pdf"]
    assert {chunk.id for chunk in result.chunks} == {"a", "b"}
