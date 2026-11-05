"""Regression coverage for date, relationship, and exact-ID list retrieval."""

import csv

from collections import Counter

from openpyxl import load_workbook

from backend.services.cache_service import BM25CorpusCache
from backend.services.chat_service import extract_authoritative_table
from backend.services.hybrid_search import HybridSearchService
from backend.services.retrieval_models import RetrievalResult, RetrievedChunk
from knowledge_base_paths import knowledge_base_file


def _service():
    return HybridSearchService(BM25CorpusCache())


def _ids(table: str, header_name: str) -> set[str]:
    lines = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    headers = [cell.strip() for cell in lines[0].strip("|").split("|")]
    index = headers.index(header_name)
    return {line.strip("|").split("|")[index].strip() for line in lines[2:]}


def test_named_month_returns_only_source_incidents_in_that_month():
    source_path = knowledge_base_file("incident_log.csv")
    with source_path.open(newline="", encoding="utf-8-sig") as handle:
        source = list(csv.DictReader(handle))
    date_column = next(header for header in source[0] if "date" in header.casefold())
    expected = {
        row["Incident ID"] for row in source
        if row[date_column].endswith("Mar-26")
    }
    result = _service().retrieve(
        "Which incidents were reported in March 2026?",
        collection_id="enterprise",
        use_semantic=False,
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    assert _ids(table, "Incident ID") == expected
    assert "INC002" not in table


def test_a_month_abbreviated_as_the_source_abbreviates_it_binds_the_same_range():
    """A month asked for in its short form names the same month as its full name.

    The incident file writes "04-Mar-26", so its own abbreviation is a natural way
    to ask about that month. Only full month names were read from a question, and a
    question the parser could not read did not fail — it quietly dropped its time
    condition and returned every month's records.
    """
    from datetime import date

    from backend.services.hybrid_search import structured_date_filters

    tables = {
        "incidents": {
            "title": "Incident Log",
            "filename": "incident_log.csv",
            "headers": ["Incident ID", "Incident Date"],
            "rows": [{"values": {"incidentid": "INC003", "incidentdate": "04-Mar-26"}}],
        }
    }
    expected = [("Incident Date", date(2026, 3, 1), date(2026, 4, 1))]
    for phrasing in (
        "Which incidents were reported in March 2026?",
        "Which incidents were reported in Mar 2026?",
        "Which incidents were reported in mar 2026?",
        "Which incidents were reported during Mar-2026?",
    ):
        assert structured_date_filters(phrasing, tables, ["incidents"]) == expected, phrasing


def test_full_and_abbreviated_month_phasings_return_the_same_incidents():
    """The two ways of naming one month are one question, so they are one row set."""
    import calendar

    source_path = knowledge_base_file("incident_log.csv")
    with source_path.open(newline="", encoding="utf-8-sig") as handle:
        source = list(csv.DictReader(handle))
    date_column = next(header for header in source[0] if "date" in header.casefold())
    dated = [(row[date_column].strip(), row["Incident ID"]) for row in source if row[date_column].strip()]
    assert dated, "the incident source needs dated rows for this check"
    cell, incident = dated[0]
    parts = cell.replace("/", "-").split("-")
    month_token = next(part for part in parts if part.isalpha())
    year_part = parts[-1]
    year = int(year_part) if len(year_part) == 4 else 2000 + int(year_part)
    month_number = next(
        number for number in range(1, 13)
        if calendar.month_name[number].casefold().startswith(month_token.casefold())
    )
    expected = {
        row["Incident ID"] for row in source
        if month_token.casefold() in row[date_column].casefold()
    }

    phrasings = (
        f"Which incidents were reported in {calendar.month_name[month_number]} {year}?",
        f"Which incidents were reported in {month_token} {year}?",
    )
    returned = []
    for question in phrasings:
        result = _service().retrieve(question, collection_id="enterprise", use_semantic=False)
        table = extract_authoritative_table(result.context)
        assert table is not None, (question, result.context)
        assert incident in table, question
        returned.append(_ids(table, "Incident ID"))
    assert returned[0] == returned[1] == expected, returned


def test_incidents_handled_by_team_use_the_incident_source_relationship():
    team = "Cyber Security"
    source_path = knowledge_base_file("incident_log.csv")
    with source_path.open(newline="", encoding="utf-8-sig") as handle:
        source = list(csv.DictReader(handle))
    expected = {
        row["Incident ID"] for row in source if row["Assigned Team"] == team
    }
    result = _service().retrieve(
        f"Which incidents did {team} handle?",
        collection_id="enterprise",
        use_semantic=False,
    )
    table = extract_authoritative_table(result.context)
    assert table is not None
    assert _ids(table, "Incident ID") == expected
    assert "Employees Who Belong" not in result.context


def test_assigned_team_query_with_status_returns_only_matching_incidents():
    """Cover the wording from the reported UI failure, including status output."""
    team = "Cyber Security"
    source_path = knowledge_base_file("incident_log.csv")
    with source_path.open(newline="", encoding="utf-8-sig") as handle:
        source = list(csv.DictReader(handle))
    expected = {
        row["Incident ID"]: row["Status"]
        for row in source
        if row["Assigned Team"] == team
    }
    result = _service().retrieve(
        "Which incidents are assigned to the Cyber Security team, and what are their current statuses?",
        collection_id="enterprise",
        use_semantic=False,
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    assert table.splitlines()[0] == "### Incidents Assigned to Cyber Security"
    assert _ids(table, "Incident ID") == set(expected)
    assert all(f"| {incident_id} |" in table and status in table for incident_id, status in expected.items())
    assert "INC002" not in table and "INC005" not in table
    assert "incident_log.csv" in result.citations
    assert "Employees Who Belong" not in result.context


def test_employee_allocation_lookup_uses_exact_id_across_full_source():
    source_path = knowledge_base_file("project_allocation.xlsx")
    workbook = load_workbook(source_path, read_only=True, data_only=True)
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    headers = [str(value).strip() for value in rows[0]]
    source = [dict(zip(headers, row)) for row in rows[1:]]
    expected = [row for row in source if str(row.get("Employee ID", "")).strip() == "EMP021"]
    result = _service().retrieve(
        "Which projects is EMP021 allocated to?",
        collection_id="enterprise",
        use_semantic=False,
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    expected_employee_ids = {
        str(row.get("Employee ID", "")).strip()
        for row in expected
    }
    assert _ids(table, "Employee ID") == expected_employee_ids
    assert "EMP021" in table
    assert "EMP0210" not in table
    assert "Project Orion" in table
    assert any(str(row.get("Project Name", "")) in table for row in expected)
    assert "project_allocation.xlsx" in result.citations


def test_employee_allocation_phrasings_keep_exact_employee_scope():
    source_path = knowledge_base_file("project_allocation.xlsx")
    workbook = load_workbook(source_path, read_only=True, data_only=True)
    rows = list(workbook.active.iter_rows(values_only=True))
    headers = [str(value).strip() for value in rows[0]]
    source = [dict(zip(headers, row)) for row in rows[1:]]
    expected = {
        str(row["Employee ID"]).strip()
        for row in source
        if str(row.get("Employee ID", "")).strip() == "EMP021"
    }
    queries = (
        "Which projects is EMP021 allocated to?",
        "Show all project allocations for EMP021.",
        "What project is EMP021 working on?",
        "What is EMP021's project role and allocation percentage?",
        "Which projects are assigned to employee EMP021?",
    )
    for query in queries:
        result = _service().retrieve(query, collection_id="enterprise", use_semantic=False)
        table = extract_authoritative_table(result.context)
        assert table is not None, (query, result.context)
        assert _ids(table, "Employee ID") == expected, query
        assert "project_allocation.xlsx" in result.citations, query
        assert "EMP022" not in table, query


def test_agent_answerability_uses_exact_structured_allocation_and_citation(monkeypatch):
    from backend.services import agent_service

    monkeypatch.setattr(agent_service, "_persist_agent_event", lambda *args, **kwargs: None)
    result = agent_service.run_agentic_rag(
        "Which projects is EMP021 allocated to?",
        use_self_rag=False,
        use_semantic_cache=True,
        max_retries=0,
    )
    table = extract_authoritative_table(result["answer"])
    assert table is not None, result["answer"]
    assert _ids(table, "Employee ID") == {"EMP021"}
    assert "Project Orion" in table
    assert "Cloud Architect" in table
    assert "40" in table
    assert "project_allocation.xlsx" in result["citations"]
    assert "Employee_Directory.xlsx" not in result["citations"]
    assert result["cache_status"] == "bypassed"


def test_allocation_query_planner_does_not_route_allocated_as_location():
    from backend.services.planner_service import create_retrieval_plan

    plan = create_retrieval_plan("Which projects is EMP021 allocated to?")
    assert any(step["tool"] == "structured_table_retrieval" for step in plan["steps"])
    assert all(step["tool"] != "visual_evidence" for step in plan["steps"])


def test_employee_allocation_query_returns_all_exact_employee_rows(tmp_path):
    """A manager ID in another row must not be mistaken for Employee ID."""
    from backend.services.retrieval_models import RetrievalResult

    sid = "structured:fixture_employee_allocations"
    headers = [
        "Employee ID", "Project ID", "Project Name", "Project Role",
        "Allocation (%)", "Reporting Manager", "Start Date", "End Date", "Status",
    ]
    source_rows = [
        ["EMP501", "PRJ010", "Atlas", "Architect", 40, "EMP001", "2025-01-01", "2025-12-31", "Active"],
        ["EMP501", "PRJ011", "Beacon", "Advisor", 60, "EMP001", "2025-02-01", "2025-12-31", "Active"],
        ["EMP502", "PRJ010", "Atlas", "Engineer", 100, "EMP501", "2025-01-01", "2025-12-31", "Active"],
    ]
    records = [{
        "id": f"{sid}:schema",
        "text": "Project Allocation Register\nColumns\n" + "\n".join(f"- {h}" for h in headers),
        "filename": "project_allocation.xlsx",
        "path": "project_allocation.xlsx",
        "metadata": {
            "doc_type": "table_schema", "structured_id": sid,
            "headers": headers, "document_title": "Project Allocation Register",
            "source_type": "data", "source_file": "project_allocation.xlsx",
        },
    }]
    for index, values in enumerate(source_rows, start=2):
        row_text = "This record comes from the Project Allocation Register.\n" + "\n".join(
            f"{header}: {value}" for header, value in zip(headers, values)
        )
        records.append({
            "id": f"{sid}:row:{index}", "text": row_text,
            "filename": "project_allocation.xlsx", "path": "project_allocation.xlsx",
            "metadata": {
                "doc_type": "table_row", "structured_id": sid,
                "headers": headers, "row": index,
                "document_title": "Project Allocation Register",
                "source_type": "data", "source_file": "project_allocation.xlsx",
            },
        })
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    cache.replace_collection("enterprise", records)
    service = HybridSearchService(cache)
    result = service._complete_structured_retrieval(
        "Which projects is EMP501 allocated to?",
        RetrievalResult(chunks=[], context="", citations=[], citation_details=[]),
        "enterprise", None,
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    lines = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    headers_out = [value.strip() for value in lines[0].strip("|").split("|")]
    employee_index = headers_out.index("Employee ID")
    project_index = headers_out.index("Project Name")
    returned_rows = [
        [value.strip() for value in line.strip("|").split("|")]
        for line in lines[2:]
    ]
    assert [row[employee_index] for row in returned_rows] == ["EMP501", "EMP501"]
    assert {row[project_index] for row in returned_rows} == {"Atlas", "Beacon"}
    assert all("project_allocation.xlsx" in citation for citation in result.citations)


def test_employee_allocation_without_id_requests_clarification_not_full_table():
    result = _service().retrieve(
        "Which projects is the employee allocated to?",
        collection_id="enterprise",
        use_semantic=False,
    )
    assert "STRUCTURED EMPLOYEE ID REQUIRED" in result.context
    assert "Provide the exact employee ID" in result.context
    assert extract_authoritative_table(result.context) is None
    assert "EMP021" not in result.context


def test_unknown_employee_id_never_falls_back_to_allocation_rows():
    result = _service().retrieve(
        "Which projects is EMP99999 allocated to?",
        collection_id="enterprise",
        use_semantic=False,
    )
    assert "[STRUCTURED ID FILTER APPLIED]" in result.context
    assert "EMP99999" in result.context
    assert extract_authoritative_table(result.context) is None
    assert "EMP021" not in result.context


def test_unparseable_filter_condition_never_returns_broader_records(tmp_path):
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    cache.replace_collection(
        "enterprise",
        [
            {
                "id": "directory:schema",
                "text": "Employee directory records",
                "filename": "employee_directory.csv",
                "path": "employee_directory.csv",
                "metadata": {
                    "doc_type": "table_schema",
                    "structured_id": "directory",
                    "headers": ["Employee ID", "Department"],
                    "source_type": "data",
                },
            },
            {
                "id": "directory:row:2",
                "text": "Employee ID: EMP001\nDepartment: Engineering",
                "filename": "employee_directory.csv",
                "path": "employee_directory.csv",
                "metadata": {
                    "doc_type": "table_row",
                    "structured_id": "directory",
                    "headers": ["Employee ID", "Department"],
                    "row": 2,
                    "source_type": "data",
                },
            },
        ],
    )
    service = HybridSearchService(cache)
    question = "List employees with salary greater than 100000."
    result = service._complete_structured_retrieval(
        question,
        RetrievalResult(chunks=[], context="", citations=[], citation_details=[]),
        "enterprise",
        None,
    )
    assert "STRUCTURED FILTER NOT APPLIED" in result.context
    assert "No broader or unfiltered record set is returned" in result.context
    assert extract_authoritative_table(result.context) is None
    assert result.citations == []
    assert all(chunk.metadata.get("unsupported_condition") for chunk in result.chunks)


def test_directional_comparisons_still_count_with_number_words():
    """A comparison can be quantified by a word instead of a numeral.

    "under" and "over" are also locative ("recorded under Finance"), so only a
    following quantity makes them a condition the records could fail to satisfy.
    """
    from backend.services.hybrid_search import _FILTER_OPERATOR_CUE

    for phrase in ("under ten", "over a thousand", "below one hundred", "above five"):
        assert _FILTER_OPERATOR_CUE.search(f"Show projects with allocation {phrase}."), phrase


def test_a_location_phrase_is_not_an_unresolved_filter():
    """A department an employee is *recorded under* is a value, not a comparison.

    Reading "under" as "less than" made the directory question look like a filter
    the records could not satisfy, so the authoritative table was withheld.
    """
    result = _service().retrieve(
        "List the employees recorded under AI Engineering.",
        collection_id="enterprise",
        use_semantic=False,
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    assert "STRUCTURED FILTER NOT APPLIED" not in result.context
    assert _ids(table, "Department") == {"AI Engineering"}


def test_month_with_no_matching_rows_never_returns_unfiltered_incidents():
    result = _service().retrieve(
        "Which incidents were reported in March 2099?",
        collection_id="enterprise",
        use_semantic=False,
    )
    assert "[STRUCTURED DATE FILTER APPLIED]" in result.context
    assert "No records" in result.context
    assert extract_authoritative_table(result.context) is None


# ---------------------------------------------------------------------------
# Predicates a question states about the allocation records: who reports to
# whom, how much of a project someone is allocated, and which project. Every
# expected row set below is read out of the source workbook, so the assertions
# describe the data rather than a remembered answer.
# ---------------------------------------------------------------------------

ALLOCATION_FILE = "project_allocation.xlsx"


def _allocation_source():
    source_path = knowledge_base_file(ALLOCATION_FILE)
    workbook = load_workbook(source_path, read_only=True, data_only=True)
    rows = list(workbook.active.iter_rows(values_only=True))
    headers = [str(value).strip() for value in rows[0]]
    return headers, [dict(zip(headers, row)) for row in rows[1:]]


def _cell(row, header):
    return str(row.get(header, "") or "").strip()


def _table_records(table: str) -> list[dict[str, str]]:
    lines = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    headers = [cell.strip() for cell in lines[0].strip("|").split("|")]
    return [
        dict(zip(headers, [cell.strip() for cell in line.strip("|").split("|")]))
        for line in lines[2:]
    ]


def _numeric_cell(value):
    try:
        return float(str(value).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None


def _manager_with_several_reports(source) -> str:
    counts = Counter(_cell(row, "Reporting Manager") for row in source)
    manager, _ = next(
        (value, count) for value, count in counts.most_common() if value and count > 1
    )
    return manager


def _allocation_value_that_not_every_row_shares(source) -> str:
    counts = Counter(_cell(row, "Allocation (%)") for row in source)
    value, _ = next(
        (raw, count)
        for raw, count in counts.most_common()
        if _numeric_cell(raw) is not None and count < len(source)
    )
    return value


def _project_with_several_rows_and_a_shared_allocation(source):
    by_project: dict[str, list[dict]] = {}
    for row in source:
        name = _cell(row, "Project Name")
        if name:
            by_project.setdefault(name, []).append(row)
    for name, rows in sorted(by_project.items(), key=lambda item: (-len(item[1]), item[0])):
        counts = Counter(_cell(row, "Allocation (%)") for row in rows)
        for value, count in counts.most_common():
            if _numeric_cell(value) is not None and 1 <= count < len(rows):
                return name, value, rows
    raise AssertionError("the source needs a project whose rows do not all share one allocation")


def test_manager_relationship_phrasings_all_filter_the_manager_column():
    _, source = _allocation_source()
    manager = _manager_with_several_reports(source)
    expected = {
        _cell(row, "Employee ID") for row in source
        if _cell(row, "Reporting Manager") == manager
    }
    assert len(expected) > 1

    phrasings = (
        f"Which employees report to {manager}?",
        f"Who reports to {manager}?",
        f"Who are {manager}'s direct reports?",
        f"List the employees reporting to {manager}.",
        f"Which employees does {manager} manage?",
    )
    returned = set()
    for question in phrasings:
        result = _service().retrieve(question, collection_id="enterprise", use_semantic=False)
        table = extract_authoritative_table(result.context)
        assert table is not None, (question, result.context)
        records = _table_records(table)
        assert {_cell(record, "Employee ID") for record in records} == expected, question
        assert {_cell(record, "Reporting Manager") for record in records} == {manager}, question
        returned.add(frozenset(_cell(record, "Employee ID") for record in records))
    assert returned == {frozenset(expected)}


def test_relationship_answer_never_widens_into_other_tables_or_placeholder_cells():
    _, source = _allocation_source()
    manager = _manager_with_several_reports(source)
    question = f"Which employees report to {manager}?"

    result = _service().retrieve(question, collection_id="enterprise", use_semantic=False)
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    assert "Incident ID" not in table
    assert "Severity" not in table
    assert "Official Email" not in table
    assert "unknown" not in table.casefold()
    assert ALLOCATION_FILE in result.citations


def test_a_column_named_by_its_inflected_word_still_scores_its_own_table():
    """The table holding a question's stated quantity has to be in scope to filter it.

    "Which employees are 25% allocated?" names the ``Allocation (%)`` column with
    the verb of the same idea, not its spelling. Tables were scoped by identical
    word spellings alone, so the allocation table scored nothing, left the scope
    the question is filtered in, and its number was answered from an unfiltered
    join of every source that shares an employee ID.
    """
    from backend.services.hybrid_search import HybridSearchService, _tokenize

    table = {
        "title": "Project Allocation",
        "headers": ["Employee ID", "Project Name", "Project Role", "Allocation (%)"],
        "rows": [
            {"values": {
                "employeeid": "EMP021",
                "projectname": "Project Orion",
                "projectrole": "Cloud Architect",
                "allocation": "25",
            }},
        ],
    }
    tokens = set(_tokenize("Which employees are 25% allocated?"))
    # Only the table's own column names are considered here: the question's number
    # has to reach the table through the column it names, exactly as it does for a
    # table whose matching rows fall outside the sampled window.
    table["rows"] = []
    assert HybridSearchService._table_structured_score(tokens, table) > 0


def test_percentage_phrasings_all_filter_the_numeric_column():
    _, source = _allocation_source()
    allocation = _allocation_value_that_not_every_row_shares(source)
    expected = {
        _cell(row, "Employee ID") for row in source
        if _numeric_cell(_cell(row, "Allocation (%)")) == _numeric_cell(allocation)
    }

    phrasings = (
        f"Which employees have a {allocation}% project allocation?",
        f"List the employees with an allocation of {allocation} percent.",
        f"Which employees are {allocation}% allocated?",
        f"Find employees allocated at exactly {allocation} percent.",
    )
    for question in phrasings:
        result = _service().retrieve(question, collection_id="enterprise", use_semantic=False)
        table = extract_authoritative_table(result.context)
        assert table is not None, (question, result.context)
        records = _table_records(table)
        assert {_cell(record, "Employee ID") for record in records} == expected, question
        values = {
            _numeric_cell(_cell(record, "Allocation (%)")) for record in records
        }
        assert values == {_numeric_cell(allocation)}, (question, values)
        assert "unknown" not in table.casefold(), question


def test_project_and_allocation_predicates_are_applied_together():
    _, source = _allocation_source()
    project, allocation, _ = _project_with_several_rows_and_a_shared_allocation(source)
    expected = {
        _cell(row, "Employee ID") for row in source
        if _cell(row, "Project Name") == project
        and _numeric_cell(_cell(row, "Allocation (%)")) == _numeric_cell(allocation)
    }

    phrasings = (
        f"Which employees are allocated to {project} at {allocation}%?",
        f"Who is on {project} with {allocation}% allocation?",
        f"List {project} allocations where the percentage is exactly {allocation}.",
    )
    for question in phrasings:
        result = _service().retrieve(question, collection_id="enterprise", use_semantic=False)
        table = extract_authoritative_table(result.context)
        assert table is not None, (question, result.context)
        records = _table_records(table)
        assert {_cell(record, "Employee ID") for record in records} == expected, question
        assert {_cell(record, "Project Name") for record in records} == {project}, question
        assert {
            _numeric_cell(_cell(record, "Allocation (%)")) for record in records
        } == {_numeric_cell(allocation)}, question


def test_allocation_rows_keep_the_column_that_identifies_them():
    """Listing allocations must name the employee each row belongs to.

    The columns the allocation table shares with other sources are its own row
    identity, not foreign keys: an incident row is identified by Incident ID and
    its Employee ID column is a reference, but an allocation row is identified
    by the employee-project pair itself.
    """
    _, source = _allocation_source()
    project, allocation, _ = _project_with_several_rows_and_a_shared_allocation(source)
    expected = {
        _cell(row, "Employee ID") for row in source
        if _cell(row, "Project Name") == project
        and _numeric_cell(_cell(row, "Allocation (%)")) == _numeric_cell(allocation)
    }

    result = _service().retrieve(
        f"List {project} allocations where the percentage is exactly {allocation}.",
        collection_id="enterprise",
        use_semantic=False,
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    records = _table_records(table)
    assert {_cell(record, "Employee ID") for record in records} == expected
    assert all(_cell(record, "Employee ID") for record in records), table


def test_project_roster_is_filtered_before_it_is_rendered():
    _, source = _allocation_source()
    project = _project_with_several_rows_and_a_shared_allocation(source)[0]
    expected = {
        _cell(row, "Employee ID") for row in source if _cell(row, "Project Name") == project
    }

    phrasings = (
        f"Which employees are allocated to {project}?",
        f"List the employees allocated to {project}.",
        f"Who works on {project}?",
    )
    for question in phrasings:
        result = _service().retrieve(question, collection_id="enterprise", use_semantic=False)
        table = extract_authoritative_table(result.context)
        assert table is not None, (question, result.context)
        records = _table_records(table)
        assert {_cell(record, "Employee ID") for record in records} == expected, question
        assert "Incident ID" not in table, question
        assert "unknown" not in table.casefold(), question


def test_row_evidence_is_limited_to_the_rows_that_pass_the_predicate():
    _, source = _allocation_source()
    allocation = _allocation_value_that_not_every_row_shares(source)
    expected_rows = {
        index + 2
        for index, row in enumerate(source)
        if _numeric_cell(_cell(row, "Allocation (%)")) == _numeric_cell(allocation)
    }

    result = _service().retrieve(
        f"Which employees have a {allocation}% project allocation?",
        collection_id="enterprise",
        use_semantic=False,
    )
    row_evidence = {
        (chunk.metadata or {}).get("row")
        for chunk in result.chunks
        if (chunk.metadata or {}).get("doc_type") == "table_row"
        and chunk.filename == ALLOCATION_FILE
    }
    assert row_evidence, result.context
    assert row_evidence == expected_rows


def test_a_relationship_value_no_row_states_returns_no_records():
    _, source = _allocation_source()
    manager = _manager_with_several_reports(source)
    absent = f"{manager}77"
    stated = {
        _cell(row, "Reporting Manager") for row in source
    } | {_cell(row, "Employee ID") for row in source}
    assert absent not in stated

    result = _service().retrieve(
        f"Which employees report to {absent}?",
        collection_id="enterprise",
        use_semantic=False,
    )
    table = extract_authoritative_table(result.context)
    assert table is None or not _table_records(table), result.context
    leaked = {_cell(row, "Employee ID") for row in source} & set((table or "").split())
    assert not leaked, table





def _allocation_value_with_several_rows(source) -> str:
    counts = Counter(_cell(row, "Allocation (%)") for row in source)
    candidates = [
        (raw, count) for raw, count in counts.items()
        if _numeric_cell(raw) is not None and count > 1
    ]
    value, count = max(candidates, key=lambda item: (item[1], -_numeric_cell(item[0])))
    assert count < len(source), "the source needs an allocation not every row shares"
    return value


def test_a_count_question_gathers_exactly_the_rows_it_would_count():
    """Counting and listing the same predicate must read from the same row evidence."""
    _, source = _allocation_source()
    allocation = _allocation_value_with_several_rows(source)
    expected = {
        _cell(row, "Employee ID") for row in source
        if _numeric_cell(_cell(row, "Allocation (%)")) == _numeric_cell(allocation)
    }
    assert len(expected) > 1

    listing = _service().retrieve(
        f"Which employees have a {allocation}% project allocation?",
        collection_id="enterprise",
        use_semantic=False,
    )
    counting = _service().retrieve(
        f"How many employees have a {allocation}% project allocation?",
        collection_id="enterprise",
        use_semantic=False,
    )

    def row_evidence(result):
        return {
            (chunk.metadata or {}).get("row")
            for chunk in result.chunks
            if (chunk.metadata or {}).get("doc_type") == "table_row"
            and chunk.filename == ALLOCATION_FILE
        }

    expected_rows = {
        index + 2
        for index, row in enumerate(source)
        if _numeric_cell(_cell(row, "Allocation (%)")) == _numeric_cell(allocation)
    }
    assert row_evidence(listing) == expected_rows
    assert row_evidence(counting) == expected_rows


def test_a_join_brings_only_the_sources_that_hold_the_asked_field():
    """Asking for one field from another table must not append every record that shares an ID.

    Employee codes key the allocation, directory and incident sources, so joining
    all of them puts an employee's incidents into an allocation answer.
    """
    _, source = _allocation_source()
    allocation = _allocation_value_with_several_rows(source)
    expected = {
        _cell(row, "Employee ID") for row in source
        if _numeric_cell(_cell(row, "Allocation (%)")) == _numeric_cell(allocation)
    }

    result = _service().retrieve(
        f"List the employees with a {allocation}% project allocation and their departments.",
        collection_id="enterprise",
        use_semantic=False,
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    records = _table_records(table)
    assert {_cell(record, "Employee ID") for record in records} == expected
    assert any(_cell(record, "Department") for record in records), table
    for unrelated in ("Incident ID", "Severity", "Assigned Team", "Incident Date"):
        assert unrelated not in table, table


def test_list_wording_without_schema_binding_leaves_document_results_intact(tmp_path):
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    policy = (
        "HR must confirm the approved policy version and effective date before "
        "implementation. Leave values in this policy require HR confirmation "
        "before they take effect."
    )
    cache.replace_collection(
        "enterprise",
        [
            {
                "id": "policy:p1",
                "text": policy,
                "filename": "02_Global_Leave_Time_Off_Policy_Revised.pdf",
                "path": "02_Global_Leave_Time_Off_Policy_Revised.pdf",
                "metadata": {"doc_type": "pdf_text", "source_type": "document", "page": 1},
            },
            {
                "id": "directory:schema",
                "text": "Employee directory records",
                "filename": "employee_directory.csv",
                "path": "employee_directory.csv",
                "metadata": {
                    "doc_type": "table_schema",
                    "structured_id": "directory",
                    "headers": ["Employee ID", "Department", "Designation"],
                    "source_type": "data",
                },
            },
            {
                "id": "directory:row:2",
                "text": "Employee ID: EMP001\nDepartment: Engineering\nDesignation: HR Director",
                "filename": "employee_directory.csv",
                "path": "employee_directory.csv",
                "metadata": {
                    "doc_type": "table_row",
                    "structured_id": "directory",
                    "headers": ["Employee ID", "Department", "Designation"],
                    "row": 2,
                    "source_type": "data",
                },
            },
        ],
    )
    service = HybridSearchService(cache)
    policy_chunk = RetrievedChunk(
        id="policy:p1",
        text=policy,
        filename="02_Global_Leave_Time_Off_Policy_Revised.pdf",
        path="02_Global_Leave_Time_Off_Policy_Revised.pdf",
        metadata={"doc_type": "pdf_text", "source_type": "document"},
    )
    result = RetrievalResult(
        chunks=[policy_chunk], context="policy context", citations=[], citation_details=[]
    )
    returned = service._complete_structured_retrieval(
        "Which leave-policy values require HR confirmation before official implementation?",
        result,
        "enterprise",
        None,
    )
    assert returned is result
    assert returned.context == "policy context"
    assert "AUTHORITATIVE TABLE" not in returned.context
    assert "STRUCTURED FILTER NOT APPLIED" not in returned.context


def test_bound_structured_lists_still_render_their_table():
    incidents = _service().retrieve(
        "List all high-severity incidents.",
        collection_id="enterprise",
        use_semantic=False,
    )
    incident_table = extract_authoritative_table(incidents.context)
    assert incident_table is not None, incidents.context
    assert "Severity" in incident_table
    assert "High" in incident_table

    allocations = _service().retrieve(
        "Which employees have an allocation below 100 percent?",
        collection_id="enterprise",
        use_semantic=False,
    )
    allocation_table = extract_authoritative_table(allocations.context)
    assert allocation_table is not None, allocations.context
    assert "Allocation (%)" in allocation_table


def test_unresolved_cue_with_empty_result_emits_no_filter_limitation(tmp_path):
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    cache.replace_collection(
        "enterprise",
        [
            {
                "id": "directory:schema",
                "text": "Employee directory records",
                "filename": "employee_directory.csv",
                "path": "employee_directory.csv",
                "metadata": {
                    "doc_type": "table_schema",
                    "structured_id": "directory",
                    "headers": ["Employee ID", "Department", "Designation"],
                    "source_type": "data",
                },
            },
            {
                "id": "directory:row:2",
                "text": "Employee ID: EMP001\nDepartment: Engineering\nDesignation: HR Director",
                "filename": "employee_directory.csv",
                "path": "employee_directory.csv",
                "metadata": {
                    "doc_type": "table_row",
                    "structured_id": "directory",
                    "headers": ["Employee ID", "Department", "Designation"],
                    "row": 2,
                    "source_type": "data",
                },
            },
        ],
    )
    service = HybridSearchService(cache)
    empty = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
    returned = service._complete_structured_retrieval(
        "Which employee communications may need revision after a leave-policy change?",
        empty,
        "enterprise",
        None,
    )
    assert returned is empty
    assert returned.context == ""
    assert returned.chunks == []
