"""Schema-driven record retrieval: planning, complete-set scope, cache hygiene,
citation provenance.

Every expectation is derived from the source data or from the fixture schema
itself — no production answer, employee ID, project ID, column name or question
string is baked into the assertions as a constant.
"""

import re
from dataclasses import replace
from unittest.mock import MagicMock, patch

import pytest
from openpyxl import load_workbook

from backend.services import agent_service
from backend.services import structured_query_planner as planner
from backend.services.agent_service import AgentOrchestrator, run_agentic_rag
from backend.services.cache_service import BM25CorpusCache
from backend.services.chat_service import (
    extract_authoritative_table,
    generate_answer,
    record_evidence_missing,
    record_evidence_refusal_answer,
)
from backend.services.hybrid_search import HybridSearchService
from backend.services.retrieval_models import RetrievalResult, RetrievedChunk, citation_location
from backend.services.semantic_cache import SemanticResponseCache, semantic_cache
from backend.services.structured_query_planner import _norm
from backend.services.evaluation_metrics import is_refusal_answer
from knowledge_base_paths import knowledge_base_file

ALLOC_HEADERS = [
    "Employee ID", "Project ID", "Project Name", "Project Role",
    "Allocation (%)", "Reporting Manager", "Start Date", "End Date", "Status",
]
DIRECTORY_HEADERS = ["Employee ID", "Employee Name", "Department", "Manager"]

# Controlled fixture: two employees share the highest allocation on one project
# (tie), one employee has a record with missing values, and EMP504 exists only
# in the directory so it has no allocations at all.
ALLOC_ROWS = [
    ["EMP501", "PRJ010", "Atlas", "Architect", 40, "EMP001", "2025-01-05 00:00:00", "2025-12-31 00:00:00", "Active"],
    ["EMP501", "PRJ011", "Beacon", "Advisor", 60, "EMP001", "2025-02-05 00:00:00", "", ""],
    ["EMP502", "PRJ010", "Atlas", "Engineer", 100, "EMP501", "2025-01-20 00:00:00", "2025-12-31 00:00:00", "Active"],
    ["EMP503", "PRJ011", "Beacon", "Analyst", 100, "EMP501", "2025-01-25 00:00:00", "2025-12-31 00:00:00", "Inactive"],
    ["EMP505", "PRJ010", "Atlas", "QA Engineer", 100, "EMP501", "2025-03-01 00:00:00", "2025-12-31 00:00:00", "Active"],
]
DIRECTORY_ROWS = [
    ["EMP501", "Ada", "Platform", "EMP001"],
    ["EMP502", "Bo", "Platform", "EMP501"],
    ["EMP503", "Cy", "Analytics", "EMP501"],
    ["EMP504", "Di", "Support", "EMP001"],
    ["EMP505", "Ed", "Quality", "EMP501"],
]


def _record(sid, headers, values, row, filename, title, text):
    return {
        "id": f"{sid}:row:{row}",
        "text": text,
        "filename": filename,
        "path": filename,
        "metadata": {
            "doc_type": "table_row", "structured_id": sid, "headers": headers,
            "row": row, "sheet": "Sheet1", "document_title": title,
            "source_type": "data", "source_file": filename, "filename": filename,
        },
    }


def _schema_record(sid, headers, filename, title):
    return {
        "id": f"{sid}:schema",
        "text": f"{title}\nColumns\n" + "\n".join(f"- {header}" for header in headers),
        "filename": filename,
        "path": filename,
        "metadata": {
            "doc_type": "table_schema", "structured_id": sid, "headers": headers,
            "sheet": "Sheet1", "document_title": title, "source_type": "data",
            "source_file": filename, "filename": filename,
        },
    }


def _fixture_records():
    records = [
        _schema_record("structured:fixture_allocations", ALLOC_HEADERS, "project_allocation.xlsx", "Project Allocation - Sheet1"),
        _schema_record("structured:fixture_directory", DIRECTORY_HEADERS, "Employee_Directory.xlsx", "Employee Directory - Sheet"),
    ]
    for index, values in enumerate(ALLOC_ROWS, start=2):
        records.append(_record(
            "structured:fixture_allocations", ALLOC_HEADERS, values, index,
            "project_allocation.xlsx", "Project Allocation - Sheet1",
            "Project allocation record.\n" + "\n".join(f"{h}: {v}" for h, v in zip(ALLOC_HEADERS, values)),
        ))
    for index, values in enumerate(DIRECTORY_ROWS, start=2):
        records.append(_record(
            "structured:fixture_directory", DIRECTORY_HEADERS, values, index,
            "Employee_Directory.xlsx", "Employee Directory - Sheet",
            "Employee directory record.\n" + "\n".join(f"{h}: {v}" for h, v in zip(DIRECTORY_HEADERS, values)),
        ))
    return records


@pytest.fixture()
def fixture_service(tmp_path):
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    cache.replace_collection("enterprise", _fixture_records())
    return HybridSearchService(cache)


def _table_rows(table):
    lines = [line for line in (table or "").splitlines() if line.strip().startswith("|")]
    if len(lines) < 3:
        return []
    headers = [cell.strip() for cell in lines[0].strip("|").split("|")]
    return [
        dict(zip(headers, [cell.strip() for cell in line.strip("|").split("|")]))
        for line in lines[2:]
    ]


def _column(records, name):
    return {record[name] for record in records if name in record}


def _source():
    path = knowledge_base_file("project_allocation.xlsx")
    workbook = load_workbook(path, read_only=True, data_only=True)
    rows = list(workbook.active.iter_rows(values_only=True))
    headers = [str(value).strip() for value in rows[0]]
    return headers, [dict(zip(headers, row)) for row in rows[1:]]


def _planner_table(headers, rows, sid, filename="Staff_Allocation.xlsx", title="Staff Allocation"):
    return {
        sid: {
            "filename": filename, "sheet": "Sheet1", "title": title,
            "headers": list(headers),
            "rows": [
                {
                    "row": index, "id": f"{sid}:row:{index}",
                    "record": {"id": f"{sid}:row:{index}", "filename": filename,
                               "metadata": {"sheet": "Sheet1", "row": index, "filename": filename}},
                    "values": {_norm(header): str(value) for header, value in zip(headers, values)},
                }
                for index, values in enumerate(rows, start=2)
            ],
        }
    }


# A schema that shares nothing with the enterprise corpus: different identifier
# prefixes, different field names, a different numeric column. Planning must work
# anyway, because it reads the schema instead of a list of known fields.
STAFF_SCHEMA = _planner_table(
    ["Staff Ref", "Site", "Duty Split", "Lead Ref", "Shift Start", "Covered"],
    [
        ["STF009", "NORTH", "60", "STF001", "2025-01-05", "yes"],
        ["STF009", "SOUTH", "40", "STF002", "2025-02-05", "yes"],
        ["STF090", "NORTH", "100", "STF001", "2025-03-05", "no"],
        ["STF010", "NORTH", "60", "STF009", "2025-04-05", "yes"],
    ],
    "structured:staff",
)


def test_planner_resolves_identifiers_and_fields_from_an_unrelated_schema():
    plan = planner.plan_structured_query("Which sites is staff STF009 assigned to?", STAFF_SCHEMA)
    assert plan is not None
    assert plan.operation == "list"
    assert plan.subject_sids == ("structured:staff",)
    assert plan.record_keys() == {"stf009": "staffref"}
    assert plan.record_scoped is True
    assert plan.extreme is None


def test_planner_never_resolves_a_neighbouring_identifier():
    assert planner.plan_structured_query("Which sites is staff STF0090 assigned to?", STAFF_SCHEMA) is None


def test_planner_leaves_a_conceptual_question_to_document_retrieval():
    assert planner.plan_structured_query("Explain the rota policy for STF009", STAFF_SCHEMA) is None


def test_planner_finds_the_extreme_only_in_a_column_that_holds_numbers():
    plan = planner.plan_structured_query("Which site gives STF009 the highest duty split?", STAFF_SCHEMA)
    assert plan is not None
    assert (plan.extreme, plan.extreme_column) == ("max", "Duty Split")
    assert plan.operation == "list"

    rows = STAFF_SCHEMA["structured:staff"]["rows"]
    top = planner.extreme_rows(rows, "Duty Split", "max")
    assert [entry["values"]["site"] for entry in top] == ["NORTH"]


def test_planner_preserves_every_row_that_attains_the_extreme_value():
    tables = _planner_table(
        ["Staff Ref", "Site", "Duty Split"],
        [["STF009", "NORTH", "60"], ["STF009", "SOUTH", "60"], ["STF009", "EAST", "20"]],
        "structured:staff",
    )
    plan = planner.plan_structured_query("Which site gives STF009 the highest duty split?", tables)
    assert plan is not None
    tied = planner.extreme_rows(tables["structured:staff"]["rows"], plan.extreme_column, plan.extreme)
    assert len(tied) == 2


def test_planner_counts_and_keeps_the_source_table_of_the_asked_field():
    plan = planner.plan_structured_query("How many sites does staff STF009 cover?", STAFF_SCHEMA)
    assert plan is not None
    assert plan.operation == "count"
    assert plan.answer_sids == ("structured:staff",)
    assert plan.answerable_by("structured:staff") is True


def test_planner_does_not_scope_a_set_whose_subject_is_the_referenced_column():
    # STF009 is stored as Staff Ref (its own record) and as Lead Ref (a reference
    # from other records). Asking for the staff who report to it is about those
    # other records, so the plan must not scope the answer to STF009's own rows.
    plan = planner.plan_structured_query("Which staff report to STF009?", STAFF_SCHEMA)
    assert plan is not None
    assert plan.record_scoped is False


def test_retrieval_keeps_only_rows_that_satisfy_the_record_scope(fixture_service):
    result = fixture_service.retrieve(
        "Which projects is EMP501 allocated to?", collection_id="enterprise", use_semantic=False
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    records = _table_rows(table)
    assert _column(records, "Employee ID") == {"EMP501"}
    assert _column(records, "Project Name") == {"Atlas", "Beacon"}
    for asked, expected in (("Employee ID", "EMP501"),):
        assert all(value == expected for value in _column(records, asked))


def test_retrieval_returns_every_matching_record_not_a_sample(fixture_service):
    result = fixture_service.retrieve(
        "Which employees are allocated to PRJ010?", collection_id="enterprise", use_semantic=False
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    records = _table_rows(table)
    keyed = ALLOC_HEADERS.index("Employee ID")
    asked = ALLOC_HEADERS.index("Project ID")
    matching = {row[keyed] for row in ALLOC_ROWS if row[asked] == "PRJ010"}
    assert _column(records, "Employee ID") == matching
    # An employee allocated only to another project cannot appear.
    excluded = {row[keyed] for row in ALLOC_ROWS if row[asked] != "PRJ010"} - matching
    assert excluded
    for other in excluded:
        assert re.search(rf"\b{other}\b(?!\d)", result.context) is None


def test_extreme_question_returns_every_row_attaining_the_value(fixture_service):
    result = fixture_service.retrieve(
        "Which employee has the highest allocation on PRJ010?",
        collection_id="enterprise", use_semantic=False,
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    records = _table_rows(table)
    assert _column(records, "Allocation (%)") == {"100"}
    assert _column(records, "Employee ID") == {"EMP502", "EMP505"}


def test_date_and_record_conditions_are_both_applied(fixture_service):
    # The record predicate and the calendar predicate must both hold: EMP501 has
    # two allocations but only one of them started in the asked month.
    result = fixture_service.retrieve(
        "Which projects did EMP501 start in January 2025?",
        collection_id="enterprise", use_semantic=False,
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    records = _table_rows(table)
    assert len(records) == 1
    assert records[0]["Project Name"] == "Atlas"


def test_a_project_the_schema_does_not_hold_cannot_render_the_unfiltered_table(fixture_service):
    # The record pass is also called directly by the agent orchestrator, without
    # the membership guard that retrieve() runs first, so an unanswerable project
    # roster must yield no rows there too.
    result = fixture_service._complete_structured_retrieval(
        "Who works on Project Mercury?",
        RetrievalResult(chunks=[], context="", citations=[], citation_details=[]),
        "enterprise", None,
    )
    assert extract_authoritative_table(result.context) is None, result.context
    for value in ("EMP501", "EMP502", "EMP503", "EMP505"):
        assert re.search(rf"\b{value}\b", result.context) is None, result.context


def test_count_aggregate_is_taken_over_the_scoped_records(fixture_service):
    result = fixture_service.retrieve(
        "How many projects is EMP501 allocated to?", collection_id="enterprise", use_semantic=False
    )
    notes = [
        chunk for chunk in result.chunks
        if (chunk.metadata or {}).get("doc_type") == "table_count"
    ]
    assert notes, result.context
    assert "2 data rows" in notes[0].text
    assert "Project Allocation" in notes[0].text
    assert "Employee Directory" not in notes[0].text


def test_missing_source_values_are_reported_as_unknown_not_invented(fixture_service):
    result = fixture_service.retrieve(
        "Which projects is EMP501 allocated to?", collection_id="enterprise", use_semantic=False
    )
    records = _table_rows(extract_authoritative_table(result.context))
    beacon = next(record for record in records if record["Project Name"] == "Beacon")
    assert beacon["Status"] == "unknown"
    assert beacon["End Date"] == "unknown"


@pytest.mark.parametrize(
    "question,identifier",
    [
        ("Which projects is EMP599 allocated to?", "EMP599"),
        ("Which projects is EMP5010 allocated to?", "EMP5010"),
        ("Which projects is EMP504 allocated to?", "EMP504"),
    ],
)
def test_absent_record_is_reported_as_no_match_without_fallback_rows(fixture_service, question, identifier):
    result = fixture_service.retrieve(question, collection_id="enterprise", use_semantic=False)
    assert "[STRUCTURED ID FILTER APPLIED]" in result.context, result.context
    assert identifier in result.context
    assert extract_authoritative_table(result.context) is None
    for other in ("EMP501", "EMP502", "EMP505"):
        if other != identifier:
            assert re.search(rf"\b{other}\b(?!\d)", result.context) is None


def test_citations_carry_row_provenance_for_the_rendered_records(fixture_service):
    result = fixture_service.retrieve(
        "Which projects is EMP501 allocated to?", collection_id="enterprise", use_semantic=False
    )
    locations = [citation_location(chunk) for chunk in result.chunks]
    table_rows = [location for location in locations if location and re.search(r"row[s]? \d", location)]
    assert table_rows, locations
    assert all("Sheet" in location for location in table_rows)


def test_document_scope_filter_keeps_rows_of_that_source(fixture_service):
    result = fixture_service.retrieve(
        "Which projects is EMP501 allocated to?",
        collection_id="enterprise",
        use_semantic=False,
        metadata_filter={"filename": "project_allocation.xlsx"},
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    assert _column(_table_rows(table), "Employee ID") == {"EMP501"}


def test_filter_keys_that_name_neither_a_column_nor_a_source_are_ignored(fixture_service):
    empty = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
    result = fixture_service._complete_structured_retrieval(
        "Which projects is EMP501 allocated to?", empty, "enterprise", {"workspace": "somewhere-else"}
    )
    assert extract_authoritative_table(result.context) is not None, result.context


def test_column_filter_still_narrows_rows(fixture_service):
    empty = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
    result = fixture_service._complete_structured_retrieval(
        "Which projects is EMP501 allocated to?", empty, "enterprise", {"status": "Active"}
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    assert _column(_table_rows(table), "Project Name") == {"Atlas"}


def test_missing_relational_source_is_not_reported_as_no_record(tmp_path):
    cache = BM25CorpusCache(str(tmp_path / "empty.json"))
    cache.replace_collection("enterprise", [
        {"id": " prose:1", "text": "Annual leave policy.", "filename": "handbook.pdf",
         "path": "handbook.pdf", "metadata": {"doc_type": "text", "source_type": "text"}},
    ])
    service = HybridSearchService(cache)
    empty = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
    record_result = service._complete_structured_retrieval(
        "Which projects is EMP501 allocated to?", empty, "enterprise", None
    )
    assert "[STRUCTURED SOURCE NOT LOADED]" in record_result.context
    assert "data-loading limitation" in record_result.context
    assert "table_source_missing" in [str((c.metadata or {}).get("doc_type")) for c in record_result.chunks]

    prose_result = service._complete_structured_retrieval(
        "What is the annual leave policy?", empty, "enterprise", None
    )
    assert prose_result is empty


@pytest.mark.parametrize(
    "question",
    [
        "Which projects is EMP021 allocated to?",
        "Who is EMP022's reporting manager?",
        "Which employee has the highest allocation on PRJ002?",
        "How many employees are allocated to Project Orion?",
    ],
)
def test_record_questions_never_read_from_or_write_to_the_response_cache(question):
    from backend.services.semantic_cache import is_cacheable

    assert is_cacheable(question) is False


def test_ordinary_document_questions_still_use_the_response_cache():
    from backend.services.semantic_cache import is_cacheable

    assert is_cacheable("What is the annual leave policy?") is True


def _embedding(index, width=64):
    values = [0.0] * width
    values[0] = 1.0
    values[1] = index
    return values


def test_refusal_answers_are_not_stored_and_record_codes_are_not_shared():
    cache = SemanticResponseCache()
    refusal = "I couldn't find this information in the enterprise knowledge base."
    assert is_refusal_answer(refusal) is True

    cache.set("Which projects is EMP501 allocated to?", _embedding(0.1), refusal)
    assert cache._entries == []

    answer = "EMP501 is allocated to Atlas and Beacon."
    cache.set("Which projects is EMP501 allocated to?", _embedding(0.1), answer)

    # The two questions embed almost identically; only the record named decides.
    assert cache.get("Which projects is EMP502 allocated to?", _embedding(0.11))[0] is None
    assert cache.get("Which projects is EMP5010 allocated to?", _embedding(0.11))[0] is None
    assert cache.get("Which projects is EMP501 assigned to?", _embedding(0.11))[0] is not None


def test_stale_pipeline_entries_are_not_served():
    cache = SemanticResponseCache()
    cache.set("What is the leave policy?", _embedding(0.1), "Leave accrues monthly.")
    entry = cache._entries[0]
    cache._entries[0] = replace(entry, metadata={"pipeline_version": entry.metadata["pipeline_version"] - 1})
    assert cache.get("What is the leave policy?", _embedding(0.1))[0] is None


def _employees_by_allocation_count():
    """Real employee codes from the corpus: the most-allocated and a single one."""
    _, source = _source()
    counts: dict[str, int] = {}
    for row in source:
        key = str(row.get("Employee ID", "")).strip()
        if key:
            counts[key] = counts.get(key, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    single = next((key for key, count in ordered if count == 1), ordered[-1][0])
    return [ordered[0][0], single]


@pytest.mark.parametrize("rank", [0, 1], ids=["most-allocations", "single-allocation"])
def test_every_real_allocation_row_of_the_record_is_returned(rank):
    employee = _employees_by_allocation_count()[rank]
    _, source = _source()
    expected = {
        str(row.get("Project ID", "")).strip()
        for row in source
        if str(row.get("Employee ID", "")).strip() == employee
    }
    service = HybridSearchService(BM25CorpusCache())
    result = service.retrieve(
        f"Which projects is {employee} allocated to?", collection_id="enterprise", use_semantic=False
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    records = _table_rows(table)
    assert _column(records, "Employee ID") == {employee}
    assert _column(records, "Project ID") == expected
    assert "project_allocation.xlsx" in result.citations


@pytest.mark.parametrize("rank", [0, 1], ids=["most-allocations", "single-allocation"])
def test_a_follow_up_that_restates_the_record_stays_scoped(rank):
    employee = _employees_by_allocation_count()[rank]
    service = HybridSearchService(BM25CorpusCache())
    result = service.retrieve(
        f"And what is {employee}'s allocation percentage on that project?",
        collection_id="enterprise", use_semantic=False,
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, result.context
    assert _column(_table_rows(table), "Employee ID") == {employee}


# ── Unrelated documents cannot answer a record question ─────────────────────
#
# The reported failure: "Which projects is EMP021 allocated to?" was answered
# with the steps of a service-desk workflow diagram. Those steps name no
# employee, no project and no allocation, so they are not evidence for the
# question — the record engine simply had contributed nothing to the context
# that reached generation.

UNRELATED_STEPS = "Incident intake. Ticket triage. Escalation to L2. Resolution. Closure."


def _visual_chunk(text: str = UNRELATED_STEPS) -> RetrievedChunk:
    return RetrievedChunk(
        id="service-desk-vision",
        text=text,
        filename="service_desk_workflow.png",
        path="service_desk_workflow.png",
        metadata={"text_origin": "vision", "source_type": "image"},
    )


def _prose_chunk() -> RetrievedChunk:
    return RetrievedChunk(
        id="policy-text",
        text="The incident response policy defines the escalation ladder.",
        filename="policy.pdf",
        path="policy.pdf",
        metadata={"doc_type": "text"},
    )


def _structured_chunk(doc_type: str, text: str) -> RetrievedChunk:
    return RetrievedChunk(
        id=f"{doc_type}-1",
        text=text,
        filename="project_allocation.xlsx",
        path="project_allocation.xlsx",
        metadata={"doc_type": doc_type, "requirement": "structured"},
    )


def _retrieval_of(*chunks: RetrievedChunk) -> RetrievalResult:
    items = list(chunks)
    return RetrievalResult(
        chunks=items,
        context="\n".join(item.text for item in items),
        citations=[item.filename for item in items],
        citation_details=[{"documentName": item.filename, "chunk_text": item.text} for item in items],
    )


def _fixture_allocations_by_employee() -> dict[str, list[list]]:
    keyed = ALLOC_HEADERS.index("Employee ID")
    grouped: dict[str, list[list]] = {}
    for row in ALLOC_ROWS:
        grouped.setdefault(str(row[keyed]), []).append(row)
    return grouped


def _fixture_employee_with_allocations(count: int) -> str:
    return next(
        employee
        for employee, rows in sorted(_fixture_allocations_by_employee().items())
        if len(rows) == count
    )


def _fixture_directory_only_employee() -> str:
    """An employee the directory holds but no allocation record references."""
    allocated = set(_fixture_allocations_by_employee())
    keyed = DIRECTORY_HEADERS.index("Employee ID")
    return next(str(row[keyed]) for row in DIRECTORY_ROWS if str(row[keyed]) not in allocated)


def test_evidence_that_holds_no_records_is_recognised_as_no_record_evidence():
    employee = _employees_by_allocation_count()[1]
    question = f"Which projects is {employee} allocated to?"

    assert record_evidence_missing(question, _retrieval_of(_visual_chunk())) is True
    assert record_evidence_missing(question, _retrieval_of(_prose_chunk(), _visual_chunk())) is True

    # Resolved rows answer the question, and the record engine's own report of
    # why no row matches explains its absence. Both stay with generation.
    assert record_evidence_missing(
        question, _retrieval_of(_structured_chunk("table_row", "Employee ID: EMP021"), _visual_chunk())
    ) is False
    assert record_evidence_missing(
        question, _retrieval_of(_structured_chunk("table_filter_no_match", "[STRUCTURED ID FILTER APPLIED] none"))
    ) is False

    # Nothing at all is the empty-context path's report, which also names the
    # source file a question asked about.
    assert record_evidence_missing(question, _retrieval_of()) is False

    # A question the documents own keeps answering from the documents.
    assert record_evidence_missing("What does the incident response policy say?", _retrieval_of(_prose_chunk())) is False


def test_record_guard_defers_to_documents_when_no_identifier_is_named():
    """A set/count phrase alone does not prove records are required.

    "Which projects are in scope for the dashboard?" names no record identifier,
    so a policy page or portfolio slide can hold the answer; refusing generation
    because no table row was retrieved would replace a supported answer.
    """
    assert record_evidence_missing(
        "Which projects are in scope for the dashboard?",
        _retrieval_of(_prose_chunk()),
    ) is False


def test_pipeline_refuses_a_record_question_supported_only_by_unrelated_documents(monkeypatch):
    employee = _employees_by_allocation_count()[1]
    question = f"Which projects is {employee} allocated to?"
    monkeypatch.setattr(agent_service, "storage", MagicMock())

    with patch.object(
        AgentOrchestrator, "execute_plan", return_value=_retrieval_of(_visual_chunk())
    ), patch(
        "backend.services.agent_service.generate_answer",
        side_effect=AssertionError("a record question must not be generated from unrelated evidence"),
    ):
        result = run_agentic_rag(question=question, workspace="enterprise", use_semantic_cache=False)

    assert result["answer"] == record_evidence_refusal_answer()
    assert is_refusal_answer(result["answer"]) is True
    assert result["citations"] == []
    assert result["citation_details"] == []


def test_pipeline_answers_the_reported_question_from_its_allocation_records(monkeypatch):
    employee = "EMP021"
    question = f"Which projects is {employee} allocated to?"
    _, source = _source()
    expected = {
        str(row["Project Name"]).strip()
        for row in source
        if str(row.get("Employee ID", "")).strip() == employee
    }
    assert expected, f"{employee} has no allocation row in the source file"

    retrieval = HybridSearchService(BM25CorpusCache()).retrieve(
        question, collection_id="enterprise", use_semantic=False
    )
    monkeypatch.setattr(agent_service, "storage", MagicMock())
    with patch.object(AgentOrchestrator, "execute_plan", return_value=retrieval):
        result = run_agentic_rag(question=question, workspace="enterprise", use_semantic_cache=False)

    records = _table_rows(extract_authoritative_table(result["answer"]))
    assert records, result["answer"]
    assert _column(records, "Employee ID") == {employee}
    assert _column(records, "Project Name") == expected
    # The cited evidence is the allocation source, and it carries the very
    # project names the answer reports — nothing else is offered as support.
    assert set(result["citations"]) == {"project_allocation.xlsx"}
    cited_text = " ".join(str(detail.get("chunk_text") or "") for detail in result["citation_details"])
    for name in expected:
        assert name in cited_text
    assert UNRELATED_STEPS not in result["answer"]


def test_a_contaminated_or_stale_cache_entry_cannot_answer_a_record_question(monkeypatch):
    employee = _employees_by_allocation_count()[1]
    question = f"Which projects is {employee} allocated to?"
    from backend.services.semantic_cache import is_cacheable

    assert is_cacheable(question) is False

    retrieval = HybridSearchService(BM25CorpusCache()).retrieve(
        question, collection_id="enterprise", use_semantic=False
    )
    semantic_cache.clear()
    # An entry written by an older pipeline that answered this question from a
    # diagram: the record path must not read it, and must not overwrite it.
    semantic_cache.set(question, _embedding(0.1), UNRELATED_STEPS, citations=["service_desk_workflow.png"])
    assert semantic_cache.size() == 1, "the contaminated entry has to be present for this to test anything"
    monkeypatch.setattr(agent_service, "storage", MagicMock())
    try:
        with patch.object(AgentOrchestrator, "execute_plan", return_value=retrieval):
            result = run_agentic_rag(question=question, workspace="enterprise")
    finally:
        semantic_cache.clear()

    assert UNRELATED_STEPS not in result["answer"]
    assert _column(_table_rows(extract_authoritative_table(result["answer"])), "Employee ID") == {employee}


def test_several_allocations_are_answered_in_full_with_unrelated_evidence_present(fixture_service):
    employee = _fixture_employee_with_allocations(2)
    expected = {
        str(row[ALLOC_HEADERS.index("Project Name")]).strip()
        for row in _fixture_allocations_by_employee()[employee]
    }
    assert len(expected) > 1
    question = f"Which projects is {employee} allocated to?"
    result = fixture_service.retrieve(question, collection_id="enterprise", use_semantic=False)

    contaminated_context = (
        result.context
        + f"\nSOURCE: service_desk_workflow.png\n  EVIDENCE 1\n    requirement: visual\n    evidence:\n      {UNRELATED_STEPS}\n"
    )
    answer = generate_answer(question, contaminated_context)

    records = _table_rows(extract_authoritative_table(answer))
    assert records, answer
    assert _column(records, "Employee ID") == {employee}
    assert _column(records, "Project Name") == expected
    assert UNRELATED_STEPS not in answer


@pytest.mark.parametrize("case", ["directory-only", "unknown-neighbour"])
def test_an_absent_record_is_reported_without_other_sources_standing_in(
    fixture_service, case
):
    if case == "directory-only":
        employee = _fixture_directory_only_employee()
    else:
        employee = f"{_fixture_employee_with_allocations(2)}0"
    question = f"Which projects is {employee} allocated to?"
    result = fixture_service.retrieve(question, collection_id="enterprise", use_semantic=False)

    assert "[STRUCTURED ID FILTER APPLIED]" in result.context, result.context
    assert extract_authoritative_table(result.context) is None
    # The record engine reported the absence itself, so this is answerable
    # evidence rather than a refusal — and no other source is offered for it.
    assert record_evidence_missing(question, result) is False
    assert all(
        (chunk.metadata or {}).get("doc_type") != "table_row" for chunk in result.chunks
    ), result.context
