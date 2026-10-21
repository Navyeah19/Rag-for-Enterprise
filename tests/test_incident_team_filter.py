"""Regression tests for exact-value filtering of incident-list questions.

A question that names a field of the incident log and quotes one of that
field's own recorded values ("incidents assigned to the Cyber Security team")
must be answered from exactly the records that satisfy that predicate — with
row-level provenance, and without a neighbouring table's roster or the
unfiltered record set leaking back in.

Every expectation is derived from ``knowledge_base/incident_log.csv``, so no
project, team, incident ID or status is hardcoded. Retrieval runs with
``use_semantic=False`` against the persisted BM25 corpus, so no live Pinecone
access is required. One test builds its own isolated corpus to prove the
mechanism follows the schema rather than this particular file.
"""

import csv
import json
import re
from pathlib import Path

import pytest

from backend.services import hybrid_search as hybrid_search_module
from backend.services.cache_service import BM25CorpusCache
from backend.services.chat_service import (
    extract_authoritative_table,
    generate_answer,
    is_structured_data_query,
)
from backend.services.hybrid_search import HybridSearchService
from knowledge_base_paths import knowledge_base_file

REPO_ROOT = Path(__file__).resolve().parent.parent
INCIDENT_LOG = knowledge_base_file("incident_log.csv")

_TEAM_QUERY = (
    "Which incidents are assigned to the {team} team, "
    "and what are their current statuses?"
)


def _source_rows() -> list[dict]:
    """Every incident row, with the 1-based sheet row number it was read from."""
    with INCIDENT_LOG.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    return [
        {**{key.strip(): value for key, value in row.items()}, "_row": index + 2}
        for index, row in enumerate(rows)
    ]


def _teams_in_source() -> list[str]:
    seen: list[str] = []
    for row in _source_rows():
        team = row["Assigned Team"].strip()
        if team and team not in seen:
            seen.append(team)
    return seen


def _expected_ids_for_team(team: str) -> list[str]:
    return [
        row["Incident ID"].strip()
        for row in _source_rows()
        if row["Assigned Team"].strip() == team
    ]


def _row_number_for(incident_id: str) -> int:
    return next(
        row["_row"]
        for row in _source_rows()
        if row["Incident ID"].strip() == incident_id
    )


def _status_for(incident_id: str) -> str:
    return next(
        row["Status"].strip()
        for row in _source_rows()
        if row["Incident ID"].strip() == incident_id
    )


def _parse_markdown_table(table: str) -> tuple[list[str], list[list[str]]]:
    lines = [line.strip() for line in table.strip().splitlines() if line.strip()]
    table_lines = [line for line in lines if line.startswith("|")]
    assert len(table_lines) >= 2, f"expected a Markdown table, got: {table!r}"
    header = [cell.strip() for cell in table_lines[0].strip("|").split("|")]
    rows = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in table_lines[2:]
    ]
    return header, rows


_SERVICE: HybridSearchService | None = None


def _service() -> HybridSearchService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = HybridSearchService(BM25CorpusCache())
    return _SERVICE


def _filtered_result(team: str):
    """Retrieve the team-filtered incident question from the real corpus."""
    query = _TEAM_QUERY.format(team=team)
    assert is_structured_data_query(query)
    result = _service().retrieve(
        query, collection_id="enterprise", use_semantic=False
    )
    table = extract_authoritative_table(result.context)
    assert table is not None, f"no authoritative table rendered for: {team!r}"
    return result, table


def _rendered_ids(table: str) -> list[str]:
    header, rows = _parse_markdown_table(table)
    return [row[header.index("Incident ID")] for row in rows]


# 1 — the reported query returns exactly the matching incidents.
def test_cyber_security_filter_returns_exactly_matching_incidents():
    team = "Cyber Security"
    _result, table = _filtered_result(team)

    rendered = _rendered_ids(table)
    expected = _expected_ids_for_team(team)

    assert rendered, "no incidents rendered"
    assert len(rendered) == len(set(rendered)), "an incident was repeated"
    assert sorted(rendered) == sorted(expected)
    assert len(expected) < len(_source_rows()), (
        "the fixture has no non-matching rows, so this test would not detect "
        "an unfiltered result"
    )


# 2 + 3 — every team recorded in the source is filtered to its own incidents.
@pytest.mark.parametrize("team", _teams_in_source())
def test_each_team_resolves_to_only_its_own_incidents(team: str):
    _result, table = _filtered_result(team)

    assert sorted(_rendered_ids(table)) == sorted(_expected_ids_for_team(team))


# 4 — incidents owned by another team are excluded, not merely reordered.
def test_cyber_security_filter_excludes_other_teams_incidents():
    team = "Cyber Security"
    _result, table = _filtered_result(team)

    rendered = set(_rendered_ids(table))
    matching = set(_expected_ids_for_team(team))
    other = {
        row["Incident ID"].strip()
        for row in _source_rows()
        if row["Assigned Team"].strip() != team
    }

    assert other, "the source has no other-team incidents to exclude"
    assert not (rendered & other), f"excluded incidents rendered: {rendered & other}"
    assert rendered == matching


# 5 — the status the query asks for is the source's value for that record.
def test_status_matches_the_source_record_for_every_returned_incident():
    team = "Cyber Security"
    _result, table = _filtered_result(team)
    header, rows = _parse_markdown_table(table)
    id_index = header.index("Incident ID")
    status_index = header.index("Status")

    rendered = {row[id_index]: row[status_index] for row in rows}
    assert rendered
    for incident_id, status in rendered.items():
        assert status == _status_for(incident_id), (
            f"{incident_id}: rendered status {status!r}, source says "
            f"{_status_for(incident_id)!r}"
        )
    # The other requested field survives too: no row loses its assigned team.
    team_index = header.index("Assigned Team")
    assert {row[team_index] for row in rows} == {team}


# 6 — a value the records do not hold yields a clarification, never the table.
def test_unknown_team_reports_the_filter_could_not_be_applied():
    team = "Cyber Reconnaissance"
    assert team not in _teams_in_source()
    query = _TEAM_QUERY.format(team=team)

    result = _service().retrieve(query, collection_id="enterprise", use_semantic=False)

    assert "[STRUCTURED FILTER NOT APPLIED]" in result.context
    assert "no record in incident_log.csv has Assigned Team = Cyber Reconnaissance" in result.context
    # The unfiltered record set must not be handed to the generator.
    assert extract_authoritative_table(result.context) is None
    for incident_id in {row["Incident ID"].strip() for row in _source_rows()}:
        assert incident_id not in result.context, (
            f"{incident_id} surfaced for a filter that matches nothing"
        )


# 7 — a question that states no exact value still gets the whole record set.
def test_general_incident_question_is_still_answered_unfiltered():
    query = "List all security incidents and their statuses"
    assert is_structured_data_query(query)

    result = _service().retrieve(query, collection_id="enterprise", use_semantic=False)
    table = extract_authoritative_table(result.context)
    assert table is not None, "the unfiltered question lost its authoritative table"

    rendered = _rendered_ids(table)
    every = [row["Incident ID"].strip() for row in _source_rows()]
    assert sorted(rendered) == sorted(every)
    assert "[STRUCTURED FILTER NOT APPLIED]" not in result.context


# 8 — filename and row-level provenance are kept for exactly what is returned.
def test_provenance_keeps_filename_and_row_number_per_incident():
    team = "Cyber Security"
    result, _table = _filtered_result(team)

    incident_details = [
        detail
        for detail in result.citation_details
        if str(detail.get("filename", "")).lower() == "incident_log.csv"
    ]
    assert incident_details, "incident_log.csv provenance lost"

    row_details = {
        detail.get("row_number")
        for detail in incident_details
        if detail.get("row_number") is not None
    }
    expected_rows = {_row_number_for(incident_id) for incident_id in _expected_ids_for_team(team)}
    assert row_details == expected_rows, (
        f"row-level provenance {row_details} != source rows {expected_rows}"
    )
    assert all(detail.get("location") for detail in incident_details)


# 9 — the deterministic answer cannot reintroduce a filtered-out row.
def test_final_answer_cannot_reintroduce_excluded_incidents():
    team = "Cyber Security"
    query = _TEAM_QUERY.format(team=team)
    result, table = _filtered_result(team)

    answer = generate_answer(query, result.context)
    assert answer.strip() == table.strip()

    mentioned = set(re.findall(r"\bINC\d+\b", answer))
    assert mentioned == set(_expected_ids_for_team(team))
    excluded = {
        row["Incident ID"].strip()
        for row in _source_rows()
        if row["Assigned Team"].strip() != team
    }
    assert not (mentioned & excluded)


def test_agent_final_boundary_removes_rows_from_later_entity_grounding(monkeypatch):
    """A later roster tool cannot replace a filtered incident set."""
    from backend.services import agent_service
    from backend.services.retrieval_models import RetrievedChunk, RetrievalResult

    team = "Cyber Security"
    query = _TEAM_QUERY.format(team=team)
    wrong = RetrievalResult(
        chunks=[RetrievedChunk(
            id="unfiltered-roster",
            text=(
                "### Employees Who Belong to Cyber Security\n\n"
                "| Incident ID | Assigned Team | Status |\n|---|---|---|\n"
                "| INC001 | Cyber Security | Resolved |\n"
                "| INC002 | Cloud Engineering | Resolved |\n"
                "| INC003 | Cyber Security | Investigating |\n"
                "| INC004 | Cyber Security | Resolved |\n"
                "| INC005 | IT Support | Resolved |"
            ),
            filename="employee_directory.xlsx",
            path="employee_directory.xlsx",
            metadata={"doc_type": "table_join", "structured_id": "roster"},
        )],
        context=(
            "### Employees Who Belong to Cyber Security\n\n"
            "| Incident ID | Assigned Team | Status |\n|---|---|---|\n"
            "| INC001 | Cyber Security | Resolved |\n"
            "| INC002 | Cloud Engineering | Resolved |\n"
            "| INC003 | Cyber Security | Investigating |\n"
            "| INC004 | Cyber Security | Resolved |\n"
            "| INC005 | IT Support | Resolved |"
        ),
        citations=["employee_directory.xlsx"],
        citation_details=[],
    )
    monkeypatch.setattr(agent_service, "hybrid_search_service", _service())
    monkeypatch.setattr(agent_service, "tool_entity_grounding", lambda *args, **kwargs: wrong)

    result = agent_service.AgentOrchestrator().execute_plan(
        question=query,
        plan={"steps": [{"tool": "entity_grounding", "query": query}]},
    )
    table = extract_authoritative_table(result.context)

    assert table is not None
    assert table.splitlines()[0] == "### Incidents Assigned to Cyber Security"
    assert sorted(_rendered_ids(table)) == sorted(_expected_ids_for_team(team))
    assert "Employees Who Belong to" not in result.context


# 10 — the neighbouring roster must not be substituted for the filtered set.
def test_filtered_incidents_do_not_become_an_employee_roster():
    team = "Cyber Security"
    result, table = _filtered_result(team)

    citations = {citation.lower() for citation in result.citations}
    assert "incident_log.csv" in citations
    assert "employee_directory.xlsx" not in citations
    assert "project_allocation.xlsx" not in citations

    # The heading describes the filter that produced the rows.
    assert team in table
    assert table.splitlines()[0] == "### Incidents Assigned to Cyber Security"
    assert "Employees Who Belong to" not in result.context
    header, _rows = _parse_markdown_table(table)
    assert "Incident ID" in header
    assert "Employee Name" not in header


# 11 — the mechanism follows the schema, not this file's names or values.
def test_filter_is_schema_driven_on_an_isolated_corpus(tmp_path):
    """A synthetic table with unrelated columns and values filters the same way."""
    sid = "structured:fixture_work_orders"
    headers = ["Work Order ID", "Wing", "Priority", "State"]
    records = [
        {
            "id": f"{sid}:schema",
            "text": "Work Order Register\n" + "\n".join(f"- {header}" for header in headers),
            "filename": "work_orders.csv",
            "path": "work_orders.csv",
            "metadata": {
                "doc_type": "table_schema",
                "structured_id": sid,
                "sheet": "work_orders",
                "document_title": "Work Order Register",
                "headers": headers,
            },
        }
    ]
    rows = [
        ("WO100", "East Wing", "High", "Open"),
        ("WO101", "West Wing", "Low", "Closed"),
        ("WO102", "East Wing", "Medium", "Open"),
    ]
    for index, row in enumerate(rows, start=2):
        values = dict(zip(headers, row))
        records.append(
            {
                "id": f"{sid}:row{index}",
                "text": "\n".join(f"{header}: {value}" for header, value in values.items()),
                "filename": "work_orders.csv",
                "path": "work_orders.csv",
                "metadata": {
                    "doc_type": "table_row",
                    "structured_id": sid,
                    "sheet": "work_orders",
                    "document_title": "Work Order Register",
                    "headers": headers,
                    "row": index,
                    **{header: value for header, value in values.items()},
                },
            }
        )

    cache_path = tmp_path / "bm25_fixture.json"
    cache_path.write_text(
        json.dumps({"collections": {"fixture": records}}), encoding="utf-8"
    )
    fixture_service = HybridSearchService(BM25CorpusCache(str(cache_path)))
    query = "List all work orders for the East Wing"

    result = fixture_service.retrieve(query, collection_id="fixture", use_semantic=False)
    table = extract_authoritative_table(result.context)
    assert table is not None, "the isolated fixture corpus rendered no table"

    header, _rows = _parse_markdown_table(table)
    rendered = [row[header.index("Work Order ID")] for row in _rows]
    expected = [row[0] for row in rows if row[1] == "East Wing"]
    assert expected and len(expected) < len(rows)
    assert sorted(rendered) == sorted(expected)
    assert "Wing is East Wing" in table


@pytest.mark.parametrize("team", _teams_in_source())
def test_value_predicates_resolve_from_the_schema_only(team: str):
    """The resolved predicate is the source's own column name and value."""
    from backend.services.entity_grounding import get_relational_store

    store = get_relational_store(BM25CorpusCache(), "enterprise")
    query = _TEAM_QUERY.format(team=team)

    assert hybrid_search_module.structured_value_filters(
        query, store.tables(), list(store.tables())
    ) == [("Assigned Team", team)]
