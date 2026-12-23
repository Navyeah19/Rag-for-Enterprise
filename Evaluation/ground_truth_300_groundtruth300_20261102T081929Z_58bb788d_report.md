# Querya AI RAG Evaluation: 300 Questions

- Run ID: `groundtruth300_20261102T081929Z_58bb788d`
- Run status: `completed`
- Questions: 300; answer entries: 300; completed: 300; failed: 0.
- Question and answer ID sets: MATCH (Q001-Q300).
- Question PDF SHA-256: `e562c9c1d0e02f309c41611bfb9f7ee9d1ea70285d2009b9207117b67c8e1c75`.
- Ground-truth PDF SHA-256: `c36499a310008aaf58b971ab02f2f28fe99b9eb48c14845a8ec22d8c0f785241`.
- Model: `ollama / nemotron-3-nano:30b-cloud`; embeddings: `sentence-transformers / models/all-MiniLM-L6-v2`; reranker: `cross-encoder/ms-marco-MiniLM-L-6-v2`.
- Semantic cache: bypassed for fresh evaluation; workspace: enterprise; elapsed: 10.0 minutes.

## Overall score

**Composite score: 71.67%**. Formula: unweighted mean of the available aggregate expected-source recall, answer token F1, existing heuristic faithfulness, and expected-source citation F1. Latency is reported separately; N/A components are omitted.

| Measure | Mean | Scored questions |
|---|---:|---:|
| Expected-source retrieval recall | 81.47% | 300 |
| Answer correctness proxy: token F1 | 45.42% | 300 |
| Faithfulness (existing heuristic) | 93.81% | 285 |
| Citation accuracy: expected-source F1 | 65.97% | 300 |
| Unsupported-claim rate proxy | 6.19% | 285 |
| Hit at least one expected source | 86.33% | 300 |
| Exact answer match | 0.00% | 300 |

## Existing evaluator metrics

| Metric | Mean | Computed | N/A | Not computed |
|---|---:|---:|---:|---:|
| faithfulness | 93.81% | 285 | 15 | 0 |
| answer_relevancy | 59.57% | 300 | 0 | 0 |
| context_precision | 79.55% | 300 | 0 | 0 |
| context_recall | 73.68% | 300 | 0 | 0 |
| citation_correctness | 92.58% | 278 | 22 | 0 |
| response_latency | 3388.9 ms | 300 | 0 | 0 |

## Latency

| Stage | Mean | Median | p95 | Measured |
|---|---:|---:|---:|---:|
| Retrieval | 1977.4 ms | 1915.6 ms | 3935.2 ms | 300 |
| Answer generation | 1311.5 ms | 1069.9 ms | 3566.9 ms | 300 |
| Total RAG response | 3388.9 ms | 3261.5 ms | 6989.8 ms | 300 |

## Failed questions

- None.

## Unsupported-answer candidates

These are answers with a computed existing faithfulness heuristic below 100%; they are flagged for review, not asserted to be actual hallucinations. The JSON detail includes the answer, contexts, score, and explanation for each.
- `Q007` — unsupported-claim proxy 10.00%.
- `Q039` — unsupported-claim proxy 100.00%.
- `Q071` — unsupported-claim proxy 100.00%.
- `Q072` — unsupported-claim proxy 100.00%.
- `Q074` — unsupported-claim proxy 100.00%.
- `Q099` — unsupported-claim proxy 50.00%.
- `Q132` — unsupported-claim proxy 13.33%.
- `Q133` — unsupported-claim proxy 60.00%.
- `Q137` — unsupported-claim proxy 100.00%.
- `Q173` — unsupported-claim proxy 40.00%.
- `Q179` — unsupported-claim proxy 100.00%.
- `Q180` — unsupported-claim proxy 100.00%.
- `Q182` — unsupported-claim proxy 100.00%.
- `Q197` — unsupported-claim proxy 100.00%.
- `Q209` — unsupported-claim proxy 33.33%.
- `Q212` — unsupported-claim proxy 66.67%.
- `Q214` — unsupported-claim proxy 5.88%.
- `Q220` — unsupported-claim proxy 16.67%.
- `Q234` — unsupported-claim proxy 7.50%.
- `Q255` — unsupported-claim proxy 100.00%.
- `Q258` — unsupported-claim proxy 50.00%.
- `Q278` — unsupported-claim proxy 66.67%.
- `Q279` — unsupported-claim proxy 100.00%.
- `Q280` — unsupported-claim proxy 33.33%.
- `Q283` — unsupported-claim proxy 50.00%.
- `Q288` — unsupported-claim proxy 50.00%.
- `Q296` — unsupported-claim proxy 100.00%.
- `Q300` — unsupported-claim proxy 9.52%.

## Method and limitations

- The existing PDF-backed question loader supplied the exact question text. Ground-truth answers and expected sources were attached only to the evaluation objects; the RAG worker receives question text only and scores against the answer after generation.
- The benchmark used the existing `run_benchmark_evaluation` worker and `run_agentic_rag` pipeline. Semantic cache was bypassed as the existing benchmark path does, ensuring fresh retrieval/generation.
- Expected-source scoring uses explicit mappings from answer-key source titles to existing KB file names. The score is file-level and does not verify exact row, section, or page completeness.
- Answer token F1 is lexical and preserves numeric tokens; exact-match rate is also reported. Faithfulness and unsupported-claim rate are the existing lexical claim-to-context heuristic. These do not substitute for expert semantic review.
- Retrieval/generation stage spans come from the RAG pipeline timing collector. They exclude evaluation scoring and persistence.
- Ground-truth PDF was read as an evaluation-only reference. It was not copied into `knowledge_base/`, submitted to ingestion, or sent to Pinecone.
- Failed responses and unsupported-answer candidates are separated above and fully detailed in the JSON results.

Detailed per-question results: `ground_truth_300_groundtruth300_20261102T081929Z_58bb788d_detailed.json`.
