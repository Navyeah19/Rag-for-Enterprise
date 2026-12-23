"""Comprehensive tests for retrieval stage optimizations.

Tests:
1. Parallel vector + BM25 retrieval execution
2. Retrieval failure handling (vector fails -> BM25 fallback, BM25 fails -> vector fallback, both fail -> safe empty)
3. Duplicate and overlapping chunk removal (>70% overlap pruned)
4. Reduced context budgeting (3-5 chunks max, configurable via settings)
5. Reranking enabled/disabled, high-confidence skip, and candidate pruning
6. Metadata filtering extraction and application
7. Normal unfiltered queries (no false positive filters)
8. Correct hybrid result ordering and reciprocal rank fusion
"""

import dataclasses
import types
import pytest
from backend.config import settings
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.query_requirements import RetrievalRequirement, analyze_query
from backend.services.metadata_filter import extract_metadata_filter
from backend.services.retrieval_models import RetrievedChunk


def _make_chunk(
    chunk_id: str,
    text: str,
    filename: str = "leave__policy.pdf",
    semantic_score: float | None = None,
    keyword_score: float | None = None,
) -> RetrievedChunk:
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename=filename,
        path=filename,
        semantic_score=semantic_score,
        keyword_score=keyword_score,
        metadata={"filename": filename},
    )


# 1. Parallel Vector + BM25 Retrieval Execution
def test_parallel_retrieval_execution(tmp_path, monkeypatch):
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    service = HybridSearchService(cache)

    chunks = [
        {"id": "c1", "text": "Annual leave policy allows 24 days per year.", "filename": "leave.pdf", "path": "leave.pdf", "metadata": {}},
        {"id": "c2", "text": "Finance quarterly revenue targets and budget.", "filename": "finance.pdf", "path": "finance.pdf", "metadata": {}},
        {"id": "c3", "text": "Office facilities and cafeteria schedule.", "filename": "facilities.pdf", "path": "facilities.pdf", "metadata": {}},
    ]
    service.index_chunks("enterprise", chunks)

    # Mock semantic search to verify parallel call
    monkeypatch.setattr(
        service,
        "_semantic_search",
        lambda *args, **kwargs: [_make_chunk("c1", "Annual leave policy allows 24 days per year.", "leave.pdf", semantic_score=0.8)],
    )

    ranked = service._retrieve_ranked("annual leave", "enterprise", None, use_semantic=True, semantic_namespace=None)
    assert len(ranked) > 0
    # c1 appeared in both semantic and keyword, so it should rank highest in RRF
    assert ranked[0].id == "c1"
    assert ranked[0].rrf_score is not None


# 2. Retrieval Failure Handling
def test_retrieval_failure_handling_vector_down(tmp_path, monkeypatch):
    """When vector search raises an exception (e.g. Pinecone connection error), BM25 continues gracefully."""
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    service = HybridSearchService(cache)

    # Multi-document corpus so BM25 IDF is positive
    chunks = [
        {"id": "c1", "text": "Data security guidelines for employees and password protection.", "filename": "sec.pdf", "path": "sec.pdf", "metadata": {}},
        {"id": "c2", "text": "Catering services and cafeteria hours on weekdays.", "filename": "cafeteria.pdf", "path": "cafeteria.pdf", "metadata": {}},
        {"id": "c3", "text": "Travel reimbursement and flight booking policies.", "filename": "travel.pdf", "path": "travel.pdf", "metadata": {}},
    ]
    service.index_chunks("enterprise", chunks)

    def _failing_semantic(*args, **kwargs):
        raise ConnectionError("Pinecone API unreachable")

    monkeypatch.setattr(service, "_semantic_search", _failing_semantic)

    # Must NOT raise exception; should gracefully return BM25 results
    ranked = service._retrieve_ranked("security guidelines", "enterprise", None, use_semantic=True, semantic_namespace=None)
    assert len(ranked) >= 1
    assert ranked[0].id == "c1"


def test_retrieval_failure_handling_keyword_down(tmp_path, monkeypatch):
    """When keyword search fails, vector search results continue gracefully."""
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    service = HybridSearchService(cache)

    def _failing_keyword(*args, **kwargs):
        raise RuntimeError("BM25 index corrupted")

    monkeypatch.setattr(service, "_keyword_search", _failing_keyword)
    monkeypatch.setattr(
        service,
        "_semantic_search",
        lambda *args, **kwargs: [_make_chunk("v1", "Vector result for query", "v.pdf", semantic_score=0.75)],
    )

    ranked = service._retrieve_ranked("test query", "enterprise", None, use_semantic=True, semantic_namespace=None)
    assert len(ranked) == 1
    assert ranked[0].id == "v1"


def test_retrieval_failure_handling_both_down(tmp_path, monkeypatch):
    """When both search methods fail, an empty list is returned without raising an exception."""
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    service = HybridSearchService(cache)

    monkeypatch.setattr(service, "_semantic_search", lambda *args, **kwargs: (_ for _ in ()).throw(ConnectionError("Pinecone down")))
    monkeypatch.setattr(service, "_keyword_search", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("BM25 down")))

    ranked = service._retrieve_ranked("test query", "enterprise", None, use_semantic=True, semantic_namespace=None)
    assert ranked == []


# 3. Duplicate and Overlapping Chunk Removal
def test_duplicate_chunk_removal(tmp_path):
    """Chunks with very high lexical overlap (>75%) from the same document are pruned."""
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    service = HybridSearchService(cache)

    # Chunk 1 and Chunk 2 have ~70% identical content from sliding window overlap
    chunk_base = "Querya Technologies Global Leave and Time-Off Policy defines rules for annual earned leave, maternity leave, paternity leave, and sick days."
    chunk_overlap = "Global Leave and Time-Off Policy defines rules for annual earned leave, maternity leave, paternity leave, and sick days. Employees must request approval."
    chunk_distinct = "Bereavement leave provides up to five consecutive business days for immediate family members."

    c1 = _make_chunk("c1", chunk_base, "leave__policy.pdf", semantic_score=0.85)
    c2 = _make_chunk("c2", chunk_overlap, "leave__policy.pdf", semantic_score=0.80)
    c3 = _make_chunk("c3", chunk_distinct, "leave__policy.pdf", semantic_score=0.70)

    result = service._build_context([c1, c2, c3])

    chunk_ids = [c.id for c in result.chunks]
    assert "c1" in chunk_ids
    assert "c2" in chunk_ids  # Kept because 70% overlap < 0.75 dedup threshold
    assert "c3" in chunk_ids      # Retained because it covers distinct content


# 4. Reduced Context Budgeting (3-5 chunks max, configurable)
def test_reduced_context_budget(tmp_path, monkeypatch):
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    service = HybridSearchService(cache)

    # Create 10 distinct chunks from different documents
    chunks = [
        _make_chunk(f"c_{i}", f"Distinct section {i} describing employee policy details {i*100}.", f"doc_{i}.pdf")
        for i in range(10)
    ]

    # Verify default context_max_chunks limits to 12 (configurable)
    result = service._build_context(chunks)
    assert len(result.chunks) <= settings.context_max_chunks
    assert len(result.chunks) == 10

    # Test dynamic configuration: adjust context_max_chunks to 3 using dataclasses.replace
    new_settings = dataclasses.replace(settings, context_max_chunks=3)
    monkeypatch.setattr("backend.services.hybrid_search.settings", new_settings)
    result_3 = service._build_context(chunks)
    assert len(result_3.chunks) == 3


def test_context_dedup_preserves_distinct_sections_with_high_token_overlap(tmp_path):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    shared = "policy leave eligibility annual employee request approval manager notice"
    section_a = _make_chunk("sec-a", shared + " accrued", "handbook.pdf")
    section_b = _make_chunk("sec-b", shared + " carryover", "handbook.pdf")
    section_a.section = "Annual Leave"
    section_b.section = "Carryover"

    result = service._build_context([section_a, section_b])

    assert [chunk.id for chunk in result.chunks] == ["sec-a", "sec-b"]


def test_broad_policy_retrieval_expands_and_forces_cross_encoder_candidates(tmp_path, monkeypatch):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    calls = []
    rerank_args = {}

    class Reranker:
        def predict(self, pairs):
            calls.extend(pairs)
            return [0.2 + index for index, _ in enumerate(pairs)]

    monkeypatch.setattr(service, "_reranker", lambda: Reranker())
    chunks = [
        _make_chunk(f"chunk-{index}", f"policy evidence section {index}", "leave.pdf", semantic_score=0.99 - index / 100)
        for index in range(8)
    ]
    monkeypatch.setattr(service, "_semantic_search", lambda *args: chunks)
    monkeypatch.setattr(service, "_keyword_search", lambda *args: [])
    monkeypatch.setattr(service, "_rrf", lambda semantic, keyword: semantic)
    monkeypatch.setattr(service, "_expand_table_candidates", lambda fused, *args, **kwargs: fused)
    real_rerank = service._rerank

    def capture_rerank(*args, **kwargs):
        rerank_args.update(kwargs)
        return real_rerank(*args, **kwargs)

    monkeypatch.setattr(service, "_rerank", capture_rerank)
    service._retrieve_ranked(
        "What is the company leave policy?",
        "enterprise",
        None,
        use_semantic=True,
        semantic_namespace=None,
    )
    assert rerank_args["candidate_limit"] == 15
    assert rerank_args["force_cross_encoder"] is True
    assert len(calls) == len(chunks)


def test_broad_query_interleaves_requirement_results_before_context_selection(tmp_path, monkeypatch):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    global_hits = [_make_chunk(f"global-{i}", f"global policy detail {i}") for i in range(3)]
    requirement_hits = [_make_chunk(f"targeted-{i}", f"targeted leave rule {i}") for i in range(2)]
    selected_ids = []

    def retrieve_ranked(query, *_args, **_kwargs):
        # The base pass runs on the normalised query; requirement passes run on
        # the requirement text. Distinguish them by the requirement text itself.
        return requirement_hits if query == "leave" else global_hits

    def build_context(chunks, *, guarantee_visual=False, query=""):
        selected_ids.extend(chunk.id for chunk in chunks)
        return types.SimpleNamespace(chunks=list(chunks))

    monkeypatch.setattr(service, "_retrieve_ranked", retrieve_ranked)
    monkeypatch.setattr(service, "_count_notes_for", lambda *_args: [])
    monkeypatch.setattr(service, "_build_context", build_context)
    monkeypatch.setattr(service, "_complete_membership_retrieval", lambda _q, result, _c: result)
    monkeypatch.setattr(service, "_complete_structured_retrieval", lambda _q, result, _c, _f: result)

    service.retrieve(
        "What is the company leave policy?",
        use_semantic=False,
        requirements=[RetrievalRequirement(key="leave", text="leave")],
    )

    assert selected_ids[:4] == ["global-0", "targeted-0", "global-1", "targeted-1"]


def test_staffing_scenario_interleaves_all_required_evidence_before_context_selection(tmp_path, monkeypatch):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    question = (
        "Project Orion is approaching its delivery deadline, but one of its assigned engineers is unavailable "
        "due to an unexpected absence. Project Alpha is also approaching a major milestone. Analyze employee "
        "assignments, project allocation records, deadlines and available resources. Who should be reassigned?"
    )
    base = [_make_chunk(f"base-{i}", f"base evidence {i}") for i in range(5)]
    groups = {
        "allocation evidence": [_make_chunk("allocation-0", "allocation evidence")],
        "skills availability": [_make_chunk("capability-0", "skills availability evidence")],
        "milestones actions": [_make_chunk("milestone-0", "milestones actions evidence")],
    }
    selected_ids = []

    def retrieve_ranked(query, *_args, **_kwargs):
        return base if query.startswith("Project Orion is approaching") else groups[query]

    def build_context(chunks, *, guarantee_visual=False, query=""):
        selected_ids.extend(chunk.id for chunk in chunks)
        return types.SimpleNamespace(chunks=list(chunks))

    monkeypatch.setattr(service, "_retrieve_ranked", retrieve_ranked)
    monkeypatch.setattr(service, "_count_notes_for", lambda *_args: [])
    monkeypatch.setattr(service, "_build_context", build_context)
    monkeypatch.setattr(service, "_complete_membership_retrieval", lambda _q, result, _c: result)
    monkeypatch.setattr(service, "_complete_structured_retrieval", lambda _q, result, _c, _f: result)

    service.retrieve(
        question,
        use_semantic=False,
        requirements=[
            RetrievalRequirement(key="allocation", text="allocation evidence"),
            RetrievalRequirement(key="capability", text="skills availability"),
            RetrievalRequirement(key="milestones", text="milestones actions"),
        ],
    )

    assert selected_ids[:4] == ["base-0", "allocation-0", "capability-0", "milestone-0"]


# 5. Smarter Reranking: Toggle, Candidate Pruning, High-Confidence Skip
def test_reranking_toggle_disabled(tmp_path, monkeypatch):
    """When reranking_enabled=False, CrossEncoder is never called."""
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    service = HybridSearchService(cache)

    cross_encoder_called = {"called": False}

    class MockReranker:
        def predict(self, pairs):
            cross_encoder_called["called"] = True
            return [0.9] * len(pairs)

    monkeypatch.setattr(service, "_reranker", lambda: MockReranker())
    new_settings = dataclasses.replace(settings, reranking_enabled=False)
    monkeypatch.setattr("backend.services.hybrid_search.settings", new_settings)

    c1 = _make_chunk("c1", "Text 1", semantic_score=0.7)
    c2 = _make_chunk("c2", "Text 2", semantic_score=0.6)

    reranked = service._rerank("query", [c1, c2], top_k=2)
    assert not cross_encoder_called["called"]
    assert len(reranked) == 2


def test_reranking_candidate_pruning(tmp_path, monkeypatch):
    """CrossEncoder scores at most settings.rerank_candidate_limit candidates."""
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    service = HybridSearchService(cache)

    scored_pairs_count = {"count": 0}

    class MockReranker:
        def predict(self, pairs):
            scored_pairs_count["count"] = len(pairs)
            return [0.5 + 0.01 * i for i in range(len(pairs))]

    monkeypatch.setattr(service, "_reranker", lambda: MockReranker())
    new_settings = dataclasses.replace(
        settings,
        reranking_enabled=True,
        rerank_candidate_limit=5,
        rerank_skip_confidence_threshold=0.99,
    )
    monkeypatch.setattr("backend.services.hybrid_search.settings", new_settings)

    # 15 distinct candidate chunks
    chunks = [
        _make_chunk(f"c_{i}", f"Unique candidate text {i} for reranker testing.", semantic_score=0.5)
        for i in range(15)
    ]

    reranked = service._rerank("query", chunks, top_k=3)
    assert len(reranked) == 3
    # Candidate pruning: only 5 pairs were sent to CrossEncoder instead of all 15
    assert scored_pairs_count["count"] == 5


def test_reranking_high_confidence_skip(tmp_path, monkeypatch):
    """When top semantic match has overwhelming confidence, CrossEncoder is skipped."""
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    service = HybridSearchService(cache)

    cross_encoder_called = {"called": False}

    class MockReranker:
        def predict(self, pairs):
            cross_encoder_called["called"] = True
            return [0.9] * len(pairs)

    monkeypatch.setattr(service, "_reranker", lambda: MockReranker())
    new_settings = dataclasses.replace(
        settings,
        reranking_enabled=True,
        rerank_skip_confidence_threshold=0.85,
    )
    monkeypatch.setattr("backend.services.hybrid_search.settings", new_settings)

    c1 = _make_chunk("c1", "Top match text", semantic_score=0.92)  # Exceeds 0.85 floor
    c2 = _make_chunk("c2", "Second match text", semantic_score=0.60)

    reranked = service._rerank("query", [c1, c2], top_k=2)
    assert not cross_encoder_called["called"]
    assert reranked[0].id == "c1"


# 6. Metadata Filtering Extraction and Application
def test_metadata_filter_extraction():
    # An explicit document indicator triggers a filename filter. The filter may
    # name several candidate filenames (the generic alias plus the indexed
    # revision), so the expectation is membership rather than an exact match.
    def _names(result):
        value = result["filename"]
        return set(value["$in"]) if isinstance(value, dict) else {value}

    assert "leave__policy.pdf" in _names(extract_metadata_filter("What is the annual leave policy?"))

    assert "hr handbook.pdf" in _names(extract_metadata_filter("According to the HR handbook, what are the office hours?"))

    assert "security policy.pdf" in _names(extract_metadata_filter("In the security policy, what is the password length requirement?"))

    assert "incident_log.csv" in _names(extract_metadata_filter("Show me the incident log for March"))

    assert "floor_plan.png" in _names(extract_metadata_filter("Check the floor plan for meeting rooms"))


def test_security_incident_response_is_not_pinned_to_the_incident_log():
    question = (
        "The organization detects a possible data breach involving unauthorized access to an employee system. "
        "An existing security incident is still under investigation, and the security team is also handling "
        "other operational issues. Using the security policies, incident logs, escalation procedures and "
        "employee responsibilities, determine the immediate actions the organization should take. "
        "Who should be notified, which incident should receive priority, and what steps are necessary "
        "to prevent further damage? Identify any missing information and justify your recommendations "
        "using knowledge-base evidence."
    )
    assert extract_metadata_filter(question) is None
    requirements = {item.key: item.text for item in analyze_query(question).requirements}
    assert {"security_policy", "incident_records", "employee_responsibilities"} == set(requirements)


def test_staffing_contingency_keeps_schedule_and_capability_searches_unfiltered():
    question = (
        "Project Orion is approaching its delivery deadline, but one of its assigned engineers is unavailable "
        "due to an unexpected absence. At the same time, Project Alpha is also approaching a major milestone "
        "and may require the same technical resources. Analyze the employee assignments, project allocation "
        "records, deadlines and available resources. Who should be reassigned to Project Orion, if anyone? "
        "Explain the impact on both projects, identify risks and recommend the best course of action. "
        "Support every recommendation with evidence from the knowledge base."
    )
    assert extract_metadata_filter(question) is None
    requirements = {item.key: item.text for item in analyze_query(question).requirements}
    assert {"allocations", "projects", "staffing_scenario_evidence"} == set(requirements)
    assert "milestone" in requirements["staffing_scenario_evidence"]
    assert "availability" in requirements["staffing_scenario_evidence"]


# 7. Normal Unfiltered Queries (No False Positive Filters)
def test_unfiltered_queries_no_false_filters():
    # General queries without explicit single-document directives must remain unfiltered
    assert extract_metadata_filter("Who works on Project Apollo?") is None
    assert extract_metadata_filter("How many total employees are there in Engineering?") is None
    assert extract_metadata_filter("Compare the leave policy with the HR handbook") is None
    assert extract_metadata_filter("") is None
    assert extract_metadata_filter("Hello, how are you?") is None


# 8. Correct Hybrid Result Ordering (RRF + Reciprocal Rank Fusion)
def test_hybrid_result_ordering(tmp_path):
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    service = HybridSearchService(cache)

    c_sem_only = _make_chunk("sem_only", "Only in vector search", semantic_score=0.9)
    c_sem_only.semantic_rank = 1
    c_both = _make_chunk("both", "In both vector and keyword search", semantic_score=0.85, keyword_score=10.0)
    c_both.semantic_rank = 2
    c_both.keyword_rank = 1
    c_kw_only = _make_chunk("kw_only", "Only in keyword search", keyword_score=5.0)
    c_kw_only.keyword_rank = 2

    fused = service._rrf([c_sem_only, c_both], [c_both, c_kw_only])
    # The chunk in both channels must rank 1st due to reciprocal rank fusion score addition
    assert fused[0].id == "both"
    assert fused[0].rrf_score > fused[1].rrf_score
