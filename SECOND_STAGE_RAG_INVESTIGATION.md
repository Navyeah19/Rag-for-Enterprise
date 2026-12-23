# Second-stage RAG investigation

## Findings and fixes

### Security incident response

The initial query already retrieved both a revised security-policy passage and incident rows, but the answer context was assembled from a top-k mixture. The incident-record expansion strongly favored incident-log chunks, and the general query also returned meeting-minutes and data-quality material. No query-level metadata filter applied to the exact test prompt; the Pinecone/BM25 corpus is in the `enterprise` workspace, and its chunk metadata has no per-document permission field that could explain the omission.

The final context now reserves evidence for the high-severity incident records and focused response/escalation passages. It uses the authoritative incident table, the revised security policy's incident-reporting section, the service-desk runbook's escalation section, and the meeting decision about high-severity alert review. The unrelated `data_quality_exceptions.csv` result is excluded from answer context.

Verified high-severity rows are `incident_log.csv` rows 2, 4 and 6: `INC001` and `INC005` are marked Resolved; `INC003` is marked Investigating. Policy evidence is `03_IT_Information_Security_Policy_Revised.pdf`, page 2, section 8. Escalation evidence is `03_IT_Service_Desk_Operations_Runbook_Revised.pdf`, page 3, section 3. The recorded high-severity investigation and Cyber Security review decision is in `05_Sprint_Meeting_Minutes_Revised.md`, chunk 7 / Orion meeting section.

The policy says incident records *may contain* specified fields; it does not make every field mandatory in the wording retrieved. The answer must preserve that distinction. The CSV's current schema records Incident ID, Employee ID, Project ID, Incident Date, Incident Type, Severity, Description, Detection Method, Assigned Team, Status and Resolution Date.

### Project Orion contingency

Live CrossEncoder reranking placed broad sprint-minute chunks ahead of the specific Orion action list. The selected chunks combined the Orion scenario with unrelated QA authority and expenditure guidance. The response therefore cited contamination while omitting the complete Orion roster and the useful action dates.

The final context now includes all 17 Orion allocation rows and source row numbers, the employee-directory schema, Orion action due dates/statuses, and only the relevant unavailability/milestone guidance from the meeting minutes. The directory columns include Designation but no Skills or Availability field. The retrieved records do not identify which engineer is absent, a confirmed two-week availability state for another employee, a replacement, an overall delivery deadline, or the full dependency chain. Active allocation percentages and titles are not evidence of availability or replacement suitability.

Allocation references are `project_allocation.xlsx` rows 22–28, 34–39 and 48–51. Orion action owners and due dates are in the revised sprint minutes, chunk 7. The general coverage guidance is in chunks 19–20; unrelated QA and expenditure sentences are removed from the final context.

### Alpha + Orion exhaustive roster

Both the structured filter and entity-grounding path extracted only the first `Project …` expression, so the exact query resolved Project Alpha and stopped before Project Orion. The multi-project path now resolves every named project independently, groups rows before answer generation, and includes a source row on each record.

The verified result is 16 Project Alpha rows and 17 Project Orion rows, all from `project_allocation.xlsx`:

- Alpha: rows 2, 3, 6, 8–15, 17–18, 29–30 and 33.
- Orion: rows 22–28, 34–39 and 48–51.

Every row includes Employee ID, role, allocation percentage, reporting-manager ID, assignment status and source row. Spreadsheet rows are not truncated by semantic top-k.

## Trace and test results

The exact query text, generated query expansions, live Pinecone dense scores, BM25 scores, RRF scores, CrossEncoder scores, returned chunk excerpts, planner route and complete final context are in [SECOND_STAGE_RAG_TRACE.md](./SECOND_STAGE_RAG_TRACE.md). The multi-project query uses the exact structured route, so Pinecone/BM25/RRF/CrossEncoder are intentionally bypassed for that request; its complete row result is traced instead.

The focused suite passed: 16 tests across the new stage-two tests and `test_agentic_rag.py`. The full `test_retrieval_optimization.py` module still has 4 failures in unrelated existing checks (semantic mock signature, configured context limit expectation, and two broad-retrieval mock/rerank cases); 14 tests in that module passed. The prior security metadata-filter regression now passes.

The exact retrieval pipeline was rerun against the configured Pinecone index and CrossEncoder without changing either. A browser/UI and LLM-generation replay was not available: no local app listener accepted the connection. The supplied trace therefore records the live retrieval pipeline and exact LLM context, not a newly generated model answer.
