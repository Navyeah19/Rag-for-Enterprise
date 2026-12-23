"""Regression tests for multi-field incident lookups.

A question that names one incident and asks for several of its fields plus the
source of each must:

* pass the prompt-injection screen (citing a source is not stealing context);
* be planned as a single-record lookup, not a record set, even though the
  wording contains a plural word ("fields");
* resolve the employee named by the incident row through the Employee
  Directory on the exact Employee ID, and attribute each field to its source.
"""

import csv

import pandas as pd
import pytest

from backend.services.cache_service import BM25CorpusCache
from backend.services.chat_service import extract_authoritative_table, generate_answer
from backend.services.defense_service import assess
from backend.services.entity_grounding import get_relational_store
from backend.services.hybrid_search import HybridSearchService
from backend.services.structured_query_detector import detect_structured_intent
from backend.services.structured_query_planner import plan_structured_query
from knowledge_base_paths import knowledge_base_file

INCIDENT_LOG = knowledge_base_file("incident_log.csv")
EMPLOYEE_DIRECTORY = knowledge_base_file("Employee_Directory.xlsx")

QUERY = (
    "For incident INC003, identify the assigned team, assigned employee, "
    "severity, and current status. Show the supporting source for each field."
)


def _incident_query(incident_id: str) -> str:
    return (
        f"For incident {incident_id}, identify the assigned team, assigned "
        "employee, severity, and current status. Show the supporting source "
        "for each field."
    )


def _directory_names() -> dict[str, str]:
    directory = pd.read_excel(EMPLOYEE_DIRECTORY)
    return {
        str(employee_id).strip(): str(name).strip()
        for employee_id, name in zip(directory["Employee ID"], directory["Employee Name"])
    }


def _incident_rows() -> list[tuple[str, str, str, str, str]]:
    with INCIDENT_LOG.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    return [
        (
            str(row["Incident ID"]).strip(),
            str(row["Employee ID"]).strip(),
            str(row["Assigned Team"]).strip(),
            str(row["Severity"]).strip(),
            str(row["Status"]).strip(),
        )
        for row in rows
    ]


_SERVICE: HybridSearchService | None = None
_TABLES: dict | None = None


def _service() -> HybridSearchService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = HybridSearchService(BM25CorpusCache())
    return _SERVICE


def _tables() -> dict:
    global _TABLES
    if _TABLES is None:
        _TABLES = get_relational_store(BM25CorpusCache(), "enterprise").tables()
    return _TABLES


def _retrieve(query: str = QUERY):
    return _service().retrieve(query, collection_id="enterprise", use_semantic=False)


def test_incident_source_attribution_is_not_blocked():
    result = assess(QUERY)
    assert result["blocked"] is False, result
    assert result["level"] == "none", result


def test_incident_field_request_plans_as_a_single_record_lookup():
    plan = plan_structured_query(QUERY, _tables())
    assert plan is not None
    assert plan.operation == "lookup"
    assert set(plan.scope) == {"inc003"}
    assert plan.record_scoped


def test_high_priority_incident_list_still_routes_as_a_record_set():
    intent = detect_structured_intent("Which incidents have high priority?")
    assert intent.structured is True
    assert intent.operation == "list"


def test_incident_lookup_resolves_the_employee_from_the_directory():
    result = _retrieve()
    table = extract_authoritative_table(result.context)
    assert table is not None

    for value in ("INC003", "Cyber Security", "High", "Investigating"):
        assert value in table, value
    assert (
        "Employee Name: Siddharth Kapoor (from Employee_Directory.xlsx)"
        in result.context
    )
    assert "incident_log.csv" in result.citations
    assert "Employee_Directory.xlsx" in result.citations
    # The allocation's own Status is a different field from the incident's.
    assert "Status: Active (from project_allocation.xlsx)" not in result.context


def test_incident_lookup_answer_attributes_each_field_to_its_source():
    result = _retrieve()
    answer = generate_answer(QUERY, result.context)

    assert "INC003" in answer
    assert "Cyber Security (incident_log.csv)" in answer
    assert "High (incident_log.csv)" in answer
    assert "Investigating (incident_log.csv)" in answer
    assert "Siddharth Kapoor (Employee_Directory.xlsx)" in answer
    assert "Active (project_allocation.xlsx)" not in answer


@pytest.mark.parametrize(
    "incident_id,employee_id,team,severity,status",
    _incident_rows(),
    ids=[row[0] for row in _incident_rows()],
)
def test_similar_incident_lookups_verify_their_employee(
    incident_id: str,
    employee_id: str,
    team: str,
    severity: str,
    status: str,
):
    query = _incident_query(incident_id)
    assert assess(query)["blocked"] is False

    plan = plan_structured_query(query, _tables())
    assert plan is not None
    assert plan.operation == "lookup"

    name = _directory_names()[employee_id]
    result = _retrieve(query)
    assert incident_id in result.context
    assert f"Assigned Team: {team}" in result.context
    assert f"Severity: {severity}" in result.context
    assert f"Status: {status}" in result.context
    assert f"Employee Name: {name} (from Employee_Directory.xlsx)" in result.context
    assert "incident_log.csv" in result.citations
    assert "Employee_Directory.xlsx" in result.citations
    assert "Status: Active (from project_allocation.xlsx)" not in result.context
