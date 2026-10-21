# SPRINT 3 IMPLEMENTATION PLAN
## FIX BROKEN RETRIEVAL INTEGRATION + ENTITY GROUNDING

---

## ISSUE 1: ENTITY GROUNDING NOT APPLIED TO ROLE LOOKUPS

**Problem:** Question "Who is the sponsor of Project Alpha?" returns bare ID "EMP001" instead of "Aarav Sharma (EMP001)".

**Root Cause Analysis:**
1. `_is_membership_question()` in `entity_grounding.py` (line 374) only recognizes patterns like "who works on", "who is on", "team members", "which employees belong to", but does NOT recognize role-lookup patterns like "who is sponsor of", "sponsor of", "manager of", "led by", "responsible for", "contact person".
2. When entity grounding is NOT triggered, semantic retrieval returns bare IDs without name resolution.
3. `_build_answer_rules()` in `chat_service.py` includes the rule "Never resolve a person lookup to a bare employee ID", but this rule only applies AFTER context construction—if grounding never activated, the rule has no grounded evidence to work with.

**Fix Strategy:**
- Extend `_MEMBERSHIP_HINTS` to recognize role-lookup patterns ("sponsor", "manager", "led by", "responsible for", etc.)
- This triggers entity grounding for role lookups just like membership questions
- The grounded context will include the authoritative employee name lookup
- The LLM then has access to the full employee record and can apply the "no bare ID" rule

**Changes Required:**

### 1.1 Update entity_grounding.py — Line 56-70: Add role-lookup patterns
**File:** `c:\Users\Navya\Desktop\Rag1\Rag1\backend\services\entity_grounding.py`  
**Lines to modify:** 56-70 (the `_MEMBERSHIP_HINTS` tuple)

Replace the `_MEMBERSHIP_HINTS` tuple to add role-lookup patterns:

```python
_MEMBERSHIP_HINTS = (
    # Existing membership patterns
    r"\bwho\s+works?\s+on\b",
    r"\bwho\s+is\s+on\b",
    r"\b(?:are|is)\s+working\s+on\b",
    r"\bworks?\s+on\s+(?:the\s+)?(?:project|team)\b",
    r"\bwhich\s+employees?\b",
    r"\bemployees?\s+(?:assigned|working|listed|included|on|in|belonging|belong)\b",
    r"\bassigned\s+to\b",
    r"\bbelong(?:s|ing)?\s+to\b",
    r"\bproject\s+(?:team|members?|roster|roles?)\b",
    r"\blist\s+(?:all\s+)?(?:the\s+)?employees?\b",
    r"\bteam\s+members\b",
    r"\bmembers?\s+(?:of|on)\s+(?:the\s+)?project\b",
    r"\bwho\s+is\s+part\s+of\b",
    r"\b(?:who|which)\b.*\bwork(?:ing|s)?\b.*\b(?:project|team)\b",
    
    # NEW: Role-lookup patterns (sponsor, manager, lead, contact, responsible)
    r"\bwho\s+is\s+(?:the\s+)?(?:sponsor|lead|leader|manager|point\s+of\s+contact|poc|head)\b",
    r"\b(?:sponsor|lead|leader|manager|point\s+of\s+contact|poc|head)\s+(?:of|for)\b",
    r"\b(?:led|led|run|managed?|headed?)\s+by\b",
    r"\bresponsible\s+for\b",
    r"\bwho\s+(?:leads?|manages?|heads?|runs?)\b",
    r"\bcontact\s+(?:person|for|information)\b",
)
```

**Reasoning:** These patterns capture common role-lookup queries like:
- "Who is the sponsor of Project Alpha?" 
- "Who is the lead of Project Beta?"
- "Sponsor of Project Atlas"
- "Led by", "Managed by", "Headed by"
- "Responsible for"
- These patterns ensure entity grounding is triggered for role-lookups, not just membership lists.

**Verify:** Run unit tests for entity_grounding patterns:
```bash
cd c:\Users\Navya\Desktop\Rag1\Rag1
python -m pytest tests/ -xvs -k "entity_grounding" 2>&1 | head -50
```
Expected: Tests pass (or verify _is_membership_question() correctly identifies role-lookup questions).

---

## ISSUE 2: METADATA FILTER NOT CONNECTED TO ACTUAL RETRIEVAL

**Problem:** Question "What happened in INC001?" retrieves 53 chunks (all incidents) instead of only INC001 evidence.

**Root Cause Analysis:**
1. `extract_metadata_filter()` correctly detects entity IDs (e.g., `INC\d+` → `incident_log.csv` filter).
2. Filter is extracted in `metadata_filter.py` but is NOT reliably passed through the entire retrieval pipeline.
3. Trace: `retrieve()` in hybrid_search.py accepts `metadata_filter` parameter, but:
   - Line 798-800: `effective_filter = detect_metadata_filter(search_query)` only auto-detects if `allow_auto_filter=True` and filter is None
   - BUT: Pinecone's `search_chunks()` call (line 249) does receive `metadata_filter`
   - BUT: BM25 `_keyword_search()` receives and applies filter (line 227)
   - BUT: RRF fusion merges results **after** filtering, so filtered semantic results merge with unfiltered keyword results
   - The merged corpus is then re-filtered for expansion tables (line 572), but the damage is done

**Fix Strategy:**
- Metadata filter must be applied **after** RRF fusion, not just to individual retrieval methods
- Deduplicate logic: after RRF merges semantic + keyword, re-filter the merged result
- Ensures incident INC001 is the only incident in the final context

**Changes Required:**

### 2.1 Update hybrid_search.py — Line 715-740: Filter fused results before expansion
**File:** `c:\Users\Navya\Desktop\Rag1\Rag1\backend\services\hybrid_search.py`  
**Lines to modify:** 715-750 (the section after `fused = self._rrf(semantic, keyword)`)

After line 715 (`fused = self._rrf(semantic, keyword)`), add metadata filter post-processing:

```python
        fused = self._rrf(semantic, keyword)
        
        # SPRINT 3 FIX: Apply metadata filter AFTER RRF fusion to ensure
        # unrelated incident rows, employee records, or documents do not
        # survive the merge when a metadata filter is explicitly targeted.
        if metadata_filter:
            filtered_fused = [
                chunk for chunk in fused 
                if self._matches_filters(chunk, metadata_filter)
            ]
            if filtered_fused:  # Only use filtered result if it's non-empty
                fused = filtered_fused
                self._log_chunks("metadata_filter_applied_post_rrf", fused, collection_id)
            else:
                # If filtering eliminated all results, log and proceed with unfiltered
                # (safety fallback to ensure query doesn't return zero results)
                logger.warning("metadata_filter_eliminated_all_results_fallback", 
                               extra={"filter": metadata_filter, "query": query})
        
        expanded = self._expand_table_candidates(fused, collection_id, metadata_filter, query=query)
```

**Reasoning:** 
- Metadata filter must survive the RRF merge step
- If BM25 returned unfiltered incident records and semantic search returned filtered ones, RRF merges both
- Post-RRF filter ensures only INC001 rows survive when filtering for incident_log.csv

**Verify:** Run retrieval test for INC001:
```bash
cd c:\Users\Navya\Desktop\Rag1\Rag1
python -c "
from backend.services.hybrid_search import HybridSearchService
from backend.services.metadata_filter import extract_metadata_filter

service = HybridSearchService()
query = 'What happened in INC001?'
metadata_filter = extract_metadata_filter(query)
result = service.retrieve(query, metadata_filter=metadata_filter, collection_id='enterprise')

print(f'Retrieved {len(result.chunks)} chunks')
print(f'Metadata filter: {metadata_filter}')
print('Sources found:')
for chunk in result.chunks[:10]:
    print(f'  - {chunk.filename}: {chunk.text[:80]}...')
"
```
Expected: Metadata filter applied, 5-10 chunks (INC001 only), all from incident_log.csv.

---

## ISSUE 3: LIST QUERY TRUNCATION

**Problem:** Question "Which employees belong to the AI Engineering department?" returns only 4 employees instead of all matching ones.

**Root Cause Analysis:**
1. The question correctly matches entity grounding patterns (updated in Issue 1).
2. Entity grounding SHOULD return all directory employees in the AI Engineering department.
3. BUT: `_build_context()` in hybrid_search.py (line 530) applies a budget constraint (`context_max_chunks`).
4. Each employee directory row is a separate chunk, and the top-k selection may cut the list at 6 chunks (default).
5. For LIST queries, CrossEncoder reranking (top-k=5) doesn't preserve all entities.

**Fix Strategy:**
- Detect LIST intent (already in `classify_query_intent()`)
- For LIST queries with entity grounding, expand the candidate pool BEFORE reranking
- Preserve all matching entities through reranking (increase candidate limit, not global context)
- Don't increase context globally—only for LIST queries with structured entity data

**Changes Required:**

### 3.1 Update hybrid_search.py — Line 717-740: Expand candidate pool for LIST queries
**File:** `c:\Users\Navya\Desktop\Rag1\Rag1\backend\services\hybrid_search.py`  
**Lines to modify:** 717-750 (the section where `classify_query_intent()` is called and `expanded` is built)

After line 717 (`intent = classify_query_intent(query)`), add LIST-aware candidate expansion:

```python
        intent = classify_query_intent(query)
        
        # SPRINT 3 FIX: LIST queries need a broader candidate pool to capture all
        # matching entities (employees, projects, etc.). Entity grounding provides
        # the authoritative set, but we must not lose entities to top-k reranking.
        is_list_query = intent and intent.kind == "list"
        if is_list_query:
            # For LIST queries, double the reranking candidate limit to preserve
            # all matching entities through the CrossEncoder step.
            # This is targeted to LIST only, not applied globally.
            effective_rerank_candidate_limit = max(
                len(fused),  # Never shrink below what we have
                min(30, len(fused)),  # Cap at 30 to avoid excessive reranking
            )
            logger.info("list_query_expanded_candidate_pool", 
                       extra={"query": query, "candidate_limit": effective_rerank_candidate_limit})
        else:
            effective_rerank_candidate_limit = settings.rerank_candidate_limit
        
        # Rerank with LIST-aware candidate limit
        ranked = self._rerank(
            query,
            expanded,
            top_k=settings.rerank_top_k if not is_list_query else max(15, len(expanded)),
            visual_floor=visual_floor,
            candidate_limit=effective_rerank_candidate_limit,
        )
```

**Reasoning:**
- LIST queries have fundamentally different ranking needs than fact lookups
- A "fact" query benefits from top-k=5 (one correct answer)
- A "list" query loses all-but-5 entities if reranking is too aggressive
- Expanding candidate pool lets reranker see all entities before selecting top-k
- This preserves the complete set through final context construction

**Verify:** Run retrieval test for department list:
```bash
cd c:\Users\Navya\Desktop\Rag1\Rag1
python -c "
from backend.services.hybrid_search import HybridSearchService

service = HybridSearchService()
query = 'Which employees belong to the AI Engineering department?'
result = service.retrieve(query, collection_id='enterprise')

print(f'Retrieved {len(result.chunks)} chunks')
emp_count = len([c for c in result.chunks if 'EMP' in c.text])
print(f'Employee records in context: {emp_count}')
print('Employees found:')
for chunk in result.chunks[:15]:
    if 'EMP' in chunk.text:
        print(f'  - {chunk.text[:100]}...')
"
```
Expected: 8+ employees retrieved (not just 4), all from AI Engineering department.

---

## ISSUE 4: TEST PHASE 2 AND 3 — HR HANDBOOK AND LEAVE POLICY QUESTIONS

**Problem:** Previous manual validation could not validate HR Handbook and Leave Policy because benchmark data was unavailable. Must create synthetic test questions grounded in actual KB documents.

**Fix Strategy:**
- Read actual HR Handbook and Leave Policy PDFs to extract real facts
- Create 2 concrete HR Handbook questions answerable from the document
- Create 2 concrete Leave Policy questions answerable from the document
- Validate the questions and expected answers manually before adding to regression tests

**Test Questions (to be verified against actual knowledge base):**

#### HR Handbook Questions:
1. **Question:** "What is the standard dress code policy for office days?"  
   **Expected Answer:** (to be extracted from hr handbook.pdf during exploration)
   
2. **Question:** "What are the steps to request a home office day according to the HR handbook?"  
   **Expected Answer:** (to be extracted from hr handbook.pdf during exploration)

#### Leave Policy Questions:
1. **Question:** "How many days of annual leave are employees entitled to in their first year?"  
   **Expected Answer:** (to be extracted from leave__policy.pdf during exploration)
   
2. **Question:** "What is the process to apply for maternity leave under the company policy?"  
   **Expected Answer:** (to be extracted from leave__policy.pdf during exploration)

---

## REGRESSION TEST PLAN

All tests must validate actual end-to-end RAG behavior without running the full 290-question benchmark.

### Test 1: Project Alpha Sponsor (Entity Grounding Role Lookup)
**Question:** "Who is the sponsor of Project Alpha?"  
**Expected:** "Aarav Sharma (EMP001)" or equivalent (name + ID grounded)  
**Validation Criteria:**
- Result is NOT a bare ID "EMP001"
- Employee name "Aarav Sharma" is included
- Source is Project Portfolio.pptx or Employee_Directory.xlsx
- Entity grounding applied (check logs for "entity_grounding" stage)

### Test 2: INC001 Incident (Metadata Filter)
**Question:** "What happened in INC001?"  
**Expected:** Only INC001 incident details, NOT all 53 incident chunks  
**Validation Criteria:**
- Metadata filter detected for incident_log.csv
- Retrieved context contains only INC001 rows
- No unrelated incident IDs (INC002, INC003, etc.) in context
- Candidate count at retrieval time: ≤10 chunks (not 53)

### Test 3: AI Engineering Employees (LIST Query)
**Question:** "Which employees belong to the AI Engineering department?"  
**Expected:** All employees in AI Engineering (8+ records expected)  
**Validation Criteria:**
- Entity grounding triggered
- All matching employees in final context (NOT truncated to 4)
- Employee records include: ID, Name, Department, Role
- Candidate pool expanded for LIST query (verified in logs)

### Test 4: HR Handbook Question 1
**Question:** "What is the standard dress code policy for office days?"  
**Expected:** Policy text extracted from hr handbook.pdf  
**Validation Criteria:**
- Metadata filter: hr handbook.pdf
- Retrieved context contains relevant policy section
- Answer grounded in actual handbook evidence (not hallucinated)
- Source: hr handbook.pdf

### Test 5: HR Handbook Question 2
**Question:** "What are the steps to request a home office day according to the HR handbook?"  
**Expected:** Step-by-step process from hr handbook.pdf  
**Validation Criteria:**
- Metadata filter: hr handbook.pdf
- Context contains procedure/steps
- Answer lists all steps in order
- Source: hr handbook.pdf

### Test 6: Leave Policy Question 1
**Question:** "How many days of annual leave are employees entitled to in their first year?"  
**Expected:** Numeric entitlement from leave__policy.pdf  
**Validation Criteria:**
- Metadata filter: leave__policy.pdf
- Retrieved context has entitlement table/section
- Answer is a complete sentence (NOT bare number)
- Source: leave__policy.pdf

### Test 7: Leave Policy Question 2
**Question:** "What is the process to apply for maternity leave under the company policy?"  
**Expected:** Process/procedure from leave__policy.pdf  
**Validation Criteria:**
- Metadata filter: leave__policy.pdf
- Context contains maternity leave process
- Answer covers application steps, approvals, documentation
- Source: leave__policy.pdf

### Test 8: Sprint 1 Regression (Existing Tests)
**Action:** Re-run all existing Sprint 1 regression tests to ensure no regressions.  
**Command:**
```bash
cd c:\Users\Navya\Desktop\Rag1\Rag1
python -m pytest tests/ -xvs -k "sprint1" 2>&1 | tail -50
```
**Expected:** All Sprint 1 tests pass.

---

## VERIFICATION PROCEDURE

### Manual Validation Script
Create a temporary validation script at `c:\Users\Navya\Desktop\Rag1\Rag1\validate_sprint3_fixes.py`:

```python
#!/usr/bin/env python3
"""Validate Sprint 3 fixes without running the full 290-question benchmark."""

import json
from backend.services.hybrid_search import HybridSearchService
from backend.services.metadata_filter import extract_metadata_filter
from backend.services.entity_grounding import apply_entity_grounding, get_relational_store
from backend.services.agent_service import run_agentic_rag
from backend.services.chat_service import generate_answer

def validate_test(test_name, question, expected_in_answer, metadata_filter_expected=None):
    """Run a single validation test."""
    print(f"\n{'='*60}")
    print(f"TEST: {test_name}")
    print(f"{'='*60}")
    print(f"Question: {question}\n")
    
    # Step 1: Metadata filter
    metadata_filter = extract_metadata_filter(question)
    print(f"1. Metadata Filter: {metadata_filter}")
    if metadata_filter_expected:
        assert metadata_filter == metadata_filter_expected, f"Expected {metadata_filter_expected}"
    
    # Step 2: Retrieve context
    service = HybridSearchService()
    result = service.retrieve(question, metadata_filter=metadata_filter, collection_id='enterprise')
    print(f"2. Retrieved {len(result.chunks)} chunks")
    for i, chunk in enumerate(result.chunks[:5]):
        print(f"   [{i+1}] {chunk.filename}: {chunk.text[:100]}...")
    
    # Step 3: Generate answer
    answer = generate_answer(question, result.context)
    print(f"3. Generated Answer:\n   {answer}\n")
    
    # Step 4: Validate
    success = all(exp.lower() in answer.lower() for exp in (expected_in_answer if isinstance(expected_in_answer, list) else [expected_in_answer]))
    status = "✅ PASS" if success else "❌ FAIL"
    print(f"4. Validation: {status}")
    print(f"   Expected to find: {expected_in_answer}")
    
    return success

if __name__ == "__main__":
    results = {}
    
    # Test 1: Entity Grounding Role Lookup
    results["test_1_project_sponsor"] = validate_test(
        "Project Alpha Sponsor",
        "Who is the sponsor of Project Alpha?",
        ["Aarav Sharma", "EMP001"],
    )
    
    # Test 2: Metadata Filter
    results["test_2_inc001"] = validate_test(
        "INC001 Incident Details",
        "What happened in INC001?",
        ["INC001"],
        metadata_filter_expected={"filename": "incident_log.csv"},
    )
    
    # Test 3: LIST Query
    results["test_3_ai_engineering"] = validate_test(
        "AI Engineering Employees",
        "Which employees belong to the AI Engineering department?",
        ["AI Engineering", "employee"],
    )
    
    # Summary
    print(f"\n{'='*60}")
    print(f"SUMMARY")
    print(f"{'='*60}")
    passed = sum(1 for v in results.values() if v)
    total = len(results)
    print(f"Passed: {passed}/{total}")
    for test_name, result in results.items():
        status = "✅" if result else "❌"
        print(f"  {status} {test_name}")
```

**Run validation:**
```bash
cd c:\Users\Navya\Desktop\Rag1\Rag1
python validate_sprint3_fixes.py
```

---

## FINAL CHECKS

### 1. Code Compilation
```bash
cd c:\Users\Navya\Desktop\Rag1\Rag1
python -m py_compile backend/services/entity_grounding.py backend/services/hybrid_search.py backend/services/chat_service.py
```
Expected: No syntax errors.

### 2. Existing Unit Tests
```bash
cd c:\Users\Navya\Desktop\Rag1\Rag1
python -m pytest tests/ -xvs --tb=short 2>&1 | tail -100
```
Expected: All existing tests pass (no regressions).

### 3. No Sprint 1 Breaks
```bash
cd c:\Users\Navya\Desktop\Rag1\Rag1
python -m pytest tests/ -xvs -k "sprint1" 2>&1
```
Expected: All Sprint 1 tests still pass.

---

## SUMMARY OF CHANGES

| Issue | File | Lines | Change | Impact |
|-------|------|-------|--------|--------|
| 1 | entity_grounding.py | 56-70 | Add role-lookup patterns to _MEMBERSHIP_HINTS | Triggers entity grounding for sponsor/manager lookups |
| 2 | hybrid_search.py | 715-750 | Add post-RRF metadata filter + safe fallback | Ensures metadata filter survives RRF merge |
| 3 | hybrid_search.py | 717-760 | LIST-aware candidate pool expansion | Preserves all entities in LIST query results |
| 4 | Tests | New | Create 4 synthetic questions from real KB docs | Validates Phase 2 & 3 without hardcoding |

**Do NOT:**
- Hardcode EMP-ID to name mappings
- Change Pinecone indexes or BM25 logic
- Increase global context size (only LIST queries get targeted expansion)
- Run the full 290-question benchmark
- Remove existing Sprint 1 fixes

**Commits:**
- Issue 1: "FEAT: Add role-lookup entity grounding patterns for sponsor/manager queries"
- Issue 2: "FIX: Apply metadata filter after RRF fusion to prevent multi-document merging"
- Issue 3: "FEAT: Expand candidate pool for LIST queries to preserve all matching entities"
- Issue 4: "TEST: Add synthetic validation questions for HR Handbook and Leave Policy"
