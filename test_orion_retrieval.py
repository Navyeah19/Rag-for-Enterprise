#!/usr/bin/env python3
"""Test the Project Orion retrieval to see duplication."""

import pandas as pd
import sys
import os

# Add the project root to Python path
sys.path.append('.')

from backend.services.hybrid_search import HybridSearchService
from backend.services.cache_service import BM25CorpusCache

def test_orion_retrieval():
    """Test the actual retrieval process."""
    
    print("=== Testing Project Orion Retrieval ===")
    
    # Initialize the hybrid search service (similar to how it's done in tests)
    cache_path = os.path.join(os.getcwd(), 'cache', 'bm25_corpus.json')
    service = HybridSearchService(BM25CorpusCache(cache_path))
    
    # Test the retrieval
    query = "What security incidents affected Project Orion, and which teams handled them?"
    result = service.retrieve(query, use_semantic=False)
    
    print(f"Query: {query}")
    print(f"Total chunks retrieved: {len(result.chunks)}")
    print(f"Citations: {result.citations}")
    
    # Analyze the chunks
    for i, chunk in enumerate(result.chunks):
        print(f"\nChunk {i+1}:")
        print(f"  ID: {chunk.id}")
        print(f"  Filename: {chunk.filename}")
        print(f"  Doc type: {chunk.metadata.get('doc_type', 'N/A')}")
        if 'INC' in chunk.text:
            # Count incidents in this chunk
            incident_ids = [line.strip() for line in chunk.text.split('\n') if 'INC' in line]
            print(f"  Incident mentions: {len(incident_ids)}")
            for inc in incident_ids[:3]:  # Show first 3
                print(f"    {inc[:100]}...")
        else:
            print(f"  Text preview: {chunk.text[:200]}...")
    
    # Check for duplicated incident IDs in context
    print(f"\n=== Context Analysis ===")
    print(f"Context length: {len(result.context)}")
    
    # Count incident ID occurrences
    incident_counts = {}
    for line in result.context.split('\n'):
        if 'INC' in line:
            for inc_id in ['INC001', 'INC002', 'INC003', 'INC004', 'INC005']:
                if inc_id in line:
                    incident_counts[inc_id] = incident_counts.get(inc_id, 0) + 1
    
    print("Incident ID occurrences in context:")
    for inc_id, count in incident_counts.items():
        if count > 0:
            print(f"  {inc_id}: {count} times")
            if count > 1:
                print(f"    WARNING: {inc_id} appears {count} times - potential duplication!")

if __name__ == "__main__":
    test_orion_retrieval()