"""
SPRINT 4 — COMPREHENSIVE LATENCY PROFILING

This script profiles all stages of the retrieval pipeline for 6 test queries.
It captures precise timing for every major operation to identify bottlenecks.

Usage:
    python sprint4_profiling.py > sprint4_profile_results.txt 2>&1

Output:
    - Per-query stage breakdown (ms)
    - Before/After comparison framework
    - Bottleneck identification
    - Recommendation for optimization
"""

import json
import time
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from backend.services.agent_service import run_agentic_rag
from backend.services.evaluation_timing import collect_stage_timings, current_timings


# Test queries covering different retrieval paths
TEST_QUERIES = [
    {
        "name": "Leave Policy",
        "query": "What is the leave policy?",
        "description": "Semantic knowledge-base question",
    },
    {
        "name": "Employee Lookup (EMP001)",
        "query": "Who is employee EMP001?",
        "description": "Explicit entity ID lookup",
    },
    {
        "name": "List Query (AI Engineering)",
        "query": "Which employees belong to AI Engineering?",
        "description": "LIST query - should retrieve all matching employees",
    },
    {
        "name": "Project Team",
        "query": "Who works on Project Orion?",
        "description": "Project membership query",
    },
    {
        "name": "Incident Lookup (INC001)",
        "query": "What happened in INC001?",
        "description": "Incident detail with metadata filtering",
    },
    {
        "name": "Normal Semantic",
        "query": "What are the main responsibilities of a project manager?",
        "description": "General semantic knowledge-base question",
    },
]


def format_table(data: list[dict], columns: list[str]) -> str:
    """Format a list of dicts as a markdown table."""
    if not data:
        return ""
    
    # Calculate column widths
    widths = {col: len(col) for col in columns}
    for row in data:
        for col in columns:
            widths[col] = max(widths[col], len(str(row.get(col, ""))))
    
    # Build table
    lines = []
    
    # Header
    header = " | ".join(f"{col:{widths[col]}}" for col in columns)
    lines.append(header)
    lines.append("-|-".join("-" * widths[col] for col in columns))
    
    # Rows
    for row in data:
        row_str = " | ".join(f"{str(row.get(col, '')):{widths[col]}}" for col in columns)
        lines.append(row_str)
    
    return "\n".join(lines)


def profile_query(query_info: dict) -> dict:
    """Profile a single query through the complete pipeline."""
    print(f"\n{'='*80}")
    print(f"PROFILING: {query_info['name']}")
    print(f"Query: {query_info['query']}")
    print(f"Description: {query_info['description']}")
    print(f"{'='*80}\n")
    
    query = query_info["query"]
    
    # Measure the complete request
    request_start = time.perf_counter()
    
    with collect_stage_timings() as timings:
        try:
            result = run_agentic_rag(
                question=query,
                workspace="enterprise",
            )
            request_end = time.perf_counter()
            
            # Get all measured stages
            measured_timings = current_timings()
            
            # Extract key metrics
            retrieval_time = measured_timings.get("retrieval_time", 0)
            generation_time = measured_timings.get("generation_time", 0)
            total_measured = sum(measured_timings.values())
            total_elapsed = (request_end - request_start) * 1000
            
            # Print detailed breakdown
            print("TIMING BREAKDOWN (milliseconds):")
            print("-" * 60)
            
            # Stage hierarchy
            stage_data = []
            for stage, ms in sorted(measured_timings.items()):
                stage_data.append({
                    "Stage": stage,
                    "Duration (ms)": f"{ms:.1f}",
                })
            
            print(format_table(stage_data, ["Stage", "Duration (ms)"]))
            
            print(f"\n{'='*60}")
            print(f"Total Measured (sum of stages): {total_measured:.1f} ms")
            print(f"Total Elapsed (wall-clock): {total_elapsed:.1f} ms")
            print(f"Retrieval Time: {retrieval_time:.1f} ms")
            print(f"Generation Time: {generation_time:.1f} ms")
            print(f"{'='*60}\n")
            
            # Answer summary
            print(f"Answer length: {len(result.get('answer', ''))} chars")
            print(f"Citations: {len(result.get('citations', []))}")
            print(f"Response status: {result.get('agent_action', 'unknown')}\n")
            
            return {
                "query": query,
                "name": query_info["name"],
                "total_elapsed_ms": total_elapsed,
                "retrieval_time_ms": retrieval_time,
                "generation_time_ms": generation_time,
                "timings": measured_timings,
                "answer_length": len(result.get('answer', '')),
                "citations_count": len(result.get('citations', [])),
                "success": True,
            }
            
        except Exception as e:
            print(f"ERROR: {e}\n")
            return {
                "query": query,
                "name": query_info["name"],
                "error": str(e),
                "success": False,
            }


def main():
    print("\n")
    print("╔" + "="*78 + "╗")
    print("║" + " "*78 + "║")
    print("║" + "SPRINT 4 — COMPREHENSIVE LATENCY PROFILING".center(78) + "║")
    print("║" + " "*78 + "║")
    print("╚" + "="*78 + "╝\n")
    
    print("This profiling script measures all stages of the retrieval pipeline.")
    print("Target: Identify bottlenecks causing 2-3 minute latency.\n")
    
    # Profile each query
    results = []
    for query_info in TEST_QUERIES:
        result = profile_query(query_info)
        results.append(result)
    
    # Summary report
    print("\n")
    print("╔" + "="*78 + "╗")
    print("║" + "SUMMARY REPORT".center(78) + "║")
    print("╚" + "="*78 + "╝\n")
    
    # Success/failure summary
    successful = [r for r in results if r.get("success")]
    failed = [r for r in results if not r.get("success")]
    
    print(f"Successful queries: {len(successful)}/{len(results)}\n")
    
    if successful:
        print("Query Performance Summary:")
        print("-" * 80)
        
        summary_data = []
        for r in successful:
            summary_data.append({
                "Query": r["name"],
                "Total (ms)": f"{r['total_elapsed_ms']:.1f}",
                "Retrieval (ms)": f"{r['retrieval_time_ms']:.1f}",
                "Generation (ms)": f"{r['generation_time_ms']:.1f}",
                "Answer Length": r["answer_length"],
                "Citations": r["citations_count"],
            })
        
        print(format_table(summary_data, [
            "Query", "Total (ms)", "Retrieval (ms)", "Generation (ms)", 
            "Answer Length", "Citations"
        ]))
        
        print("\n" + "="*80)
        
        # Find bottlenecks
        print("\nBOTTLENECK ANALYSIS:\n")
        
        total_times = [r["total_elapsed_ms"] for r in successful]
        slowest = max(successful, key=lambda r: r["total_elapsed_ms"])
        fastest = min(successful, key=lambda r: r["total_elapsed_ms"])
        
        print(f"Slowest query: {slowest['name']} ({slowest['total_elapsed_ms']:.1f} ms)")
        print(f"Fastest query: {fastest['name']} ({fastest['total_elapsed_ms']:.1f} ms)")
        print(f"Average: {sum(total_times)/len(total_times):.1f} ms\n")
        
        # Stage analysis across all queries
        print("STAGE ANALYSIS (aggregated across all queries):")
        print("-" * 80)
        
        all_stages = {}
        for r in successful:
            for stage, ms in r["timings"].items():
                if stage not in all_stages:
                    all_stages[stage] = []
                all_stages[stage].append(ms)
        
        stage_stats = []
        for stage in sorted(all_stages.keys()):
            times = all_stages[stage]
            stage_stats.append({
                "Stage": stage,
                "Avg (ms)": f"{sum(times)/len(times):.1f}",
                "Min (ms)": f"{min(times):.1f}",
                "Max (ms)": f"{max(times):.1f}",
                "Count": len(times),
            })
        
        print(format_table(stage_stats, ["Stage", "Avg (ms)", "Min (ms)", "Max (ms)", "Count"]))
        
        print("\n" + "="*80)
        print("\nKEY FINDINGS:\n")
        
        # Identify slow stages
        stage_averages = {
            stage: sum(all_stages[stage]) / len(all_stages[stage])
            for stage in all_stages
        }
        
        sorted_stages = sorted(stage_averages.items(), key=lambda x: x[1], reverse=True)
        
        print("Slowest stages (by average):")
        for i, (stage, avg) in enumerate(sorted_stages[:5], 1):
            pct = (avg / sum(stage_averages.values())) * 100
            print(f"  {i}. {stage}: {avg:.1f} ms ({pct:.1f}% of total stage time)")
        
        print("\n" + "="*80)
        print("\nRECOMMENDATIONS:\n")
        
        # Check if retrieval or generation is the bottleneck
        avg_retrieval = sum(r["retrieval_time_ms"] for r in successful) / len(successful)
        avg_generation = sum(r["generation_time_ms"] for r in successful) / len(successful)
        
        print(f"Average Retrieval Time: {avg_retrieval:.1f} ms")
        print(f"Average Generation Time: {avg_generation:.1f} ms")
        print(f"Retrieval/Total Ratio: {avg_retrieval/(avg_retrieval+avg_generation)*100:.1f}%")
        print(f"Generation/Total Ratio: {avg_generation/(avg_retrieval+avg_generation)*100:.1f}%\n")
        
        if avg_generation > avg_retrieval * 2:
            print("⚠️  FINDING: Generation (LLM) is the dominant bottleneck.")
            print("   → Retrieval is NOT the primary cause of latency.")
            print("   → Optimization should focus on LLM performance (model/params/etc)")
        elif avg_retrieval > avg_generation * 2:
            print("⚠️  FINDING: Retrieval is the dominant bottleneck.")
            print("   → Optimization opportunities in retrieval pipeline.")
            print("   → Slowest stages (above) should be targeted.")
        else:
            print("⚠️  FINDING: Retrieval and Generation contribute equally.")
            print("   → Both pipelines need optimization.")
        
        # Write JSON results for before/after comparison
        with open("sprint4_profile_baseline.json", "w") as f:
            json.dump({
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "results": successful,
                "summary": {
                    "avg_total_ms": sum(total_times) / len(total_times),
                    "avg_retrieval_ms": avg_retrieval,
                    "avg_generation_ms": avg_generation,
                    "slowest_query": slowest["name"],
                    "slowest_total_ms": slowest["total_elapsed_ms"],
                },
            }, f, indent=2)
        
        print(f"\n✓ Baseline results saved to: sprint4_profile_baseline.json")
    
    if failed:
        print(f"\n⚠️  {len(failed)} queries failed:")
        for r in failed:
            print(f"  - {r['name']}: {r['error']}")
    
    print("\n")


if __name__ == "__main__":
    main()
