#!/usr/bin/env python3
"""Test the full pipeline to find where duplication occurs."""

import sys
import os

# Add the project root to Python path
sys.path.append('.')

def test_full_pipeline():
    """Test the complete pipeline step by step."""
    
    print("=== Testing Full Pipeline ===")
    
    # Test with a simple script that doesn't require the full service setup
    from backend.services.structured_query_detector import detect_structured_intent
    
    query = "What security incidents affected Project Orion, and which teams handled them?"
    intent = detect_structured_intent(query)
    print(f"Query: {query}")
    print(f"Intent: {intent}")
    
    # Try to get the relational store directly
    print("\n=== Testing Relational Store ===")
    try:
        from backend.services.entity_grounding import get_relational_store
        from backend.services.cache_service import BM25CorpusCache
        
        cache_path = os.path.join(os.getcwd(), 'cache', 'bm25_corpus.json')
        cache = BM25CorpusCache(cache_path)
        store = get_relational_store(cache, "enterprise")
        
        tables = store.tables()
        print(f"Available tables: {list(tables.keys())}")
        
        # Look for incident tables
        for sid, table in tables.items():
            headers = table.get("headers", [])
            if any("incident" in h.lower() for h in headers):
                print(f"\nIncident table: {sid}")
                print(f"  Headers: {headers}")
                print(f"  Rows: {len(table.get('rows', []))}")
                
                # Show Project Orion incidents
                orion_rows = []
                for row in table.get('rows', []):
                    values = row.get('values', {})
                    if 'prj002' in str(values.get('projectid', '')).lower():
                        orion_rows.append(row)
                
                print(f"  Project Orion incidents: {len(orion_rows)}")
                for row in orion_rows:
                    values = row.get('values', {})
                    inc_id = values.get('incidentid', 'N/A')
                    emp_id = values.get('employeeid', 'N/A')
                    team = values.get('assignedteam', 'N/A')
                    print(f"    {inc_id}: {emp_id} -> {team}")
                    
        # Try the structured query processing
        print(f"\n=== Testing Structured Query Processing ===")
        
        # Check if hybrid search service can process this
        from backend.services.hybrid_search import HybridSearchService
        
        service = HybridSearchService(cache)
        
        # See if we can get the corpus
        loaded = service._get_bm25("enterprise")
        if loaded:
            corpus, _ = loaded
            print(f"Corpus size: {len(corpus)}")
            
            # Check for incident-related chunks
            incident_chunks = [chunk for chunk in corpus if 'INC' in chunk.text]
            print(f"Incident chunks: {len(incident_chunks)}")
            
            # Look for Project Orion specifically
            orion_chunks = [chunk for chunk in corpus if 'PRJ002' in chunk.text or 'Project Orion' in chunk.text]
            print(f"Project Orion chunks: {len(orion_chunks)}")
            
            # Show first few Project Orion chunks
            for i, chunk in enumerate(orion_chunks[:3]):
                print(f"\nChunk {i+1}: {chunk.id}")
                print(f"  Filename: {chunk.filename}")
                print(f"  Doc type: {chunk.metadata.get('doc_type', 'N/A')}")
                print(f"  Text (first 200 chars): {chunk.text[:200]}...")
                
        else:
            print("No corpus loaded")
            
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    test_full_pipeline()