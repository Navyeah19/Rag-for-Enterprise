#!/usr/bin/env python3
"""Test the Project Orion incident query to identify duplication issue."""

import pandas as pd
import os
import sys

# Add the project root to Python path
sys.path.append('.')

from backend.services.hybrid_search import HybridSearchService
from backend.services.cache_service import BM25CorpusCache
from backend.services.structured_query_detector import detect_structured_intent

def test_orion_query():
    """Test the Project Orion incident query."""
    
    print("=== Testing Project Orion Incident Query ===")
    
    # First, check if it's detected as structured
    query = "What security incidents affected Project Orion, and which teams handled them?"
    intent = detect_structured_intent(query)
    print(f"Query: {query}")
    print(f"Structured intent: {intent}")
    
    # Check incident data
    print("\n=== Incident Data ===")
    incident_df = pd.read_csv('knowledge_base/incident_log.csv')
    print(f"Total incidents: {len(incident_df)}")
    
    # Filter for Project Orion (PRJ002)
    orion_incidents = incident_df[incident_df['Project ID'] == 'PRJ002']
    print(f"Project Orion incidents: {len(orion_incidents)}")
    for _, row in orion_incidents.iterrows():
        print(f"  {row['Incident ID']}: {row['Incident Type']} - {row['Assigned Team']} ({row['Severity']})")
    
    # Check project allocation
    print("\n=== Project Allocation ===")
    try:
        alloc_df = pd.read_excel('knowledge_base/project_allocation.xlsx')
        orion_allocs = alloc_df[alloc_df['Project ID'] == 'PRJ002']
        print(f"Project Orion allocations: {len(orion_allocs)}")
        
        # Check for one-to-many issues
        for _, incident in orion_incidents.iterrows():
            emp_id = incident['Employee ID']
            matching_allocs = alloc_df[alloc_df['Employee ID'] == emp_id]
            print(f"  Incident {incident['Incident ID']} employee {emp_id} has {len(matching_allocs)} allocation records")
            
    except Exception as e:
        print(f"Error reading allocations: {e}")

if __name__ == "__main__":
    test_orion_query()