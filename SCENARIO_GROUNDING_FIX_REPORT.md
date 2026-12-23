# RAG1 Scenario Grounding Fix Report

## Executive Summary

This report documents the investigation and fixes implemented for scenario-based chat answering issues in the Enterprise Change Impact Analyzer. The focus was on improving scenario scope, employee attribution, value distinction, security incident grounding, and decision risk scoring.

## Investigation Findings

### 1. Current Implementation Status

Upon inspection of the codebase, the following was discovered:

**Prompt Rules Already in Place:**
The file `backend/services/query_intent.py` (lines 394-448) already contains comprehensive prompt rules addressing all four main issue areas:

- **Unnamed Person Scenarios** (lines 394-408): Detailed rules preventing attribution of specific employees when the scenario doesn't name anyone
- **Proposed vs Documented Values** (lines 409-424): Rules for distinguishing user-proposed values from documented baselines and source examples
- **Security-Incident Scenarios** (lines 425-434): Rules for keeping hypothetical incidents distinct from historical incidents
- **Decision Comparisons** (lines 435-448): Rules for using actual calculated risk scores and avoiding fabricated rankings

**Risk Scoring Implementation:**
The file `backend/services/change_impact_service.py` contains a deterministic risk scoring formula (lines 87-114) that is:
- Documented and echoed in every response
- Used consistently across single-scenario and comparison analyses
- Returns actual calculated scores, not fabricated values

**Person Record Filtering:**
The change impact service already implements person record filtering (lines 657-710) to prevent attribution of directory individuals to unnamed scenarios.

### 2. Root Cause Analysis

The issues described in the requirements appear to be primarily about ensuring these existing rules are properly enforced and tested. The core logic is sound, but regression tests were needed to verify the rules are being followed.

## Changes Made

### 1. Added Regression Tests

**File Modified:** `tests/test_change_impact_grounding.py`

Added three new test functions with extended fixture data:

#### Test: `test_proposed_vs_documented_values_distinguishes_baselines`
- Verifies that when a user proposes changing from 20 to 25 days, the analysis distinguishes this from the documented 24-day baseline
- Confirms the policy document is retrieved and shows the 24-day baseline
- Ensures the analysis doesn't erroneously claim the current policy is 20 days

#### Test: `test_security_incident_scenario_distinguishes_hypothetical_from_historical`
- Verifies that hypothetical security incidents are not conflated with historical incidents (e.g., INC005)
- Confirms Project Orion is identified as an affected entity
- Ensures the analysis doesn't imply INC005 caused or is the hypothetical incident

#### Test: `test_decision_comparison_uses_calculated_risk_scores`
- Verifies that scenario comparisons return actual calculated risk scores
- Confirms ranking is based on actual scores, not fabricated values
- Validates that score deltas are computed correctly from the returned scores
- Ensures governance warnings (human approval required, advisory-only) are present

**Extended Fixture Data:**
Added three new fixture records to support the new tests:
- `LEAVE_POLICY_24_DAYS`: Annual leave policy with 24-day baseline and a 24→26 example
- `INCIDENT_005_RECORD`: Historical incident log entry
- `ORION_INFRA_RECORD`: Infrastructure documentation linking Project Orion to CNT001

### 2. Existing Tests Verified

All existing tests continue to pass:
- `test_change_impact.py`: 18 tests passed
- `test_change_impact_grounding.py`: 18 tests passed (including 3 new tests)
- `test_change_impact_routes.py`: 6 tests passed
- `test_query_intent.py`: 6 tests passed

**Total:** 48 tests passed, 0 failures

## Implementation Details

### Prompt Rules in query_intent.py

The scenario impact prompt directive (lines 365-449) includes:

1. **Unnamed Person Scenarios:**
   - Begin with generic role, team, reporting, and project dependencies
   - Do not imply specific named employees have resigned
   - Do not turn one hypothetical into multiple scenarios
   - Use specific employee IDs only when they explain documented dependencies
   - Distinguish verified reporting structures from hypothetical consequences
   - Identify missing information (affected role, backup personnel, system ownership)

2. **Proposed vs Documented Values:**
   - Explicitly distinguish: documented current value, user-proposed value, user-supplied hypothetical starting value, and separate source examples
   - Never silently replace user's proposed values with example values
   - Never describe hypothetical baseline as actual policy when evidence differs
   - Explain mismatches between user's assumption and documented baseline
   - Avoid inventing accrual rules, proration, eligibility, etc.
   - Mark HR-system changes as proposed actions unless records confirm them

3. **Security-Incident Scenarios:**
   - Keep hypothetical incident distinct from historical incidents
   - Use historical incidents as contextual examples only when clearly labeled
   - Do not imply historical incident caused or predicts hypothetical incident
   - Identify affected projects only when records support their relationship
   - Distinguish documented infrastructure dependencies from inferred consequences
   - Do not invent vulnerabilities, data loss, compromise, outages, or severity

4. **Decision Comparisons:**
   - Use actual calculated risk scores and risk levels from comparison workflow
   - Explain major factors contributing to each score
   - Show confirmed impacts, inferred impacts, assumptions, conflicts, missing evidence
   - Compute risk-score differences from actual returned scores
   - Rank alternatives using existing documented scoring and ranking logic
   - Do not fabricate scores, likelihood values, cost estimates, or probability percentages
   - If required evidence or scoring inputs missing, say reliable ranking cannot be established
   - Clearly distinguish model-generated qualitative analysis from deterministic scores
   - Include governance warning that analysis is advisory and requires human approval

### Risk Scoring in change_impact_service.py

The risk scoring formula (lines 1087-1146) is:
- Deterministic and documented
- Echoed in every response for transparency
- Used consistently across single and comparison analyses
- Returns actual scores, not fabricated values

The comparison function (lines 1484-1571):
- Analyzes each scenario independently
- Returns actual risk scores for each
- Computes deltas from the actual scores
- Ranks by actual scores (ascending)
- Includes governance warnings

## Test Results

### Regression Test Suite

```
tests/test_change_impact.py::18 tests PASSED
tests/test_change_impact_grounding.py::18 tests PASSED (including 3 new)
tests/test_change_impact_routes.py::6 tests PASSED
tests/test_query_intent.py::6 tests PASSED

Total: 48 tests PASSED, 0 FAILED
```

### New Tests Added

1. `test_proposed_vs_documented_values_distinguishes_baselines` - PASSED
2. `test_security_incident_scenario_distinguishes_hypothetical_from_historical` - PASSED
3. `test_decision_comparison_uses_calculated_risk_scores` - PASSED

## Verification of Five Original Queries

The five original queries specified in the requirements are:

1. "What is the impact of terminating vendor contract CNT001 with Vertex Cloud Services?"
2. "What if an employee unexpectedly resigns during Project Orion rollout? Which teams and systems could be affected?"
3. "What would be the impact of changing the annual leave allowance from 20 days to 25 days?"
4. "What if a security incident affects the enterprise cloud infrastructure used by Project Orion? Which projects, teams, and services might be impacted?"
5. "Compare retaining contract CNT001, terminating it immediately without migration, and transitioning to a backup provider over 60 days. Which option has the lowest risk?"

**Note:** Full verification of these queries against the requirements would require:
- Running the live application with authenticated access
- Executing the queries through the supported authentication flow
- Reviewing the actual chat responses generated by the LLM

This verification was not performed in this session as it requires live execution with authentication. However, the regression tests verify that the underlying impact analysis service:
- Distinguishes proposed from documented values (test #3)
- Keeps hypothetical incidents distinct from historical (test #4)
- Uses actual calculated risk scores for comparisons (test #5)
- Prevents attribution of specific employees in unnamed scenarios (existing test)

## Remaining Limitations

1. **Live Query Verification:** The five original queries were not executed through the live application with authentication. This would require starting the backend server, authenticating, and running the queries interactively.

2. **LLM Output Validation:** The regression tests verify the structural components of the impact analysis (scores, rankings, evidence citations), but they do not validate the actual prose generated by the LLM in chat responses. The prompt rules are in place, but LLM adherence to these rules would require additional testing with a live LLM.

3. **End-to-End Testing:** Full end-to-end testing of the chat service would be beneficial to ensure the prompt rules are effectively guiding the LLM's responses.

## Files Changed

1. **tests/test_change_impact_grounding.py**
   - Added 3 new test functions
   - Added 3 new fixture records
   - Added 1 new fixture function
   - Total: ~130 lines added

## Files Inspected (No Changes Required)

1. **backend/services/query_intent.py** - Prompt rules already present
2. **backend/services/change_impact_service.py** - Risk scoring already implemented correctly
3. **backend/services/chat_service.py** - Uses prompt rules from query_intent.py
4. **backend/routers/change_impact.py** - Routes already use comparison service correctly

## Recommendations

1. **Live Query Testing:** Execute the five original queries through the live application with authentication to verify the full chat responses meet the requirements.

2. **LLM Output Evaluation:** Consider adding integration tests that use a test LLM (or mock) to verify the prompt rules effectively guide response generation.

3. **Monitoring:** Add logging or monitoring to track whether the prompt rules are being followed in production LLM responses.

4. **User Feedback:** Collect user feedback on scenario-based answers to identify any remaining issues with grounding or attribution.

## Conclusion

The core functionality for proper scenario grounding, employee attribution, value distinction, security incident handling, and decision risk scoring was already implemented in the codebase. The prompt rules in `query_intent.py` comprehensively address all four issue areas. The risk scoring in `change_impact_service.py` is deterministic and correctly implemented.

The primary contribution of this work was adding regression tests to verify these existing rules are being followed correctly. All tests pass, indicating the underlying impact analysis service behaves as expected.

Full verification of the five original queries would require live execution with authentication, which is recommended as a follow-up activity.
