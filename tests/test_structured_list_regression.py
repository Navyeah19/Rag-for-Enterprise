"""Phase 1 regression: a detector-confirmed record ask renders the full table.

Each test pins one requirement of the structured-retrieval regression fix:

* "list all records" retrieves every record of the matched tables instead of
  an empty top-k sample;
* a structured join carries the related records and cites both sources;
* an incident predicate filters to exactly the matching incidents;
* project membership lists exactly that project's members;
* a genuinely unstructured list keeps its document results untouched;
* an explicit filter that matches nothing never widens into unfiltered rows.

All corpora are synthetic and retrieval runs with ``use_semantic=False``.
"""

from backend.services.cache_service import BM25CorpusCache
from backend.services.chat_service import extract_authoritative_table
from backend.services.hybrid_search import HybridSearchService


class _FakeReranker:
    def predict(self, pairs):
        return [len(document) for _, document in pairs]


def _schema_chunk(chunk_id, title, headers, filename, sid):
    return {
        "id": chunk_id,
        "text": f"{title}\nColumns\n" + "\n".join(headers),
        "filename": filename,
        "path": filename,
        "metadata": {
            "doc_type": "table_schema",
            "structured_id": sid,
            "headers": headers,
            "document_title": title,
            "sheet": "Sheet1",
        },
    }


def _row_chunk(chunk_id, title, headers, filename, sid, row, values):
    fields = "\n".join(f"{header}: {value}" for header, value in zip(headers, values))
    return {
        "id": chunk_id,
        "text": f"This record comes from the {title}.\n{fields}\nSheet: Sheet1",
        "filename": filename,
        "path": filename,
        "metadata": {
            "doc_type": "table_row",
            "structured_id": sid,
            "headers": headers,
            "document_title": title,
            "sheet": "Sheet1",
            "row": row,
        },
    }


def _document_chunk(chunk_id, text, filename):
    return {
        "id": chunk_id,
        "text": text,
        "filename": filename,
        "path": filename,
        "metadata": {"doc_type": "pdf_text", "source_type": "document", "page": 1},
    }


def _service(tmp_path, chunks):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks("enterprise", chunks)
    return service


def _retrieve(service, question):
    return service.retrieve(question, collection_id="enterprise", use_semantic=False)


# ── 1. "List all records" returns the complete record set ────────────────────

def test_list_all_records_returns_every_row(tmp_path):
    headers = ["Name", "Amount"]
    chunks = [
        _schema_chunk("schema", "Records", headers, "records.csv", "rec"),
        _row_chunk("r2", "Records", headers, "records.csv", "rec", 2, ["Alpha", 10]),
        _row_chunk("r3", "Records", headers, "records.csv", "rec", 3, ["Beta", 20]),
        _row_chunk("r4", "Records", headers, "records.csv", "rec", 4, ["Gamma", 30]),
    ]
    service = _service(tmp_path, chunks)

    result = _retrieve(service, "List all records")

    rows = [c for c in result.chunks if c.metadata.get("doc_type") == "table_row"]
    assert {c.id for c in rows} == {"r2", "r3", "r4"}
    assert all(c.metadata.get("requirement") == "structured" for c in rows)


# ── 2. A structured join returns the related records and both sources ────────

def _assignments_and_directory(tmp_path):
    a_headers = ["record_id", "project_role"]
    b_headers = ["record_id", "department"]
    chunks = [
        _schema_chunk("a-schema", "Assignments", a_headers, "assignments.csv", "sid-a"),
        _row_chunk("a1", "Assignments", a_headers, "assignments.csv", "sid-a", 2, ["R1", "Engineer"]),
        _row_chunk("a2", "Assignments", a_headers, "assignments.csv", "sid-a", 3, ["R9", "Analyst"]),
        _schema_chunk("b-schema", "Directory", b_headers, "directory.csv", "sid-b"),
        _row_chunk("b1", "Directory", b_headers, "directory.csv", "sid-b", 2, ["R1", "Engineering"]),
    ]
    return _service(tmp_path, chunks)


def test_structured_join_returns_related_records(tmp_path):
    service = _assignments_and_directory(tmp_path)

    result = _retrieve(service, "list all assignments")

    join_notes = [c for c in result.chunks if c.metadata.get("doc_type") == "table_join"]
    assert join_notes
    assert "department: Engineering (from directory.csv)" in join_notes[0].text
    related = [
        c for c in result.chunks
        if c.metadata.get("doc_type") == "table_row" and c.metadata.get("join_of") == "sid-a"
    ]
    assert [c.id for c in related] == ["b1"]
    assert {"assignments.csv", "directory.csv"} <= set(result.citations)


# ── 3. An incident predicate filters to exactly the matching incidents ───────

def test_incident_team_filter_keeps_only_that_team(tmp_path):
    headers = ["Incident ID", "Incident Type", "Severity", "Assigned Team", "Status"]
    rows = [
        ["INC001", "Phishing", "High", "Cyber Security", "Open"],
        ["INC002", "Malware", "Low", "Cloud Engineering", "Resolved"],
        ["INC003", "Phishing", "Medium", "Cyber Security", "Open"],
    ]
    chunks = [
        _schema_chunk("inc-schema", "Incident Register", headers, "incident_register.xlsx", "inc"),
        *(
            _row_chunk(f"inc{index}", "Incident Register", headers,
                       "incident_register.xlsx", "inc", index + 1, values)
            for index, values in enumerate(rows, start=2)
        ),
    ]
    service = _service(tmp_path, chunks)

    result = _retrieve(
        service,
        "Which incidents are assigned to the Cyber Security team, "
        "and what are their current statuses?",
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    assert "INC001" in table and "INC003" in table
    assert "INC002" not in table
    assert "incident_register.xlsx" in result.citations


# ── 4. Project membership lists exactly that project's members ───────────────

def test_project_membership_lists_only_that_project(tmp_path):
    alloc_headers = [
        "Employee ID", "Project ID", "Project Name", "Project Role",
        "Allocation (%)", "Reporting Manager",
    ]
    allocations = [
        ["EMP001", "PRJ001", "Project Falcon", "Engineer", 100, "EMP009"],
        ["EMP002", "PRJ002", "Project Gemini", "Analyst", 80, "EMP009"],
        ["EMP003", "PRJ001", "Project Falcon", "Manager", 60, "EMP009"],
    ]
    dir_headers = ["Employee ID", "Department", "Designation"]
    directory = [
        ["EMP001", "Engineering", "Developer"],
        ["EMP002", "Research", "Scientist"],
        ["EMP003", "Engineering", "Manager"],
    ]
    chunks = [
        _schema_chunk("alloc-schema", "Project Allocation", alloc_headers,
                      "allocations.xlsx", "alloc"),
        *(
            _row_chunk(f"alloc{index}", "Project Allocation", alloc_headers,
                       "allocations.xlsx", "alloc", index + 1, values)
            for index, values in enumerate(allocations, start=2)
        ),
        _schema_chunk("dir-schema", "Employee Directory", dir_headers,
                      "directory.xlsx", "dir"),
        *(
            _row_chunk(f"dir{index}", "Employee Directory", dir_headers,
                       "directory.xlsx", "dir", index + 1, values)
            for index, values in enumerate(directory, start=2)
        ),
    ]
    service = _service(tmp_path, chunks)

    result = _retrieve(service, "Which employees are allocated to Project Falcon?")
    rendered = result.context or ""

    assert "EMP001" in rendered and "EMP003" in rendered, rendered[:400]
    assert "EMP002" not in rendered
    assert "Project Gemini" not in rendered
    assert "allocations.xlsx" in result.citations


# ── 5. A genuinely unstructured list keeps its document results ──────────────

def test_unstructured_list_keeps_document_results(tmp_path):
    policy = (
        "Global leave policy: leave values in this policy require HR "
        "confirmation before they take effect."
    )
    dir_headers = ["Employee ID", "Department", "Designation"]
    chunks = [
        _document_chunk("policy:p1", policy, "leave_policy.pdf"),
        _schema_chunk("dir-schema", "Employee Directory", dir_headers,
                      "directory.csv", "dir"),
        _row_chunk("dir2", "Employee Directory", dir_headers, "directory.csv", "dir",
                   2, ["EMP001", "Engineering", "HR Director"]),
    ]
    service = _service(tmp_path, chunks)

    result = _retrieve(
        service,
        "Which leave-policy values require HR confirmation before official implementation?",
    )
    rendered = result.context or ""

    assert "AUTHORITATIVE TABLE" not in rendered
    assert "require HR" in rendered
    assert "leave_policy.pdf" in result.citations


# ── 6. An explicit filter matching nothing never widens the record set ───────

def test_empty_explicit_filter_returns_no_unfiltered_records(tmp_path):
    alloc_headers = [
        "Employee ID", "Project ID", "Project Name", "Project Role",
        "Allocation (%)", "Reporting Manager",
    ]
    allocations = [
        ["EMP001", "PRJ001", "Project Falcon", "Engineer", 100, "EMP009"],
        ["EMP002", "PRJ002", "Project Gemini", "Analyst", 80, "EMP009"],
    ]
    chunks = [
        _schema_chunk("alloc-schema", "Project Allocation", alloc_headers,
                      "allocations.xlsx", "alloc"),
        *(
            _row_chunk(f"alloc{index}", "Project Allocation", alloc_headers,
                       "allocations.xlsx", "alloc", index + 1, values)
            for index, values in enumerate(allocations, start=2)
        ),
    ]
    service = _service(tmp_path, chunks)

    result = _retrieve(service, "Which employees have an allocation below 1%?")
    rendered = result.context or ""

    assert "EMP001" not in rendered
    assert "EMP002" not in rendered
    assert "Project Falcon" not in rendered and "Project Gemini" not in rendered
