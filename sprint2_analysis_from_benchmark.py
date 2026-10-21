#!/usr/bin/env python3
"""
Sprint 2 Validation Analysis from Benchmark Data
Analyzes saved benchmark results to validate the 5 test cases
"""

import json
import glob
from pathlib import Path
from collections import defaultdict

def analyze_test_questions():
    """Extract test question results from benchmark JSON files"""
    
    benchmark_dir = Path("Evaluation/evaluation_results/benchmark")
    
    # Test questions to analyze
    test_patterns = {
        "HR Handbook": "work-from-home",
        "Leave Policy": "types of leave",
        "Employee Directory": "AI Engineering",
        "Incident Log": "INC001",
        "Project Portfolio": "sponsor of Project Alpha",
    }
    
    results = defaultdict(lambda: {
        "questions": [],
        "retrieved_chunks_avg": 0,
        "metrics": defaultdict(list),
    })
    
    # Parse all benchmark files
    for json_file in sorted(benchmark_dir.glob("bench_*.json"))[:120]:
        try:
            with open(json_file) as f:
                data = json.load(f)
            
            question = data.get("question", "").lower()
            category = data.get("category", "")
            
            # Extract metrics
            metrics = {m.get("name"): m.get("value") for m in data.get("metrics", []) if isinstance(m, dict)}
            
            # Match to test patterns
            for test_name, pattern in test_patterns.items():
                if pattern.lower() in question:
                    retrieved_count = len(data.get("retrieved_contexts", []))
                    answer = data.get("answer", "")
                    
                    results[test_name]["questions"].append({
                        "question_id": data.get("question_id", "?"),
                        "question": question[:100],
                        "category": category,
                        "retrieved_chunks": retrieved_count,
                        "answer": answer[:200],
                        "metrics": metrics,
                    })
                    
                    # Track metrics
                    for metric_name, metric_value in metrics.items():
                        if metric_value is not None:
                            results[test_name]["metrics"][metric_name].append(metric_value)
        
        except Exception as e:
            pass
    
    return results


def print_test_analysis():
    """Print detailed analysis for each test"""
    
    results = analyze_test_questions()
    
    print("\n" + "="*80)
    print("SPRINT 2 VALIDATION ANALYSIS FROM BENCHMARK DATA")
    print("="*80)
    
    test_results = {}
    
    # TEST 1: HR Handbook
    print("\n" + "="*80)
    print("TEST 1: HR HANDBOOK")
    print("="*80)
    
    test_name = "HR Handbook"
    if test_name in results and results[test_name]["questions"]:
        qs = results[test_name]["questions"]
        print(f"\nFound {len(qs)} question(s) matching pattern")
        
        for q in qs[:2]:
            print(f"\nQuestion: {q['question']}")
            print(f"  Category: {q['category']}")
            print(f"  Retrieved chunks: {q['retrieved_chunks']}")
            print(f"  Answer: {q['answer']}")
            
            metrics = q["metrics"]
            print(f"  Metrics:")
            for metric, value in metrics.items():
                if value is not None:
                    print(f"    {metric}: {value:.1%}")
        
        # Validation logic
        avg_chunks = sum(q["retrieved_chunks"] for q in qs) / len(qs)
        relevant = sum(1 for q in qs if q["retrieved_chunks"] <= 20)
        
        if relevant >= len(qs) * 0.5:
            test_results["HR Handbook"] = "PASS"
            print(f"\n  Status: PASS (avg {avg_chunks:.0f} chunks, Phase 2 filter effective)")
        else:
            test_results["HR Handbook"] = "FAIL"
            print(f"\n  Status: FAIL (avg {avg_chunks:.0f} chunks, too many)")
    else:
        print("\nNo matching questions found")
        test_results["HR Handbook"] = "NO DATA"
    
    # TEST 2: Leave Policy
    print("\n" + "="*80)
    print("TEST 2: LEAVE POLICY")
    print("="*80)
    
    test_name = "Leave Policy"
    if test_name in results and results[test_name]["questions"]:
        qs = results[test_name]["questions"]
        print(f"\nFound {len(qs)} question(s) matching pattern")
        
        for q in qs[:2]:
            print(f"\nQuestion: {q['question']}")
            print(f"  Category: {q['category']}")
            print(f"  Retrieved chunks: {q['retrieved_chunks']}")
            print(f"  Answer length: {len(q['answer'])} chars")
            
            metrics = q["metrics"]
            print(f"  Metrics:")
            for metric, value in metrics.items():
                if value is not None:
                    print(f"    {metric}: {value:.1%}")
        
        # Validation logic
        avg_chunks = sum(q["retrieved_chunks"] for q in qs) / len(qs)
        recall_values = [m for q in qs for m in q["metrics"].get("context_recall", []) or [q["metrics"].get("context_recall")]]
        avg_recall = sum(recall_values) / len(recall_values) if recall_values else 0
        
        if avg_chunks >= 6 and avg_recall > 0.4:
            test_results["Leave Policy"] = "PASS"
            print(f"\n  Status: PASS (avg {avg_chunks:.0f} chunks, recall {avg_recall:.1%})")
        elif avg_chunks >= 4:
            test_results["Leave Policy"] = "PARTIAL"
            print(f"\n  Status: PARTIAL (avg {avg_chunks:.0f} chunks, recall {avg_recall:.1%})")
        else:
            test_results["Leave Policy"] = "FAIL"
            print(f"\n  Status: FAIL (avg {avg_chunks:.0f} chunks, recall {avg_recall:.1%})")
    else:
        print("\nNo matching questions found")
        test_results["Leave Policy"] = "NO DATA"
    
    # TEST 3: Employee Directory
    print("\n" + "="*80)
    print("TEST 3: EMPLOYEE DIRECTORY LIST")
    print("="*80)
    
    test_name = "Employee Directory"
    if test_name in results and results[test_name]["questions"]:
        qs = results[test_name]["questions"]
        print(f"\nFound {len(qs)} question(s) matching pattern")
        
        for q in qs[:2]:
            print(f"\nQuestion: {q['question']}")
            print(f"  Retrieved chunks: {q['retrieved_chunks']}")
            
            # Count employee IDs in answer
            import re
            emp_ids = re.findall(r"EMP\d{3}", q['answer'])
            print(f"  Employees in answer: {len(set(emp_ids))}")
            print(f"  Answer: {q['answer']}")
            
            metrics = q["metrics"]
            print(f"  Metrics:")
            for metric, value in metrics.items():
                if value is not None:
                    print(f"    {metric}: {value:.1%}")
        
        # Validation logic
        emp_counts = []
        for q in qs:
            import re
            emp_ids = re.findall(r"EMP\d{3}", q['answer'])
            emp_counts.append(len(set(emp_ids)))
        
        avg_employees = sum(emp_counts) / len(emp_counts) if emp_counts else 0
        
        if avg_employees >= 6:
            test_results["Employee Directory"] = "PASS"
            print(f"\n  Status: PASS (avg {avg_employees:.1f} employees retrieved)")
        elif avg_employees >= 4:
            test_results["Employee Directory"] = "PARTIAL"
            print(f"\n  Status: PARTIAL (avg {avg_employees:.1f} employees, target 6+)")
        else:
            test_results["Employee Directory"] = "FAIL"
            print(f"\n  Status: FAIL (avg {avg_employees:.1f} employees, Phase 5 needed)")
    else:
        print("\nNo matching questions found")
        test_results["Employee Directory"] = "NO DATA"
    
    # TEST 4: Incident Log
    print("\n" + "="*80)
    print("TEST 4: INCIDENT LOG")
    print("="*80)
    
    test_name = "Incident Log"
    if test_name in results and results[test_name]["questions"]:
        qs = results[test_name]["questions"]
        print(f"\nFound {len(qs)} question(s) matching pattern")
        
        for q in qs[:2]:
            print(f"\nQuestion: {q['question']}")
            print(f"  Category: {q['category']}")
            print(f"  Retrieved chunks: {q['retrieved_chunks']}")
            print(f"  Answer: {q['answer']}")
            
            # Check if answer has only INC001 or multiple incidents
            import re
            inc_ids = re.findall(r"INC\d{3}", q['answer'])
            print(f"  Incident IDs in answer: {set(inc_ids)}")
            
            metrics = q["metrics"]
            print(f"  Metrics:")
            for metric, value in metrics.items():
                if value is not None:
                    print(f"    {metric}: {value:.1%}")
        
        # Validation logic
        avg_chunks = sum(q["retrieved_chunks"] for q in qs) / len(qs)
        
        if avg_chunks <= 5:
            test_results["Incident Log"] = "PASS"
            print(f"\n  Status: PASS (avg {avg_chunks:.0f} chunks, Phase 4 entity filter working)")
        elif avg_chunks <= 15:
            test_results["Incident Log"] = "PARTIAL"
            print(f"\n  Status: PARTIAL (avg {avg_chunks:.0f} chunks, some noise)")
        else:
            test_results["Incident Log"] = "FAIL"
            print(f"\n  Status: FAIL (avg {avg_chunks:.0f} chunks, Phase 4 not working)")
    else:
        print("\nNo matching questions found")
        test_results["Incident Log"] = "NO DATA"
    
    # TEST 5: Project Portfolio
    print("\n" + "="*80)
    print("TEST 5: PROJECT PORTFOLIO ENTITY GROUNDING")
    print("="*80)
    
    test_name = "Project Portfolio"
    if test_name in results and results[test_name]["questions"]:
        qs = results[test_name]["questions"]
        print(f"\nFound {len(qs)} question(s) matching pattern")
        
        for q in qs[:3]:
            print(f"\nQuestion: {q['question']}")
            print(f"  Retrieved chunks: {q['retrieved_chunks']}")
            print(f"  Answer: {q['answer']}")
            
            # Check if answer has bare ID or resolved name
            has_emp_id = "EMP" in q['answer']
            has_aarav = "aarav" in q['answer'].lower() or "Aarav" in q['answer']
            
            print(f"  Has EMP ID: {has_emp_id}, Has Name: {has_aarav}")
            
            metrics = q["metrics"]
            print(f"  Metrics:")
            for metric, value in metrics.items():
                if value is not None:
                    print(f"    {metric}: {value:.1%}")
        
        # Validation logic
        name_resolved = sum(1 for q in qs if "aarav" in q['answer'].lower() or "Aarav" in q['answer'])
        
        if name_resolved >= len(qs) * 0.7:
            test_results["Project Portfolio"] = "PASS"
            print(f"\n  Status: PASS ({name_resolved}/{len(qs)} answers have name, not bare ID)")
        elif name_resolved >= len(qs) * 0.3:
            test_results["Project Portfolio"] = "PARTIAL"
            print(f"\n  Status: PARTIAL ({name_resolved}/{len(qs)} resolved, Sprint 1 fixes incomplete)")
        else:
            test_results["Project Portfolio"] = "FAIL"
            print(f"\n  Status: FAIL (bare IDs only, entity grounding not working)")
    else:
        print("\nNo matching questions found")
        test_results["Project Portfolio"] = "NO DATA"
    
    # Summary table
    print("\n" + "="*80)
    print("SPRINT 2 VALIDATION SUMMARY")
    print("="*80)
    
    print("\n| Test | Result |")
    print("|------|--------|")
    for test_name in ["HR Handbook", "Leave Policy", "Employee Directory", "Incident Log", "Project Portfolio"]:
        result = test_results.get(test_name, "UNKNOWN")
        print(f"| {test_name:20} | {result:7} |")
    
    passed = sum(1 for r in test_results.values() if r in ["PASS", "PARTIAL"])
    print(f"\nResult: {passed}/{len(test_results)} tests passed or partial")
    
    return test_results


if __name__ == "__main__":
    test_results = print_test_analysis()
