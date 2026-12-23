#!/usr/bin/env python3
"""Debug the detailed path to find where duplications are added."""

import os
import sys

# Add the project root to Python path
sys.path.append('.')

from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.structured_query_detector import detect_structured_intent


class DebuggingHybridSearchService(HybridSearchService):
    """Extended service for debugging."""
    
    def _complete_structured_retrieval(self, query, result, collection_id, metadata_filter):
        """Debug version that logs what's happening."""
        print(f"\n=== DEBUG: _complete_structured_retrieval called ===")
        print(f"Query: {query}")
        
        # Call parent implementation but capture what it does
        intent = detect_structured_intent(query)
        print(f"Intent: {intent}")
        
        if not intent.structured:
            print("Not structured - returning original result")
            return result
        
        from backend.services.entity_grounding import get_relational_store
        store = get_relational_store(self._cache, collection_id)
        tables = store.tables()
        print(f"Available tables: {list(tables.keys())}")
        
        # Find incident table
        incident_table_id = None
        for sid, table in tables.items():
            headers = table.get("headers", [])
            if any("incident" in h.lower() for h in headers):
                incident_table_id = sid
                print(f"Found incident table: {sid}")
                break
        
        # Track what gets added where
        print(f"\nInitial result chunks: {len(result.chunks)}")
        print(f"Initial result context length: {len(result.context)}")
        
        # Call the original method
        final_result = super()._complete_structured_retrieval(query, result, collection_id, metadata_filter)
        
        print(f"\nFinal result chunks: {len(final_result.chunks)}")
        print(f"Final result context length: {len(final_result.context)}")
        
        # Analyze what was added
        added_chunks = len(final_result.chunks) - len(result.chunks)
        print(f"Added {added_chunks} chunks")
        
        # Show the last few chunks that were added
        if added_chunks > 0:
            print("\nLast few chunks added:")
            for i, chunk in enumerate(final_result.chunks[-min(5, added_chunks):]):
                print(f"  Chunk {i+1}: {chunk.id[:20]}...")
                print(f"    Doc type: {chunk.metadata.get('doc_type', 'N/A')}")
                print(f"    Filename: {chunk.filename}")
                print(f"    Has INC002: {'INC002' in chunk.text}")
                if 'INC002' in chunk.text and len(chunk.text) < 500:
                    print(f"    Text: {chunk.text}")
        
        # Count incidents in final context
        incident_counts = {}
        for line in final_result.context.split('\n'):
            for inc_id in ['INC001', 'INC002', 'INC005']:
                if inc_id in line:
                    incident_counts[inc_id] = incident_counts.get(inc_id, 0) + 1
        
        print(f"\nIncident counts in final context: {incident_counts}")
        
        return final_result


def test_debugging():
    """Test with debugging service."""
    
    cache_path = os.path.join(os.getcwd(), 'cache', 'bm25_corpus.json')
    service = DebuggingHybridSearchService(BM25CorpusCache(cache_path))
    
    query = "What security incidents affected Project Orion, and which teams handled them?"
    result = service.retrieve(query, use_semantic=False)
    
    print(f"\n=== Final Analysis ===")
    print(f"Total context length: {len(result.context)}")
    
    # Show where each incident appears
    for inc_id in ['INC001', 'INC002', 'INC005']:
        lines_with_incident = [line for line in result.context.split('\n') if inc_id in line]
        print(f"\n{inc_id} appears {len(lines_with_incident)} times:")
        for i, line in enumerate(lines_with_incident):
            print(f"  {i+1}: {line[:100]}...")

if __name__ == "__main__":
    test_debugging()