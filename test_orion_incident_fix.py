#!/usr/bin/env python3
"""Test to reproduce and fix the Project Orion incident duplication issue."""

import pytest
import os
import sys

# Add the project root to Python path
sys.path.append('.')

from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.structured_query_detector import detect_structured_intent


class _FakeReranker:
    def predict(self, pairs):
        return [len(document) for _, document in pairs]


def test_project_orion_incident_query():
    """Test the Project Orion incident query for duplications."""
    
    # Initialize service with actual cache
    cache_path = os.path.join(os.getcwd(), 'cache', 'bm25_corpus.json')
    service = HybridSearchService(BM25CorpusCache(cache_path))
    service._reranker = lambda: _FakeReranker()
    
    query = "What security incidents affected Project Orion, and which teams handled them?"
    
    # Verify it's detected as structured
    intent = detect_structured_intent(query)
    assert intent.structured
    assert intent.operation == "list"
    
    # Retrieve the results
    result = service.retrieve(query, use_semantic=False)
    
    print(f"\n=== Results Analysis ===")
    print(f"Total chunks: {len(result.chunks)}")
    print(f"Citations: {result.citations}")
    
    # Analyze the chunks and context
    incident_mentions = {}
    
    for chunk in result.chunks:
        print(f"\nChunk: {chunk.id}")
        print(f"  Filename: {chunk.filename}")
        print(f"  Doc type: {chunk.metadata.get('doc_type', 'N/A')}")
        
        # Count incident mentions in text
        for inc_id in ['INC001', 'INC002', 'INC003', 'INC004', 'INC005']:
            if inc_id in chunk.text:
                incident_mentions[inc_id] = incident_mentions.get(inc_id, 0) + 1
                print(f"  Contains: {inc_id}")
    
    # Check context for duplications
    print(f"\n=== Context Analysis ===")
    print(f"Context length: {len(result.context)}")
    
    # Count incident occurrences in context
    context_mentions = {}
    for line in result.context.split('\n'):
        for inc_id in ['INC001', 'INC002', 'INC003', 'INC004', 'INC005']:
            if inc_id in line:
                context_mentions[inc_id] = context_mentions.get(inc_id, 0) + 1
    
    print("Incident mentions in context:")
    total_duplicates = 0
    for inc_id, count in context_mentions.items():
        if count > 0:
            print(f"  {inc_id}: {count} times")
            if count > 1:
                print(f"    WARNING: {inc_id} appears {count} times!")
                total_duplicates += count - 1
    
    # The main assertion: No incident should appear more than once
    for inc_id, count in context_mentions.items():
        if inc_id.startswith('INC') and count > 1:
            # Check if this incident is relevant to Project Orion
            if inc_id in ['INC001', 'INC002', 'INC005']:  # These are PRJ002 incidents
                print(f"ERROR: Project Orion incident {inc_id} appears {count} times!")
                
                # Show the duplicate lines
                duplicate_lines = [line for line in result.context.split('\n') if inc_id in line]
                print(f"Duplicate lines for {inc_id}:")
                for i, line in enumerate(duplicate_lines):
                    print(f"  {i+1}: {line}")
    
    # Should have exactly 3 Project Orion incidents, each appearing exactly once
    project_orion_incidents = ['INC001', 'INC002', 'INC005']
    for inc_id in project_orion_incidents:
        count = context_mentions.get(inc_id, 0)
        if count != 1:
            print(f"ERROR: Expected {inc_id} to appear exactly once, but it appears {count} times")
    
    # Check that only relevant Project Orion incidents are included
    irrelevant_incidents = ['INC003', 'INC004']  # These are not PRJ002
    for inc_id in irrelevant_incidents:
        count = context_mentions.get(inc_id, 0)
        if count > 0:
            print(f"WARNING: Irrelevant incident {inc_id} appears {count} times (should be 0)")
    
    return result, incident_mentions, context_mentions


if __name__ == "__main__":
    result, incident_mentions, context_mentions = test_project_orion_incident_query()
    
    # Print summary
    print(f"\n=== Summary ===")
    project_orion_incidents = ['INC001', 'INC002', 'INC005']
    
    all_good = True
    for inc_id in project_orion_incidents:
        count = context_mentions.get(inc_id, 0)
        if count == 1:
            print(f"✓ {inc_id}: appears exactly once (correct)")
        else:
            print(f"✗ {inc_id}: appears {count} times (should be 1)")
            all_good = False
    
    if all_good:
        print("\n✓ No duplication issues detected!")
    else:
        print("\n✗ Duplication issues found - needs fixing!")
        
    print(f"\nAnswer preview:")
    print(result.context[:500] + "..." if len(result.context) > 500 else result.context)