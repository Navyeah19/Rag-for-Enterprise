"""Regression test for structured "who works on [project]" queries."""

import pytest
from backend.services.hybrid_search import HybridSearchService
from backend.services.cache_service import BM25CorpusCache
from backend.services.chat_service import generate_answer, is_structured_data_query, extract_authoritative_table


def test_who_works_on_existing_project():
    """Test that 'Who works on [existing project]' returns project-specific data."""
    
    cache = BM25CorpusCache()
    service = HybridSearchService(cache)
    
    # Test with existing project (Project Alpha)
    query = "Who works on Project Alpha?"
    
    # Verify query is detected as structured
    assert is_structured_data_query(query), "Query should be detected as structured"
    
    # Retrieve
    retrieval = service.retrieve(query, collection_id="enterprise")
    
    # Should have context with authoritative table
    assert len(retrieval.context) > 0, "Should have context"
    assert "AUTHORITATIVE TABLE" in retrieval.context, "Should contain authoritative table"
    
    # Extract table
    extracted_table = extract_authoritative_table(retrieval.context)
    assert extracted_table is not None, "Should extract authoritative table"
    
    # Generate answer
    answer = generate_answer(query, retrieval.context)
    
    # Verify answer contains project-specific data
    assert "Project Alpha" in answer or "Alpha" in answer, "Answer should mention Project Alpha"
    assert "couldn't find" not in answer.lower(), "Should not return 'not found' for existing project"
    
    # Verify citations include project allocation file
    assert any("allocation" in cit.lower() for cit in retrieval.citations), "Should cite allocation file"


def test_who_works_on_nonexistent_project():
    """Test that 'Who works on [non-existent project]' returns 'not found'."""
    
    cache = BM25CorpusCache()
    service = HybridSearchService(cache)
    
    # Test with non-existent project (Project Apollo doesn't exist in data)
    query = "Who works on Project Apollo?"
    
    # Verify query is detected as structured
    assert is_structured_data_query(query), "Query should be detected as structured"
    
    # Retrieve
    retrieval = service.retrieve(query, collection_id="enterprise")
    
    # Should have empty context (no matching rows)
    assert len(retrieval.context) == 0, "Should have empty context for non-existent project"
    assert len(retrieval.chunks) == 0, "Should have no chunks for non-existent project"
    
    # Generate answer
    answer = generate_answer(query, retrieval.context)
    
    # Verify answer is "not found"
    assert "couldn't find" in answer.lower() or "not found" in answer.lower(), "Should return 'not found' for non-existent project"


def test_who_works_on_another_project():
    """Test with another existing project to ensure general solution."""
    
    cache = BM25CorpusCache()
    service = HybridSearchService(cache)
    
    # Test with Project Orion (another existing project)
    query = "Who works on Project Orion?"
    
    # Verify query is detected as structured
    assert is_structured_data_query(query), "Query should be detected as structured"
    
    # Retrieve
    retrieval = service.retrieve(query, collection_id="enterprise")
    
    # Should have context with authoritative table
    assert len(retrieval.context) > 0, "Should have context"
    assert "AUTHORITATIVE TABLE" in retrieval.context, "Should contain authoritative table"
    
    # Extract table
    extracted_table = extract_authoritative_table(retrieval.context)
    assert extracted_table is not None, "Should extract authoritative table"
    
    # Generate answer
    answer = generate_answer(query, retrieval.context)
    
    # Verify answer contains project-specific data
    assert "Project Orion" in answer or "Orion" in answer, "Answer should mention Project Orion"
    assert "couldn't find" not in answer.lower(), "Should not return 'not found' for existing project"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
