"""Tests for semantic response cache SET integration."""

import pytest
from unittest.mock import Mock, patch, MagicMock
from backend.services.semantic_cache import SemanticResponseCache, semantic_cache, is_cacheable
from backend.services.agent_service import run_agentic_rag
from backend.config import settings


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


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


def test_semantic_cache_rejects_entries_from_older_rag_prompt_version():
    cache = SemanticResponseCache()
    embedding = [1.0, 0.0]
    cache.set("policy overview", embedding, "old generic answer")
    cache._entries[0].metadata["pipeline_version"] = 1

    entry, similarity = cache.get("policy overview", embedding)

    assert entry is None
    assert similarity == 0.0


def test_semantic_cache_marks_current_pipeline_entries():
    cache = SemanticResponseCache()
    embedding = [1.0, 0.0]
    cache.set("policy overview", embedding, "grounded answer")

    entry, similarity = cache.get("policy overview", embedding)

    assert entry is not None
    assert entry.metadata["pipeline_version"] == 2
    assert similarity == 1.0
