"""Retrieval stage latency & relevance benchmark.

Measures:
- Vector retrieval latency (Pinecone)
- BM25 retrieval latency (Keyword)
- Combined retrieval latency (Parallel execution)
- Reranking latency (CrossEncoder with candidate pruning & skip)
- Final context size (characters & chunk count)
- Total retrieval-stage latency
"""

import sys
import time
import json
from dataclasses import replace

# Ensure UTF-8 output on Windows
sys.stdout.reconfigure(encoding="utf-8")

from backend.config import settings
from backend.services.hybrid_search import hybrid_search_service


def run_benchmark_for_query(query: str, warm_up: bool = True):
    print(f"\n{'='*70}")
    print(f"BENCHMARK QUERY: \"{query}\"")
    print(f"{'='*70}")

    if warm_up:
        # Warm-up to ensure model weights & connections are loaded
        hybrid_search_service.retrieve(query, collection_id="enterprise")

    # 1. Measure Isolated Vector Retrieval Latency
    t0 = time.perf_counter()
    sem_chunks = hybrid_search_service._semantic_search(query, None, None, "enterprise")
    t_vector = (time.perf_counter() - t0) * 1000.0

    # 2. Measure Isolated BM25 Latency
    t0 = time.perf_counter()
    kw_chunks = hybrid_search_service._keyword_search(query, "enterprise", None)
    t_bm25 = (time.perf_counter() - t0) * 1000.0

    # 3. Measure Parallel Combined Retrieval (Vector + BM25)
    t0 = time.perf_counter()
    fused_chunks = hybrid_search_service._retrieve_ranked(
        query, "enterprise", None, use_semantic=True, semantic_namespace=None, rerank_top_k=settings.rerank_top_k
    )
    t_combined = (time.perf_counter() - t0) * 1000.0

    # 4. Measure Isolated Reranking Latency on candidate set
    fused = hybrid_search_service._rrf(sem_chunks, kw_chunks)
    expanded = hybrid_search_service._expand_table_candidates(fused, "enterprise", None)
    t0 = time.perf_counter()
    reranked = hybrid_search_service._rerank(query, expanded)
    t_rerank = (time.perf_counter() - t0) * 1000.0

    # 5. Measure Full End-to-End Retrieval Stage
    t0 = time.perf_counter()
    res = hybrid_search_service.retrieve(query, collection_id="enterprise")
    t_total = (time.perf_counter() - t0) * 1000.0

    results = {
        "query": query,
        "vector_latency_ms": round(t_vector, 2),
        "bm25_latency_ms": round(t_bm25, 2),
        "combined_retrieval_latency_ms": round(t_combined, 2),
        "reranking_latency_ms": round(t_rerank, 2),
        "total_retrieval_stage_ms": round(t_total, 2),
        "chunks_selected_count": len(res.chunks),
        "context_character_count": len(res.context),
        "citations": res.citations,
    }

    print(f"  - Vector Retrieval Latency:   {results['vector_latency_ms']:>8.2f} ms")
    print(f"  - BM25 Keyword Latency:        {results['bm25_latency_ms']:>8.2f} ms")
    print(f"  - Combined Parallel Latency:   {results['combined_retrieval_latency_ms']:>8.2f} ms")
    print(f"  - Reranking Latency:           {results['reranking_latency_ms']:>8.2f} ms")
    print(f"  - Total Retrieval Stage:       {results['total_retrieval_stage_ms']:>8.2f} ms")
    print(f"  - Chunks Sent to Context:      {results['chunks_selected_count']:>8d}")
    print(f"  - Context Size:                {results['context_character_count']:>8d} chars")
    print(f"  - Citations:                   {results['citations']}")

    return results


def main():
    queries = [
        "What is the annual leave policy?",
        "In the security policy, what are the password and access requirements?",
        "Who works on Project Apollo?",
    ]

    all_results = []
    for q in queries:
        all_results.append(run_benchmark_for_query(q))

    print("\n" + "="*70)
    print("BENCHMARK SUMMARY (Optimized Retrieval Pipeline)")
    print("="*70)
    print(f"{'Query':<45} | {'Vec (ms)':<9} | {'BM25 (ms)':<9} | {'Rerank':<9} | {'Total':<9} | {'Chunks':<6} | {'Chars':<6}")
    print("-" * 100)
    for r in all_results:
        q_short = (r['query'][:42] + "...") if len(r['query']) > 45 else r['query']
        print(f"{q_short:<45} | {r['vector_latency_ms']:<9.1f} | {r['bm25_latency_ms']:<9.1f} | {r['reranking_latency_ms']:<9.1f} | {r['total_retrieval_stage_ms']:<9.1f} | {r['chunks_selected_count']:<6d} | {r['context_character_count']:<6d}")


if __name__ == "__main__":
    main()
