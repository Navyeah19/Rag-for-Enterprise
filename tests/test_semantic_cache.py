"""Tests for semantic response cache SET integration."""

import pytest
from types import SimpleNamespace
from unittest.mock import Mock, patch, MagicMock
from backend.services.semantic_cache import SemanticResponseCache, semantic_cache, is_cacheable
from backend.services.agent_service import run_agentic_rag
from backend.config import settings


@pytest.mark.parametrize(
    "question",
    [
        "What is visible in this dashboard?",
        "Describe our sales performance dashboard. What metrics and trends are visible?",
        "Explain the architecture diagram.",
        "Does the answer cite the actual PNG?",
    ],
)
def test_visual_queries_bypass_semantic_cache(question):
    assert not is_cacheable(question)


@pytest.fixture(autouse=True)
def clear_cache():
    """Clear semantic cache before each test."""
    semantic_cache.clear()
    yield
    semantic_cache.clear()


def test_semantic_cache_set_after_rag_generation():
    """Test that semantic cache SET is called after successful RAG answer generation."""
    
    # Mock the embedding service to return a fixed embedding
    mock_embedding = [0.1] * 384
    
    with patch('backend.services.embedding_service.generate_embedding') as mock_gen_embed:
        mock_gen_embed.return_value = mock_embedding
        
        # Mock the entire RAG pipeline components
        with patch('backend.services.agent_service.create_retrieval_plan') as mock_plan:
            mock_plan.return_value = {
                "tools": ["hybrid_retrieval"],
                "steps": [{"step": 1, "tool": "hybrid_retrieval", "query": "test query"}],
                "search_queries": ["test query"],
                "reasoning": "Test plan",
            }
            
            with patch('backend.services.agent_service.classify_query') as mock_classify:
                mock_classify.return_value = "factual"
                
                with patch('backend.services.agent_service.AgentOrchestrator') as mock_orch:
                    mock_orch_instance = Mock()
                    mock_orch.return_value = mock_orch_instance
                    
                    # Mock retrieval result
                    from backend.services.retrieval_models import RetrievalResult
                    mock_retrieval = RetrievalResult(
                        chunks=[],
                        context="Test context for answering",
                        citations=["test_doc.pdf"],
                        citation_details=[{
                            "document_name": "test_doc.pdf",
                            "page": 1,
                            "chunk_id": "chunk1",
                            "similarity_score": 0.85,
                        }]
                    )
                    mock_orch_instance.execute_plan.return_value = mock_retrieval
                    
                    with patch('backend.services.agent_service.filter_by_relevance') as mock_filter_rel:
                        mock_filter_rel.return_value = mock_retrieval
                        
                        with patch('backend.services.agent_service.filter_by_grounding') as mock_filter_ground:
                            mock_filter_ground.return_value = mock_retrieval
                            
                            with patch('backend.services.agent_service.generate_answer') as mock_gen_answer:
                                mock_gen_answer.return_value = "Test answer from RAG pipeline"
                                
                                with patch('backend.services.agent_service.defense_service') as mock_defense:
                                    mock_defense.assess.return_value = {"blocked": False, "level": "low", "reason": "safe"}
                                    
                                    with patch('backend.services.agent_service._persist_agent_event'):
                                        # First query - should be a cache MISS and store the answer
                                        result1 = run_agentic_rag(
                                            question="What is the test policy?",
                                            workspace="enterprise",
                                            session_id=None,
                                            memory_context="",
                                            uploaded_files=None,
                                        )
                                        
                                        # Verify the first call went through the normal RAG pipeline
                                        assert result1["answer"] == "Test answer from RAG pipeline"
                                        assert result1["agent_action"] == "agentic_rag"
                                        assert mock_gen_answer.called
                                        
                                        # Verify the answer was stored in cache
                                        cache_size_after_first = semantic_cache.size()
                                        assert cache_size_after_first == 1, f"Expected cache size 1, got {cache_size_after_first}"
                                        
                                        # Second identical query - should be a cache HIT
                                        result2 = run_agentic_rag(
                                            question="What is the test policy?",
                                            workspace="enterprise",
                                            session_id=None,
                                            memory_context="",
                                            uploaded_files=None,
                                        )
                                        
                                        # Verify the second call returned cached answer
                                        assert result2["answer"] == "Test answer from RAG pipeline"
                                        assert result2["agent_action"] == "semantic_cache_hit"
                                        
                                        # Verify RAG pipeline was NOT called on cache hit
                                        # The second call should not have called generate_answer again
                                        assert mock_gen_answer.call_count == 1, "generate_answer should only be called once (on cache miss)"


def test_semantic_cache_bypasses_retrieval_on_hit():
    """Test that cache HIT bypasses Pinecone, BM25, reranker, and Nemotron."""
    
    mock_embedding = [0.1] * 384
    
    with patch('backend.services.embedding_service.generate_embedding') as mock_gen_embed:
        mock_gen_embed.return_value = mock_embedding
        
        # First call - populate cache
        with patch('backend.services.agent_service.create_retrieval_plan') as mock_plan:
            mock_plan.return_value = {
                "tools": ["hybrid_retrieval"],
                "steps": [{"step": 1, "tool": "hybrid_retrieval", "query": "test"}],
                "search_queries": ["test"],
                "reasoning": "Test",
            }
            
            with patch('backend.services.agent_service.classify_query') as mock_classify:
                mock_classify.return_value = "factual"
                
                with patch('backend.services.agent_service.AgentOrchestrator') as mock_orch:
                    mock_orch_instance = Mock()
                    mock_orch.return_value = mock_orch_instance
                    
                    from backend.services.retrieval_models import RetrievalResult
                    mock_retrieval = RetrievalResult(
                        chunks=[],
                        context="Context",
                        citations=["doc.pdf"],
                        citation_details=[{
                            "document_name": "doc.pdf",
                            "page": 1,
                            "chunk_id": "chunk1",
                            "similarity_score": 0.85,
                        }]
                    )
                    mock_orch_instance.execute_plan.return_value = mock_retrieval
                    
                    with patch('backend.services.agent_service.filter_by_relevance') as mock_filter_rel:
                        mock_filter_rel.return_value = mock_retrieval
                        
                        with patch('backend.services.agent_service.filter_by_grounding') as mock_filter_ground:
                            mock_filter_ground.return_value = mock_retrieval
                            
                            with patch('backend.services.agent_service.generate_answer') as mock_gen_answer:
                                mock_gen_answer.return_value = "Answer"
                                
                                with patch('backend.services.agent_service.defense_service') as mock_defense:
                                    mock_defense.assess.return_value = {"blocked": False, "level": "low", "reason": "safe"}
                                    
                                    with patch('backend.services.agent_service._persist_agent_event'):
                                        # First call - cache MISS
                                        run_agentic_rag(
                                            question="test question",
                                            workspace="enterprise",
                                        )
                                        
                                        # Reset mocks to track second call
                                        mock_plan.reset_mock()
                                        mock_orch_instance.reset_mock()
                                        mock_filter_rel.reset_mock()
                                        mock_filter_ground.reset_mock()
                                        mock_gen_answer.reset_mock()
                                        
                                        # Second call - cache HIT
                                        result = run_agentic_rag(
                                            question="test question",
                                            workspace="enterprise",
                                        )
                                        
                                        # Verify cache HIT response
                                        assert result["agent_action"] == "semantic_cache_hit"
                                        
                                        # Verify retrieval pipeline was bypassed
                                        assert not mock_plan.called, "create_retrieval_plan should not be called on cache hit"
                                        assert not mock_orch_instance.execute_plan.called, "AgentOrchestrator should not be called on cache hit"
                                        assert not mock_filter_rel.called, "filter_by_relevance should not be called on cache hit"
                                        assert not mock_filter_ground.called, "filter_by_grounding should not be called on cache hit"
                                        assert not mock_gen_answer.called, "generate_answer should not be called on cache hit"


def test_cacheability_guards_prevent_caching():
    """Test that non-cacheable queries are not stored in cache."""
    
    mock_embedding = [0.1] * 384
    
    with patch('backend.services.embedding_service.generate_embedding') as mock_gen_embed:
        mock_gen_embed.return_value = mock_embedding
        
        with patch('backend.services.agent_service.create_retrieval_plan') as mock_plan:
            mock_plan.return_value = {
                "tools": ["hybrid_retrieval"],
                "steps": [{"step": 1, "tool": "hybrid_retrieval", "query": "test"}],
                "search_queries": ["test"],
                "reasoning": "Test",
            }
            
            with patch('backend.services.agent_service.classify_query') as mock_classify:
                mock_classify.return_value = "factual"
                
                with patch('backend.services.agent_service.AgentOrchestrator') as mock_orch:
                    mock_orch_instance = Mock()
                    mock_orch.return_value = mock_orch_instance
                    
                    from backend.services.retrieval_models import RetrievalResult
                    mock_retrieval = RetrievalResult(
                        chunks=[],
                        context="Context",
                        citations=["doc.pdf"],
                        citation_details=[{
                            "document_name": "doc.pdf",
                            "page": 1,
                            "chunk_id": "chunk1",
                            "similarity_score": 0.85,
                        }]
                    )
                    mock_orch_instance.execute_plan.return_value = mock_retrieval
                    
                    with patch('backend.services.agent_service.filter_by_relevance') as mock_filter_rel:
                        mock_filter_rel.return_value = mock_retrieval
                        
                        with patch('backend.services.agent_service.filter_by_grounding') as mock_filter_ground:
                            mock_filter_ground.return_value = mock_retrieval
                            
                            with patch('backend.services.agent_service.generate_answer') as mock_gen_answer:
                                mock_gen_answer.return_value = "Answer"
                                
                                with patch('backend.services.agent_service.defense_service') as mock_defense:
                                    mock_defense.assess.return_value = {"blocked": False, "level": "low", "reason": "safe"}
                                    
                                    with patch('backend.services.agent_service._persist_agent_event'):
                                        # Query with uploaded files - should NOT be cached
                                        result = run_agentic_rag(
                                            question="test question",
                                            workspace="enterprise",
                                            uploaded_files=["test.pdf"],  # This makes it non-cacheable
                                        )
                                        
                                        # Verify cache is still empty
                                        cache_size = semantic_cache.size()
                                        assert cache_size == 0, f"Expected cache size 0 for non-cacheable query, got {cache_size}"


def test_agent_passes_conversation_memory_to_cache_guard():
    """A context-dependent follow-up must not hit semantic cache before retrieval."""
    from backend.services.retrieval_models import RetrievalResult

    memory = "Previous exchange identified employee EMP013 from incident INC003."
    retrieval = RetrievalResult(chunks=[], context="context", citations=[], citation_details=[])
    with patch("backend.config.settings", SimpleNamespace(semantic_cache_enabled=True)), \
         patch("backend.services.semantic_cache.is_cacheable", return_value=False) as cacheable, \
         patch("backend.services.agent_service.create_retrieval_plan", return_value={
             "tools": ["hybrid_retrieval"],
             "steps": [{"step": 1, "tool": "hybrid_retrieval", "query": "Who is their manager?"}],
             "search_queries": ["Who is their manager?"],
             "reasoning": "memory follow-up",
         }), \
         patch("backend.services.agent_service.classify_query", return_value="text_only"), \
         patch("backend.services.agent_service.AgentOrchestrator") as orchestrator, \
         patch("backend.services.agent_service.filter_by_relevance", return_value=retrieval), \
         patch("backend.services.agent_service.filter_by_grounding", return_value=retrieval), \
         patch("backend.services.agent_service.generate_workspace_answer", return_value="Answer"), \
         patch("backend.services.agent_service.defense_service") as defense, \
         patch("backend.services.agent_service._persist_agent_event"):
        orchestrator.return_value.execute_plan.return_value = retrieval
        defense.assess.return_value = {"blocked": False, "level": "low", "reason": "safe"}

        result = run_agentic_rag(
            question="Who is their manager?",
            workspace="enterprise",
            memory_context=memory,
            use_semantic_cache=True,
        )

    assert result["agent_action"] == "agentic_rag"
    assert result["cache_status"] == "bypassed"
    assert cacheable.call_args.kwargs["memory_context"] == memory


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


def test_semantic_cache_rejects_entries_from_older_rag_prompt_version():
    from backend.services.semantic_cache import RAG_RESPONSE_CACHE_VERSION

    cache = SemanticResponseCache()
    embedding = [1.0, 0.0]
    cache.set("policy overview", embedding, "old generic answer")
    cache._entries[0].metadata["pipeline_version"] = RAG_RESPONSE_CACHE_VERSION - 1

    entry, similarity = cache.get("policy overview", embedding)

    assert entry is None
    assert similarity == 0.0


def test_semantic_cache_marks_current_pipeline_entries():
    from backend.services.semantic_cache import RAG_RESPONSE_CACHE_VERSION

    cache = SemanticResponseCache()
    embedding = [1.0, 0.0]
    cache.set("policy overview", embedding, "grounded answer")

    entry, similarity = cache.get("policy overview", embedding)

    assert entry is not None
    assert entry.metadata["pipeline_version"] == RAG_RESPONSE_CACHE_VERSION
    assert similarity == 1.0


@pytest.mark.parametrize("question", [
    "Which projects is EMP021 allocated to?",
    "Show all project allocations for EMP021.",
    "What project is EMP021 working on?",
    "What is EMP021's project role and allocation percentage?",
    "Which projects are assigned to employee EMP021?",
    "Which incidents are assigned to the Cyber Security team, and what are their current statuses?",
    "List all incidents assigned to Cloud Engineering",
    "Who works in the Finance department?",
])
def test_structured_queries_bypass_semantic_answer_cache(question):
    """Structured rows and their filters must be revalidated on each request."""
    assert not is_cacheable(question, workspace="enterprise")


def test_metadata_scoped_queries_bypass_semantic_answer_cache():
    assert not is_cacheable(
        "Summarize the policy",
        workspace="enterprise",
        metadata_filter={"source_folder": "Old"},
    )


def test_a_stated_quantity_is_part_of_the_cached_question_identity():
    """Two questions that differ only by the number they filter on are not the same question.

    A near-identical embedding must not serve the other quantity's rows: the cached
    answer was produced for one predicate, and the only difference between the two
    phrasings is the value of that predicate.
    """
    cache = SemanticResponseCache()
    embedding = [1.0, 0.0]
    cache.set(
        "Which employees have a 40% project allocation?",
        embedding,
        "the rows whose allocation is 40",
    )

    entry, _ = cache.get(
        "Which employees have a 100% project allocation?", embedding
    )
    assert entry is None

    same, _ = cache.get(
        "Which employees have a 40% project allocation?", embedding
    )
    assert same is not None


@pytest.mark.parametrize("question", [
    "Which employees have a 40% project allocation?",
    "Which employees report to EMP021?",
    "Which incidents were reported in March 2025?",
])
def test_questions_that_state_a_row_predicate_are_not_cacheable(question):
    """A cached prose answer cannot vouch for which rows satisfy a predicate."""
    assert not is_cacheable(question, workspace="enterprise")


def test_an_unstructured_question_stays_cacheable():
    from backend.services.semantic_cache import states_record_predicate

    question = "Explain the incident response policy."

    assert is_cacheable(question, workspace="enterprise")
    assert not states_record_predicate(question, "enterprise")


def test_a_stated_comparison_is_part_of_the_cached_question_identity():
    """The same number on the other side of the relation asks about other rows.

    "above 40%" and "below 40%" state one quantity and embed identically, so a
    similarity threshold cannot tell them apart; the relation has to travel with
    the value it bounds.
    """
    cache = SemanticResponseCache()
    embedding = [1.0, 0.0]
    cache.set(
        "How many employees have an allocation above 40%?",
        embedding,
        "Three employees are allocated above 40%.",
    )

    entry, similarity = cache.get(
        "How many employees have an allocation below 40%?", embedding
    )
    assert entry is None
    # An entry whose question states a different constraint is never even
    # compared, so a perfect embedding cannot rescue it.
    assert similarity == 0.0

    same, _ = cache.get("How many employees have an allocation above 40%?", embedding)
    assert same is not None


def test_a_stored_count_is_not_served_to_a_roster_of_the_same_records():
    """The shape of the requested result is part of the question's identity."""
    cache = SemanticResponseCache()
    embedding = [1.0, 0.0]
    cache.set(
        "How many employees report to EMP021?",
        embedding,
        "8 employees report to EMP021.",
    )

    entry, _ = cache.get("Which employees report to EMP021?", embedding)
    assert entry is None


@pytest.mark.parametrize(
    "contract, reason",
    [
        (
            {"authoritative": True, "complete": False, "problems": []},
            "a predicate the engine never executed",
        ),
        (
            {"authoritative": True, "complete": True, "problems": ["citation-without-contribution"]},
            "a citation that contributed nothing",
        ),
    ],
)
def test_an_unsettled_structured_answer_is_not_stored(contract, reason):
    """A contract the evidence flagged is one bad retrieval, not a settled result."""
    cache = SemanticResponseCache()
    embedding = [1.0, 0.0]
    cache.set(
        "What is the remote work policy?",
        embedding,
        "Remote work is allowed two days a week.",
        evidence_contract=contract,
    )

    assert cache.size() == 0
    entry, _ = cache.get("What is the remote work policy?", embedding)
    assert entry is None


def test_a_settled_structured_answer_is_stored_with_its_contract():
    cache = SemanticResponseCache()
    embedding = [1.0, 0.0]
    contract = {
        "authoritative": True,
        "complete": True,
        "problems": [],
        "rows_by_source": {"project_allocation.xlsx": [23, 24]},
    }
    cache.set(
        "What is the remote work policy?",
        embedding,
        "Remote work is allowed two days a week.",
        evidence_contract=contract,
    )

    entry, _ = cache.get("What is the remote work policy?", embedding)
    assert entry is not None
    assert entry.metadata["evidence_contract"] == contract
