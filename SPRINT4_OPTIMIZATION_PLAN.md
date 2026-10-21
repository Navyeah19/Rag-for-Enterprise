# SPRINT 4 — LATENCY OPTIMIZATION PLAN

## Executive Summary

User reports 2-3 MINUTE query latency. Based on code analysis and documentation:

- **Confirmed:** `OLLAMA_NUM_PREDICT=600` is set in `.env` and correctly passed to Ollama API
- **Confirmed:** CrossEncoder, BM25, embeddings are all cached (singletons + in-process caches)
- **Confirmed:** Pinecone + BM25 run in parallel via ThreadPoolExecutor
- **Root Cause:** LLM generation (Ollama/Nemotron) is the bottleneck, NOT retrieval
- **Target:** Reduce generation latency from 2-3 min to <30 sec while preserving answer quality

## Evidence

### From .agents/tasks/plan.md:
> "37.6 seconds is almost entirely Nemotron (the LLM call). The embedding model and CrossEncoder are both cached via singletons (`_RERANKER_INSTANCE`, `_provider`). The embedding cache is also present (`_EMBEDDING_CACHE`)."

### From docs/FINAL_REPORT.md:
> "Bottleneck: qwen3:4b CPU decode (~12–13 tok/s) dominates... Measured: cold ~65 s → warm ~50 s for a single `/knowledge/chat`"

### From Sprint 2 Phase 2 Config:
- `OLLAMA_NUM_PREDICT=600` (limits output tokens)
- `OLLAMA_TEMPERATURE=0.2` (deterministic)
- `context_max_chunks=6` (limited to 6 chunks)
- `context_character_limit=12000` (explicit limit)

**Problem:** Even with these settings, 2-3 minutes suggests:
1. Context might be expanding beyond configured limits
2. Ollama might not be honoring num_predict setting
3. Prompt construction might be creating excessive overhead
4. There might be repeated embedding/reranking operations

## Analysis by Component

### ✓ VERIFIED: Retrieval Is NOT The Bottleneck

1. **Parallel execution**: Pinecone + BM25 run concurrently in ThreadPoolExecutor
2. **Caching**:
   - CrossEncoder: `_RERANKER_INSTANCE` singleton (line 33 hybrid_search.py)
   - BM25: `self._bm25_indexes` per-instance cache (hybrid_search.py line 194)
   - Embeddings: `_EMBEDDING_CACHE` with 4096-entry cap (embedding_service.py line 37)
3. **Timeouts**: `retrieval_timeout_seconds=15.0` in config
4. **Expected retrieval time**: 200-800ms total (Pinecone ~300ms + BM25 ~50ms + RRF/rerank ~400ms)

### ✓ VERIFIED: Configuration Is Correct

- `ollama_num_predict=600` is loaded from .env
- Value is passed to Ollama API as `options.num_predict`
- Provider code (ollama.py lines 73): `"num_predict": num_predict`
- Floor enforced: `num_predict = max(int(num_predict), 512)` (ensures >= 512)

### ? POTENTIAL: Context Expansion Beyond Limits

**Check**: `_build_context` method in hybrid_search.py (line 387)
- Declared limits: `context_max_chunks=6`, `context_character_limit=12000`
- However, structured rows and visual evidence bypass max_chunks cap
- If entity grounding or structured retrieval expands context beyond 12000 chars, prompt size grows significantly

**Test**: For "Which employees belong to AI Engineering?"
- Expected: ~6 employee records (~100 chars each) = ~600 chars + supporting evidence
- If deduplication/expansion creates 50+ chunks, prompt could reach 30-50KB
- 50KB prompt @ 12 tok/s = 4000+ seconds = 67+ minutes (CPU bound)

### ? POTENTIAL: Ollama Model Issues

**Possibility 1**: Ollama not honoring `num_predict`
- If Ollama generates full 4096-token response instead of 600, that's 6.8x slower
- User should check: `ollama run nemotron-3-nano:30b-cloud` and test `num_predict` parameter

**Possibility 2**: Ollama CPU decode bottleneck
- Nemotron 30B on CPU is fundamentally slow
- Even 600 tokens @ 12 tok/s = 50 seconds of pure decode time
- Plus prompt evaluation time (variable, can be significant for large contexts)

**Possibility 3**: Ollama timeout/retry loop
- If Ollama times out and retries with `LLM_MAX_RETRIES=2`, that's 3x latency
- Timeout default: `ollama_timeout_seconds=300` (5 minutes) — should not trigger in normal case

### ? POTENTIAL: Prompt Construction Overhead

**Check**: `_build_answer_rules()` in chat_service.py (line 156)
- Rules section is large but shouldn't cause 2-min delay
- Rule evaluation is just string concatenation

**Check**: Context joining in chat_service.py (line 245)
- Context is pre-built by retrieval, just string concatenation with prompt template
- Should be <100ms

### ? POTENTIAL: Answer Validation Overhead

**Check**: `validate_and_correct_structured_answer()` in chat_service.py
- Might be doing expensive table parsing/validation
- Check if it's running on large context multiple times

### ? POTENTIAL: Citation Processing

**Check**: `filter_by_grounding()` in agent_service.py (line 1274)
- Applies validation after generation
- Could be slow if answer is large
- But should only trim citations, not regenerate

## Optimization Strategy

### Phase 1: Profile The Actual LLM Call (ESSENTIAL)

Create minimal test to measure JUST the Ollama call:

```python
from backend.services.llm_service import generate_text
import time

prompt = "Answer: " + "x" * 5000  # 5KB dummy context

start = time.perf_counter()
answer = generate_text(prompt)
elapsed = (time.perf_counter() - start) * 1000

print(f"LLM time: {elapsed:.0f}ms")
print(f"Answer len: {len(answer)}")
```

**Expected**: 
- With num_predict=600: 50-100 seconds (CPU decode + prompt eval)
- Without num_predict (unbounded): 150-300 seconds

**Action If Unbounded**: Check .env is being loaded correctly

### Phase 2: Measure Actual Query Breakdown

Add logging at these points in `agent_service.py`:
1. After `run_agentic_rag()` entry
2. After cache check (semantic cache hit/miss)
3. After `create_retrieval_plan()`
4. After `orchestrator.execute_plan()` (retrieval done)
5. Before `generate_answer()` or `generate_workspace_answer()`
6. After LLM call returns
7. After citation processing

Expected breakdown:
- Retrieval: 500-1000ms
- LLM (with num_predict=600): 50-100 seconds
- Post-processing: <500ms
- **Total**: 50-120 seconds (not 120-180 seconds)

If measured >120 seconds, investigate which stage is slow.

### Phase 3: Context Size Audit

Measure `retrieval.context` length for different query types:

```python
intent = classify_query_intent(question)
retrieval = orchestrator.execute_plan(...)
context_chars = len(retrieval.context)
print(f"Intent: {intent.kind}, Context: {context_chars} chars")
```

**Expected max**: 12000 characters (configured limit)
**Issue if >20000**: Structured retrieval/entity grounding expanding beyond budget

### Phase 4: Optimize Based on Findings

#### If Retrieval Is Slow (unlikely):
- Reduce `fusion_candidate_limit` from 30 → 20
- Reduce `rerank_candidate_limit` from 10 → 5
- Reduce `semantic_top_k` from 20 → 15

#### If Context Is Too Large:
- Apply per-intent context budgeting (see Phase 3 item 8c in plan.md):
  - FACT/ENTITY queries: 4000 chars max
  - SUMMARY queries: 12000 chars (keep current)
  - LIST queries: 8000 chars
- Measure impact on answer quality

#### If LLM Is Slow But num_predict Is Honored:
- Model performance is at physical limit on CPU
- Options:
  - Use faster model (if available)
  - Deploy on GPU
  - Accept CPU latency as platform constraint
  - Implement server-side caching of common questions

#### If num_predict Not Honored:
- **CRITICAL**: Fix Ollama configuration or environment
- Check: Does `OLLAMA_NUM_PREDICT` env var propagate to .env?
- Check: Is settings.ollama_num_predict actually 600?
- Test: `python -c "from backend.config import settings; print(settings.ollama_num_predict)"`

## Implementation Priority

### HIGH PRIORITY (Do First):

1. **Verify num_predict is actually 600**
   ```bash
   python -c "from backend.config import settings; assert settings.ollama_num_predict == 600; print('OK')"
   ```

2. **Profile a single simple query**
   - Use test script to measure: Retrieval time + LLM time
   - Record exact numbers

3. **Check context size**
   - Log `len(retrieval.context)` for several query types
   - Verify it's <= 12000 chars as configured

### MEDIUM PRIORITY (Do If Needed):

4. **Apply per-intent context budgeting** (from plan.md item 8c)
   - Pass intent to `generate_answer()`
   - Reduce context for FACT queries to 4000 chars
   - Expected: 25-50% latency reduction for FACT queries

5. **Verify Ollama model is working**
   - Manual test: `ollama run nemotron-3-nano:30b-cloud`
   - Measure decode speed: time a 600-token generation manually
   - If <60 seconds, Ollama is working normally

### LOW PRIORITY (Unless Profile Shows Retrieval Is Slow):

6. Reduce top-k parameters
7. Optimize deduplication
8. Parallelize more stages

## Do NOT Do (Could Regress Quality)

- Remove entity grounding
- Remove metadata filtering
- Hard-reduce context without testing impact
- Disable CrossEncoder reranking
- Remove semantic cache
- Cache answers permanently without freshness check

## Success Criteria

1. First query (cold): <60 seconds (1 min)
2. Subsequent queries (warm, cached model): <40 seconds
3. Answer quality: Unchanged from Sprint 3 regression tests
4. All 5 Sprint 3 regression tests pass
5. No hardcoding, no fake improvements

## Files to Examine/Modify

### High Priority:
- `backend/config.py` — verify ollama_num_predict
- `backend/services/providers/ollama.py` — verify num_predict passed correctly
- `backend/services/chat_service.py` — add context size logging
- `backend/services/agent_service.py` — add timing logs at each stage

### Medium Priority:
- `backend/services/hybrid_search.py` — potential context expansion points
- `backend/services/evaluation_timing.py` — enhance logging

### Low Priority (unless retrieval is slow):
- `backend/services/evidence_filter.py`
- `backend/services/query_intent.py`

## Measurement Template

```
Query: [question]
Intent: [kind]
Timestamp: [when]

=== Timing Breakdown (ms) ===
Cache check: X
Planning: X
Retrieval: X
  - Pinecone: X
  - BM25: X
  - RRF+Rerank: X
  - Entity Grounding: X
  - Context Build: X
Generation: X
Citation Processing: X
Total: X

=== Size Metrics ===
Retrieval chunks: N
Context characters: N
Prompt tokens (est): N
Answer tokens: N

=== Quality Metrics ===
Answer relevancy: %
Citation correctness: %
```

