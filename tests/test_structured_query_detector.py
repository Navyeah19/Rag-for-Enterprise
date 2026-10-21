"""Generic tests for structured-data retrieval detection.

The detector and the complete-record retrieval pass are deliberately free of
domain vocabulary: no company, project, employee, filename, or specific
question is referenced by the implementation, so the fixtures here use the
same neutral, table-agnostic vocabulary.
"""

import re

import pytest

from backend.config import settings
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.structured_query_detector import (
    detect_structured_intent,
    is_structured_query,
)
from backend.routers.workspace_router import _resolve_employee_reference


class _FakeReranker:
    def predict(self, pairs):
        return [len(document) for _, document in pairs]


# ── Detector unit tests ─────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "query",
    [
        "list all records where status is active",
        "show me every row in the table",
        "how many records match the condition",
        "count the entries in the table",
        "what is the total number of records",
        "sum the amounts of all matching rows",
        "what is the total value of the filtered items",
        "filter the records by region",
        "list the items that were updated",
        "which records have a pending state",
        "all entries matching the criteria",
        "give me a complete list of the results",
        "how many rows contain a null value",
        "where status equals active",
        "filtered by amount",
        "all employees in a project",
        "show me all employees in the project",
    ],
)
def test_detects_structured_retrieval_queries(query):
    intent = detect_structured_intent(query)
    assert intent.structured
    assert intent.operation in ("list", "count", "sum", "filter")
    assert intent.hints
    assert is_structured_query(query)


@pytest.mark.parametrize(
    "query",
    [
        "what is the leave policy",
        "summarize the handbook",
        "who is responsible for the report",
        "explain how the system works",
        "where is the office located",
        "list the steps to troubleshoot",
        "describe the floor plan",
        "what is the project overview",
        "give me an overview of the project",
    ],
)
def test_does_not_flag_document_queries(query):
    intent = detect_structured_intent(query)
    assert not intent.structured
    assert intent.operation == "none"
    assert not intent.hints
    assert not is_structured_query(query)


@pytest.mark.parametrize(
    ("query", "operation"),
    [
        ("how many records match the condition", "count"),
        ("count the entries in the table", "count"),
        ("sum the amounts of all matching rows", "sum"),
        ("what is the total value of the filtered items", "sum"),
        ("list all records where status is active", "list"),
        ("filter the records by region", "filter"),
    ],
)
def test_operation_priority(query, operation):
    assert detect_structured_intent(query).operation == operation


@pytest.mark.parametrize(
    "query",
    ["", "   ", None],
)
def test_empty_or_blank_queries_are_not_structured(query):
    assert not detect_structured_intent(query).structured


def test_intent_bool_reflects_detection():
    assert detect_structured_intent("count all records")
    assert not detect_structured_intent("summarize the handbook")


# ── Incident / employee attribute lookups (requirement: narrow ID-gated intent) ──

@pytest.mark.parametrize(
    ("query", "hint"),
    [
        ("Who is involved in incident INC003?", "incident_attribute"),
        ("Which project is associated with incident INC003?", "incident_attribute"),
        ("Which employee is involved in incident INC003?", "incident_attribute"),
        ("What is the project role of the employee involved in INC003?", "incident_attribute"),
        ("Which project and role are associated with incident INC003?", "incident_attribute"),
        ("Who is the reporting manager of employee EMP013?", "employee_attribute"),
        ("What is the status and severity of incident INC003?", "incident_attribute"),
        ("What is the official designation of employee EMP013?", "employee_attribute"),
    ],
)
def test_incident_and_employee_attribute_queries_are_structured_lookups(query, hint):
    """The previously-failing incident/employee attribute questions now route to
    the structured join via the narrow ``lookup`` operation."""
    intent = detect_structured_intent(query)
    assert intent.structured
    assert intent.operation == "lookup"
    assert hint in intent.hints
    assert is_structured_query(query)


@pytest.mark.parametrize(
    "query",
    [
        # Follow-up reference with no identifier: the detector has no
        # conversation state, so it must NOT guess the antecedent.
        "who is the reporting manager of that employee",
        "what is the project role of that employee",
        "who is involved in that incident",
        # Ordinary conceptual questions that mention an employee/project but
        # carry no record identifier.
        "what is the project overview",
        "who is responsible for the report",
        "explain how the incident review process works",
        "what does a reporting manager do",
        "explain how incident INC003 response reviews work",
    ],
)
def test_id_less_questions_are_not_routed_to_structured_lookup(query):
    intent = detect_structured_intent(query)
    assert not intent.structured
    assert intent.operation == "none"
    assert not is_structured_query(query)


def test_lookup_takes_priority_over_generic_list_for_identified_incident():
    """'which project ... incident INC003' also matches the generic list
    construction, but the explicit identifier must win so it resolves to the
    single referenced incident instead of enumerating a set."""
    intent = detect_structured_intent("which project and role are associated with incident INC003")
    assert intent.operation == "lookup"


def test_membership_queries_keep_their_existing_list_intent():
    """Project-roster phrasing without an identifier is untouched (membership
    path, not lookup)."""
    assert detect_structured_intent("Who works on Project Alpha?").operation == "list"
    allocated = detect_structured_intent("Employees allocated to Project Alpha and their roles.")
    assert allocated.operation == "list"
    assert "employee_allocated_to_project" in allocated.hints


def test_follow_up_employee_reference_resolves_only_from_immediate_incident_turn():
    previous = [
        {"role": "user", "content": "Who is involved in incident INC003?"},
        {"role": "assistant", "content": "Siddharth Kapoor (EMP013) is involved in INC003."},
    ]
    is_reference, rewritten = _resolve_employee_reference(
        "Who is the reporting manager of that employee?", previous
    )
    assert is_reference
    assert rewritten == "Who is the reporting manager of employee EMP013?"


def test_follow_up_their_manager_resolves_only_one_immediately_identified_employee():
    previous = [
        {"role": "user", "content": "Who is involved in incident INC003?"},
        {"role": "assistant", "content": "Siddharth Kapoor (EMP013) is involved in INC003."},
    ]
    is_reference, rewritten = _resolve_employee_reference("Who is their manager?", previous)
    assert is_reference
    assert rewritten == "Who is the reporting manager of employee EMP013?"


def test_follow_up_that_manager_resolves_only_explicit_verified_manager_id():
    previous = [
        {"role": "user", "content": "Who is the reporting manager of employee EMP013?"},
        {"role": "assistant", "content": "Project Allocation records reporting manager ID EMP011 for employee EMP013. "
         "Employee Directory identifies EMP011 as Arjun Verma."},
    ]
    is_reference, rewritten = _resolve_employee_reference(
        "Which department does that manager belong to?", previous
    )
    assert is_reference
    assert rewritten == "What is the department of employee EMP011?"


def test_follow_up_that_manager_with_no_explicit_manager_id_requires_clarification():
    previous = [
        {"role": "user", "content": "Who is the reporting manager of employee EMP013?"},
        {"role": "assistant", "content": "The manager is Arjun Verma."},
    ]
    is_reference, rewritten = _resolve_employee_reference(
        "Which department does that manager belong to?", previous
    )
    assert is_reference
    assert rewritten is None


@pytest.mark.parametrize(
    "previous",
    [
        [],
        [{"role": "user", "content": "Who is involved in incident INC003?"}],
        [
            {"role": "user", "content": "Who is involved in incident INC003?"},
            {"role": "assistant", "content": "EMP013 and EMP014 are mentioned."},
        ],
        [
            {"role": "user", "content": "Who is involved in incident INC003?"},
            {"role": "assistant", "content": "EMP013 is involved in INC004."},
        ],
    ],
)
def test_ambiguous_or_stale_employee_follow_up_requires_clarification(previous):
    is_reference, rewritten = _resolve_employee_reference(
        "Who is the reporting manager of that employee?", previous
    )
    assert is_reference
    assert rewritten is None


# ── Complete-record retrieval pass (integration) ────────────────────────────

def _structured_chunk(chunk_id, text, doc_type, sid, headers, row=None):
    metadata = {
        "doc_type": doc_type,
        "structured_id": sid,
        "headers": headers,
        "document_title": "Records",
        "sheet": "Sheet1",
    }
    if row is not None:
        metadata["row"] = row
    return {
        "id": chunk_id,
        "text": text,
        "filename": "records.csv",
        "path": "records.csv",
        "metadata": metadata,
    }


def _table_corpus():
    headers = ["Name", "Amount"]
    chunks = [
        _structured_chunk(
            "schema", "Records\nColumns\nName\nAmount", "table_schema", "sid", headers
        )
    ]
    for index, (name, amount) in enumerate(
        [("Alpha", 10), ("Beta", 20), ("Gamma", 30)], start=2
    ):
        chunks.append(
            _structured_chunk(
                f"row{index}",
                f"This record comes from the Records.\nName: {name}\nAmount: {amount}\nSheet: Sheet1",
                "table_row",
                "sid",
                headers,
                row=index,
            )
        )
    return chunks


def _service(tmp_path, chunks):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks("enterprise", chunks)
    return service


def test_structured_query_returns_every_record(tmp_path):
    """'List all' must not be answered from a top-k sample: all rows are present."""
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve("list all records", use_semantic=False)

    rows = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_row"]
    assert len(rows) == 3
    assert all(chunk.metadata.get("requirement") == "structured" for chunk in rows)


def test_count_query_emits_exact_aggregate_note(tmp_path):
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve("how many records", use_semantic=False)

    notes = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_count"]
    assert notes
    assert "contains 3 data rows" in notes[0].text
    rows = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_row"]
    assert len(rows) == 3


def test_sum_query_emits_aggregate_note(tmp_path):
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve("sum the amounts", use_semantic=False)

    notes = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_sum"]
    assert notes
    assert "total of the 'Amount' column across 3 matching rows" in notes[0].text
    assert "is 60" in notes[0].text


def test_filter_query_returns_full_record_set(tmp_path):
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve("filter the records by region", use_semantic=False)

    rows = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_row"]
    assert len(rows) == 3


def test_metadata_filter_narrows_structured_records(tmp_path):
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve(
        "count all records",
        use_semantic=False,
        metadata_filter={"Name": "Beta"},
    )

    notes = [chunk for chunk in result.chunks if chunk.metadata.get("doc_type") == "table_count"]
    assert notes and "contains 1 data rows" in notes[0].text


def test_non_structured_query_does_not_inject_table_rows(tmp_path):
    """Plain document questions keep normal retrieval; no structured pass."""
    service = _service(tmp_path, _table_corpus())

    result = service.retrieve("summarize the handbook", use_semantic=False)

    assert not [c for c in result.chunks if c.metadata.get("doc_type") == "table_row"]


def test_structured_query_on_corpus_without_tables_is_noop(tmp_path):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks(
        "enterprise",
        [
            {
                "id": "pdf1",
                "text": "The leave policy grants annual leave.",
                "filename": "handbook.pdf",
                "path": "handbook.pdf",
                "metadata": {"doc_type": "text"},
            }
        ],
    )

    result = service.retrieve("count all records", use_semantic=False)

    assert result.chunks == []


def test_structured_pass_does_not_alter_top_k_retrieval(tmp_path):
    """Detector wiring leaves the normal ranked pipeline untouched for docs."""
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks(
        "enterprise",
        [
            {
                "id": "a",
                "text": "The HR leave policy grants annual leave.",
                "filename": "handbook.pdf",
                "path": "handbook.pdf",
                "metadata": {},
            },
            {
                "id": "b",
                "text": "Engineering leave policy differs from the HR policy.",
                "filename": "handbook.pdf",
                "path": "handbook.pdf",
                "metadata": {},
            },
            {
                "id": "c",
                "text": "Finance quarterly revenue targets.",
                "filename": "finance.pdf",
                "path": "finance.pdf",
                "metadata": {},
            },
            {
                "id": "d",
                "text": "Sales onboarding checklist.",
                "filename": "sales.pdf",
                "path": "sales.pdf",
                "metadata": {},
            },
            {
                "id": "e",
                "text": "Support escalation workflow.",
                "filename": "support.pdf",
                "path": "support.pdf",
                "metadata": {},
            },
            {
                "id": "f",
                "text": "Procurement vendor evaluation.",
                "filename": "procurement.pdf",
                "path": "procurement.pdf",
                "metadata": {},
            },
        ],
    )

    result = service.retrieve("leave policy", use_semantic=False)
    assert result.citations == ["handbook.pdf"]
    assert {chunk.id for chunk in result.chunks} == {"a", "b"}


# ── Incident/employee attribute routing through the real retrieval path ──────
#
# These exercise the full retrieve() pipeline (detector → target selection →
# composite identifier join) over a three-table corpus that reproduces the
# reported incident: INC003 belongs to EMP013 on PRJ001, whose project also has
# other members (EMP014/EMP016) that must never surface for an INC003 question.

def _inc_chunk(chunk_id, doc_type, sid, title, headers, filename, values=None, row=None):
    metadata = {
        "doc_type": doc_type,
        "structured_id": sid,
        "headers": headers,
        "document_title": title,
        "sheet": "Sheet1",
    }
    if row is not None:
        metadata["row"] = row
    if values is None:
        text = f"{title}\nColumns\n" + "\n".join(headers)
    else:
        text = (
            f"This record comes from the {title}.\n"
            + "\n".join(f"{header}: {values[key]}" for header, key in
                        zip(headers, [_norm_key(h) for h in headers]))
            + "\nSheet: Sheet1"
        )
    return {
        "id": chunk_id,
        "text": text,
        "filename": filename,
        "path": filename,
        "metadata": metadata,
    }


def _norm_key(header):
    return re.sub(r"[^a-z0-9]+", "", header.lower())


def _incident_join_corpus():
    inc_headers = ["incident_id", "employee_id", "project_id", "status"]
    alloc_headers = ["employee_id", "project_id", "project_name", "project_role", "reporting_manager", "status"]
    dir_headers = ["employee_id", "employee_name", "department", "designation"]
    return [
        _inc_chunk("inc-schema", "table_schema", "sid-inc", "Incident Log", inc_headers, "incident_log.csv"),
        _inc_chunk("i1", "table_row", "sid-inc", "Incident Log", inc_headers, "incident_log.csv",
                   {"incidentid": "INC001", "employeeid": "EMP020", "projectid": "PRJ002", "status": "Closed"}, row=2),
        _inc_chunk("i3", "table_row", "sid-inc", "Incident Log", inc_headers, "incident_log.csv",
                   {"incidentid": "INC003", "employeeid": "EMP013", "projectid": "PRJ001", "status": "Investigating"}, row=3),
        _inc_chunk("alloc-schema", "table_schema", "sid-alloc", "Project Allocation", alloc_headers, "project_allocation.xlsx"),
        _inc_chunk("a13", "table_row", "sid-alloc", "Project Allocation", alloc_headers, "project_allocation.xlsx",
                   {"employeeid": "EMP013", "projectid": "PRJ001", "projectname": "Project Alpha", "projectrole": "Backend Engineer",
                    "reportingmanager": "EMP011", "status": "Active"}, row=2),
        _inc_chunk("a14", "table_row", "sid-alloc", "Project Allocation", alloc_headers, "project_allocation.xlsx",
                   {"employeeid": "EMP014", "projectid": "PRJ001", "projectname": "Project Alpha", "projectrole": "Frontend Engineer",
                    "reportingmanager": "EMP011", "status": "Active"}, row=3),
        _inc_chunk("a16", "table_row", "sid-alloc", "Project Allocation", alloc_headers, "project_allocation.xlsx",
                   {"employeeid": "EMP016", "projectid": "PRJ001", "projectname": "Project Alpha", "projectrole": "QA Engineer",
                    "reportingmanager": "EMP011", "status": "Active"}, row=4),
        _inc_chunk("dir-schema", "table_schema", "sid-dir", "Employee Directory", dir_headers, "employee_directory.xlsx"),
        _inc_chunk("d13", "table_row", "sid-dir", "Employee Directory", dir_headers, "employee_directory.xlsx",
                   {"employeeid": "EMP013", "employeename": "Siddharth Kapoor",
                    "department": "Software Engineering", "designation": "Software Engineer"}, row=2),
        _inc_chunk("d14", "table_row", "sid-dir", "Employee Directory", dir_headers, "employee_directory.xlsx",
                   {"employeeid": "EMP014", "employeename": "Other Person",
                    "department": "Software Engineering", "designation": "Frontend Engineer"}, row=3),
        _inc_chunk("d11", "table_row", "sid-dir", "Employee Directory", dir_headers, "employee_directory.xlsx",
                   {"employeeid": "EMP011", "employeename": "Arjun Verma",
                    "department": "Software Engineering", "designation": "Engineering Manager"}, row=4),
        _inc_chunk("d110", "table_row", "sid-dir", "Employee Directory", dir_headers, "employee_directory.xlsx",
                   {"employeeid": "EMP0110", "employeename": "Wrong Neighbor",
                    "department": "Wrong Department", "designation": "Wrong Title"}, row=5),
        _inc_chunk("a20", "table_row", "sid-alloc", "Project Allocation", alloc_headers, "project_allocation.xlsx",
                   {"employeeid": "EMP020", "projectid": "PRJ002", "projectname": "Project Beta", "projectrole": "Cloud Engineer",
                    "reportingmanager": "EMP019", "status": "Active"}, row=6),
        _inc_chunk("d20", "table_row", "sid-dir", "Employee Directory", dir_headers, "employee_directory.xlsx",
                   {"employeeid": "EMP020", "employeename": "Beta Teammate",
                    "department": "Cloud Engineering", "designation": "Cloud Engineer"}, row=6),
    ]


_FOREIGN = ("EMP014", "EMP016", "EMP020", "Frontend Engineer", "QA Engineer", "Other Person", "INC001")


def _join_text(result):
    return "\n".join(c.text for c in result.chunks if c.metadata.get("doc_type") == "table_join")


def test_incident_query_returns_scoped_evidence_without_fanout(tmp_path):
    """'Who is involved in incident INC003' resolves to EMP013's own evidence and
    never expands to the other employees assigned to PRJ001."""
    service = _service(tmp_path, _incident_join_corpus())

    result = service.retrieve("Who is involved in incident INC003?", use_semantic=False)

    text = _join_text(result)
    assert text, "expected an authoritative join block for the incident"
    for expected in ("INC003", "EMP013", "PRJ001", "Backend Engineer", "Siddharth Kapoor"):
        assert expected in text
    for foreign in _FOREIGN:
        assert foreign not in text
    # Provenance: incident facts, project role, and employee name each keep their source.
    assert {"incident_log.csv", "project_allocation.xlsx", "employee_directory.xlsx"} <= set(result.citations)


def test_one_stated_condition_records_one_executed_predicate(tmp_path):
    """The engine records the filter it ran once, not once per reading of the words.

    The same stated code reaches the predicate list from the question's own
    spelling and from the cell that records it. Two entries for one executed
    filter would let a later check satisfy one condition twice, and would report
    a filter the question never stated as though it were a second one.
    """
    service = _service(tmp_path, _incident_join_corpus())

    result = service.retrieve("Who is involved in incident INC003?", use_semantic=False)

    join = next(c for c in result.chunks if c.metadata.get("doc_type") == "table_join")
    predicates = join.metadata.get("applied_predicates") or []
    conditions = [
        (str(p["column"]).upper().replace("_", " "), p["operator"], str(p["value"]).upper())
        for p in predicates
    ]
    assert conditions == [("INCIDENT ID", "=", "INC003")], predicates
    assert join.metadata.get("row_numbers") == [3]


@pytest.mark.parametrize(
    "query",
    [
        "Which employee is involved in incident INC003?",
        "Which project and role are associated with incident INC003?",
        "What is the department of the employee involved in INC003?",
        "Who is the reporting manager of the employee involved in INC003?",
        "What is the department of employee EMP013?",
    ],
)
def test_additional_incident_attribute_phrasings_use_exact_id_join(tmp_path, query):
    service = _service(tmp_path, _incident_join_corpus())

    result = service.retrieve(query, use_semantic=False)

    text = _join_text(result)
    assert "INC003" in text
    assert "EMP013" in text
    assert "Backend Engineer" in text
    for foreign in _FOREIGN:
        assert foreign not in text


def test_incident_project_role_query_is_scoped(tmp_path):
    service = _service(tmp_path, _incident_join_corpus())

    result = service.retrieve("What is the project role of the employee involved in INC003?", use_semantic=False)

    text = _join_text(result)
    assert "Backend Engineer" in text
    assert "EMP013" in text
    for foreign in _FOREIGN:
        assert foreign not in text


def test_employee_reporting_manager_query_resolves_and_stays_scoped(tmp_path):
    """Resolve the manager through the exact directory ID and retain provenance."""
    service = _service(tmp_path, _incident_join_corpus())

    result = service.retrieve("Who is the reporting manager of employee EMP013?", use_semantic=False)

    text = _join_text(result)
    assert "EMP011" in text
    assert "EMP013" in text
    assert "Siddharth Kapoor" in text
    assert "Arjun Verma" in text
    assert "Engineering Manager" in text
    assert "Software Engineering" in text
    assert "reporting manager unavailable" not in text.lower()
    assert "Wrong Neighbor" not in text
    assert "Backend Engineer" in text
    assert "Software Engineer" in text
    for foreign in ("EMP014", "EMP016", "Frontend Engineer", "QA Engineer", "Other Person"):
        assert foreign not in text
    assert {"incident_log.csv", "project_allocation.xlsx", "employee_directory.xlsx"} <= set(result.citations)
    manager_detail = next(
        detail for detail in result.citation_details
        if detail.get("filename") == "employee_directory.xlsx" and detail.get("row_number") == 4
    )
    allocation_detail = next(
        detail for detail in result.citation_details
        if detail.get("filename") == "project_allocation.xlsx" and detail.get("row_number") == 2
    )
    assert "employee_id: EMP011" in manager_detail["chunk_text"]
    assert "reporting_manager: EMP011" in allocation_detail["chunk_text"]


def test_manager_id_missing_is_explicitly_unavailable(tmp_path):
    corpus = _incident_join_corpus()
    for chunk in corpus:
        if chunk["id"] == "a13":
            chunk["text"] = chunk["text"].replace("reporting_manager: EMP011", "reporting_manager: ")
    service = _service(tmp_path, corpus)

    result = service.retrieve("Who is the reporting manager of employee EMP013?", use_semantic=False)

    text = _join_text(result)
    assert "reporting manager unavailable" in text
    assert "Arjun Verma" not in text


def test_unknown_manager_id_is_returned_without_guessing_a_name(tmp_path):
    corpus = _incident_join_corpus()
    for chunk in corpus:
        if chunk["id"] == "a13":
            chunk["text"] = chunk["text"].replace("reporting_manager: EMP011", "reporting_manager: EMP999")
    service = _service(tmp_path, corpus)

    result = service.retrieve("Who is the reporting manager of employee EMP013?", use_semantic=False)

    text = _join_text(result)
    assert "EMP999" in text
    assert "name could not be verified" in text
    assert "Arjun Verma" not in text


def test_neighboring_employee_directory_id_cannot_match_manager_id(tmp_path):
    corpus = [chunk for chunk in _incident_join_corpus() if chunk["id"] != "d11"]
    service = _service(tmp_path, corpus)

    result = service.retrieve("Who is the reporting manager of employee EMP013?", use_semantic=False)

    text = _join_text(result)
    assert "EMP011" in text
    assert "name could not be verified" in text
    assert "Wrong Neighbor" not in text


def test_resolved_follow_up_reaches_exact_id_retrieval_path(tmp_path):
    previous = [
        {"role": "user", "content": "Who is involved in incident INC003?"},
        {"role": "assistant", "content": "Siddharth Kapoor (EMP013) is involved in INC003."},
    ]
    _, query = _resolve_employee_reference(
        "Who is the reporting manager of that employee?", previous
    )
    assert query
    service = _service(tmp_path, _incident_join_corpus())

    result = service.retrieve(query, use_semantic=False)

    text = _join_text(result)
    assert "EMP011" in text
    assert "EMP013" in text
    for foreign in ("EMP014", "EMP016", "Frontend Engineer", "QA Engineer"):
        assert foreign not in text


def test_unknown_incident_id_produces_no_structured_evidence(tmp_path):
    """An identifier with no matching record yields no join block — the pipeline
    does not fabricate an answer for an unknown incident."""
    service = _service(tmp_path, _incident_join_corpus())

    result = service.retrieve("Who is involved in incident INC999?", use_semantic=False)

    assert not any(c.metadata.get("doc_type") == "table_join" for c in result.chunks)


def test_membership_roster_query_still_returns_full_project_set(tmp_path):
    """Requirement: exact-filter project membership is preserved — a roster query
    with no incident/employee identifier still returns every allocation on the
    project, not a scoped single record."""
    service = _service(tmp_path, _incident_join_corpus())

    result = service.retrieve("Who works on Project PRJ001?", use_semantic=False)

    # Not routed through the scoped lookup path.
    assert detect_structured_intent("Who works on Project PRJ001?").operation != "lookup"
    # The membership/structured evidence still contains all three PRJ001 members.
    blob = result.context
    for member in ("EMP013", "EMP014", "EMP016"):
        assert member in blob


def test_named_project_roster_filters_out_other_project_allocations(tmp_path):
    service = _service(tmp_path, _incident_join_corpus())

    result = service.retrieve(
        "Employees allocated to Project Alpha and their roles.",
        use_semantic=False,
    )

    assert "EMP013" in result.context
    assert "EMP014" in result.context
    assert "EMP016" in result.context
    assert "EMP020" not in result.context
    assert "Cloud Engineer" not in result.context


def test_exact_structured_queries_use_authoritative_rows_without_semantic_candidate_search(tmp_path):
    service = _service(tmp_path, _incident_join_corpus())

    def unexpected_semantic_retrieval(*args, **kwargs):
        raise AssertionError("exact structured query should use the indexed relational records directly")

    service._retrieve_ranked = unexpected_semantic_retrieval

    incident = service.retrieve("Who is involved in incident INC003?", use_semantic=True)
    assert "EMP013" in incident.context
    assert "EMP014" not in incident.context

    roster = service.retrieve("Who works on Project Alpha?", use_semantic=True)
    assert all(employee_id in roster.context for employee_id in ("EMP013", "EMP014", "EMP016"))

    unknown_project = service.retrieve("Who works on Project Apollo?", use_semantic=True)
    assert unknown_project.context == ""
    assert unknown_project.citations == []

