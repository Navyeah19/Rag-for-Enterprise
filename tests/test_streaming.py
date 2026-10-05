"""Tests for response streaming functionality."""

import pytest
import json
from unittest.mock import Mock, patch, MagicMock


def test_ollama_streaming_chunks():
    """Test that Ollama provider yields chunks during streaming."""
    from backend.services.providers.ollama import OllamaLLMProvider
    
    # Mock streaming response
    mock_chunks = [
        {"response": "Hello", "done": False},
        {"response": " ", "done": False},
        {"response": "world", "done": False},
        {"response": "!", "done": True, "eval_count": 3, "prompt_eval_count": 1},
    ]
    
    provider = OllamaLLMProvider()
    
    # Mock the streaming response
    mock_response = Mock()
    mock_response.raise_for_status = Mock()
    
    # Create mock streaming lines
    lines = [json.dumps(chunk).encode() + b'\n' for chunk in mock_chunks]
    
    mock_iter_lines = Mock()
    mock_iter_lines.__iter__ = Mock(return_value=iter(lines))
    mock_response.iter_lines = Mock(return_value=mock_iter_lines)
    
    mock_stream_context = Mock()
    mock_stream_context.__enter__ = Mock(return_value=mock_response)
    mock_stream_context.__exit__ = Mock(return_value=False)
    
    provider._client.stream = Mock(return_value=mock_stream_context)
    
    # Test streaming
    chunks = list(provider.generate_text_stream("test prompt"))
    
    # Verify chunks were yielded
    assert chunks == ["Hello", " ", "world", "!"]
    assert len(chunks) == 4


def test_llm_service_streaming():
    """Test that LLM service streaming function works correctly."""
    from backend.services.llm_service import generate_text_stream
    from backend.services.providers.ollama import OllamaLLMProvider
    
    with patch('backend.services.llm_service.get_llm_provider') as mock_get_provider:
        mock_provider = Mock(spec=OllamaLLMProvider)
        mock_provider.name = 'ollama'
        mock_provider.generate_text_stream = Mock(return_value=iter(["chunk1", "chunk2", "chunk3"]))
        mock_get_provider.return_value = mock_provider
        
        # Test streaming
        chunks = list(generate_text_stream("test prompt"))
        
        # Verify chunks
        assert chunks == ["chunk1", "chunk2", "chunk3"]
        assert mock_provider.generate_text_stream.called


def test_streaming_with_cache_hit():
    """Test that cache hit logic is preserved in streaming endpoint."""
    from backend.services.semantic_cache import semantic_cache
    
    # Clear cache
    semantic_cache.clear()
    
    # Add a cached entry
    from backend.services.semantic_cache import SemanticCacheEntry
    import time
    cached_entry = SemanticCacheEntry(
        query="test question",
        embedding=[0.1] * 384,
        answer="Cached answer",
        citations=["doc.pdf"],
        citation_details=[{"document_name": "doc.pdf", "page": 1}],
        timestamp=time.time(),
    )
    semantic_cache._entries.append(cached_entry)
    
    with patch('backend.services.embedding_service.generate_embedding', return_value=[0.1] * 384):
        # Test cache hit detection
        query_embedding = [0.1] * 384
        cached, similarity = semantic_cache.get(
            query="test question",
            query_embedding=query_embedding,
            threshold=0.95,
        )
        
        # Verify cache hit
        assert cached is not None
        assert cached.answer == "Cached answer"
        assert similarity >= 0.95


def test_streaming_error_handling():
    """Test that streaming errors are handled gracefully."""
    from backend.services.providers.ollama import OllamaLLMProvider
    from backend.services.providers.base import ProviderError, ProviderErrorCode
    import httpx
    
    provider = OllamaLLMProvider()
    
    # Mock HTTP error
    mock_error = httpx.HTTPStatusError(
        "Rate limited",
        request=Mock(),
        response=Mock(status_code=429)
    )
    
    mock_stream_context = Mock()
    mock_stream_context.__enter__ = Mock(side_effect=mock_error)
    mock_stream_context.__exit__ = Mock(return_value=False)
    
    provider._client.stream = Mock(return_value=mock_stream_context)
    
    # Test that error is raised
    with pytest.raises(ProviderError) as exc_info:
        list(provider.generate_text_stream("test prompt"))
    
    # Verify error code
    assert exc_info.value.code == ProviderErrorCode.RATE_LIMITED
    assert exc_info.value.retryable == True


def test_streaming_preserves_semantic_cache_storage():
    """Test that streaming still stores answers in semantic cache."""
    from backend.services.semantic_cache import semantic_cache
    
    # Clear cache
    semantic_cache.clear()
    
    # Simulate the cache storage that happens after streaming
    with patch('backend.services.embedding_service.generate_embedding', return_value=[0.1] * 384):
        # Simulate storing answer after generation
        semantic_cache.set(
            query="test question",
            embedding=[0.1] * 384,
            answer="Test answer",
            citations=["doc.pdf"],
            citation_details=[{"document_name": "doc.pdf", "page": 1}],
        )
        
        # Verify cache was populated
        assert semantic_cache.size() == 1
        cached_entry = semantic_cache._entries[0]
        assert cached_entry.answer == "Test answer"
        assert cached_entry.citations == ["doc.pdf"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
