#!/usr/bin/env python3
"""
Sprint 2 Retrieval Gap Diagnostic Script

Scans benchmark results and identifies:
- Low context recall questions
- Low context precision questions
- Refusal answers
- Zero-metric questions
- Project Portfolio issues
- Per-category performance

Read-only analysis of benchmark data.
"""

import json
import os
from pathlib import Path
from collections import defaultdict
from statistics import mean, stdev
from datetime import datetime


def load_benchmark_results(benchmark_dir):
    """
    Recursively scan benchmark_dir for *.json files.
    Load each as JSON (single object or list).
    Return flat list of result objects.
    """
    results = []
    benchmark_path = Path(benchmark_dir)
    
    if not benchmark_path.exists():
        print(f"Warning: Benchmark directory does not exist: {benchmark_dir}")
        return results
    
    for json_file in benchmark_path.rglob("*.json"):
        try:
            with open(json_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            
            # Handle both single object and list of objects
            if isinstance(data, list):
                results.extend(data)
            elif isinstance(data, dict):
                results.append(data)
        except json.JSONDecodeError as e:
            print(f"Warning: Failed to parse JSON {json_file}: {e}")
        except Exception as e:
            print(f"Warning: Error reading {json_file}: {e}")
    
    return results


def is_refusal(answer):
    """
    Detect refusal patterns in answer text.
    Case-insensitive check for common refusal phrases.
    """
    if not answer:
        return True
    
    answer_lower = str(answer).lower()
    refusal_patterns = [
        "i don't",
        "i dont",
        "cannot",
        "unable",
        "couldn't find",
        "could not find",
        "no information",
        "not found",
    ]
    
    for pattern in refusal_patterns:
        if pattern in answer_lower:
            return True
    
    return False


def compute_per_category_stats(results):
    """
    Group results by category and compute averages for each metric.
    Metrics can be a dict or a list of metric objects with 'name' and 'value' fields.
    """
    category_data = defaultdict(lambda: {
        "count": 0,
        "context_recall": [],
        "context_precision": [],
        "answer_relevancy": [],
        "citation_correctness": [],
    })
    
    for result in results:
        category = result.get("category", "Unknown")
        metrics = result.get("metrics", {})
        
        category_data[category]["count"] += 1
        
        # Handle metrics as list of objects (new format)
        if isinstance(metrics, list):
            metric_dict = {m.get("name"): m.get("value") for m in metrics if isinstance(m, dict)}
        else:
            metric_dict = metrics
        
        if metric_dict.get("context_recall") is not None:
            category_data[category]["context_recall"].append(metric_dict["context_recall"])
        if metric_dict.get("context_precision") is not None:
            category_data[category]["context_precision"].append(metric_dict["context_precision"])
        if metric_dict.get("answer_relevancy") is not None:
            category_data[category]["answer_relevancy"].append(metric_dict["answer_relevancy"])
        if metric_dict.get("citation_correctness") is not None:
            category_data[category]["citation_correctness"].append(metric_dict["citation_correctness"])
    
    # Compute averages
    category_stats = {}
    for category, data in category_data.items():
        category_stats[category] = {
            "count": data["count"],
            "avg_context_recall": mean(data["context_recall"]) if data["context_recall"] else None,
            "avg_context_precision": mean(data["context_precision"]) if data["context_precision"] else None,
            "avg_answer_relevancy": mean(data["answer_relevancy"]) if data["answer_relevancy"] else None,
            "avg_citation_correctness": mean(data["citation_correctness"]) if data["citation_correctness"] else None,
        }
    
    return category_stats


def format_metric_row(row_data):
    """Format a row of metric data for table output."""
    def fmt_metric(val):
        return f"{val:.1%}" if val is not None else "N/A"
    
    return {
        "metric": row_data.get("metric", ""),
        "context_recall": fmt_metric(row_data.get("context_recall")),
        "context_precision": fmt_metric(row_data.get("context_precision")),
        "answer_relevancy": fmt_metric(row_data.get("answer_relevancy")),
        "citation_correctness": fmt_metric(row_data.get("citation_correctness")),
    }


def generate_report(results, output_file):
    """
    Generate comprehensive retrieval gap analysis report.
    """
    
    def get_metric_value(metric_field, result):
        """Extract a metric value from result, handling list or dict metrics format."""
        metrics = result.get("metrics", {})
        if isinstance(metrics, list):
            for m in metrics:
                if isinstance(m, dict) and m.get("name") == metric_field:
                    return m.get("value")
            return None
        else:
            return metrics.get(metric_field)
    
    # Compute statistics
    category_stats = compute_per_category_stats(results)
    
    # Identify low-scoring questions
    low_recall = sorted(
        [r for r in results if get_metric_value("context_recall", r) is not None],
        key=lambda x: get_metric_value("context_recall", x) or 1.0
    )[:20]
    
    low_precision = sorted(
        [r for r in results if get_metric_value("context_precision", r) is not None],
        key=lambda x: get_metric_value("context_precision", x) or 1.0
    )[:20]
    
    refusal_answers = [r for r in results if is_refusal(r.get("answer"))]
    
    zero_metric_questions = [
        r for r in results
        if any(
            get_metric_value(metric, r) == 0.0
            for metric in ["context_recall", "context_precision", "answer_relevancy", "citation_correctness"]
        )
    ]
    
    project_portfolio = sorted(
        [r for r in results if r.get("category") == "Project Portfolio"],
        key=lambda x: get_metric_value("answer_relevancy", x) or 1.0
    )
    
    # Build markdown report
    report = []
    report.append("# Sprint 2 Retrieval Gap Analysis")
    report.append("")
    report.append(f"*Report generated: {datetime.now().isoformat()}*")
    report.append("")
    
    # Summary Statistics
    report.append("## Summary Statistics")
    report.append("")
    report.append(f"- **Total Questions**: {len(results)}")
    report.append(f"- **Total Benchmark Files**: {len(set(r.get('_file', 'unknown') for r in results))}")
    report.append(f"- **Refusal Answers**: {len(refusal_answers)} ({100*len(refusal_answers)/len(results):.1f}%)")
    report.append(f"- **Zero-Metric Questions**: {len(zero_metric_questions)}")
    report.append("")
    
    # Category-Level Breakdown
    report.append("## Category-Level Breakdown")
    report.append("")
    report.append("| Category | Count | Avg Context Recall | Avg Context Precision | Avg Answer Relevancy | Avg Citation Correctness |")
    report.append("|----------|-------|--------------------|-----------------------|----------------------|--------------------------|")
    
    sorted_categories = sorted(
        category_stats.items(),
        key=lambda x: x[1]["avg_context_recall"] or 1.0
    )
    
    for category, stats in sorted_categories:
        recall = stats["avg_context_recall"]
        precision = stats["avg_context_precision"]
        relevancy = stats["avg_answer_relevancy"]
        correctness = stats["avg_citation_correctness"]
        
        recall_str = f"{recall:.1%}" if recall is not None else "N/A"
        precision_str = f"{precision:.1%}" if precision is not None else "N/A"
        relevancy_str = f"{relevancy:.1%}" if relevancy is not None else "N/A"
        correctness_str = f"{correctness:.1%}" if correctness is not None else "N/A"
        
        report.append(
            f"| {category} | {stats['count']} | {recall_str} | {precision_str} | {relevancy_str} | {correctness_str} |"
        )
    
    report.append("")
    
    # Top 20 Lowest Context Recall
    report.append("## Top 20 Questions — Lowest Context Recall")
    report.append("")
    report.append("| Rank | Category | Question | Context Recall | Context Precision | Answer Relevancy | Answer (first 200 chars) | Retrieved Contexts | Refusal? |")
    report.append("|------|----------|----------|----------------|-------------------|------------------|--------------------------|-------------------|----------|")
    
    for rank, result in enumerate(low_recall, 1):
        question = result.get("question", "")[:100]
        answer = result.get("answer", "")[:200]
        category = result.get("category", "Unknown")
        num_contexts = len(result.get("retrieved_contexts", []))
        is_ref = "Yes" if is_refusal(result.get("answer")) else "No"
        
        recall = get_metric_value("context_recall", result)
        precision = get_metric_value("context_precision", result)
        relevancy = get_metric_value("answer_relevancy", result)
        
        recall_str = f"{recall:.1%}" if recall is not None else "N/A"
        precision_str = f"{precision:.1%}" if precision is not None else "N/A"
        relevancy_str = f"{relevancy:.1%}" if relevancy is not None else "N/A"
        
        report.append(
            f"| {rank} | {category} | {question} | {recall_str} | {precision_str} | {relevancy_str} | {answer} | {num_contexts} | {is_ref} |"
        )
    
    report.append("")
    
    # Top 20 Lowest Context Precision
    report.append("## Top 20 Questions — Lowest Context Precision")
    report.append("")
    report.append("| Rank | Category | Question | Context Precision | Context Recall | Answer Relevancy | Answer (first 200 chars) | Retrieved Contexts | Refusal? |")
    report.append("|------|----------|----------|-------------------|-----------------|------------------|--------------------------|-------------------|----------|")
    
    for rank, result in enumerate(low_precision, 1):
        question = result.get("question", "")[:100]
        answer = result.get("answer", "")[:200]
        category = result.get("category", "Unknown")
        num_contexts = len(result.get("retrieved_contexts", []))
        is_ref = "Yes" if is_refusal(result.get("answer")) else "No"
        
        precision = get_metric_value("context_precision", result)
        recall = get_metric_value("context_recall", result)
        relevancy = get_metric_value("answer_relevancy", result)
        
        precision_str = f"{precision:.1%}" if precision is not None else "N/A"
        recall_str = f"{recall:.1%}" if recall is not None else "N/A"
        relevancy_str = f"{relevancy:.1%}" if relevancy is not None else "N/A"
        
        report.append(
            f"| {rank} | {category} | {question} | {precision_str} | {recall_str} | {relevancy_str} | {answer} | {num_contexts} | {is_ref} |"
        )
    
    report.append("")
    
    # Refusal Answers
    report.append("## Refusal Answers")
    report.append("")
    if refusal_answers:
        report.append("| Category | Question | Answer (first 300 chars) | Context Recall | Context Precision | Retrieved Contexts | First Context Snippet (150 chars) |")
        report.append("|----------|----------|--------------------------|-----------------|-------------------|-------------------|----------------------------------|")
        
        for result in refusal_answers:
            question = result.get("question", "")[:80]
            answer = result.get("answer", "")[:300]
            category = result.get("category", "Unknown")
            retrieved_contexts = result.get("retrieved_contexts", [])
            num_contexts = len(retrieved_contexts)
            
            # Handle context snippet - could be dict or string
            if retrieved_contexts:
                first_context = retrieved_contexts[0]
                if isinstance(first_context, dict):
                    first_context_snippet = first_context.get("chunk_text", first_context.get("preview", "N/A"))[:150]
                else:
                    first_context_snippet = str(first_context)[:150]
            else:
                first_context_snippet = "N/A"
            
            recall = get_metric_value("context_recall", result)
            precision = get_metric_value("context_precision", result)
            
            recall_str = f"{recall:.1%}" if recall is not None else "N/A"
            precision_str = f"{precision:.1%}" if precision is not None else "N/A"
            
            report.append(
                f"| {category} | {question} | {answer} | {recall_str} | {precision_str} | {num_contexts} | {first_context_snippet} |"
            )
    else:
        report.append("*(No refusal answers detected)*")
    
    report.append("")
    
    # Zero-Metric Questions
    report.append("## Zero-Metric Questions")
    report.append("")
    if zero_metric_questions:
        report.append("| Question | Category | Metrics = 0.0 |")
        report.append("|----------|----------|----------------|")
        
        for result in zero_metric_questions:
            question = result.get("question", "")[:100]
            category = result.get("category", "Unknown")
            
            zero_metrics = []
            for metric in ["context_recall", "context_precision", "answer_relevancy", "citation_correctness"]:
                if get_metric_value(metric, result) == 0.0:
                    zero_metrics.append(metric)
            
            report.append(f"| {question} | {category} | {', '.join(zero_metrics)} |")
    else:
        report.append("*(No zero-metric questions detected)*")
    
    report.append("")
    
    # Project Portfolio Analysis
    report.append("## Project Portfolio Analysis")
    report.append("")
    if project_portfolio:
        report.append(f"**Total Project Portfolio Questions**: {len(project_portfolio)}")
        report.append("")
        report.append("| Question | Answer Relevancy | Context Recall | Context Precision | Refusal? | Answer (first 200 chars) |")
        report.append("|----------|------------------|-----------------|-------------------|----------|--------------------------|")
        
        for result in project_portfolio:
            question = result.get("question", "")[:100]
            answer = result.get("answer", "")[:200]
            is_ref = "Yes" if is_refusal(result.get("answer")) else "No"
            
            relevancy = get_metric_value("answer_relevancy", result)
            recall = get_metric_value("context_recall", result)
            precision = get_metric_value("context_precision", result)
            
            relevancy_str = f"{relevancy:.1%}" if relevancy is not None else "N/A"
            recall_str = f"{recall:.1%}" if recall is not None else "N/A"
            precision_str = f"{precision:.1%}" if precision is not None else "N/A"
            
            report.append(
                f"| {question} | {relevancy_str} | {recall_str} | {precision_str} | {is_ref} | {answer} |"
            )
    else:
        report.append("*(No Project Portfolio questions found)*")
    
    report.append("")
    
    # Diagnostic Next Steps
    report.append("## Diagnostic Next Steps")
    report.append("")
    
    recommendations = []
    
    # Check context recall by category
    low_recall_categories = [
        (cat, stats["avg_context_recall"])
        for cat, stats in sorted_categories
        if stats["avg_context_recall"] is not None and stats["avg_context_recall"] < 0.75
    ]
    if low_recall_categories:
        recommendations.append(f"**Low Context Recall**: {len(low_recall_categories)} categories below 75%")
        for cat, recall in low_recall_categories[:3]:
            recommendations.append(f"  - {cat}: {recall:.1%}")
    
    # Check refusal rate
    refusal_rate = len(refusal_answers) / len(results) if results else 0
    if refusal_rate > 0.1:
        recommendations.append(f"**High Refusal Rate**: {refusal_rate:.1%} of answers are refusals (threshold: 10%)")
    
    # Check Project Portfolio
    if project_portfolio:
        pp_avg_relevancy_values = [
            get_metric_value("answer_relevancy", r)
            for r in project_portfolio
            if get_metric_value("answer_relevancy", r) is not None
        ]
        pp_avg_relevancy = mean(pp_avg_relevancy_values) if pp_avg_relevancy_values else None
        
        if pp_avg_relevancy is not None and pp_avg_relevancy < 0.5:
            recommendations.append(f"**Project Portfolio Underperformance**: Avg Answer Relevancy {pp_avg_relevancy:.1%} (below 50%)")
    
    # Top 3 categories needing attention
    categories_needing_attention = [
        (cat, stats["avg_context_recall"] or 0)
        for cat, stats in sorted_categories
    ][:3]
    
    if categories_needing_attention:
        recommendations.append("**Top 3 Categories Needing Attention (by lowest Context Recall)**:")
        for cat, recall in categories_needing_attention:
            recommendations.append(f"  - {cat}: {recall:.1%}")
    
    if recommendations:
        for rec in recommendations:
            report.append(rec)
    else:
        report.append("*(All metrics within acceptable ranges)*")
    
    report.append("")
    
    # Write report
    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(report))
    
    return len(results), len(refusal_answers), len(zero_metric_questions)


def main():
    """Main execution."""
    
    benchmark_dir = r"c:\Users\Navya\Desktop\Rag1\Rag1\Evaluation\evaluation_results\benchmark"
    output_file = r"c:\Users\Navya\Desktop\Rag1\Rag1\.agents\tasks\SPRINT2_RETRIEVAL_GAPS.md"
    
    print(f"Scanning benchmark results from: {benchmark_dir}")
    results = load_benchmark_results(benchmark_dir)
    
    if not results:
        print("ERROR: No benchmark results found. Exiting.")
        return
    
    print(f"Loaded {len(results)} result objects.")
    
    # Attach file tracking (for debugging)
    for result in results:
        if "_file" not in result:
            result["_file"] = "unknown"
    
    print(f"Generating report to: {output_file}")
    total_q, refusal_count, zero_count = generate_report(results, output_file)
    
    print(f"\n=== SUMMARY ===")
    print(f"Total questions: {total_q}")
    print(f"Refusal answers: {refusal_count} ({100*refusal_count/total_q:.1f}%)")
    print(f"Zero-metric questions: {zero_count}")
    print(f"Report written to: {output_file}")


if __name__ == "__main__":
    main()
