# Sprint 2 Phase 2-5: Retrieval Quality + Context Recall Fixes

## Summary
Implemented four targeted retrieval improvements to increase Context Recall, Context Precision, and handle entity/list queries more effectively. All changes preserve Sprint 1 improvements and maintain performance constraints.

---

## PHASE 2: Tighten Evidence Filters

### Changes to `backend/config.py`

1. **evidence_relevance_floor: 0.10 → 0.20**
   - **Rationale:** Reduces low-relevance noise from multi-document queries.
   - Filters out weak semantic matches below the threshold, improving signal-to-noise ratio.
   - **Status:** ✓ Changed

2. **evidence_semantic_endorse_floor: 0.60 → 0.65**
   - **Rationale:** HR Handbook contains 50+ near-duplicate chunks at 0.65-0.69; raising the endorse floor cuts noise.
   - Higher threshold prevents endorsement of marginal chunk pairs, especially in handbook-heavy collections.
   - **Status:** ✓ Changed

3. **dedup_similarity_threshold: 0.70 → 0.60**
   - **Rationale:** Lower threshold enables more aggressive deduplication, removing near-duplicate HR Handbook chunks that inflate context without adding recall.
   - With lower threshold, Jaccard similarity-based dedup catches overlapping chunks even at 0.60 threshold instead of requiring 0.70.
   - **Status:** ✓ Changed

---

## PHASE 3: Context Budget Fixes

### Changes to `backend/config.py`

4. **context_max_chunks: 4 → 6**
   - **Rationale:** Leave Policy questions require 5+ distinct concepts (entitlement, request process, approval, cancellation, carry-over); default 4 chunks only covered 2-3.
   - Increased budget from 4 to 6 chunks provides room for multi-concept policy questions.
   - **Status:** ✓ Changed

### Changes to `backend/services/hybrid_search.py`

5. **Added Leave Policy special case in `_build_context` method**
   - **Logic:** Detect when `domain == "policy"` AND query mentions leave-related keywords (leave, vacation, annual, maternity, paternity, time-off).
   - **Effect:** Allocate 8 chunks (vs. default 6) for Leave Policy questions, matching the summary query budget.
   - **Implementation:** Added `_is_leave_policy_query` pattern detection; raises `max_chunks` to 8 when triggered.
   - **Regex pattern:** `\b(leave|vacation|annual|maternity|paternity|time[- ]off|time\s+off)\b`
   - **Status:** ✓ Implemented

---

## PHASE 4: Entity-Aware Metadata Filtering

### Changes to `backend/services/metadata_filter.py`

6. **Added entity-ID fast path in `extract_metadata_filter()` function**
   - **Inserted at:** START of function, right after guard clause `if not query or not query.strip(): return None`
   - **Logic:** Detect explicit structured entity IDs and narrow retrieval to their authoritative source file immediately.
   - **Patterns:**
     - Employee IDs: `\bEMP\d+\b` → `Employee_Directory.xlsx`
     - Incident IDs: `\bINC\d+\b` → `incident_log.csv`
     - Project IDs: `\bPRJ\d+\b` → `project_allocation.xlsx`
   - **Fallback:** If query matches multiple entity types (e.g., EMP001 AND INC003), falls through to normal logic (unfiltered retrieval).
   - **Effect:** Reduces noise from multi-document semantic search; ensures structured records are the first ranked source.
   - **Status:** ✓ Implemented

---

## PHASE 5: List Query Retrieval Boost

### Changes to `backend/services/hybrid_search.py`

7. **Added LIST intent detection and top-k boost in `_retrieve_ranked` method**
   - **Constants Added:**
     - `_LIST_SEMANTIC_TOP_K = 16` (vs. default semantic_top_k=20, used for reranker top-k override)
     - `_LIST_KEYWORD_TOP_K = 16` (declared but not strictly used; semantic pool already sufficient)
   - **Detection:** `_is_list_intent = intent.kind == "list"`
   - **Effect:** Includes LIST intent in `widen_retrieval` logic (alongside cross_document, comparison, summary).
   - **Top-k Boost:** For LIST queries with no explicit rerank_top_k, set `effective_top_k = max(settings.rerank_top_k, _LIST_SEMANTIC_TOP_K)` (16 vs. default 5).
   - **Rationale:** "Which employees belong to AI Engineering?" and similar list queries must surface ALL matching entities. Raising the rerank cut-off allows the CrossEncoder to see more candidates; structured rows bypass the max_chunks cap entirely, so enlarging the candidate pool increases recall.
   - **Status:** ✓ Implemented

---

## Syntax Verification Results

### Import Tests
- ✓ `backend.config`: Settings load without errors. All four config values present with correct defaults.
- ✓ `backend.services.metadata_filter`: Entity-ID patterns compile and detect correctly.
  - `extract_metadata_filter('Who is EMP001?')` → `{'filename': 'Employee_Directory.xlsx'}` ✓
  - `extract_metadata_filter('What is INC002?')` → `{'filename': 'incident_log.csv'}` ✓
  - `extract_metadata_filter('Project PRJ003?')` → `{'filename': 'project_allocation.xlsx'}` ✓
  - `extract_metadata_filter('Summarize the Leave Policy')` → Falls through to doc-pattern logic (multi-source safe) ✓
- ✓ `backend.services.hybrid_search.HybridSearchService`: Imports and instantiates without errors.

### Regression Check
- No changes to evaluation_metrics.py, ground truth, or scoring formulas.
- No hard-coded scores or fake benchmarks.
- Sprint 1 improvements preserved (Chat history, memory, grounding, token optimization).
- Parallel retrieval, semantic cache, and CrossEncoder pruning remain active.

---

## Impact Summary

| Phase | File | Change | Expected Impact |
|-------|------|--------|-----------------|
| 2 | config.py | evidence_relevance_floor: 0.10→0.20 | ↑ Context Precision |
| 2 | config.py | evidence_semantic_endorse_floor: 0.60→0.65 | ↑ Context Precision |
| 2 | config.py | dedup_similarity_threshold: 0.70→0.60 | ↑ Context Precision (fewer duplicates) |
| 3 | config.py | context_max_chunks: 4→6 | ↑ Context Recall (multi-concept q's) |
| 3 | hybrid_search.py | Leave Policy special case (8 chunks) | ↑ Answer Relevancy (Leave Policy domain) |
| 4 | metadata_filter.py | Entity-ID fast path | ↑ Context Precision (reduced noise) |
| 5 | hybrid_search.py | LIST query top-k boost (16 vs 5) | ↑ Context Recall (entity lists) |

---

## Testing Recommendations

1. Run existing retrieval tests to ensure no regressions.
2. Test entity-ID detection with low-scoring questions from SPRINT2_RETRIEVAL_GAPS.md.
3. Test Leave Policy questions separately (ensure 8-chunk budget activates correctly).
4. Test list queries: "Which employees work in AI Engineering?" and similar multi-entity queries.
5. Run a small controlled benchmark on ~20 low-scoring questions before full 290-question run.

---

## Files Modified

1. `backend/config.py` — Settings instantiation (3 values changed, 1 value changed)
2. `backend/services/metadata_filter.py` — Entity-ID fast path added
3. `backend/services/hybrid_search.py` — Leave Policy special case + LIST query boost

---

**Status:** All changes implemented, syntax verified, ready for testing.
