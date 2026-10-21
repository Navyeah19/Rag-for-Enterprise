"""Focused answer/citation tests for exact reporting-manager resolution."""

from backend.services.chat_service import (
    _verified_reporting_manager_answer,
    _verified_project_roster_answer,
    generate_answer,
)
from backend.services.evidence_filter import filter_by_grounding
from backend.services.retrieval_models import RetrievedChunk, RetrievalResult, detail_from_chunk


def _manager_evidence():
    allocation = RetrievedChunk(
        id="allocation-emp013-prj001",
        text=(
            "Employee ID: EMP013\nProject ID: PRJ001\nProject Role: Backend Engineer\n"
            "Reporting Manager ID: EMP011"
        ),
        filename="project_allocation.xlsx",
        path="project_allocation.xlsx",
        metadata={"doc_type": "table_row", "sheet": "Sheet", "row": 14},
    )
    manager = RetrievedChunk(
        id="directory-emp011",
        text=(
            "Employee ID: EMP011\nEmployee Name: Arjun Verma\n"
            "Designation: Engineering Manager\nDepartment: Software Engineering"
        ),
        filename="Employee_Directory.xlsx",
        path="Employee_Directory.xlsx",
        metadata={"doc_type": "table_row", "sheet": "Sheet", "row": 12},
    )
    incident = RetrievedChunk(
        id="incident-inc003", text="Incident ID: INC003\nEmployee ID: EMP013\nProject ID: PRJ001",
        filename="incident_log.csv", path="incident_log.csv", metadata={"doc_type": "table_row", "row": 4},
    )
    employee = RetrievedChunk(
        id="directory-emp013", text="Employee ID: EMP013\nEmployee Name: Siddharth Kapoor\nDesignation: Backend Engineer",
        filename="Employee_Directory.xlsx", path="Employee_Directory.xlsx", metadata={"doc_type": "table_row", "row": 14},
    )
    verification = (
        "[REPORTING MANAGER VERIFIED FROM EXACT EMPLOYEE ID]\n"
        "- EMP013: reporting manager ID EMP011 (project_allocation.xlsx, row 14); "
        "name: Arjun Verma; official designation: Engineering Manager; "
        "department: Software Engineering (Employee_Directory.xlsx, row 12)."
    )
    join_note = RetrievedChunk(
        id="joined-manager-note",
        text=verification + "\nReporting Manager: EMP011 (from Project Allocation)",
        filename="incident_log.csv",
        path="incident_log.csv",
        metadata={"doc_type": "table_join", "requirement": "structured"},
    )
    chunks = [join_note, incident, allocation, employee, manager]
    return verification, RetrievalResult(
        chunks=chunks,
        context="\n\n".join(chunk.text for chunk in chunks) + "\n\n" + verification,
        citations=[chunk.filename for chunk in chunks],
        citation_details=[detail_from_chunk(chunk) for chunk in chunks],
    )


def test_manager_answer_uses_exact_verified_directory_fields_and_both_citations():
    context, retrieval = _manager_evidence()

    answer = generate_answer(
        "Who is the reporting manager of employee EMP013?",
        context,
    )
    grounded = filter_by_grounding(retrieval, answer)

    assert "EMP011" in answer
    assert "Arjun Verma" in answer
    assert "Engineering Manager" in answer
    assert "Software Engineering" in answer
    assert "project role" not in answer.lower()
    assert set(grounded.citations) == {"project_allocation.xlsx", "Employee_Directory.xlsx"}
    assert {detail["row_number"] for detail in grounded.citation_details} == {12, 14}


def test_incident_scoped_manager_answer_cites_incident_allocation_and_manager_directory():
    context, retrieval = _manager_evidence()
    incident_table = """AUTHORITATIVE TABLE:
### Incident Log
| Incident ID | Employee ID | Project ID |
|---|---|---|
| INC003 | EMP013 | PRJ001 |
"""
    answer = generate_answer(
        "Who is the reporting manager of the employee involved in INC003?",
        incident_table + "\n" + context,
    )
    grounded = filter_by_grounding(retrieval, answer)
    assert "For incident INC003, the Incident Log identifies employee EMP013." in answer
    assert "Arjun Verma" in answer
    assert set(grounded.citations) == {"incident_log.csv", "project_allocation.xlsx", "Employee_Directory.xlsx"}
    assert {detail["row_number"] for detail in grounded.citation_details} == {4, 12, 14}


def test_missing_manager_id_produces_unavailable_answer_without_a_name():
    context = (
        "[REPORTING MANAGER VERIFIED FROM EXACT EMPLOYEE ID]\n"
        "- EMP013: reporting manager unavailable; the allocation record contains no manager ID "
        "(project_allocation.xlsx, row 14)."
    )

    answer = generate_answer("Who is the reporting manager of employee EMP013?", context)

    assert "not available" in answer.lower()
    assert "Arjun Verma" not in answer


def test_unmatched_manager_id_is_reported_without_guessing_directory_name():
    context = (
        "[REPORTING MANAGER VERIFIED FROM EXACT EMPLOYEE ID]\n"
        "- EMP013: reporting manager ID EMP999 is recorded in project_allocation.xlsx, row 14; "
        "the manager's name could not be verified because no exact Employee Directory record matches."
    )

    answer = generate_answer("Who is the reporting manager of employee EMP013?", context)

    assert "EMP999" in answer
    assert "could not be verified" in answer.lower()
    assert "Arjun Verma" not in answer


def test_manager_answer_requires_unambiguous_verified_record():
    context = "\n".join(
        [
            "[REPORTING MANAGER VERIFIED FROM EXACT EMPLOYEE ID]",
            "- EMP013: reporting manager ID EMP011 (project_allocation.xlsx, row 14); name: Arjun Verma; official designation: Engineering Manager; department: Software Engineering (Employee_Directory.xlsx, row 12).",
            "- EMP014: reporting manager ID EMP012 (project_allocation.xlsx, row 15); name: Other Person; official designation: Manager; department: Other (Employee_Directory.xlsx, row 13).",
        ]
    )

    assert _verified_reporting_manager_answer("Who is the reporting manager?", context) is None


def test_incident_participant_answer_does_not_attribute_reporting_manager_as_involved():
    incident_row = RetrievedChunk(
        id="incident-inc003",
        text="Incident ID: INC003\nEmployee ID: EMP013\nProject ID: PRJ001",
        filename="incident_log.csv",
        path="incident_log.csv",
        metadata={"doc_type": "table_row", "row": 4},
    )
    employee_row = RetrievedChunk(
        id="directory-emp013",
        text="Employee ID: EMP013\nEmployee Name: Siddharth Kapoor\nDepartment: Software Engineering",
        filename="Employee_Directory.xlsx",
        path="Employee_Directory.xlsx",
        metadata={"doc_type": "table_row", "sheet": "Sheet", "row": 14},
    )
    allocation_row = RetrievedChunk(
        id="allocation-emp013",
        text="Employee ID: EMP013\nProject ID: PRJ001\nProject Role: Backend Engineer\nReporting Manager: EMP011",
        filename="project_allocation.xlsx", path="project_allocation.xlsx",
        metadata={"doc_type": "table_row", "sheet": "Sheet1", "row": 14},
    )
    context = """AUTHORITATIVE TABLE:
### Incident Log

| Incident ID | Employee ID | Project ID | Employee Name | Project Role | Reporting Manager |
|---|---|---|---|---|---|
| INC003 | EMP013 | PRJ001 | Siddharth Kapoor | Backend Engineer | EMP011 |

[JOINED STRUCTURED RECORDS]
- Incident ID: INC003 | Employee ID: EMP013 | Project ID: PRJ001
    Reporting Manager: EMP011 (from Project Allocation)
    Employee Name: Siddharth Kapoor (from Employee Directory)
"""
    join_note = RetrievedChunk(
        id="joined-incident", text=context, filename="incident_log.csv", path="incident_log.csv",
        metadata={"doc_type": "table_join", "requirement": "structured"},
    )
    chunks = [join_note, incident_row, allocation_row, employee_row]
    retrieval = RetrievalResult(
        chunks=chunks,
        context=context,
        citations=[chunk.filename for chunk in chunks],
        citation_details=[detail_from_chunk(chunk) for chunk in chunks],
    )

    answer = generate_answer("Who is involved in incident INC003?", context)
    grounded = filter_by_grounding(retrieval, answer)

    assert answer == "Siddharth Kapoor (EMP013) is recorded as the employee involved in INC003."
    assert "EMP011" not in answer
    assert set(grounded.citations) == {"incident_log.csv", "Employee_Directory.xlsx"}


def test_incident_status_answer_cites_only_the_incident_log_row():
    incident_row = RetrievedChunk(
        id="incident-status", text="Incident ID: INC003\nStatus: Investigating\nSeverity: High",
        filename="incident_log.csv", path="incident_log.csv",
        metadata={"doc_type": "table_row", "row": 4},
    )
    allocation_row = RetrievedChunk(
        id="allocation-status", text="Employee ID: EMP013\nProject Role: Backend Engineer\nStatus: Active",
        filename="project_allocation.xlsx", path="project_allocation.xlsx",
        metadata={"doc_type": "table_row", "row": 14},
    )
    join_note = RetrievedChunk(
        id="joined-status", text="Incident ID: INC003\nStatus: Investigating\nSeverity: High\nProject Role: Backend Engineer",
        filename="incident_log.csv", path="incident_log.csv",
        metadata={"doc_type": "table_join", "requirement": "structured"},
    )
    table = """AUTHORITATIVE TABLE:
### Incident Log

| Incident ID | Status | Severity |
|---|---|---|
| INC003 | Investigating | High |
| INC003 | Investigating | High |
"""
    chunks = [join_note, incident_row, allocation_row]
    retrieval = RetrievalResult(
        chunks=chunks, context=table,
        citations=[chunk.filename for chunk in chunks],
        citation_details=[detail_from_chunk(chunk) for chunk in chunks],
    )

    answer = generate_answer("What is the status and severity of incident INC003?", table)
    grounded = filter_by_grounding(retrieval, answer)

    assert answer == "The status of incident INC003 is Investigating and its severity is High."
    assert grounded.citations == ["incident_log.csv"]


def test_incident_project_answer_is_concise_and_cites_incident_and_allocation():
    from backend.services.chat_service import _verified_incident_project_answer

    table = """AUTHORITATIVE TABLE:
### Incident Log
| Incident ID | Employee ID | Project ID | Project Name | Project Role | Employee Name |
|---|---|---|---|---|---|
| INC003 | EMP013 | PRJ001 | Project Alpha | Backend Engineer | unknown |
| INC003 | EMP013 | PRJ001 | unknown | unknown | Siddharth Kapoor |
"""
    incident = RetrievedChunk(
        id="inc", text="Incident ID: INC003\nEmployee ID: EMP013\nProject ID: PRJ001",
        filename="incident_log.csv", path="incident_log.csv", metadata={"doc_type": "table_row"},
    )
    allocation = RetrievedChunk(
        id="allocation", text="Employee ID: EMP013\nProject ID: PRJ001\nProject Name: Project Alpha",
        filename="project_allocation.xlsx", path="project_allocation.xlsx", metadata={"doc_type": "table_row"},
    )
    directory = RetrievedChunk(
        id="directory", text="Employee ID: EMP013\nEmployee Name: Siddharth Kapoor",
        filename="Employee_Directory.xlsx", path="Employee_Directory.xlsx", metadata={"doc_type": "table_row"},
    )
    answer = generate_answer("Which project is associated with incident INC003?", table)
    grounded = filter_by_grounding(
        RetrievalResult([incident, allocation, directory], table, [c.filename for c in (incident, allocation, directory)],
                        [detail_from_chunk(c) for c in (incident, allocation, directory)]),
        answer,
    )
    assert answer == "Incident INC003 is associated with Project Alpha (PRJ001)."
    assert set(grounded.citations) == {"incident_log.csv", "project_allocation.xlsx"}


def test_incident_project_role_answer_keeps_role_distinct_and_cites_exact_rows():
    from backend.services.chat_service import _verified_incident_project_role_answer

    table = """AUTHORITATIVE TABLE:
### Incident Log
| Incident ID | Employee ID | Project ID | Project Role | Designation |
|---|---|---|---|---|
| INC003 | EMP013 | PRJ001 | Backend Engineer | Backend Engineer |
"""
    incident = RetrievedChunk(
        id="inc-role", text="Incident ID: INC003\nEmployee ID: EMP013\nProject ID: PRJ001",
        filename="incident_log.csv", path="incident_log.csv", metadata={"doc_type": "table_row"},
    )
    allocation = RetrievedChunk(
        id="allocation-role", text="Employee ID: EMP013\nProject ID: PRJ001\nProject Role: Backend Engineer",
        filename="project_allocation.xlsx", path="project_allocation.xlsx", metadata={"doc_type": "table_row"},
    )
    directory = RetrievedChunk(
        id="directory-role", text="Employee ID: EMP013\nDesignation: Backend Engineer",
        filename="Employee_Directory.xlsx", path="Employee_Directory.xlsx", metadata={"doc_type": "table_row"},
    )
    query = "What is the project role of the employee involved in INC003?"
    answer = generate_answer(query, table)
    grounded = filter_by_grounding(
        RetrievalResult([incident, allocation, directory], table, [c.filename for c in (incident, allocation, directory)],
                        [detail_from_chunk(c) for c in (incident, allocation, directory)]),
        answer,
    )
    assert answer == "The project role for employee EMP013 on incident INC003 is Backend Engineer (project PRJ001)."
    assert "official designation" not in answer.lower()
    assert set(grounded.citations) == {"incident_log.csv", "project_allocation.xlsx"}


def test_exact_employee_designation_answer_cites_directory_only():
    directory_row = RetrievedChunk(
        id="directory-designation", text="Employee ID: EMP013\nDesignation: Backend Engineer\nDepartment: Software Engineering",
        filename="Employee_Directory.xlsx", path="Employee_Directory.xlsx",
        metadata={"doc_type": "table_row", "row": 14},
    )
    allocation_row = RetrievedChunk(
        id="allocation-role", text="Employee ID: EMP013\nProject Role: Backend Engineer\nProject ID: PRJ001",
        filename="project_allocation.xlsx", path="project_allocation.xlsx",
        metadata={"doc_type": "table_row", "row": 14},
    )
    table = """AUTHORITATIVE TABLE:
### Employee Directory

| Employee ID | Department | Designation | Project Role |
|---|---|---|---|
| EMP013 | Software Engineering | Backend Engineer | Backend Engineer |
"""
    chunks = [allocation_row, directory_row]
    retrieval = RetrievalResult(
        chunks=chunks, context=table,
        citations=[chunk.filename for chunk in chunks],
        citation_details=[detail_from_chunk(chunk) for chunk in chunks],
    )

    answer = generate_answer("What is the official designation of employee EMP013?", table)
    grounded = filter_by_grounding(retrieval, answer)

    assert answer == "The official designation of employee EMP013 is Backend Engineer."
    assert grounded.citations == ["Employee_Directory.xlsx"]


def test_relevance_filter_preserves_exact_structured_source_provenance():
    from backend.services.evidence_filter import filter_by_relevance

    chunks = [
        RetrievedChunk(
            id="incident-row", text="Incident ID: INC003 Employee ID: EMP013",
            filename="incident_log.csv", path="incident_log.csv",
            metadata={"requirement": "structured", "row": 4},
        ),
        RetrievedChunk(
            id="allocation-row", text="Employee ID: EMP013 Reporting Manager: EMP011",
            filename="project_allocation.xlsx", path="project_allocation.xlsx",
            metadata={"requirement": "structured", "row": 14},
        ),
        RetrievedChunk(
            id="directory-row", text="Employee ID: EMP011 Employee Name: Arjun Verma",
            filename="Employee_Directory.xlsx", path="Employee_Directory.xlsx",
            metadata={"requirement": "structured", "row": 12},
        ),
    ]
    result = RetrievalResult(
        chunks=chunks,
        context="",
        citations=[chunk.filename for chunk in chunks],
        citation_details=[detail_from_chunk(chunk) for chunk in chunks],
    )

    filtered = filter_by_relevance(result)

    assert [chunk.id for chunk in filtered.chunks] == ["incident-row", "allocation-row", "directory-row"]
    assert set(filtered.citations) == {"incident_log.csv", "project_allocation.xlsx", "Employee_Directory.xlsx"}


def test_project_roster_deduplicates_join_rows_and_excludes_other_projects():
    context = """AUTHORITATIVE TABLE:
### Project Allocation

| Employee ID | Project ID | Project Name | Project Role | Employee Name | Incident ID |
|---|---|---|---|---|---|
| EMP013 | PRJ001 | Project Alpha | Backend Engineer | unknown | unknown |
| EMP013 | PRJ001 | Project Alpha | Backend Engineer | Siddharth Kapoor | INC003 |
| EMP014 | PRJ001 | Project Alpha | Frontend Engineer | Priya Shetty | unknown |
| EMP020 | PRJ002 | Project Beta | Cloud Engineer | Beta Teammate | unknown |
"""

    answer = _verified_project_roster_answer(
        "Employees allocated to Project Alpha and their roles.",
        context,
    )

    assert answer is not None
    assert answer.count("EMP013") == 1
    assert "Siddharth Kapoor | Backend Engineer" in answer
    assert "EMP014" in answer
    assert "EMP020" not in answer
    assert "Cloud Engineer" not in answer


def test_project_roster_shows_every_column_of_the_evidence_the_question_names():
    """A roster that also asks for a field must render that field, not a fixed trio.

    "The name and department of the employee assigned to Project Alpha" is both a
    roster question and a field request. The renderer printed Employee ID, Employee
    Name and Project Role whatever the question asked, so the department the table
    held was dropped from the answer as though it did not exist.
    """
    context = """AUTHORITATIVE TABLE:
### Project Allocation joined with Employee Directory

| Employee ID | Project Name | Project Role | Allocation (%) | Employee Name | Department |
|---|---|---|---|---|---|
| EMP013 | Project Alpha | Backend Engineer | 50 | Siddharth Kapoor | Software Engineering |
| EMP014 | Project Alpha | Frontend Engineer | 40 | Priya Shetty | Platform Engineering |
| EMP020 | Project Beta | Cloud Engineer | 50 | Beta Teammate | Infrastructure |
"""

    answer = _verified_project_roster_answer(
        "What is the name and department of the employee assigned to Project Alpha"
        " as a Backend Engineer?",
        context,
    )

    assert answer is not None
    header = [line for line in answer.splitlines() if line.startswith("| Employee ID")][0]
    assert "Department" in header, header
    assert "Employee Name" in header, header
    rows = [line for line in answer.splitlines()[3:] if line.startswith("| EMP")]
    assert len(rows) == 2, answer
    assert any("Software Engineering" in row and "Siddharth Kapoor" in row for row in rows), rows
    assert "Infrastructure" not in answer

    # A question that names no extra column is still the plain roster it was.
    roles_only = _verified_project_roster_answer(
        "Employees allocated to Project Alpha and their roles.",
        context,
    )
    assert roles_only is not None
    assert "Department" not in roles_only.splitlines()[2], roles_only


def test_project_roster_refuses_when_one_record_claims_two_values_for_a_field():
    """Two departments for one employee and role is contradictory evidence."""
    context = """AUTHORITATIVE TABLE:
### Project Allocation joined with Employee Directory

| Employee ID | Project Name | Project Role | Employee Name | Department |
|---|---|---|---|---|
| EMP013 | Project Alpha | Backend Engineer | Siddharth Kapoor | Software Engineering |
| EMP013 | Project Alpha | Backend Engineer | Siddharth Kapoor | Data Engineering |
"""

    assert _verified_project_roster_answer(
        "What is the name and department of the employee assigned to Project Alpha?",
        context,
    ) is None


def test_project_roster_citations_exclude_unrelated_visual_evidence():
    allocation = RetrievedChunk(
        id="allocation-roster", text="Employee ID: EMP013\nProject Role: Backend Engineer",
        filename="project_allocation.xlsx", path="project_allocation.xlsx", metadata={"doc_type": "table_row"},
    )
    directory = RetrievedChunk(
        id="directory-roster", text="Employee ID: EMP013\nEmployee Name: Siddharth Kapoor",
        filename="Employee_Directory.xlsx", path="Employee_Directory.xlsx", metadata={"doc_type": "table_row"},
    )
    visual = RetrievedChunk(
        id="floor-plan", text="HR Department Floor 1 Room 101", filename="floor_plan.png", path="floor_plan.png",
        metadata={"source_type": "image", "text_origin": "vision"},
    )
    answer = """### Employees Allocated to Project Alpha and Their Roles
| Employee ID | Employee Name | Project Role |
|---|---|---|
| EMP013 | Siddharth Kapoor | Backend Engineer |
"""
    chunks = [allocation, directory, visual]
    grounded = filter_by_grounding(
        RetrievalResult(chunks, answer, [chunk.filename for chunk in chunks], [detail_from_chunk(chunk) for chunk in chunks]),
        answer,
    )
    assert set(grounded.citations) == {"project_allocation.xlsx", "Employee_Directory.xlsx"}


def test_generated_inline_source_list_is_not_exposed_as_a_citation(monkeypatch):
    from backend.services import chat_service

    monkeypatch.setattr(
        chat_service,
        "generate_text",
        lambda _prompt: "Incident INC003 has High severity.\n\nSources: incident_log.csv, project_allocation.xlsx",
    )

    answer = generate_answer(
        "What is the severity of incident INC003?",
        "Incident ID: INC003\nSeverity: High",
    )

    assert answer == "Incident INC003 has High severity."
