"""Focused regression tests for incident-list query output.

An incident-focused question must be answered from the incident
log's own rows: every matching incident exactly once, carrying the
incident's descriptive fields, without the employee/allocation
foreign-key columns and without a wide merged allocation table.

Expected incidents are derived from the source tables
(``knowledge_base/incident_log.csv`` and ``project_allocation.xlsx``)
so the tests never hardcode a project or its incident IDs.
"""

import csv
from pathlib import Path

import pandas as pd

from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.chat_service import (
    extract_authoritative_table,
    generate_answer,
    is_structured_data_query,
)
from knowledge_base_paths import knowledge_base_file

REPO_ROOT = Path(__file__).resolve().parent.parent
INCIDENT_LOG = knowledge_base_file("incident_log.csv")
ALLOCATION = knowledge_base_file("project_allocation.xlsx")

ORION_QUERY = "What security incidents affected Project Orion, and which teams handled them?"

# Incident fields that belong to the incident record itself.
_INCIDENT_FIELDS = [
    "Incident ID",
    "Incident Date",
    "Incident Type",
    "Severity",
    "Description",
    "Assigned Team",
    "Status",
    "Resolution Date",
]
# Foreign-key identifiers that relate an incident to another entity.
_FOREIGN_KEY_FIELDS = ["Employee ID", "Project ID"]


def _parse_markdown_table(table: str) -> tuple[list[str], list[list[str]]]:
    """Return the header cells and data rows of a Markdown table."""
    lines = [line.strip() for line in table.strip().splitlines() if line.strip()]
    table_lines = [line for line in lines if line.startswith("|")]
    assert len(table_lines) >= 2, f"expected a Markdown table, got: {table!r}"
    header = [cell.strip() for cell in table_lines[0].strip("|").split("|")]
    rows = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in table_lines[2:]
    ]
    return header, rows


def _project_id(name: str) -> str:
    """Resolve a project's exact ID from the allocation source."""
    alloc = pd.read_excel(ALLOCATION)
    matches = alloc[
        alloc["Project Name"].astype(str).str.strip().str.lower() == name.lower()
    ]
    ids = sorted({str(value).strip() for value in matches["Project ID"].tolist()})
    assert ids, f"no project named {name!r} in {ALLOCATION.name}"
    return ids[0]


def _expected_incident_ids(project_name: str) -> list[str]:
    """The exact incident IDs a project owns, read from the incident log."""
    project_id = _project_id(project_name)
    with INCIDENT_LOG.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    return [
        str(row["Incident ID"]).strip()
        for row in rows
        if str(row["Project ID"]).strip() == project_id
    ]


_SERVICE: HybridSearchService | None = None


def _service() -> HybridSearchService:
    """Lazily build (and reuse) a service over the persisted corpus."""
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = HybridSearchService(BM25CorpusCache())
    return _SERVICE


def _retrieve(query: str):
    """Retrieve against the persisted enterprise corpus."""
    return _service().retrieve(
        query, collection_id="enterprise", use_semantic=False
    )


def _incident_table(query: str):
    """Return the authoritative incident Markdown table for a query."""
    result = _retrieve(query)
    table = extract_authoritative_table(result.context)
    assert table is not None, f"no authoritative table rendered for: {query!r}"
    return result, table


def test_exact_query_returns_each_matching_incident_once():
    """The exact Orion query renders every matching incident exactly once."""
    assert is_structured_data_query(ORION_QUERY)

    _result, table = _incident_table(ORION_QUERY)
    header, rows = _parse_markdown_table(table)

    id_index = header.index("Incident ID")
    rendered_ids = [row[id_index] for row in rows]
    expected_ids = _expected_incident_ids("Project Orion")

    assert rendered_ids, "no incidents rendered"
    assert len(rendered_ids) == len(set(rendered_ids)), "an incident was repeated"
    assert sorted(rendered_ids) == sorted(expected_ids)


def test_incident_query_filters_to_the_requested_project():
    """Only the requested project's incidents are returned, never another's."""
    cases = {
        "Project Orion": "Project Orion",
        "Project Alpha": "Project Alpha",
        "Project Phoenix": "Project Phoenix",
    }
    for project_name, query_project in cases.items():
        query = (
            f"What security incidents affected {query_project}, "
            "and which teams handled them?"
        )
        _result, table = _incident_table(query)
        header, rows = _parse_markdown_table(table)

        id_index = header.index("Incident ID")
        rendered_ids = [row[id_index] for row in rows]
        expected_ids = _expected_incident_ids(project_name)

        assert sorted(rendered_ids) == sorted(expected_ids), (
            f"{project_name}: expected {expected_ids}, rendered {rendered_ids}"
        )
        # No incident from a different project may leak into the result.
        with INCIDENT_LOG.open(newline="", encoding="utf-8-sig") as handle:
            all_ids = {
                str(row["Incident ID"]).strip()
                for row in csv.DictReader(handle)
            }
        foreign_ids = all_ids - set(expected_ids)
        assert not (set(rendered_ids) & foreign_ids)


def test_incident_table_projects_only_incident_columns():
    """The rendered evidence carries incident fields, not employee/allocation keys."""
    _result, table = _incident_table(ORION_QUERY)
    header, _rows = _parse_markdown_table(table)

    for field in _INCIDENT_FIELDS:
        assert field in header, f"incident field {field!r} missing from {header}"
    for field in _FOREIGN_KEY_FIELDS:
        assert field not in header, (
            f"unrelated {field!r} foreign key leaked into incident evidence {header}"
        )


def test_incident_query_renders_concise_markdown_table():
    """One Markdown data row per matching incident, with no merged wide table."""
    result, table = _incident_table(ORION_QUERY)
    header, rows = _parse_markdown_table(table)

    expected_ids = _expected_incident_ids("Project Orion")
    assert len(rows) == len(expected_ids), (
        f"expected {len(expected_ids)} concise rows, rendered {len(rows)}"
    )
    assert len(rows) == len(set(tuple(row) for row in rows)), "duplicate rows rendered"

    # The deterministic answer path returns the concise table verbatim.
    answer = generate_answer(ORION_QUERY, result.context)
    assert answer.strip() == table.strip()
    assert "Project Allocation" not in answer


def test_incident_query_cites_incident_log_not_allocation_or_directory():
    """Incident evidence preserves incident_log provenance and drops the others."""
    result = _retrieve(ORION_QUERY)

    citations = {citation.lower() for citation in result.citations}
    assert "incident_log.csv" in citations
    assert "project_allocation.xlsx" not in citations
    assert "employee_directory.xlsx" not in citations

    # The incident citation details point at real incident_log rows.
    incident_details = [
        detail
        for detail in result.citation_details
        if str(detail.get("filename", "")).lower() == "incident_log.csv"
    ]
    assert incident_details, "incident_log.csv citation detail missing"


if __name__ == "__main__":
    import pytest

    pytest.main([__file__, "-v"])
