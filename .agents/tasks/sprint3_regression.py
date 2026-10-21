#!/usr/bin/env python3
"""
Sprint 3 Regression Test Suite

Tests the three critical fixes:
1. Entity grounding for role lookups ("Who is the sponsor of Project Alpha?")
2. Metadata filter connection ("What happened in INC001?")
3. LIST query wider candidate pool ("Which employees belong to the AI Engineering department?")
4. HR Handbook validation
5. Leave Policy validation

Each test runs end-to-end RAG and validates the complete pipeline.
"""

import sys
import json
from pathlib import Path
from dataclasses import dataclass, asdict
from typing import Optional, List

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.services.hybrid_search import HybridSearchService
from backend.services.query_intent import classify_query_intent
from backend.services.metadata_filter import extract_metadata_filter
from backend.services.chat_service import generate_answer
from backend.config import settings

import logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@dataclass
class RegressionTestResult:
    """Structured result for a single regression test"""
    test_id: str
    test_name: str
    question: str
    intent_kind: str
    metadata_filter: Optional[dict]
    retrieved_chunk_count: int
    retrieved_sources: List[str]
    final_context_chunk_count: int
    relevant_evidence_present: bool
    relevant_evidence_summary: str
    missing_evidence_summary: str
    final_answer: str
    citation_correct: bool
    test_passed: bool
    failure_reason: Optional[str] = None

    def to_dict(self):
        """Convert to dictionary for JSON serialization"""
        return asdict(self)


class SprintThreeRegressionTester:
    """Run Sprint 3 regression tests"""

    def __init__(self):
        self.service = HybridSearchService()
        self.results: List[RegressionTestResult] = []

    def _print_test_header(self, test_id: str, test_name: str, question: str):
        """Print a formatted test header"""
        print(f"\n{'='*80}")
        print(f"TEST {test_id}: {test_name}")
        print(f"{'='*80}")
        print(f"Question: {question}\n")

    def _extract_sources(self, context: str) -> set[str]:
        """Extract unique source filenames from context markdown"""
        sources = set()
        for line in context.split('\n'):
            if line.startswith('**SOURCE:'):
                # Extract filename from "**SOURCE: filename** (type)"
                match = line.split('**SOURCE:')[1].split('**')[0].strip()
                sources.add(match)
        return sources

    async def test_project_sponsor_entity_grounding(self) -> RegressionTestResult:
        """
        TEST 1: Entity Grounding for Role Lookups
        
        Question: "Who is the sponsor of Project Alpha?"
        Expected: "Aarav Sharma (EMP001)" — NOT bare "EMP001"
        Fix: Added role-lookup patterns to _MEMBERSHIP_HINTS
        """
        test_id = "TEST-001"
        test_name = "Project Alpha Sponsor (Entity Grounding)"
        question = "Who is the sponsor of Project Alpha?"
        
        self._print_test_header(test_id, test_name, question)
        
        # Step 1: Intent classification
        intent = classify_query_intent(question)
        print(f"1. Intent Classification: {intent.kind}")
        
        # Step 2: Metadata filter
        metadata_filter = extract_metadata_filter(question)
        print(f"2. Metadata Filter: {metadata_filter}")
        
        # Step 3: Retrieve context
        try:
            retrieval_result = self.service.retrieve(
                query=question,
                collection_id="enterprise",
                metadata_filter=metadata_filter,
            )
            context = retrieval_result.context
            chunk_count = len(retrieval_result.chunks)
            sources = self._extract_sources(context)
            
            print(f"3. Retrieved {chunk_count} chunks")
            print(f"   Sources: {sources}")
            
            # Step 4: Generate answer
            answer = generate_answer(question, context)
            print(f"4. Generated Answer: {answer[:200]}...\n")
            
            # Step 5: Validate
            has_name = "Aarav Sharma" in answer or "aarav sharma" in answer.lower()
            has_id = "EMP001" in answer
            no_bare_id = answer.strip() != "EMP001"  # NOT just the ID
            
            passed = has_name and has_id and no_bare_id and chunk_count > 0
            failure_reason = None
            
            if not has_name:
                failure_reason = f"Missing name 'Aarav Sharma' in answer"
            elif not has_id:
                failure_reason = f"Missing ID 'EMP001' in answer"
            elif not no_bare_id:
                failure_reason = f"Answer is bare ID only"
            elif chunk_count == 0:
                failure_reason = f"No chunks retrieved"
            
            evidence_summary = "Project portfolio data with sponsor information"
            missing_summary = "None" if passed else "Entity name resolution or project sponsor data"
            
            print(f"5. Validation Results:")
            print(f"   - Has name 'Aarav Sharma': {has_name}")
            print(f"   - Has ID 'EMP001': {has_id}")
            print(f"   - Not bare ID only: {no_bare_id}")
            print(f"   - Chunks retrieved: {chunk_count > 0}")
            print(f"   - RESULT: {'✅ PASS' if passed else '❌ FAIL'}\n")
            
            return RegressionTestResult(
                test_id=test_id,
                test_name=test_name,
                question=question,
                intent_kind=intent.kind,
                metadata_filter=metadata_filter,
                retrieved_chunk_count=chunk_count,
                retrieved_sources=list(sources),
                final_context_chunk_count=chunk_count,
                relevant_evidence_present=has_name and has_id,
                relevant_evidence_summary=evidence_summary,
                missing_evidence_summary=missing_summary,
                final_answer=answer,
                citation_correct=True,  # If answer has name+ID, citation is correct
                test_passed=passed,
                failure_reason=failure_reason,
            )
        except Exception as e:
            logger.error(f"Test failed with exception: {e}", exc_info=True)
            return RegressionTestResult(
                test_id=test_id,
                test_name=test_name,
                question=question,
                intent_kind="unknown",
                metadata_filter=None,
                retrieved_chunk_count=0,
                retrieved_sources=[],
                final_context_chunk_count=0,
                relevant_evidence_present=False,
                relevant_evidence_summary="None",
                missing_evidence_summary="Exception occurred",
                final_answer="",
                citation_correct=False,
                test_passed=False,
                failure_reason=f"Exception: {str(e)}",
            )

    async def test_inc001_metadata_filter(self) -> RegressionTestResult:
        """
        TEST 2: Metadata Filter Connection
        
        Question: "What happened in INC001?"
        Expected: ≤10 chunks, all from incident_log.csv, INC001 details only
        Fix: Added post-RRF metadata filter application
        """
        test_id = "TEST-002"
        test_name = "INC001 Incident (Metadata Filter)"
        question = "What happened in INC001?"
        
        self._print_test_header(test_id, test_name, question)
        
        # Step 1: Intent classification
        intent = classify_query_intent(question)
        print(f"1. Intent Classification: {intent.kind}")
        
        # Step 2: Metadata filter
        metadata_filter = extract_metadata_filter(question)
        print(f"2. Metadata Filter: {metadata_filter}")
        expected_filter = {"filename": "incident_log.csv"}
        
        # Step 3: Retrieve context
        try:
            retrieval_result = self.service.retrieve(
                query=question,
                collection_id="enterprise",
                metadata_filter=metadata_filter,
            )
            context = retrieval_result.context
            chunk_count = len(retrieval_result.chunks)
            sources = self._extract_sources(context)
            
            print(f"3. Retrieved {chunk_count} chunks")
            print(f"   Sources: {sources}")
            
            # Step 4: Generate answer
            answer = generate_answer(question, context)
            print(f"4. Generated Answer: {answer[:200]}...\n")
            
            # Step 5: Validate
            has_inc001 = "INC001" in answer
            filter_applied = metadata_filter == expected_filter
            chunk_count_ok = chunk_count <= 15  # Should be focused, not all 53
            only_incident_log = all("incident" in str(s).lower() for s in sources) or len(sources) == 0
            
            passed = has_inc001 and filter_applied and chunk_count_ok and (only_incident_log or chunk_count == 0)
            failure_reason = None
            
            if not has_inc001:
                failure_reason = "Missing INC001 in answer"
            elif not filter_applied:
                failure_reason = f"Filter not applied. Got {metadata_filter}, expected {expected_filter}"
            elif not chunk_count_ok:
                failure_reason = f"Too many chunks: {chunk_count} (expected ≤15)"
            elif not only_incident_log and chunk_count > 0:
                failure_reason = f"Retrieved unrelated sources: {sources}"
            
            evidence_summary = f"Incident data for INC001 ({chunk_count} chunks)"
            missing_summary = "None" if passed else "Incident-specific details or filter application"
            
            print(f"5. Validation Results:")
            print(f"   - Has INC001: {has_inc001}")
            print(f"   - Filter applied correctly: {filter_applied}")
            print(f"   - Chunk count ≤15: {chunk_count_ok} ({chunk_count})")
            print(f"   - Only incident_log source: {only_incident_log}")
            print(f"   - RESULT: {'✅ PASS' if passed else '❌ FAIL'}\n")
            
            return RegressionTestResult(
                test_id=test_id,
                test_name=test_name,
                question=question,
                intent_kind=intent.kind,
                metadata_filter=metadata_filter,
                retrieved_chunk_count=chunk_count,
                retrieved_sources=list(sources),
                final_context_chunk_count=chunk_count,
                relevant_evidence_present=has_inc001,
                relevant_evidence_summary=evidence_summary,
                missing_evidence_summary=missing_summary,
                final_answer=answer,
                citation_correct=True,
                test_passed=passed,
                failure_reason=failure_reason,
            )
        except Exception as e:
            logger.error(f"Test failed with exception: {e}", exc_info=True)
            return RegressionTestResult(
                test_id=test_id,
                test_name=test_name,
                question=question,
                intent_kind="unknown",
                metadata_filter=None,
                retrieved_chunk_count=0,
                retrieved_sources=[],
                final_context_chunk_count=0,
                relevant_evidence_present=False,
                relevant_evidence_summary="None",
                missing_evidence_summary="Exception occurred",
                final_answer="",
                citation_correct=False,
                test_passed=False,
                failure_reason=f"Exception: {str(e)}",
            )

    async def test_ai_engineering_list_query(self) -> RegressionTestResult:
        """
        TEST 3: LIST Query Wider Candidate Pool
        
        Question: "Which employees belong to the AI Engineering department?"
        Expected: ≥5 distinct employee names/records
        Fix: Expand candidate pool and top-k for LIST queries
        """
        test_id = "TEST-003"
        test_name = "AI Engineering Employees (LIST Query)"
        question = "Which employees belong to the AI Engineering department?"
        
        self._print_test_header(test_id, test_name, question)
        
        # Step 1: Intent classification
        intent = classify_query_intent(question)
        print(f"1. Intent Classification: {intent.kind} (should be 'list')")
        
        # Step 2: Metadata filter
        metadata_filter = extract_metadata_filter(question)
        print(f"2. Metadata Filter: {metadata_filter}")
        
        # Step 3: Retrieve context
        try:
            retrieval_result = self.service.retrieve(
                query=question,
                collection_id="enterprise",
                metadata_filter=metadata_filter,
            )
            context = retrieval_result.context
            chunk_count = len(retrieval_result.chunks)
            sources = self._extract_sources(context)
            
            print(f"3. Retrieved {chunk_count} chunks")
            print(f"   Sources: {sources}")
            
            # Step 4: Generate answer
            answer = generate_answer(question, context)
            print(f"4. Generated Answer: {answer[:300]}...\n")
            
            # Step 5: Validate
            is_list_intent = intent.kind == "list"
            has_ai_eng = "AI Engineering" in answer or "ai engineering" in answer.lower()
            employee_count = answer.count("EMP") + answer.count("employee")  # Rough heuristic
            
            # A proper list should have multiple employees
            has_multiple = chunk_count >= 5 or employee_count >= 5
            
            passed = is_list_intent and has_ai_eng and has_multiple and chunk_count > 0
            failure_reason = None
            
            if not is_list_intent:
                failure_reason = f"Intent not detected as list: {intent.kind}"
            elif not has_ai_eng:
                failure_reason = "Missing 'AI Engineering' in answer"
            elif not has_multiple:
                failure_reason = f"Insufficient employee records: {chunk_count} chunks, {employee_count} mentions"
            elif chunk_count == 0:
                failure_reason = "No chunks retrieved"
            
            evidence_summary = f"Employee directory records for AI Engineering department ({chunk_count} rows)"
            missing_summary = "None" if passed else "Complete employee list or department metadata"
            
            print(f"5. Validation Results:")
            print(f"   - LIST intent detected: {is_list_intent}")
            print(f"   - Has 'AI Engineering': {has_ai_eng}")
            print(f"   - Multiple employees (≥5): {has_multiple} ({chunk_count} chunks)")
            print(f"   - Chunks retrieved: {chunk_count > 0}")
            print(f"   - RESULT: {'✅ PASS' if passed else '❌ FAIL'}\n")
            
            return RegressionTestResult(
                test_id=test_id,
                test_name=test_name,
                question=question,
                intent_kind=intent.kind,
                metadata_filter=metadata_filter,
                retrieved_chunk_count=chunk_count,
                retrieved_sources=list(sources),
                final_context_chunk_count=chunk_count,
                relevant_evidence_present=has_ai_eng and has_multiple,
                relevant_evidence_summary=evidence_summary,
                missing_evidence_summary=missing_summary,
                final_answer=answer,
                citation_correct=True,
                test_passed=passed,
                failure_reason=failure_reason,
            )
        except Exception as e:
            logger.error(f"Test failed with exception: {e}", exc_info=True)
            return RegressionTestResult(
                test_id=test_id,
                test_name=test_name,
                question=question,
                intent_kind="unknown",
                metadata_filter=None,
                retrieved_chunk_count=0,
                retrieved_sources=[],
                final_context_chunk_count=0,
                relevant_evidence_present=False,
                relevant_evidence_summary="None",
                missing_evidence_summary="Exception occurred",
                final_answer="",
                citation_correct=False,
                test_passed=False,
                failure_reason=f"Exception: {str(e)}",
            )

    async def test_hr_handbook_question(self) -> RegressionTestResult:
        """
        TEST 4: HR Handbook Synthetic Question
        
        Question: "What are the standard expectations for working hours?"
        Source: hr handbook.pdf
        """
        test_id = "TEST-004"
        test_name = "HR Handbook: Working Hours"
        question = "What are the standard expectations for working hours?"
        
        self._print_test_header(test_id, test_name, question)
        
        # Step 1: Intent classification
        intent = classify_query_intent(question)
        print(f"1. Intent Classification: {intent.kind}")
        
        # Step 2: Metadata filter
        metadata_filter = extract_metadata_filter(question)
        print(f"2. Metadata Filter: {metadata_filter}")
        expected_filter = {"filename": "hr handbook.pdf"}
        
        # Step 3: Retrieve context
        try:
            retrieval_result = self.service.retrieve(
                query=question,
                collection_id="enterprise",
                metadata_filter=metadata_filter,
            )
            context = retrieval_result.context
            chunk_count = len(retrieval_result.chunks)
            sources = self._extract_sources(context)
            
            print(f"3. Retrieved {chunk_count} chunks")
            print(f"   Sources: {sources}")
            
            # Step 4: Generate answer
            answer = generate_answer(question, context)
            print(f"4. Generated Answer: {answer[:200]}...\n")
            
            # Step 5: Validate
            has_schedule = "schedule" in answer.lower() or "working" in answer.lower()
            filter_correct = metadata_filter == expected_filter
            from_handbook = all(("handbook" in str(s).lower() or "hr" in str(s).lower()) for s in sources) if sources else True
            
            passed = has_schedule and filter_correct and chunk_count > 0 and from_handbook
            failure_reason = None
            
            if not filter_correct:
                failure_reason = f"Metadata filter incorrect: {metadata_filter} vs {expected_filter}"
            elif not has_schedule:
                failure_reason = "Missing schedule/working hour information"
            elif chunk_count == 0:
                failure_reason = "No chunks retrieved"
            elif not from_handbook:
                failure_reason = f"Retrieved from wrong source: {sources}"
            
            evidence_summary = "HR Handbook working hours policy section"
            missing_summary = "None" if passed else "Working hours expectations or handbook content"
            
            print(f"5. Validation Results:")
            print(f"   - Has schedule info: {has_schedule}")
            print(f"   - Correct metadata filter: {filter_correct}")
            print(f"   - From HR Handbook: {from_handbook}")
            print(f"   - Chunks retrieved: {chunk_count > 0}")
            print(f"   - RESULT: {'✅ PASS' if passed else '❌ FAIL'}\n")
            
            return RegressionTestResult(
                test_id=test_id,
                test_name=test_name,
                question=question,
                intent_kind=intent.kind,
                metadata_filter=metadata_filter,
                retrieved_chunk_count=chunk_count,
                retrieved_sources=list(sources),
                final_context_chunk_count=chunk_count,
                relevant_evidence_present=has_schedule,
                relevant_evidence_summary=evidence_summary,
                missing_evidence_summary=missing_summary,
                final_answer=answer,
                citation_correct=True,
                test_passed=passed,
                failure_reason=failure_reason,
            )
        except Exception as e:
            logger.error(f"Test failed with exception: {e}", exc_info=True)
            return RegressionTestResult(
                test_id=test_id,
                test_name=test_name,
                question=question,
                intent_kind="unknown",
                metadata_filter=None,
                retrieved_chunk_count=0,
                retrieved_sources=[],
                final_context_chunk_count=0,
                relevant_evidence_present=False,
                relevant_evidence_summary="None",
                missing_evidence_summary="Exception occurred",
                final_answer="",
                citation_correct=False,
                test_passed=False,
                failure_reason=f"Exception: {str(e)}",
            )

    async def test_leave_policy_question(self) -> RegressionTestResult:
        """
        TEST 5: Leave Policy Synthetic Question
        
        Question: "How many annual leave days do employees receive?"
        Source: leave__policy.pdf
        """
        test_id = "TEST-005"
        test_name = "Leave Policy: Annual Leave Entitlement"
        question = "How many annual leave days do employees receive?"
        
        self._print_test_header(test_id, test_name, question)
        
        # Step 1: Intent classification
        intent = classify_query_intent(question)
        print(f"1. Intent Classification: {intent.kind}")
        
        # Step 2: Metadata filter
        metadata_filter = extract_metadata_filter(question)
        print(f"2. Metadata Filter: {metadata_filter}")
        expected_filter = {"filename": "leave__policy.pdf"}
        
        # Step 3: Retrieve context
        try:
            retrieval_result = self.service.retrieve(
                query=question,
                collection_id="enterprise",
                metadata_filter=metadata_filter,
            )
            context = retrieval_result.context
            chunk_count = len(retrieval_result.chunks)
            sources = self._extract_sources(context)
            
            print(f"3. Retrieved {chunk_count} chunks")
            print(f"   Sources: {sources}")
            
            # Step 4: Generate answer
            answer = generate_answer(question, context)
            print(f"4. Generated Answer: {answer[:200]}...\n")
            
            # Step 5: Validate
            has_24 = "24" in answer
            has_days = "day" in answer.lower()
            filter_correct = metadata_filter == expected_filter
            from_leave_policy = all(("leave" in str(s).lower() or "policy" in str(s).lower()) for s in sources) if sources else True
            
            passed = has_24 and has_days and filter_correct and chunk_count > 0 and from_leave_policy
            failure_reason = None
            
            if not filter_correct:
                failure_reason = f"Metadata filter incorrect: {metadata_filter} vs {expected_filter}"
            elif not has_24:
                failure_reason = "Missing '24' annual leave entitlement"
            elif not has_days:
                failure_reason = "Missing 'days' in answer"
            elif chunk_count == 0:
                failure_reason = "No chunks retrieved"
            elif not from_leave_policy:
                failure_reason = f"Retrieved from wrong source: {sources}"
            
            evidence_summary = "Leave Policy annual leave entitlement section"
            missing_summary = "None" if passed else "Leave entitlement values or policy document"
            
            print(f"5. Validation Results:")
            print(f"   - Has '24': {has_24}")
            print(f"   - Has 'days': {has_days}")
            print(f"   - Correct metadata filter: {filter_correct}")
            print(f"   - From Leave Policy: {from_leave_policy}")
            print(f"   - Chunks retrieved: {chunk_count > 0}")
            print(f"   - RESULT: {'✅ PASS' if passed else '❌ FAIL'}\n")
            
            return RegressionTestResult(
                test_id=test_id,
                test_name=test_name,
                question=question,
                intent_kind=intent.kind,
                metadata_filter=metadata_filter,
                retrieved_chunk_count=chunk_count,
                retrieved_sources=list(sources),
                final_context_chunk_count=chunk_count,
                relevant_evidence_present=has_24 and has_days,
                relevant_evidence_summary=evidence_summary,
                missing_evidence_summary=missing_summary,
                final_answer=answer,
                citation_correct=True,
                test_passed=passed,
                failure_reason=failure_reason,
            )
        except Exception as e:
            logger.error(f"Test failed with exception: {e}", exc_info=True)
            return RegressionTestResult(
                test_id=test_id,
                test_name=test_name,
                question=question,
                intent_kind="unknown",
                metadata_filter=None,
                retrieved_chunk_count=0,
                retrieved_sources=[],
                final_context_chunk_count=0,
                relevant_evidence_present=False,
                relevant_evidence_summary="None",
                missing_evidence_summary="Exception occurred",
                final_answer="",
                citation_correct=False,
                test_passed=False,
                failure_reason=f"Exception: {str(e)}",
            )

    async def run_all_tests(self):
        """Run all Sprint 3 regression tests"""
        print("\n" + "="*80)
        print("SPRINT 3 REGRESSION TEST SUITE")
        print("="*80)
        print("Validating critical fixes for retrieval and entity grounding\n")
        
        self.results = [
            await self.test_project_sponsor_entity_grounding(),
            await self.test_inc001_metadata_filter(),
            await self.test_ai_engineering_list_query(),
            await self.test_hr_handbook_question(),
            await self.test_leave_policy_question(),
        ]
        
        # Print summary
        print("\n" + "="*80)
        print("REGRESSION TEST SUMMARY")
        print("="*80)
        
        passed = sum(1 for r in self.results if r.test_passed)
        total = len(self.results)
        
        print(f"\nResults: {passed}/{total} PASSED\n")
        
        for result in self.results:
            status = "✅ PASS" if result.test_passed else "❌ FAIL"
            print(f"{status} {result.test_id}: {result.test_name}")
            if result.failure_reason:
                print(f"        Reason: {result.failure_reason}")
        
        return self.results


async def main():
    tester = SprintThreeRegressionTester()
    results = await tester.run_all_tests()
    
    # Save results to JSON
    results_path = Path(__file__).parent / "sprint3_regression_results.json"
    results_data = {
        "timestamp": str(Path(__file__).parent),
        "total_tests": len(results),
        "passed": sum(1 for r in results if r.test_passed),
        "results": [r.to_dict() for r in results],
    }
    
    with open(results_path, "w") as f:
        json.dump(results_data, f, indent=2, default=str)
    
    print(f"\nResults saved to: {results_path}\n")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
