#!/usr/bin/env python3
"""
Sprint 2 Phase 2-5 Validation Test
Tests 5 key low-scoring questions to verify fixes are working.
Run AFTER Phase 2-5 implementation is complete.
"""

import asyncio
import sys
import json
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent / "backend"))

from services.hybrid_search import HybridSearchService
from services.query_intent import classify_query_intent
from services.metadata_filter import extract_metadata_filter
from backend.config import settings


async def test_employee_directory_low_recall():
    """Test Case 1: Employee Directory - Q001"""
    print("\n" + "="*70)
    print("TEST 1: Employee Directory Low Recall (Q001)")
    print("="*70)
    
    query = "Who is employee EMP001?"
    print(f"Query: {query}")
    
    # Check intent classification
    intent = classify_query_intent(query)
    print(f"Intent: {intent.kind} (domain: {intent.domain})")
    
    # Check metadata filter
    metadata_filter = extract_metadata_filter(query)
    print(f"Metadata filter: {metadata_filter}")
    expected_filter = {"filename": "Employee_Directory.xlsx"}
    if metadata_filter == expected_filter:
        print("✅ Entity-aware filter working: EMP ID detected → Employee_Directory")
    else:
        print(f"⚠️  Expected {expected_filter}, got {metadata_filter}")
    
    # Perform retrieval
    service = HybridSearchService()
    try:
        results = await service.retrieve(
            query=query,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        print(f"✅ Retrieval succeeded: {len(results)} chunks returned")
        if results:
            print(f"   Top chunk: {results[0].text[:150]}...")
    except Exception as e:
        print(f"❌ Retrieval failed: {e}")


async def test_leave_policy_recall():
    """Test Case 2: Leave Policy - Q070"""
    print("\n" + "="*70)
    print("TEST 2: Leave Policy Context Recall (Q070)")
    print("="*70)
    
    query = "How should annual leave normally be requested?"
    print(f"Query: {query}")
    
    intent = classify_query_intent(query)
    print(f"Intent: {intent.kind} (domain: {intent.domain})")
    
    service = HybridSearchService()
    try:
        results = await service.retrieve(
            query=query,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        print(f"✅ Retrieved {len(results)} chunks")
        
        # Check if we have multiple chunks covering different aspects
        combined_text = " ".join([r.text for r in results])
        
        coverage = {
            "process/workday": "workday" in combined_text.lower() or "leave request" in combined_text.lower(),
            "approval": "approval" in combined_text.lower() or "manager" in combined_text.lower(),
            "policy": "policy" in combined_text.lower() or "global" in combined_text.lower(),
            "exceptions": "exception" in combined_text.lower() or "special" in combined_text.lower(),
        }
        
        covered = sum(coverage.values())
        print(f"   Topic coverage: {covered}/4 (process, approval, policy, exceptions)")
        for topic, is_covered in coverage.items():
            status = "✅" if is_covered else "❌"
            print(f"     {status} {topic}")
        
        # Check context_max_chunks increased (should have more chunks now)
        if len(results) >= 6:
            print(f"✅ context_max_chunks increase working: {len(results)} chunks retrieved (was 4)")
        else:
            print(f"⚠️  context_max_chunks may not be increased: only {len(results)} chunks (expected ≥6)")
            
    except Exception as e:
        print(f"❌ Retrieval failed: {e}")


async def test_hr_handbook_precision():
    """Test Case 3: HR Handbook Precision - Q049"""
    print("\n" + "="*70)
    print("TEST 3: HR Handbook Precision Crash (Q049)")
    print("="*70)
    
    query = "What development activities are available to employees?"
    print(f"Query: {query}")
    
    service = HybridSearchService()
    try:
        results = await service.retrieve(
            query=query,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        print(f"Retrieved {len(results)} chunks")
        
        # Before fixes: 50+ chunks
        # After fixes (evidence_relevance_floor 0.10→0.20): should be ~8-15
        if len(results) <= 20:
            print(f"✅ Precision improved: {len(results)} chunks (was 54 before)")
        else:
            print(f"⚠️  Still too many chunks: {len(results)} (target: <20)")
        
        # Check top chunks are relevant
        top3_text = " ".join([r.text[:100] for r in results[:3]]).lower()
        if "development" in top3_text or "training" in top3_text or "learning" in top3_text:
            print("✅ Top chunks are relevant to query")
        else:
            print("❌ Top chunks seem irrelevant")
            
    except Exception as e:
        print(f"❌ Retrieval failed: {e}")


async def test_incident_log_precision():
    """Test Case 4: Incident Log - Q250"""
    print("\n" + "="*70)
    print("TEST 4: Incident Log Precision (Q250)")
    print("="*70)
    
    query = "Which employee was involved in INC001, and what security issue occurred?"
    print(f"Query: {query}")
    
    # Check metadata filter
    metadata_filter = extract_metadata_filter(query)
    print(f"Metadata filter: {metadata_filter}")
    expected_filter = {"filename": "incident_log.csv"}
    if metadata_filter == expected_filter:
        print("✅ Entity-aware filter working: INC ID detected → incident_log.csv")
    else:
        print(f"⚠️  Expected {expected_filter}, got {metadata_filter}")
    
    service = HybridSearchService()
    try:
        results = await service.retrieve(
            query=query,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        print(f"Retrieved {len(results)} chunks")
        
        # Before fixes: 53 chunks (all incidents)
        # After fixes (entity filter INC001): should be ~1-2 chunks
        if len(results) <= 5:
            print(f"✅ Precision improved: {len(results)} chunks (was 53 before)")
        else:
            print(f"⚠️  Still retrieving too many chunks: {len(results)} (target: <5)")
        
        # Check chunk mentions INC001
        inc_found = any("INC001" in r.text or "inc001" in r.text.lower() for r in results)
        if inc_found:
            print("✅ Retrieved chunks contain INC001")
        else:
            print("❌ INC001 not found in retrieved chunks")
            
    except Exception as e:
        print(f"❌ Retrieval failed: {e}")


async def test_config_changes():
    """Verify config changes were applied"""
    print("\n" + "="*70)
    print("CONFIG VERIFICATION")
    print("="*70)
    
    print(f"evidence_relevance_floor: {settings.evidence_relevance_floor} (target: 0.20)")
    if settings.evidence_relevance_floor == 0.20:
        print("✅ Phase 2 change applied")
    else:
        print("⚠️  Phase 2 change may not be applied")
    
    print(f"evidence_semantic_endorse_floor: {settings.evidence_semantic_endorse_floor} (target: 0.65)")
    if settings.evidence_semantic_endorse_floor == 0.65:
        print("✅ Phase 2 change applied")
    else:
        print("⚠️  Phase 2 change may not be applied")
    
    print(f"dedup_similarity_threshold: {settings.dedup_similarity_threshold} (target: 0.60)")
    if settings.dedup_similarity_threshold == 0.60:
        print("✅ Phase 2 change applied")
    else:
        print("⚠️  Phase 2 change may not be applied")
    
    print(f"context_max_chunks: {settings.context_max_chunks} (target: 6)")
    if settings.context_max_chunks == 6:
        print("✅ Phase 3 change applied")
    else:
        print("⚠️  Phase 3 change may not be applied")


async def main():
    """Run all validation tests"""
    print("\n" + "="*70)
    print("SPRINT 2 PHASE 2-5 VALIDATION TEST SUITE")
    print("="*70)
    
    # Test config first
    test_config_changes()
    
    # Test retrieval paths
    try:
        await test_employee_directory_low_recall()
        await test_leave_policy_recall()
        await test_hr_handbook_precision()
        await test_incident_log_precision()
    except Exception as e:
        print(f"\n❌ Test suite failed: {e}")
        import traceback
        traceback.print_exc()
        return 1
    
    print("\n" + "="*70)
    print("VALIDATION COMPLETE")
    print("="*70)
    return 0


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
