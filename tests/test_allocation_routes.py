"""Route-level allocation regressions for both live chat endpoints.

Chat.jsx posts to /workspace/conversations/{id}/messages; the streaming hook
posts to /knowledge/chat/stream. Both are driven here over a fixture corpus that
deliberately stores the same employee code in several tables, because that is
what makes an allocation question answerable from the wrong record source.

Expectations come from the fixture rows themselves, never from a production
answer, employee ID or project name baked into an assertion.
"""

import json
import re
import threading
from collections import Counter

import pytest
from fastapi.testclient import TestClient

import test_allocation_schema_driven as allocation_fixtures
from backend.app import app
from backend.config import settings
from backend.services import entity_grounding, hybrid_search, storage_service
from backend.services.agent_service import AgentOrchestrator
from backend.services.cache_service import BM25CorpusCache
from backend.services.chat_service import extract_authoritative_table, is_structured_data_query
from backend.services.retrieval_models import RetrievalResult, RetrievedChunk
from backend.services.security_service import get_current_user

WORKSPACE = "enterprise"

INCIDENT_HEADERS = ["Incident ID", "Employee ID", "Project ID", "Severity", "Assigned Team"]
# EMP502 and EMP503 own incident rows as well as allocation rows, so their code
# keys two tables and only one of them holds what the question asks for.
INCIDENT_ROWS = [
    ["INC901", "EMP502", "PRJ010", "High", "Cyber Security"],
    ["INC902", "EMP503", "PRJ011", "Medium", "IT Support"],
]

ALLOCATION_SOURCE = "project_allocation.xlsx"

UNRELATED_VISUAL_TEXT = (
    "Diagram of the IT service desk workflow: incident intake, ticket triage, "
    "escalation to L2, resolution, closure."
)


def _fixture_records():
    records = allocation_fixtures._fixture_records()
    sid = "structured:fixture_incidents"
    records.append(allocation_fixtures._schema_record(
        sid, INCIDENT_HEADERS, "incident_log.csv", "Incident Log - Incident_Log"))
    for index, values in enumerate(INCIDENT_ROWS, start=2):
        records.append(allocation_fixtures._record(
            sid, INCIDENT_HEADERS, values, index, "incident_log.csv", "Incident Log - Incident_Log",
            "Incident record.\n" + "\n".join(f"{header}: {value}"
                                             for header, value in zip(INCIDENT_HEADERS, values)),
        ))
    return records


def _allocations_of(employee: str) -> list[dict]:
    """The fixture rows that allocate ``employee`` to a project."""
    headers = allocation_fixtures.ALLOC_HEADERS
    return [dict(zip(headers, values))
            for values in allocation_fixtures.ALLOC_ROWS if values[0] == employee]


def _employee_without_allocations() -> str:
    """A directory employee that no allocation row names."""
    allocated = {row[0] for row in allocation_fixtures.ALLOC_ROWS}
    for row in allocation_fixtures.DIRECTORY_ROWS:
        if row[0] not in allocated:
            return row[0]
    raise AssertionError("fixture needs a directory-only employee")


def _employee_with_several_allocations() -> str:
    counts = {}
    for row in allocation_fixtures.ALLOC_ROWS:
        counts[row[0]] = counts.get(row[0], 0) + 1
    for employee, count in counts.items():
        if count > 1:
            return employee
    raise AssertionError("fixture needs an employee with several allocations")


def _employee_in_two_tables() -> str:
    """An allocated employee whose code also keys the incident table."""
    allocated = {row[0] for row in allocation_fixtures.ALLOC_ROWS}
    for row in INCIDENT_ROWS:
        if row[1] in allocated:
            return row[1]
    raise AssertionError("fixture needs a code that keys two tables")


@pytest.fixture()
def route_client(tmp_path, monkeypatch):
    """TestClient over a fixture corpus and a throwaway conversation database."""
    cache_path = str(tmp_path / "bm25_corpus.json")
    cache = BM25CorpusCache(cache_path)
    cache.replace_collection(WORKSPACE, _fixture_records())

    # settings is frozen, so the corpus and cache switches are set directly and
    # restored here rather than left to the test process.
    changed = {"bm25_cache_path": cache_path, "semantic_cache_enabled": False}
    previous = {name: getattr(settings, name) for name in changed}
    for name, value in changed.items():
        object.__setattr__(settings, name, value)

    monkeypatch.setattr(hybrid_search.hybrid_search_service, "_cache", cache)
    hybrid_search.hybrid_search_service._bm25_indexes.clear()
    entity_grounding.clear_relational_store_cache()

    database_path = tmp_path / "routes.db"
    monkeypatch.setattr(storage_service.storage, "_path", database_path)
    storage_service.storage._local = threading.local()
    storage_service.storage._init_db()

    app.dependency_overrides[get_current_user] = lambda: {
        "id": "route-tester", "username": "route-tester", "role": "user"}
    try:
        with TestClient(app) as client:
            yield client
    finally:
        for name, value in previous.items():
            object.__setattr__(settings, name, value)
        app.dependency_overrides.clear()
        hybrid_search.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()


def _post_message(client, question: str) -> dict:
    conversation = client.post("/workspace/conversations", json={"workspace": WORKSPACE})
    assert conversation.status_code == 200
    conversation_id = conversation.json()["id"]
    response = client.post(
        f"/workspace/conversations/{conversation_id}/messages",
        json={"question": question, "workspace": WORKSPACE},
    )
    if response.status_code == 503:
        # A provider outage is surfaced as service-unavailable rather than
        # stored as an answer. The body must still never carry another record.
        return {"answer": response.json().get("detail") or "", "citations": []}
    assert response.status_code == 200
    return response.json()


def _stream_events(client, question: str) -> list[dict]:
    response = client.post("/knowledge/chat/stream", json={"question": question})
    assert response.status_code == 200
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def _table_rows(table: str | None) -> list[dict]:
    if not table:
        return []
    lines = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    if len(lines) < 2:
        return []
    headers = [cell.strip() for cell in lines[0].strip("|").split("|")]
    return [dict(zip(headers, [cell.strip() for cell in row.strip("|").split("|")]))
            for row in lines[2:]]


def _project_names(rows: list[dict]) -> set[str]:
    return {row["Project Name"] for row in rows}


def test_a_single_allocation_is_answered_from_its_own_rows_on_both_routes(route_client):
    allocated = {row[0] for row in allocation_fixtures.ALLOC_ROWS}
    keyed_elsewhere = {row[1] for row in INCIDENT_ROWS}
    employee = sorted(emp for emp in allocated
                      if len(_allocations_of(emp)) == 1 and emp not in keyed_elsewhere)[0]
    expected = _allocations_of(employee)
    question = f"Which projects is {employee} allocated to?"

    result = _post_message(route_client, question)
    rows = _table_rows(extract_authoritative_table(result["answer"], question))
    assert _project_names(rows) == {record["Project Name"] for record in expected}
    assert {row["Employee ID"] for row in rows} == {employee}
    assert ALLOCATION_SOURCE in result["citations"]
    assert is_structured_data_query(question)

    events = _stream_events(route_client, question)
    streamed = "".join(event.get("content") or "" for event in events if event.get("type") == "chunk")
    assert _project_names(_table_rows(extract_authoritative_table(streamed, question))) == {
        record["Project Name"] for record in expected}

    # The same record asked for as one field is answered from those rows too.
    lookup = _post_message(route_client, f"Which project is {employee} allocated to?")
    assert expected[0]["Project Name"] in lookup["answer"]
    assert expected[0]["Project ID"] in lookup["answer"]
    assert ALLOCATION_SOURCE in lookup["citations"]


def test_every_allocation_of_an_employee_is_answered_on_both_routes(route_client):
    employee = _employee_with_several_allocations()
    expected = {record["Project Name"] for record in _allocations_of(employee)}
    assert len(expected) > 1
    question = f"Which projects is {employee} allocated to?"

    result = _post_message(route_client, question)
    rows = _table_rows(extract_authoritative_table(result["answer"], question))
    assert _project_names(rows) == expected
    assert len(rows) == len(_allocations_of(employee))

    events = _stream_events(route_client, question)
    streamed = "".join(event.get("content") or "" for event in events if event.get("type") == "chunk")
    assert _project_names(_table_rows(extract_authoritative_table(streamed, question))) == expected


def test_an_allocation_code_that_also_keys_another_table_is_answered_from_allocations(route_client):
    """The record engine may return both tables; only the asked-about one is shown.

    One employee code is a key column of the allocation table and of the
    incident table, so both partly match the wording. Printing whichever table
    arrived first answered an allocation question with incident rows.
    """
    employee = _employee_in_two_tables()
    expected = {record["Project Name"] for record in _allocations_of(employee)}
    question = f"Which projects is {employee} allocated to?"

    result = _post_message(route_client, question)
    rows = _table_rows(extract_authoritative_table(result["answer"], question))
    assert _project_names(rows) == expected
    assert "Incident ID" not in "".join(result["answer"])
    incident_ids = {row[0] for row in INCIDENT_ROWS if row[1] == employee}
    assert incident_ids and not any(incident_id in result["answer"] for incident_id in incident_ids)

    events = _stream_events(route_client, question)
    streamed = "".join(event.get("content") or "" for event in events if event.get("type") == "chunk")
    assert _project_names(_table_rows(extract_authoritative_table(streamed, question))) == expected


def test_an_employee_without_allocation_rows_is_not_answered_with_other_records(route_client):
    employee = _employee_without_allocations()
    question = f"Which projects is {employee} allocated to?"

    result = _post_message(route_client, question)
    assert _table_rows(extract_authoritative_table(result["answer"], question)) == []
    assert _project_names(_table_rows(extract_authoritative_table(result["answer"], question))) == set()
    # No allocation row exists, so nothing from the allocation source is
    # presented as support for a table the answer never renders.
    assert "Employee Name" not in (result["answer"] or "")


def test_an_unknown_employee_id_renders_no_records_on_either_route(route_client):
    unknown = "EMP990"
    assert all(row[0] != unknown for row in allocation_fixtures.ALLOC_ROWS)
    assert all(row[0] != unknown for row in allocation_fixtures.DIRECTORY_ROWS)
    question = f"Which projects is {unknown} allocated to?"

    result = _post_message(route_client, question)
    # The answer may name the source that was searched and report that no record
    # matches, which is evidence about the search rather than about an employee.
    # What must never happen is another employee's rows being served for an
    # identifier no row states.
    allocated = {row[0] for row in allocation_fixtures.ALLOC_ROWS}
    assert extract_authoritative_table(result["answer"], question) is None
    assert not (allocated & set(re.findall(r"\bEMP\d+\b", result["answer"])))

    events = _stream_events(route_client, question)
    streamed = "".join(event.get("content") or "" for event in events if event.get("type") == "chunk")
    assert extract_authoritative_table(streamed, question) is None
    assert not (allocated & set(re.findall(r"\bEMP\d+\b", streamed)))


def _visual_only_retrieval() -> RetrievalResult:
    chunk = RetrievedChunk(
        id="visual-1",
        text=UNRELATED_VISUAL_TEXT,
        filename="service_desk_workflow.png",
        path="knowledge_base/service_desk_workflow.png",
        metadata={
            "source_file": "service_desk_workflow.png",
            "text_origin": "vision",
            "source_type": "image",
        },
    )
    return RetrievalResult(
        chunks=[chunk],
        context=f"SOURCE: service_desk_workflow.png\n{UNRELATED_VISUAL_TEXT}",
        citations=["service_desk_workflow.png"],
        citation_details=[{"documentName": "service_desk_workflow.png", "chunk_text": UNRELATED_VISUAL_TEXT}],
    )


@pytest.fixture()
def unrelated_visual_evidence(monkeypatch):
    """Every retrieval route answers from a diagram that holds no records."""
    monkeypatch.setattr(
        AgentOrchestrator, "execute_plan",
        lambda self, **kwargs: _visual_only_retrieval(),
    )
    return _visual_only_retrieval()


def test_the_workspace_route_refuses_an_allocation_question_backed_only_by_a_diagram(route_client, unrelated_visual_evidence, monkeypatch):
    def _no_generation(*args, **kwargs):
        raise AssertionError("a record question with no record evidence must not reach the model")

    monkeypatch.setattr("backend.services.agent_service.generate_answer", _no_generation)
    monkeypatch.setattr("backend.services.agent_service.generate_workspace_answer", _no_generation)

    employee = _employee_with_several_allocations()
    result = _post_message(route_client, f"Which projects is {employee} allocated to?")

    assert result["citations"] == []
    assert UNRELATED_VISUAL_TEXT not in result["answer"]
    assert _project_names(_table_rows(extract_authoritative_table(
        result["answer"], f"Which projects is {employee} allocated to?"))) == set()


def test_the_streaming_route_refuses_an_allocation_question_backed_only_by_a_diagram(route_client, unrelated_visual_evidence, monkeypatch):
    monkeypatch.setattr("backend.services.llm_service.generate_text_stream",
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            AssertionError("must not stream an answer from a diagram")))
    monkeypatch.setattr("backend.routers.knowledge_chat.capture_live_evaluation_artifacts",
                        lambda *args, **kwargs: None)
    monkeypatch.setattr("backend.routers.knowledge_chat.schedule_live_evaluation",
                        lambda *args, **kwargs: None)

    employee = _employee_with_several_allocations()
    events = _stream_events(route_client, f"Which projects is {employee} allocated to?")

    metadata = next(event for event in events if event.get("type") == "metadata")
    assert metadata["citations"] == []
    streamed = "".join(event.get("content") or "" for event in events if event.get("type") == "chunk")
    assert UNRELATED_VISUAL_TEXT not in streamed
    assert streamed.strip()


# ---------------------------------------------------------------------------
# Predicates a question states about the records themselves: who reports to
# whom, and how much of a project someone is allocated. Expectations are read
# out of the fixture rows, so the assertions follow the data.
# ---------------------------------------------------------------------------

def _allocation_records() -> list[dict]:
    headers = allocation_fixtures.ALLOC_HEADERS
    return [dict(zip(headers, values)) for values in allocation_fixtures.ALLOC_ROWS]


def _a_manager_of_several_rows() -> str:
    counts = Counter(str(row["Reporting Manager"]) for row in _allocation_records())
    manager, _ = next((value, count) for value, count in counts.most_common() if value and count > 1)
    return manager


def _an_allocation_value_some_rows_share() -> str:
    records = _allocation_records()
    counts = Counter(str(row["Allocation (%)"]) for row in records)
    value, _ = next(
        (raw, count) for raw, count in counts.most_common()
        if count < len(records) and count >= 1
    )
    return value


def _a_project_and_allocation():
    records = _allocation_records()
    for project in sorted({str(row["Project Name"]) for row in records}):
        rows = [row for row in records if str(row["Project Name"]) == project]
        values = Counter(str(row["Allocation (%)"]) for row in rows)
        for value, count in values.most_common():
            if count < len(rows):
                return project, value
    raise AssertionError("the fixture needs a project whose rows do not share one allocation")


def test_a_manager_roster_is_filtered_on_the_manager_column_on_both_routes(route_client):
    manager = _a_manager_of_several_rows()
    expected = {
        str(row["Employee ID"]) for row in _allocation_records()
        if str(row["Reporting Manager"]) == manager
    }
    assert len(expected) > 1

    question = f"Which employees report to {manager}?"
    result = _post_message(route_client, question)
    rows = _table_rows(extract_authoritative_table(result["answer"], question))
    assert {row["Employee ID"] for row in rows} == expected
    assert {row["Reporting Manager"] for row in rows} == {manager}
    assert "Incident ID" not in result["answer"]
    assert "unknown" not in result["answer"].casefold()
    assert ALLOCATION_SOURCE in result["citations"]

    events = _stream_events(route_client, question)
    streamed = "".join(event.get("content") or "" for event in events if event.get("type") == "chunk")
    streamed_rows = _table_rows(extract_authoritative_table(streamed, question))
    assert {row["Employee ID"] for row in streamed_rows} == expected
    assert "unknown" not in streamed.casefold()


def test_equivalent_relationship_phrasings_ask_for_the_same_rows(route_client):
    manager = _a_manager_of_several_rows()
    expected = {
        str(row["Employee ID"]) for row in _allocation_records()
        if str(row["Reporting Manager"]) == manager
    }

    seen = set()
    for question in (
        f"Which employees report to {manager}?",
        f"Who reports to {manager}?",
        f"Who are {manager}'s direct reports?",
        f"Which employees does {manager} manage?",
    ):
        result = _post_message(route_client, question)
        rows = _table_rows(extract_authoritative_table(result["answer"], question))
        assert {row["Employee ID"] for row in rows} == expected, question
        seen.add(tuple(sorted(_project_names(rows))))
    assert len(seen) == 1, "paraphrases must not answer with different records"


def test_an_allocation_percentage_filter_returns_only_those_rows_on_both_routes(route_client):
    allocation = _an_allocation_value_some_rows_share()
    expected = {
        str(row["Employee ID"]) for row in _allocation_records()
        if str(row["Allocation (%)"]) == allocation
    }
    excluded = {
        str(row["Employee ID"]) for row in _allocation_records()
        if str(row["Allocation (%)"]) != allocation
    }

    question = f"Which employees have a {allocation}% project allocation?"
    result = _post_message(route_client, question)
    rows = _table_rows(extract_authoritative_table(result["answer"], question))
    assert {row["Employee ID"] for row in rows} == expected
    assert {row["Allocation (%)"] for row in rows} == {allocation}
    assert "unknown" not in result["answer"].casefold()

    events = _stream_events(route_client, question)
    streamed = "".join(event.get("content") or "" for event in events if event.get("type") == "chunk")
    streamed_rows = _table_rows(extract_authoritative_table(streamed, question))
    assert {row["Employee ID"] for row in streamed_rows} == expected
    assert all(row["Employee ID"] in expected for row in streamed_rows)
    assert not (excluded & {row["Employee ID"] for row in streamed_rows})


def test_project_and_allocation_predicates_apply_together_on_both_routes(route_client):
    project, allocation = _a_project_and_allocation()
    expected = {
        str(row["Employee ID"]) for row in _allocation_records()
        if str(row["Project Name"]) == project and str(row["Allocation (%)"]) == allocation
    }

    question = f"Which employees are allocated to {project} at {allocation}%?"
    result = _post_message(route_client, question)
    rows = _table_rows(extract_authoritative_table(result["answer"], question))
    assert {row["Employee ID"] for row in rows} == expected
    assert {row["Project Name"] for row in rows} == {project}
    assert {row["Allocation (%)"] for row in rows} == {allocation}

    events = _stream_events(route_client, question)
    streamed = "".join(event.get("content") or "" for event in events if event.get("type") == "chunk")
    assert {
        row["Employee ID"] for row in _table_rows(extract_authoritative_table(streamed, question))
    } == expected


def test_a_record_question_about_an_identifier_no_row_states_shows_no_records(route_client):
    manager = _a_manager_of_several_rows()
    absent = f"{manager}77"
    stated = {str(row["Employee ID"]) for row in _allocation_records()} | {
        str(row["Reporting Manager"]) for row in _allocation_records()
    }
    assert absent not in stated

    question = f"Which employees report to {absent}?"
    result = _post_message(route_client, question)
    rows = _table_rows(extract_authoritative_table(result["answer"], question))
    assert rows == []
    assert not (stated & set(result["answer"].split()))

    events = _stream_events(route_client, question)
    streamed = "".join(event.get("content") or "" for event in events if event.get("type") == "chunk")
    assert _table_rows(extract_authoritative_table(streamed, question)) == []


def test_a_project_roster_is_not_widened_with_unrelated_tables(route_client):
    project = sorted({str(row["Project Name"]) for row in _allocation_records()})[0]
    expected = {
        str(row["Employee ID"]) for row in _allocation_records()
        if str(row["Project Name"]) == project
    }

    question = f"Which employees are allocated to {project}?"
    result = _post_message(route_client, question)
    rows = _table_rows(extract_authoritative_table(result["answer"], question))
    assert {row["Employee ID"] for row in rows} == expected
    assert "Incident ID" not in result["answer"]
    assert "Severity" not in result["answer"]
    assert "unknown" not in result["answer"].casefold()
