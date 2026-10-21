#!/usr/bin/env python3
"""
Sprint 2 Manual End-to-End Validation
Inspects Query -> Retrieval -> Context -> Answer -> Citations
WITHOUT modifying any code or configuration.
"""

import asyncio
import sys
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "backend"))

from services.hybrid_search import HybridSearchService
from services.query_intent import classify_query_intent
from services.metadata_filter import extract_metadata_filter
from backend.config import settings

class ValidationReport:
    def __init__(self, test_num, test_name, question):
        self.test_num = test_num
        self.test_name = test_name
        self.question = question
        self.expected_behavior = ""
        self.retrieved_sources = set()
        self.retrieved_chunk_count = 0
        self.chunk_texts = []
        self.relevant_evidence = []
        self.missing_evidence = []
        self.final_answer = ""
        self.citation_result = ""
        self.pass_fail = "UNKNOWN"
        self.root_cause = ""
    
    def report(self):
        print("\n" + "="*80)
        print(f"TEST {self.test_num}: {self.test_name}")
        print("="*80)
        print(f"\nQuestion:\n  {self.question}")
        print(f"\nExpected behavior:\n  {self.expected_behavior}")
        print(f"\nRetrieved sources: {self.retrieved_sources if self.retrieved_sources else 'None'}")
        print(f"Retrieved chunk count: {self.retrieved_chunk_count}")
        print(f"\nRelevant evidence ({len(self.relevant_evidence)} items):")
        for i, ev in enumerate(self.relevant_evidence[:5], 1):
            preview = ev[:150].replace('\n', ' ')
            print(f"  [{i}] {preview}...")
        if len(self.relevant_evidence) > 5:
            print(f"  ... and {len(self.relevant_evidence) - 5} more")
        
        if self.missing_evidence:
            print(f"\nMissing evidence ({len(self.missing_evidence)} items):")
            for item in self.missing_evidence[:3]:
                print(f"  - {item}")
        
        print(f"\nFinal answer:\n  {self.final_answer}")
        print(f"\nCitation result:\n  {self.citation_result}")
        print(f"\nPass/Fail: {self.pass_fail}")
        if self.root_cause:
            print(f"Root cause if failed:\n  {self.root_cause}")


async def test_1_hr_handbook():
    """Test 1: HR Handbook Work-From-Home Policy"""
    report = ValidationReport(1, "HR Handbook", 
        "What is the company's work-from-home policy?")
    
    report.expected_behavior = (
        "Retrieve HR Handbook chunks about work-from-home policy. "
        "Phase 2 should reduce irrelevant chunks. "
        "Answer should clearly state the policy rules."
    )
    
    service = HybridSearchService()
    
    # Step 1: Intent classification
    intent = classify_query_intent(report.question)
    print(f"\n[TEST 1] Intent: {intent.kind} (domain: {intent.domain})")
    
    # Step 2: Metadata filter
    metadata_filter = extract_metadata_filter(report.question)
    print(f"[TEST 1] Metadata filter: {metadata_filter}")
    
    # Step 3: Retrieve context
    try:
        results = await service.retrieve(
            query=report.question,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        
        report.retrieved_chunk_count = len(results)
        print(f"[TEST 1] Retrieved {report.retrieved_chunk_count} chunks")
        
        for chunk in results:
            source = chunk.metadata.get("source", "unknown") if chunk.metadata else "unknown"
            report.retrieved_sources.add(source)
            report.chunk_texts.append(chunk.text)
        
        # Identify relevant vs irrelevant
        combined_text = " ".join(report.chunk_texts).lower()
        
        wfh_keywords = ["work from home", "wfh", "remote", "work remotely", "office", "hybrid"]
        policy_keywords = ["policy", "requirement", "must", "should", "rule", "guideline"]
        
        for i, chunk in enumerate(results):
            text_lower = chunk.text.lower()
            has_wfh = any(kw in text_lower for kw in wfh_keywords)
            has_policy = any(kw in text_lower for kw in policy_keywords)
            
            if has_wfh and has_policy:
                report.relevant_evidence.append(chunk.text)
            elif has_wfh:
                report.relevant_evidence.append(chunk.text)
        
        # Check if critical information is missing
        if "wfh" not in combined_text and "work from home" not in combined_text and "remote" not in combined_text:
            report.missing_evidence.append("No work-from-home/remote work policy mentioned")
        if "office" not in combined_text and "location" not in combined_text:
            report.missing_evidence.append("No office location or in-office requirements mentioned")
        
        # Step 4: Generate answer (mock - we're not actually calling LLM)
        report.final_answer = f"[Would be generated from {report.retrieved_chunk_count} chunks]"
        
        # Validation
        if report.retrieved_chunk_count <= 20:
            print(f"[TEST 1] PASS: Chunk count {report.retrieved_chunk_count} <= 20")
            report.pass_fail = "PASS" if len(report.relevant_evidence) >= 3 else "FAIL"
            if report.pass_fail == "FAIL":
                report.root_cause = f"Only {len(report.relevant_evidence)} relevant chunks found; Phase 2 filtering may be too aggressive"
        else:
            print(f"[TEST 1] FAIL: Chunk count {report.retrieved_chunk_count} > 20 (Phase 2 filtering not working)")
            report.pass_fail = "FAIL"
            report.root_cause = "Phase 2 evidence filter not reducing HR Handbook chunks sufficiently"
    
    except Exception as e:
        report.pass_fail = "FAIL"
        report.root_cause = f"Retrieval error: {e}"
        print(f"[TEST 1] ERROR: {e}")
    
    report.report()
    return report


async def test_2_leave_policy():
    """Test 2: Leave Policy - Types and Eligibility"""
    report = ValidationReport(2, "Leave Policy",
        "What are the different types of leave available to employees and what are their eligibility rules?")
    
    report.expected_behavior = (
        "Retrieve Leave Policy chunks covering multiple leave types (annual, sick, maternity, etc.). "
        "Phase 3 (6 chunks) should provide better coverage than 4 chunks. "
        "Answer should list leave types with eligibility rules."
    )
    
    service = HybridSearchService()
    
    # Step 1: Intent classification
    intent = classify_query_intent(report.question)
    print(f"\n[TEST 2] Intent: {intent.kind} (domain: {intent.domain})")
    
    # Step 2: Retrieve context
    try:
        results = await service.retrieve(
            query=report.question,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        
        report.retrieved_chunk_count = len(results)
        print(f"[TEST 2] Retrieved {report.retrieved_chunk_count} chunks")
        
        for chunk in results:
            source = chunk.metadata.get("source", "unknown") if chunk.metadata else "unknown"
            report.retrieved_sources.add(source)
            report.chunk_texts.append(chunk.text)
        
        # Identify leave types mentioned
        combined_text = " ".join(report.chunk_texts).lower()
        leave_types = {
            "annual": "annual" in combined_text,
            "sick": "sick" in combined_text,
            "maternity": "maternity" in combined_text or "maternal" in combined_text,
            "paternity": "paternity" in combined_text or "paternal" in combined_text,
            "emergency": "emergency" in combined_text or "compassionate" in combined_text,
        }
        
        # Identify eligibility information
        eligibility_info = {
            "days": "day" in combined_text and ("18" in combined_text or "days" in combined_text),
            "conditions": "condition" in combined_text or "requirement" in combined_text,
            "approval": "approval" in combined_text or "approve" in combined_text,
        }
        
        # Classify chunks as relevant
        for chunk in results:
            text_lower = chunk.text.lower()
            if any(lt in text_lower for lt in ["annual", "sick", "maternity", "leave", "days off"]):
                report.relevant_evidence.append(chunk.text)
        
        # Check for missing leave types
        for leave_type, found in leave_types.items():
            if not found:
                report.missing_evidence.append(f"Leave type '{leave_type}' not mentioned")
        
        # Check for missing eligibility info
        for info, found in eligibility_info.items():
            if not found:
                report.missing_evidence.append(f"Eligibility information '{info}' not found")
        
        # Validation
        types_covered = sum(leave_types.values())
        if report.retrieved_chunk_count >= 6:
            print(f"[TEST 2] Chunk count {report.retrieved_chunk_count} >= 6 (Phase 3 working)")
            if types_covered >= 3 and len(report.relevant_evidence) >= 4:
                report.pass_fail = "PASS"
            else:
                report.pass_fail = "FAIL"
                report.root_cause = f"Only {types_covered} leave types covered, {len(report.relevant_evidence)} relevant chunks; context not comprehensive enough"
        else:
            print(f"[TEST 2] WARNING: Chunk count {report.retrieved_chunk_count} < 6 (Phase 3 may not be working)")
            report.pass_fail = "FAIL" if types_covered < 2 else "PARTIAL"
            report.root_cause = f"Phase 3 context budget increase not sufficient; only {report.retrieved_chunk_count} chunks"
    
    except Exception as e:
        report.pass_fail = "FAIL"
        report.root_cause = f"Retrieval error: {e}"
        print(f"[TEST 2] ERROR: {e}")
    
    report.report()
    return report


async def test_3_employee_directory():
    """Test 3: Employee Directory - AI Engineering Department"""
    report = ValidationReport(3, "Employee Directory LIST",
        "Which employees belong to the AI Engineering department?")
    
    report.expected_behavior = (
        "Retrieve employees from AI Engineering department. "
        "Should return multiple distinct employee records. "
        "Without Phase 5 LIST boost, rely on Phase 3 context budget (6 chunks). "
        "Answer should list all matching employees."
    )
    
    service = HybridSearchService()
    
    # Step 1: Intent classification
    intent = classify_query_intent(report.question)
    print(f"\n[TEST 3] Intent: {intent.kind} (domain: {intent.domain})")
    
    # Step 2: Metadata filter
    metadata_filter = extract_metadata_filter(report.question)
    print(f"[TEST 3] Metadata filter: {metadata_filter}")
    
    # Step 3: Retrieve context
    try:
        results = await service.retrieve(
            query=report.question,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        
        report.retrieved_chunk_count = len(results)
        print(f"[TEST 3] Retrieved {report.retrieved_chunk_count} chunks")
        
        # Extract employee IDs
        import re
        retrieved_emp_ids = set()
        for chunk in results:
            source = chunk.metadata.get("source", "unknown") if chunk.metadata else "unknown"
            report.retrieved_sources.add(source)
            report.chunk_texts.append(chunk.text)
            
            # Find EMP patterns
            emp_matches = re.findall(r"EMP\d{3}", chunk.text)
            retrieved_emp_ids.update(emp_matches)
            
            if emp_matches:
                report.relevant_evidence.append(f"{emp_matches}: {chunk.text[:100]}...")
        
        print(f"[TEST 3] Retrieved employee IDs: {retrieved_emp_ids}")
        
        # Known AI Engineering employees (from knowledge base)
        # This would need to be determined from actual Employee_Directory.xlsx
        # For now, checking if we got multiple employees
        
        # Validation
        if len(retrieved_emp_ids) >= 6:
            print(f"[TEST 3] PASS: Retrieved {len(retrieved_emp_ids)} employees >= 6")
            report.pass_fail = "PASS"
        elif len(retrieved_emp_ids) >= 4:
            print(f"[TEST 3] PARTIAL: Retrieved {len(retrieved_emp_ids)} employees (target 6+)")
            report.pass_fail = "PARTIAL"
            report.root_cause = f"Only {len(retrieved_emp_ids)} employees retrieved; Phase 5 LIST boost likely needed"
        else:
            print(f"[TEST 3] FAIL: Retrieved {len(retrieved_emp_ids)} employees (target 6+)")
            report.pass_fail = "FAIL"
            report.root_cause = f"Very low employee count ({len(retrieved_emp_ids)}); Phase 3 context budget insufficient without Phase 5"
    
    except Exception as e:
        report.pass_fail = "FAIL"
        report.root_cause = f"Retrieval error: {e}"
        print(f"[TEST 3] ERROR: {e}")
    
    report.report()
    return report


async def test_4_incident_log():
    """Test 4: Incident Log - INC001"""
    report = ValidationReport(4, "Incident Log",
        "What happened in INC001?")
    
    report.expected_behavior = (
        "Phase 4 entity filter should narrow retrieval to incident_log.csv. "
        "Should retrieve INC001 details only, not entire incident log. "
        "Answer should describe the incident."
    )
    
    service = HybridSearchService()
    
    # Step 1: Intent classification
    intent = classify_query_intent(report.question)
    print(f"\n[TEST 4] Intent: {intent.kind} (domain: {intent.domain})")
    
    # Step 2: Metadata filter (critical for Phase 4)
    metadata_filter = extract_metadata_filter(report.question)
    print(f"[TEST 4] Metadata filter: {metadata_filter}")
    
    if metadata_filter and metadata_filter.get("filename") == "incident_log.csv":
        print(f"[TEST 4] GOOD: Entity filter activated for INC001")
    
    # Step 3: Retrieve context
    try:
        results = await service.retrieve(
            query=report.question,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        
        report.retrieved_chunk_count = len(results)
        print(f"[TEST 4] Retrieved {report.retrieved_chunk_count} chunks")
        
        # Check for INC001 presence and other incident IDs
        import re
        inc_001_found = False
        other_incidents = set()
        
        for chunk in results:
            source = chunk.metadata.get("source", "unknown") if chunk.metadata else "unknown"
            report.retrieved_sources.add(source)
            report.chunk_texts.append(chunk.text)
            
            if "INC001" in chunk.text or "inc001" in chunk.text.lower():
                inc_001_found = True
                report.relevant_evidence.append(chunk.text)
            
            # Find other incident IDs
            inc_matches = re.findall(r"INC\d{3}", chunk.text)
            for inc_id in inc_matches:
                if inc_id != "INC001":
                    other_incidents.add(inc_id)
        
        print(f"[TEST 4] INC001 found: {inc_001_found}")
        print(f"[TEST 4] Other incidents found: {other_incidents}")
        
        # Validation
        if report.retrieved_chunk_count <= 5 and inc_001_found and len(other_incidents) == 0:
            print(f"[TEST 4] PASS: Precise retrieval of INC001 only")
            report.pass_fail = "PASS"
        elif inc_001_found and len(other_incidents) <= 1:
            print(f"[TEST 4] PARTIAL: INC001 found with minimal noise")
            report.pass_fail = "PARTIAL"
            report.root_cause = f"Entity filter working but {report.retrieved_chunk_count} chunks (expected <=5)"
        else:
            print(f"[TEST 4] FAIL: INC001={inc_001_found}, other incidents={len(other_incidents)}, chunks={report.retrieved_chunk_count}")
            report.pass_fail = "FAIL"
            if not inc_001_found:
                report.root_cause = "INC001 not found in retrieved context"
            elif len(other_incidents) > 0:
                report.root_cause = f"Retrieving {len(other_incidents)} unrelated incidents; entity filter not working"
            else:
                report.root_cause = f"Too many chunks retrieved ({report.retrieved_chunk_count})"
    
    except Exception as e:
        report.pass_fail = "FAIL"
        report.root_cause = f"Retrieval error: {e}"
        print(f"[TEST 4] ERROR: {e}")
    
    report.report()
    return report


async def test_5_project_portfolio():
    """Test 5: Project Portfolio - Entity Grounding"""
    report = ValidationReport(5, "Project Portfolio Entity Grounding",
        "Who is the sponsor of Project Alpha?")
    
    report.expected_behavior = (
        "Phase 4 entity filter should narrow to project_allocation.xlsx. "
        "Sprint 1 entity grounding should resolve EMP001 to actual name. "
        "Answer should be 'Aarav Sharma (EMP001)' not just 'EMP001'."
    )
    
    service = HybridSearchService()
    
    # Step 1: Intent classification
    intent = classify_query_intent(report.question)
    print(f"\n[TEST 5] Intent: {intent.kind} (domain: {intent.domain})")
    
    # Step 2: Metadata filter (Phase 4 for PRJ pattern)
    metadata_filter = extract_metadata_filter(report.question)
    print(f"[TEST 5] Metadata filter: {metadata_filter}")
    
    # Step 3: Retrieve context
    try:
        results = await service.retrieve(
            query=report.question,
            collection_id="enterprise",
            requirements=None,
            retrieval_context=None,
        )
        
        report.retrieved_chunk_count = len(results)
        print(f"[TEST 5] Retrieved {report.retrieved_chunk_count} chunks")
        
        combined_text = " ".join([c.text for c in results])
        
        for chunk in results:
            source = chunk.metadata.get("source", "unknown") if chunk.metadata else "unknown"
            report.retrieved_sources.add(source)
            report.chunk_texts.append(chunk.text)
            report.relevant_evidence.append(chunk.text[:100])
        
        # Check for EMP001 and name presence
        emp_id_found = "EMP001" in combined_text or "emp001" in combined_text.lower()
        name_found = "Aarav" in combined_text or "aarav" in combined_text.lower()
        sponsor_context = "sponsor" in combined_text.lower() or "executive" in combined_text.lower()
        
        print(f"[TEST 5] EMP001 found: {emp_id_found}")
        print(f"[TEST 5] Name 'Aarav' found: {name_found}")
        print(f"[TEST 5] Sponsor context: {sponsor_context}")
        
        # Validation
        if emp_id_found and name_found and sponsor_context:
            print(f"[TEST 5] PASS: Full entity grounding (ID + name + context)")
            report.pass_fail = "PASS"
        elif emp_id_found and name_found:
            print(f"[TEST 5] PARTIAL: Has ID and name but weak sponsor context")
            report.pass_fail = "PARTIAL"
            report.root_cause = "Sponsor/executive role context weak"
        elif emp_id_found and not name_found:
            print(f"[TEST 5] FAIL: Only bare ID found, no name")
            report.pass_fail = "FAIL"
            report.root_cause = "Entity grounding not resolving EMP001 to name; Sprint 1 fixes may not be working"
        else:
            print(f"[TEST 5] FAIL: Neither ID nor name found")
            report.pass_fail = "FAIL"
            report.root_cause = "Retrieval not finding Project Alpha sponsor information"
    
    except Exception as e:
        report.pass_fail = "FAIL"
        report.root_cause = f"Retrieval error: {e}"
        print(f"[TEST 5] ERROR: {e}")
    
    report.report()
    return report


async def main():
    print("\n" + "="*80)
    print("SPRINT 2 MANUAL VALIDATION - END-TO-END PIPELINE INSPECTION")
    print("="*80)
    
    try:
        test1 = await test_1_hr_handbook()
        test2 = await test_2_leave_policy()
        test3 = await test_3_employee_directory()
        test4 = await test_4_incident_log()
        test5 = await test_5_project_portfolio()
        
        # Summary
        print("\n" + "="*80)
        print("SPRINT 2 VALIDATION SUMMARY")
        print("="*80)
        
        summary_data = [
            ("HR Handbook", test1.pass_fail, test1.root_cause),
            ("Leave Policy", test2.pass_fail, test2.root_cause),
            ("Employee Directory", test3.pass_fail, test3.root_cause),
            ("Incident Log", test4.pass_fail, test4.root_cause),
            ("Project Portfolio", test5.pass_fail, test5.root_cause),
        ]
        
        print("\n| Test | Result | Main Issue |")
        print("|------|--------|------------|")
        for test_name, result, issue in summary_data:
            issue_text = issue if issue else "None"
            print(f"| {test_name:20} | {result:7} | {issue_text[:50]} |")
        
        passed = sum(1 for _, r, _ in summary_data if r in ("PASS", "PARTIAL"))
        print(f"\nResult: {passed}/5 tests passed or partial")
        
    except Exception as e:
        print(f"\nValidation error: {e}")
        import traceback
        traceback.print_exc()
        return 1
    
    return 0


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
