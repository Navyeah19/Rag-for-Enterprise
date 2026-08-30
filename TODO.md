# Structured Document Ingestion & Retrieval Fix

## Goal
Fix retrieval so queries like "List all employees" retrieve `Employee_Directory.xlsx`
instead of unrelated PDFs — using a **generic** schema-driven approach (no hardcoded rules).

## Plan Steps
- [x] 1. Analyze pipeline (document_loader, chunking, hybrid_search, pinecone, routers)
- [x] 2. Inspect Employee_Directory.xlsx structure
- [x] 3. Create `backend/services/structured_loader.py` (row + schema documents)
- [x] 4. Wire `document_loader.py` to use structured loader for CSV/XLSX
- [x] 5. Wire `upload_session_service.py` to use structured loader for CSV/XLSX
- [x] 6. Add `structure_boost_weight` to `config.py`
- [x] 7. Add schema-driven boost in `hybrid_search.py`
- [x] 8. Verify citations point to filename/sheet/row
- [x] 9. Add tests to `tests/test_hybrid_search.py`
- [x] 10. Run tests and verify

## Architecture Changes
- New generic structured loader producing row + per-sheet schema documents.
- Schema documents embedded so queries match the whole table.
- Schema-driven ranking boost applied to rows sharing the schema's structured_id.

## Verification
- `load_documents()` produces 1 schema chunk + 50 row chunks for Employee_Directory.xlsx.
- Schema chunk text: "Employee Directory - Sheet / Columns / Employee ID / Name / Department..."
- Row chunk text: "This record comes from the Employee Directory - Sheet. Employee ID: EMP001..."
- `_table_boost` reorders `['pdf', 'row1', 'schema']` -> `['row1', 'schema', 'pdf']` (employee row above unrelated PDF).
- Citation location resolves to `Sheet Employees, row 3`.
- All modified files compile (`py_compile` OK).
