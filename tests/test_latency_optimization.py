"""Tests for Sprint 6.6 — RAG Pipeline Latency Optimization."""

import time
from pathlib import Path
from backend.services.cache_service import BM25CorpusCache
from backend.services.embedding_service import (
    clear_embedding_cache,
    generate_embedding,
    generate_embeddings,
    get_embedding_provider,
)
from backend.services.llm_service import get_llm_provider
from backend.services.entity_grounding import (
    RelationalStore,
    get_relational_store,
    apply_entity_grounding,
)
from backend.services.hybrid_search import HybridSearchService
from backend.services.query_requirements import analyze_query
from backend.services.spell_correction import correct_query
from backend.services.structured_joins import join_table, render_join_table
from backend.services.structured_query_detector import detect_structured_intent
from backend.services.retrieval_models import RetrievedChunk


def _build_test_corpus():
    alloc_headers = ["employee_id", "project_role", "project_name", "project_id"]
    dir_headers = ["employee_id", "employee_name", "department", "office_floor"]
    
    chunks = [
        {
            "id": "alloc-schema",
            "text": "Project Allocations\nColumns\nemployee_id\nproject_role\nproject_name\nproject_id",
            "filename": "allocations.csv",
            "path": "allocations.csv",
            "metadata": {
                "doc_type": "table_schema",
                "structured_id": "sid-alloc",
                "headers": alloc_headers,
                "document_title": "Project Allocations",
                "sheet": "Sheet1",
            },
        },
        {
            "id": "dir-schema",
            "text": "Employee Directory\nColumns\nemployee_id\nemployee_name\ndepartment\noffice_floor",
            "filename": "directory.csv",
            "path": "directory.csv",
            "metadata": {
                "doc_type": "table_schema",
                "structured_id": "sid-dir",
                "headers": dir_headers,
                "document_title": "Employee Directory",
                "sheet": "Sheet1",
            },
        },
    ]
    for i in range(1, 15):
        chunks.append({
            "id": f"a{i}",
            "text": f"This record comes from the Project Allocations.\nemployee_id: EMP{i:03d}\nproject_role: Engineer{i}\nproject_name: Apollo\nproject_id: PRJ001\nSheet: Sheet1",
            "filename": "allocations.csv",
            "path": "allocations.csv",
            "metadata": {
                "doc_type": "table_row",
                "structured_id": "sid-alloc",
                "headers": alloc_headers,
                "row": i + 1,
                "document_title": "Project Allocations",
                "sheet": "Sheet1",
            },
        })
        chunks.append({
            "id": f"d{i}",
            "text": f"This record comes from the Employee Directory.\nemployee_id: EMP{i:03d}\nemployee_name: Employee {i}\ndepartment: Engineering\noffice_floor: Floor 2\nSheet: Sheet1",
            "filename": "directory.csv",
            "path": "directory.csv",
            "metadata": {
                "doc_type": "table_row",
                "structured_id": "sid-dir",
                "headers": dir_headers,
                "row": i + 1,
                "document_title": "Employee Directory",
                "sheet": "Sheet1",
            },
        })
    chunks.append({
        "id": "doc1",
        "text": "All employees must follow data security and privacy policies when handling confidential documents.",
        "filename": "policy.pdf",
        "path": "policy.pdf",
        "metadata": {"doc_type": "document", "section": "Security Guidelines"},
    })
    return chunks


# 1. Embedding Cache Correctness
def test_1_embedding_cache_correctness(monkeypatch):
    clear_embedding_cache()
    call_counts = {"count": 0}

    class MockProvider:
        name = "mock"

        def embed_texts(self, texts):
            call_counts["count"] += len(texts)
            return [[0.1] * 384 for _ in texts]

    monkeypatch.setattr(
        "backend.services.embedding_service.get_embedding_provider",
        lambda: MockProvider(),
    )

    t0 = time.perf_counter()
    v1 = generate_embedding("test query text")
    t_first = (time.perf_counter() - t0) * 1000.0

    assert call_counts["count"] == 1
    assert len(v1) == 384

    t1 = time.perf_counter()
    v2 = generate_embedding("test query text")
    t_cached = (time.perf_counter() - t1) * 1000.0

    assert call_counts["count"] == 1
    assert v1 == v2
    assert t_cached < t_first + 1.0

    batch_res = generate_embeddings(["test query text", "new query text"])
    assert len(batch_res) == 2
    assert call_counts["count"] == 2


# 2. Cache Invalidation
def test_2_cache_invalidation(tmp_path):
    cache_path = tmp_path / "bm25_cache.json"
    cache = BM25CorpusCache(str(cache_path))
    chunks = _build_test_corpus()
    
    service = HybridSearchService(cache)
    service.index_chunks("test_col", chunks)

    s1 = get_relational_store(cache, "test_col")
    s2 = get_relational_store(cache, "test_col")
    assert s1 is s2
    assert len(s1.allocation_rows_for_project("PRJ001")) == 14

    new_chunks = chunks + [{
        "id": "a999",
        "text": "This record comes from the Project Allocations.\nemployee_id: EMP999\nproject_role: Architect\nproject_name: Apollo\nproject_id: PRJ001\nSheet: Sheet1",
        "filename": "allocations.csv",
        "path": "allocations.csv",
        "metadata": {
            "doc_type": "table_row",
            "structured_id": "sid-alloc",
            "headers": ["employee_id", "project_role", "project_name", "project_id"],
            "row": 99,
            "document_title": "Project Allocations",
            "sheet": "Sheet1",
        },
    }]
    service.index_chunks("test_col", new_chunks)
    s3 = get_relational_store(cache, "test_col")
    assert s3 is not s1
    assert len(s3.allocation_rows_for_project("PRJ001")) == 15


# 3. Parallel Retrieval Equivalence
def test_3_parallel_retrieval_equivalence(monkeypatch, tmp_path):
    cache_path = tmp_path / "bm25_cache.json"
    cache = BM25CorpusCache(str(cache_path))
    chunks = _build_test_corpus()
    service = HybridSearchService(cache)
    service.index_chunks("test_col", chunks)

    monkeypatch.setattr(service, "_semantic_search", lambda q, m, n, c: [
        RetrievedChunk.from_cache_record(chunks[2])
    ])

    ranked = service._retrieve_ranked("Apollo Engineer", "test_col", None, use_semantic=True, semantic_namespace=None)
    assert len(ranked) > 0
    assert any("allocations.csv" in chunk.filename for chunk in ranked)


# 4. Reranker Deduplication Equivalence
def test_4_reranker_deduplication_equivalence(monkeypatch):
    cache = BM25CorpusCache()
    service = HybridSearchService(cache)
    chunks = _build_test_corpus()
    service.index_chunks("test_col", chunks)

    predict_calls = {"count": 0, "pairs_len": 0}

    class MockReranker:
        def predict(self, pairs):
            predict_calls["count"] += 1
            predict_calls["pairs_len"] += len(pairs)
            return [0.75 + 0.05 * i for i in range(len(pairs))]

    monkeypatch.setattr(service, "_reranker", lambda: MockReranker())

    ret_chunks = [RetrievedChunk.from_cache_record(chunks[2])] * 3 + [RetrievedChunk.from_cache_record(chunks[3])] * 2
    reranked = service._rerank("query", ret_chunks, top_k=5)
    
    assert len(reranked) == 5
    assert predict_calls["pairs_len"] == 2  # Only 2 unique texts
    scores_chunk2 = [c.rerank_score for c in reranked if c.id == ret_chunks[0].id]
    assert all(s == scores_chunk2[0] for s in scores_chunk2)


# 5. Complete Structured Retrieval
def test_5_complete_structured_retrieval(tmp_path):
    cache_path = tmp_path / "bm25_cache.json"
    cache = BM25CorpusCache(str(cache_path))
    chunks = _build_test_corpus()
    service = HybridSearchService(cache)
    service.index_chunks("test_col", chunks)

    query = "Who works on Project Apollo?"
    reqs = analyze_query(query)
    retrieval = service.retrieve(query, collection_id="test_col", use_semantic=False, requirements=reqs.requirements)
    
    assert "[AUTHORITATIVE STRUCTURED EVIDENCE" in retrieval.context
    assert "MEMBERS" in retrieval.context
    for i in range(1, 15):
        assert f"EMP{i:03d}" in retrieval.context


# 6. Cross-Table Joins
def test_6_cross_table_joins(tmp_path):
    cache_path = tmp_path / "bm25_cache.json"
    cache = BM25CorpusCache(str(cache_path))
    chunks = _build_test_corpus()
    service = HybridSearchService(cache)
    service.index_chunks("test_col", chunks)

    store = get_relational_store(cache, "test_col")
    tables = store.tables()
    join_res = join_table(tables, "sid-alloc")
    table_str = render_join_table(join_res)
    
    assert "### Project Allocations" in table_str or "### Allocations" in table_str
    assert "| Employee ID | Project Role | Project Name | Project ID | Employee Name | Department | Office Floor |" in table_str
    for i in range(1, 15):
        assert f"EMP{i:03d}" in table_str
        assert f"Employee {i}" in table_str
        assert "Engineering" in table_str
        assert "Floor 2" in table_str


# 7. Citations Preserved
def test_7_citations_preserved(tmp_path):
    cache_path = tmp_path / "bm25_cache.json"
    cache = BM25CorpusCache(str(cache_path))
    chunks = _build_test_corpus()
    service = HybridSearchService(cache)
    service.index_chunks("test_col", chunks)

    query = "Who works on Project Apollo?"
    reqs = analyze_query(query)
    retrieval = service.retrieve(query, collection_id="test_col", use_semantic=False, requirements=reqs.requirements)

    assert "allocations.csv" in retrieval.citations
    assert "directory.csv" in retrieval.citations
    assert len(retrieval.citation_details) >= 2


# 8. Normal Top-K Retrieval
def test_8_normal_top_k_retrieval(tmp_path):
    cache_path = tmp_path / "bm25_cache.json"
    cache = BM25CorpusCache(str(cache_path))
    chunks = _build_test_corpus()
    service = HybridSearchService(cache)
    service.index_chunks("test_col", chunks)

    query = "What are the data security guidelines?"
    reqs = analyze_query(query)
    retrieval = service.retrieve(query, collection_id="test_col", use_semantic=False, requirements=reqs.requirements)

    assert not detect_structured_intent(query).structured
    assert len(retrieval.chunks) <= 10
    assert any("policy.pdf" in c for c in retrieval.citations)


# 9. Connection Reuse / Provider Singleton
def test_9_connection_reuse():
    p1 = get_embedding_provider()
    p2 = get_embedding_provider()
    assert p1 is p2

    llm1 = get_llm_provider()
    llm2 = get_llm_provider()
    assert llm1 is llm2
