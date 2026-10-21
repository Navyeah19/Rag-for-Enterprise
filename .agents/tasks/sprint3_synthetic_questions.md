# Sprint 3 Synthetic Validation Questions

## Purpose
These questions are created from actual knowledge base documents to validate Phase 2 (HR Handbook) and Phase 3 (Leave Policy) without using the official 290-question benchmark.

**Important:** These questions are NOT added to the official evaluation dataset.

---

## HR Handbook Questions

### SYN-HR-001: Standard Working Hours Expectations
**Question:**
"What are the standard expectations for working hours?"

**Source Document:**
hr handbook.pdf

**Expected Answer:**
"Follow the assigned working schedule, be available during required team collaboration hours, inform the reporting manager about planned schedule changes, and record attendance where required."

**Verification Notes:**
- Must be grounded in the actual HR handbook
- Should mention schedule, collaboration hours, manager notification, and attendance recording
- Do NOT hardcode the answer
- Retrieved context must come from hr handbook.pdf only (metadata filter)

---

### SYN-HR-002: Absence Notification Procedure
**Question:**
"What should an employee do if they cannot attend work unexpectedly?"

**Source Document:**
hr handbook.pdf

**Expected Answer:**
"Notify their reporting manager as soon as reasonably possible."

**Verification Notes:**
- Must emphasize immediate manager notification
- Should mention 'reasonably possible' timing constraint
- Do NOT hardcode the answer
- Retrieved context must come from hr handbook.pdf only (metadata filter)

---

## Leave Policy Questions

### SYN-LEAVE-001: Annual Leave Entitlement
**Question:**
"How many annual leave days do employees receive?"

**Source Document:**
leave__policy.pdf

**Expected Answer:**
"24 days of annual leave per calendar year."

**Verification Notes:**
- Must be a complete sentence (not just "24 days")
- Should include the timeframe (calendar year)
- Do NOT hardcode the answer
- Retrieved context must come from leave__policy.pdf only (metadata filter)

---

### SYN-LEAVE-002: Sick Leave Carry-Forward Policy
**Question:**
"Does sick leave carry forward to the next year?"

**Source Document:**
leave__policy.pdf

**Expected Answer:**
"No. Unused sick leave does not carry forward to the next calendar year."

**Verification Notes:**
- Must clearly state that carry-forward is NOT allowed
- Should mention both the policy and the timeframe
- Do NOT hardcode the answer
- Retrieved context must come from leave__policy.pdf only (metadata filter)

---

## Validation Procedure

For each question, the regression test will verify:

1. **Metadata Filter Detection:**
   - HR questions: `extract_metadata_filter()` returns `{"filename": "hr handbook.pdf"}`
   - Leave questions: `extract_metadata_filter()` returns `{"filename": "leave__policy.pdf"}`

2. **Retrieved Context:**
   - Only chunks from the expected source document
   - No chunks from unrelated documents (e.g., employee directory, project portfolio)
   - Context contains the required factual evidence

3. **Final Answer:**
   - Complete, self-contained sentence(s)
   - Not a bare number or fragment
   - Grounded in retrieved evidence
   - Matches expected answer semantically

4. **Citation Correctness:**
   - Evidence is from the correct source file
   - Source is cited in the final answer

---

## Registration

These questions are used ONLY for Sprint 3 focused regression testing.

They will NOT be:
- Added to `evaluation_dataset.json`
- Included in the 290-question benchmark
- Used for official system evaluation

They WILL be:
- Referenced in `sprint3_regression.py`
- Results recorded in `sprint3_regression_results.md`
- Used to validate Fixes #1, #2, and #4
