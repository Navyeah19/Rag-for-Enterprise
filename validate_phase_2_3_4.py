#!/usr/bin/env python3
"""
Quick validation of Phases 2-3-4 implementation
Checks config values and metadata filter behavior without async code
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "backend"))

# Phase 2-3 Validation: Config Values
print("="*70)
print("PHASE 2-3-4 IMPLEMENTATION VALIDATION")
print("="*70)

from backend.config import settings

print("\nPHASE 2: Evidence Filters")
print(f"  evidence_relevance_floor: {settings.evidence_relevance_floor} (target: 0.20)")
phase2_a = settings.evidence_relevance_floor == 0.20
print(f"    {'PASS' if phase2_a else 'FAIL'}")

print(f"  evidence_semantic_endorse_floor: {settings.evidence_semantic_endorse_floor} (target: 0.65)")
phase2_b = settings.evidence_semantic_endorse_floor == 0.65
print(f"    {'PASS' if phase2_b else 'FAIL'}")

print(f"  dedup_similarity_threshold: {settings.dedup_similarity_threshold} (target: 0.60)")
phase2_c = settings.dedup_similarity_threshold == 0.60
print(f"    {'PASS' if phase2_c else 'FAIL'}")

phase2_pass = phase2_a and phase2_b and phase2_c
print(f"\n  Phase 2 Overall: {'PASS' if phase2_pass else 'FAIL'}")

print("\nPHASE 3: Context Budget")
print(f"  context_max_chunks: {settings.context_max_chunks} (target: 6)")
phase3_pass = settings.context_max_chunks == 6
print(f"    {'PASS' if phase3_pass else 'FAIL'}")

print("\nPHASE 4: Entity-Aware Metadata Filtering")
from backend.services.metadata_filter import extract_metadata_filter

test_queries = [
    ("Who is employee EMP001?", "Employee_Directory.xlsx"),
    ("What happened in INC001?", "incident_log.csv"),
    ("Who is sponsor of PRJ001?", "project_allocation.xlsx"),
    ("Which employees belong to AI?", None),  # No entity ID, should not filter
]

phase4_results = []
for query, expected in test_queries:
    result = extract_metadata_filter(query)
    if expected is None:
        # Should be None or not match entity pattern
        passed = result is None or "filename" not in str(result)
    else:
        passed = result and result.get("filename") == expected
    
    status = "PASS" if passed else "FAIL"
    print(f"  {status} '{query[:40]}...'")
    print(f"      Expected: {expected}, Got: {result}")
    phase4_results.append(passed)

phase4_pass = all(phase4_results)
print(f"\n  Phase 4 Overall: {'PASS' if phase4_pass else 'FAIL'}")

# Final Summary
print("\n" + "="*70)
print("SUMMARY")
print("="*70)

results = [
    ("Phase 2: Evidence Filters", phase2_pass),
    ("Phase 3: Context Budget", phase3_pass),
    ("Phase 4: Entity Filtering", phase4_pass),
]

passed = sum(1 for _, p in results if p)
total = len(results)

for name, is_pass in results:
    status = "PASS" if is_pass else "FAIL"
    print(f"{status}: {name}")

print(f"\nOverall: {passed}/{total} phases verified")

if passed == 3:
    print("\nReady for manual retrieval validation (Tests 1-5)")
    sys.exit(0)
else:
    print("\nConfig verification failed. Check implementation.")
    sys.exit(1)
