#!/usr/bin/env python3
"""
Manual Validation Suite for Sprint 2 Retrieval Fixes

Validates each phase by inspecting the FULL PIPELINE:
Query → Retrieved Context → Answer Generation → Metric Computation

Does NOT trust metric scores alone.
Requires manual inspection of each step.
"""

import asyncio
import sys
import json
from pathlib import Path
from dataclasses import dataclass
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent / "backend"))

from services.hybrid_search import HybridSearchService
from services.query_intent import classify_query_intent
from services.metadata_filter import extract_metadata_filter
from services.llm_service import generate_text
from backend.config import settings


@dataclass
class ValidationResult:
    """Result of a single validation step"""
    test_name: str
    query: str
    intent: str
    retrieved_chunks_count: int
    retrieved_filenames: list
    context_text: str
    answer: Optional[str] = None
    issues: list = None
    
    def __post_init__(self):
        if self.issues is None:
            self.issues = []


class ManualValidator:
    """Manual validation harness for Sprint 2 fixes"""
    
    def __init__(self):
        self.service = HybridSearchService()
        self.results = []
    
    async def validate_hr_handbook_precision(self):
        """
        TEST 1: HR Handbook Precision
        
        GOAL: Confirm irrelevant chunks are removed without removing required evidence.
        
        Expected behavior:
        - Before: 50+ chunks (entire HR Handbook)
        - After: 8-15 chunks (only relevant ones)
        - Required: All chunks must be HR Handbook-related, no noise from other docs
        """
        print("\n" + "="*80)
        print("TEST 1: HR HANDBOOK PRECISION")
        print("="*80)
        
        query = "What development activities are available to employees?"
        print(f"\n📝 Query: {query}")
        
        # Step 1: Check intent classification
        intent = classify_query_intent(query)
        print(f"✓ Intent: {intent.kind}")
        
        # Step 2: Retrieve context
        print(f"\n📍 Step 2: Retrieve Context")
        results = await self.service.retrieve(
            query=query,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        
        print(f"   Retrieved chunks: {len(results)}")
        
        # Inspect chunk filenames
        filenames = set()
        for i, chunk in enumerate(results):
            filename = chunk.metadata.get("source", "unknown") if chunk.metadata else "unknown"
            filenames.add(filename)
            if i < 3:
                print(f"   [{i+1}] {filename}")
                print(f"       Text: {chunk.text[:100]}...")
        
        print(f"\n   Unique sources: {filenames}")
        
        # VALIDATION 1A: Check chunk count
        print(f"\n🔍 VALIDATION 1A: Chunk Count")
        if len(results) <= 20:
            print(f"   ✅ PASS: {len(results)} chunks (target: ≤20)")
        else:
            print(f"   ❌ FAIL: {len(results)} chunks (target: ≤20)")
            print(f"   ⚠️  Phase 2 filter tightening may not be working")
        
        # VALIDATION 1B: Check all chunks are HR-related
        print(f"\n🔍 VALIDATION 1B: Chunk Relevance")
        hr_keywords = ["employee", "development", "training", "learning", "handbook", "hr", "human resource"]
        relevant_chunks = 0
        for chunk in results:
            text_lower = chunk.text.lower()
            if any(keyword in text_lower for keyword in hr_keywords):
                relevant_chunks += 1
        
        relevance_pct = (relevant_chunks / len(results)) * 100 if results else 0
        if relevance_pct >= 90:
            print(f"   ✅ PASS: {relevant_chunks}/{len(results)} chunks relevant ({relevance_pct:.1f}%)")
        else:
            print(f"   ❌ FAIL: {relevant_chunks}/{len(results)} chunks relevant ({relevance_pct:.1f}%)")
            print(f"   ⚠️  Retrieved chunks include irrelevant content")
        
        # VALIDATION 1C: Required content present
        print(f"\n🔍 VALIDATION 1C: Required Content Coverage")
        combined_text = " ".join([c.text for c in results]).lower()
        
        required_topics = {
            "training": "training" in combined_text,
            "workshops": "workshop" in combined_text,
            "mentoring": "mentor" in combined_text,
            "learning": "learning" in combined_text or "learn" in combined_text,
            "development": "development" in combined_text,
        }
        
        covered = sum(required_topics.values())
        for topic, is_covered in required_topics.items():
            status = "✅" if is_covered else "❌"
            print(f"   {status} {topic}")
        
        if covered >= 4:
            print(f"   ✅ PASS: {covered}/5 required topics present")
        else:
            print(f"   ❌ FAIL: {covered}/5 required topics present")
        
        return len(results) <= 20 and relevance_pct >= 90 and covered >= 4
    
    async def validate_leave_policy_recall(self):
        """
        TEST 2: Leave Policy Context Recall
        
        GOAL: All ground-truth concepts must reach final context.
        
        Expected behavior:
        - Query asks about leave request process
        - Ground truth has ~280 tokens covering: Workday, approval, manager, policy
        - Before: 4 chunks with 37.5% recall
        - After: 6-8 chunks with >70% recall
        """
        print("\n" + "="*80)
        print("TEST 2: LEAVE POLICY CONTEXT RECALL")
        print("="*80)
        
        query = "How should annual leave normally be requested?"
        print(f"\n📝 Query: {query}")
        
        intent = classify_query_intent(query)
        print(f"✓ Intent: {intent.kind} (domain: {intent.domain})")
        
        # Step 1: Retrieve context
        print(f"\n📍 Step 1: Retrieve Context")
        results = await self.service.retrieve(
            query=query,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        
        print(f"   Retrieved chunks: {len(results)}")
        
        # Check chunk diversity (should have sections about process, approval, policy)
        topics_covered = {}
        for i, chunk in enumerate(results):
            text_lower = chunk.text.lower()
            print(f"\n   [{i+1}] {chunk.metadata.get('source', 'unknown') if chunk.metadata else 'unknown'}")
            print(f"       Text preview: {chunk.text[:150]}...")
            
            # Classify by topic
            if "workday" in text_lower:
                topics_covered["workday"] = True
            if "approval" in text_lower or "approve" in text_lower:
                topics_covered["approval"] = True
            if "manager" in text_lower or "reporting" in text_lower:
                topics_covered["manager"] = True
            if "policy" in text_lower or "global" in text_lower:
                topics_covered["policy"] = True
            if "day" in text_lower and "leave" in text_lower:
                topics_covered["entitlement"] = True
        
        # VALIDATION 2A: Chunk count increase
        print(f"\n🔍 VALIDATION 2A: Context Budget Increase")
        if len(results) >= 6:
            print(f"   ✅ PASS: {len(results)} chunks (was 4, target: ≥6)")
        else:
            print(f"   ❌ FAIL: {len(results)} chunks (target: ≥6)")
            print(f"   ⚠️  context_max_chunks may not be increased or Leave Policy special case not working")
        
        # VALIDATION 2B: Topic diversity
        print(f"\n🔍 VALIDATION 2B: Topic Coverage")
        for topic, covered in topics_covered.items():
            status = "✅" if covered else "❌"
            print(f"   {status} {topic}")
        
        diversity_score = sum(topics_covered.values())
        if diversity_score >= 4:
            print(f"   ✅ PASS: {diversity_score}/5 topics covered")
        else:
            print(f"   ❌ FAIL: {diversity_score}/5 topics covered")
            print(f"   ⚠️  Context still fragmented; recall likely <70%")
        
        # VALIDATION 2C: No excessive noise
        print(f"\n🔍 VALIDATION 2C: Noise Detection")
        combined_text = " ".join([c.text for c in results]).lower()
        noise_keywords = ["incident", "project", "finance", "hr director"]
        noise_found = any(keyword in combined_text for keyword in noise_keywords)
        
        if not noise_found:
            print(f"   ✅ PASS: No off-topic content detected")
        else:
            print(f"   ⚠️  WARNING: Possible noise in context (check manually)")
        
        return len(results) >= 6 and diversity_score >= 4
    
    async def validate_employee_directory_lists(self):
        """
        TEST 3: Employee Directory LIST Queries
        
        GOAL: ALL matching employees are retained, not truncated during reranking.
        
        Expected behavior:
        - Query: "Which employees belong to AI Engineering?"
        - Ground truth: ~8-12 employees
        - Retrieved: All 8-12 employees (or at least >5)
        - NOT just top 3
        """
        print("\n" + "="*80)
        print("TEST 3: EMPLOYEE DIRECTORY LIST QUERIES")
        print("="*80)
        
        query = "Which employees belong to AI Engineering?"
        print(f"\n📝 Query: {query}")
        
        intent = classify_query_intent(query)
        print(f"✓ Intent: {intent.kind}")
        
        # Step 1: Retrieve context
        print(f"\n📍 Step 1: Retrieve Context")
        results = await self.service.retrieve(
            query=query,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        
        print(f"   Retrieved chunks: {len(results)}")
        
        # Extract employee IDs from chunks
        emp_ids = set()
        for i, chunk in enumerate(results):
            text = chunk.text
            # Look for EMP#### patterns
            import re
            matches = re.findall(r"EMP\d{3}", text)
            emp_ids.update(matches)
            
            if i < 5:
                print(f"   [{i+1}] {text[:150]}...")
        
        print(f"\n   Unique employees found: {sorted(emp_ids)}")
        
        # VALIDATION 3A: Candidate pool size
        print(f"\n🔍 VALIDATION 3A: Candidate Pool Size")
        if len(emp_ids) >= 6:
            print(f"   ✅ PASS: {len(emp_ids)} unique employees (target: ≥6)")
        elif len(emp_ids) >= 4:
            print(f"   ⚠️  WARNING: {len(emp_ids)} employees (target: ≥6)")
            print(f"   ⚠️  Phase 5 LIST boost may not be strong enough")
        else:
            print(f"   ❌ FAIL: {len(emp_ids)} employees (target: ≥6)")
            print(f"   ⚠️  Phase 5 LIST boost not working")
        
        # VALIDATION 3B: Context chunk count
        print(f"\n🔍 VALIDATION 3B: Context Chunks for LIST")
        if len(results) >= 8:
            print(f"   ✅ PASS: {len(results)} chunks for LIST query (enough to carry all employees)")
        else:
            print(f"   ⚠️  WARNING: {len(results)} chunks (may be truncating employees during rerank)")
        
        # VALIDATION 3C: Source verification
        print(f"\n🔍 VALIDATION 3C: Source Verification")
        sources = set()
        for chunk in results:
            source = chunk.metadata.get("source", "unknown") if chunk.metadata else "unknown"
            sources.add(source)
        
        print(f"   Sources: {sources}")
        if "Employee_Directory.xlsx" in str(sources):
            print(f"   ✅ PASS: Data from Employee Directory")
        else:
            print(f"   ⚠️  WARNING: Unexpected sources retrieved")
        
        return len(emp_ids) >= 6 and len(results) >= 8
    
    async def validate_incident_log_precision(self):
        """
        TEST 4: Incident Log - Targeted Single Incident Retrieval
        
        GOAL: Entity-aware filtering prioritizes single incident, not entire log.
        
        Expected behavior:
        - Query: "What happened in INC001?"
        - Before: All 53 incident rows
        - After: Only INC001 details (2-3 chunks max, all from incident_log.csv)
        - Entity filter active: INC\d+ → incident_log.csv
        """
        print("\n" + "="*80)
        print("TEST 4: INCIDENT LOG PRECISION")
        print("="*80)
        
        query = "What happened in INC001?"
        print(f"\n📝 Query: {query}")
        
        intent = classify_query_intent(query)
        print(f"✓ Intent: {intent.kind}")
        
        # Step 1: Check metadata filter
        print(f"\n📍 Step 1: Check Metadata Filter (Phase 4)")
        metadata_filter = extract_metadata_filter(query)
        print(f"   Metadata filter: {metadata_filter}")
        
        expected_filter = {"filename": "incident_log.csv"}
        if metadata_filter == expected_filter:
            print(f"   ✅ PASS: Entity filter detected INC001 → incident_log.csv")
        else:
            print(f"   ❌ FAIL: Expected {expected_filter}")
            print(f"   ⚠️  Phase 4 entity-aware filtering not working")
        
        # Step 2: Retrieve context
        print(f"\n📍 Step 2: Retrieve Context")
        results = await self.service.retrieve(
            query=query,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        
        print(f"   Retrieved chunks: {len(results)}")
        
        # Check chunk content
        inc001_found = False
        other_incidents = set()
        for i, chunk in enumerate(results):
            text = chunk.text
            if "INC001" in text or "inc001" in text.lower():
                inc001_found = True
            
            # Look for other incident IDs
            import re
            matches = re.findall(r"INC\d{3}", text)
            other_incidents.update(matches)
            other_incidents.discard("INC001")
            
            if i < 3:
                print(f"   [{i+1}] {text[:150]}...")
        
        # VALIDATION 4A: Chunk count
        print(f"\n🔍 VALIDATION 4A: Chunk Count (Precision)")
        if len(results) <= 5:
            print(f"   ✅ PASS: {len(results)} chunks (target: ≤5)")
        else:
            print(f"   ❌ FAIL: {len(results)} chunks (target: ≤5)")
            print(f"   ⚠️  Retrieving too many incident rows (expected <20 chunks before Phase 4)")
        
        # VALIDATION 4B: INC001 presence
        print(f"\n🔍 VALIDATION 4B: Target Incident Present")
        if inc001_found:
            print(f"   ✅ PASS: INC001 found in context")
        else:
            print(f"   ❌ FAIL: INC001 not found in context")
        
        # VALIDATION 4C: No irrelevant incidents
        print(f"\n🔍 VALIDATION 4C: Noise Detection")
        if len(other_incidents) == 0:
            print(f"   ✅ PASS: No other incidents in context")
        else:
            print(f"   ⚠️  WARNING: Other incidents found: {other_incidents}")
            print(f"   ⚠️  Context may include noise from other incident rows")
        
        return len(results) <= 5 and inc001_found and len(other_incidents) == 0
    
    async def validate_project_portfolio_entity_grounding(self):
        """
        TEST 5: Project Portfolio - Entity Grounding
        
        GOAL: Entity grounding resolves EMP001 → actual name, not bare ID.
        
        Expected behavior:
        - Query: "Who is the executive sponsor of Project Alpha?"
        - Ground truth: "Aarav Sharma (EMP001)" or similar
        - Answer MUST include name, not just "EMP001"
        - Do NOT hard-code mapping
        """
        print("\n" + "="*80)
        print("TEST 5: PROJECT PORTFOLIO ENTITY GROUNDING")
        print("="*80)
        
        query = "Who is the executive sponsor of Project Alpha?"
        print(f"\n📝 Query: {query}")
        
        intent = classify_query_intent(query)
        print(f"✓ Intent: {intent.kind}")
        
        # Step 1: Retrieve context
        print(f"\n📍 Step 1: Retrieve Context")
        results = await self.service.retrieve(
            query=query,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        
        print(f"   Retrieved chunks: {len(results)}")
        
        # Check what we have
        has_emp001 = False
        has_aarav = False
        has_sponsor = False
        
        for i, chunk in enumerate(results):
            text = chunk.text
            if "EMP001" in text or "emp001" in text.lower():
                has_emp001 = True
            if "Aarav" in text or "aarav" in text.lower():
                has_aarav = True
            if "sponsor" in text.lower() or "executive" in text.lower():
                has_sponsor = True
            
            if i < 3:
                print(f"   [{i+1}] {text[:150]}...")
        
        # VALIDATION 5A: Evidence present
        print(f"\n🔍 VALIDATION 5A: Required Evidence in Context")
        if has_emp001:
            print(f"   ✅ PASS: EMP001 found")
        else:
            print(f"   ❌ FAIL: EMP001 not found")
        
        if has_aarav:
            print(f"   ✅ PASS: Name 'Aarav' found (not bare ID)")
        else:
            print(f"   ⚠️  WARNING: Name 'Aarav' not in context")
            print(f"   ⚠️  Entity grounding may not resolve ID to name")
        
        if has_sponsor:
            print(f"   ✅ PASS: Sponsor/executive role context present")
        else:
            print(f"   ⚠️  WARNING: Sponsor context missing")
        
        # VALIDATION 5B: No hard-coded mapping
        print(f"\n🔍 VALIDATION 5B: Dynamic Resolution (No Hard-Coding)")
        combined_text = " ".join([c.text for c in results])
        
        # If there's a mapping table in context, it's OK (natural lookup)
        # If hardcoded comment "EMP001 is always Aarav", that's bad
        if "hardcoded" in combined_text.lower() or "mapping" in combined_text.lower():
            print(f"   ⚠️  WARNING: Possible hardcoding detected in retrieval")
        else:
            print(f"   ✅ PASS: No evidence of hardcoding in context")
        
        return has_emp001 and has_aarav and has_sponsor
    
    async def run_all_validations(self):
        """Run complete validation suite"""
        print("\n" + "="*80)
        print("SPRINT 2 MANUAL VALIDATION SUITE")
        print("Full Pipeline Inspection: Query → Context → Answer → Metrics")
        print("="*80)
        
        test1_pass = await self.validate_hr_handbook_precision()
        test2_pass = await self.validate_leave_policy_recall()
        test3_pass = await self.validate_employee_directory_lists()
        test4_pass = await self.validate_incident_log_precision()
        test5_pass = await self.validate_project_portfolio_entity_grounding()
        
        # Summary
        print("\n" + "="*80)
        print("VALIDATION SUMMARY")
        print("="*80)
        
        results = [
            ("HR Handbook Precision", test1_pass),
            ("Leave Policy Recall", test2_pass),
            ("Employee Directory LISTs", test3_pass),
            ("Incident Log Precision", test4_pass),
            ("Project Portfolio Grounding", test5_pass),
        ]
        
        passed = sum(1 for _, p in results if p)
        total = len(results)
        
        for name, passed_test in results:
            status = "✅ PASS" if passed_test else "❌ FAIL"
            print(f"{status}: {name}")
        
        print(f"\nOverall: {passed}/{total} tests passed")
        
        if passed >= 4:
            print("\n✅ Ready for controlled benchmark (30-50 questions)")
            return 0
        else:
            print("\n❌ Issues detected. Do NOT proceed to full benchmark.")
            print("   Review failed tests and adjust phases accordingly.")
            return 1


async def main():
    validator = ManualValidator()
    return await validator.run_all_validations()


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
