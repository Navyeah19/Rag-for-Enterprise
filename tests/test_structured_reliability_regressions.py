"""Structured-answer reliability, fixed at the point where each failure came from.

Each test reproduces a question that a semantically equivalent wording answered
correctly, which is how the defects were reported: correctness was lost between
the question and the record engine rather than in the model.

* routing — an interrogative with a modifier before its set noun never reached the
  record pass, so the answer came back as a top-k document sample;
* predicate binding — a roster asked by its relationship column returned the
  manager's own row instead of the rows that name that manager;
* comparison — "below 100%" was read as "= 100", the only value the question
  quotes;
* alternatives — "Atlas or Beacon" kept the first value and dropped the second;
* provenance — a record set rendered from tables cited documents that hold no
  row of it, and a missing record was reported against an unrelated table.

Expectations are computed from the fixture rows themselves, never from a
production answer, and no identifier, column, filename or question appears in
production logic.
"""

import re
from datetime import datetime

import pytest

import test_allocation_schema_driven as allocation_fixtures
from backend.config import settings
from backend.services.cache_service import BM25CorpusCache
from backend.services import entity_grounding
from backend.services.chat_service import extract_authoritative_table
from backend.services.evidence_contract import build_contract, validate_retrieval
from backend.services.hybrid_search import HybridSearchService, _norm_structured
from backend.services.retrieval_models import applied_predicates
from backend.services.semantic_cache import SemanticResponseCache, is_cacheable
from backend.services.structured_query_detector import detect_structured_intent

WORKSPACE = "enterprise"
ALLOCATION_SOURCE = "project_allocation.xlsx"
DIRECTORY_SOURCE = "Employee_Directory.xlsx"
INCIDENT_SOURCE = "incident_register.xlsx"
MINUTES_SOURCE = "Sprint_Meeting_Minutes.md"
GUIDE_SOURCE = "organization_reporting_directory_guide.pdf"

HEADERS = allocation_fixtures.ALLOC_HEADERS
DIRECTORY_HEADERS = allocation_fixtures.DIRECTORY_HEADERS
EMPLOYEE_OF = 0

# The allocations only this file adds, stated as phrases the way the reported
# questions state them ("Project Orion", "DevOps Engineer"), because a value a
# question quotes in full is the shape that has to bind to its column:
# * the first holds a project and a role the employee directory describes, so a
#   join can be checked against a department some source actually states;
# * the second holds a project and a role no directory record describes, so a
#   question may ask for its department while no record in the corpus has one.
ADDED_ALLOCATIONS = [
    ["EMP502", "PRJ012", "Project Cobalt", "Site Reliability Engineer", 55, "EMP501",
     "2025-03-05 00:00:00", "2025-11-30 00:00:00", "Active"],
    ["EMP507", "PRJ013", "Project Copper Ridge", "Database Administrator", 50, "EMP501",
     "2025-04-01 00:00:00", "2025-12-31 00:00:00", "Active"],
]
JOIN_ALLOCATION, UNDOCUMENTED_ALLOCATION = ADDED_ALLOCATIONS
assert UNDOCUMENTED_ALLOCATION[EMPLOYEE_OF] not in {
    row[0] for row in allocation_fixtures.DIRECTORY_ROWS
}, "the fixture employee must be the one the directory does not know"

ROWS = [*allocation_fixtures.ALLOC_ROWS, *ADDED_ALLOCATIONS]
EMPLOYEE = HEADERS.index("Employee ID")
PROJECT = HEADERS.index("Project Name")
ROLE = HEADERS.index("Project Role")
ALLOCATION = HEADERS.index("Allocation (%)")
MANAGER = HEADERS.index("Reporting Manager")

# Dates are recorded the way the incident log records them, as day-month-year
# with a two-digit year, so the month filter is exercised over the format the
# source actually uses.
INCIDENT_HEADERS = ["Incident ID", "Incident Date", "Incident Type", "Severity", "Assigned Team", "Status"]
INCIDENT_ROWS = [
    ["INC901", "12-Jan-25", "Phishing", "High", "Cyber Security", "Resolved"],
    ["INC902", "03-Feb-25", "Malware", "Low", "Cloud Engineering", "Open"],
    ["INC903", "21-Feb-25", "Ransomware", "High", "Cyber Security", "Open"],
    ["INC904", "27-Feb-25", "Data Loss", "Critical", "IT Support", "Resolved"],
    ["INC905", "04-Mar-25", "Access Violation", "High", "Infrastructure Monitoring", "Resolved"],
    ["INC906", "18-Mar-25", "Phishing", "Medium", "Cyber Security", "Resolved"],
    ["INC907", "09-Apr-25", "Malware", "High", "Cloud Engineering", "Open"],
]
INCIDENT_ID = 0
INCIDENT_DATE = 1
INCIDENT_SEVERITY = 3
INCIDENT_TEAM = 4


def _column(index: int) -> set[str]:
    return {str(row[index]).strip() for row in ROWS}


def _employees_where(predicate) -> set[str]:
    return {str(row[EMPLOYEE]).strip() for row in ROWS if predicate(row)}


def _row_numbers(index: int, predicate) -> set[int]:
    """Sheet rows of the fixture records satisfying ``predicate`` (header is row 1)."""
    return {
        position + 2 for position, row in enumerate(ROWS)
        if predicate(row)
    }


def _incidents_where(predicate) -> set[str]:
    return {row[INCIDENT_ID] for row in INCIDENT_ROWS if predicate(row)}


_MONTHS = [name for name in
           ("January", "February", "March", "April", "May", "June", "July",
            "August", "September", "October", "November", "December")]


def _record_date(row):
    """The date an incident record states, read in the format it states it in."""
    recorded = str(row[INCIDENT_DATE]).strip()
    for pattern, value in (("%Y-%m-%d", recorded[:10]), ("%d-%b-%y", recorded)):
        try:
            return datetime.strptime(value, pattern)
        except ValueError:
            continue
    raise AssertionError(f"the fixture records an unreadable date: {recorded!r}")


def _in_month_year(row, month: str, year: str) -> bool:
    """Whether an incident's own recorded date falls in the stated calendar month."""
    recorded = _record_date(row)
    return recorded.month == _MONTHS.index(month) + 1 and recorded.year == int(year)


def _table_values(table: str | None, key_header: str) -> set[str]:
    if not table:
        return set()
    lines = [line for line in table.splitlines() if line.strip().startswith("|")]
    if len(lines) < 3:
        return set()
    headers = [cell.strip() for cell in lines[0].strip("|").split("|")]
    index = headers.index(key_header)
    return {line.strip("|").split("|")[index].strip() for line in lines[2:]}


def _row_locators(details: list[dict], filename: str) -> set[int]:
    rows: set[int] = set()
    for detail in details:
        if detail.get("documentName") != filename and detail.get("filename") != filename:
            continue
        for value in [detail.get("row_number"), *(detail.get("row_numbers") or [])]:
            if isinstance(value, int):
                rows.add(value)
    return rows


def _prose_records() -> list[dict]:
    """Documents that use the questions' own words while holding none of the records."""
    manager = _most_common_manager()
    projects = sorted(_column(PROJECT))
    severities = sorted({row[INCIDENT_SEVERITY] for row in INCIDENT_ROWS})
    return [
        {
            "id": f"{MINUTES_SOURCE}:1",
            "text": (
                f"Sprint meeting minutes: the {projects[0]} and {projects[1]} projects were "
                f"reviewed, {manager} confirmed the allocation of the team and the "
                f"{severities[0]} severity incidents from February 2025 were discussed."
            ),
            "filename": MINUTES_SOURCE,
            "path": f"knowledge_base/{MINUTES_SOURCE}",
            "metadata": {"doc_type": "text", "source_type": "text", "filename": MINUTES_SOURCE},
        },
        {
            "id": f"{GUIDE_SOURCE}:1",
            "text": (
                f"Reporting directory guide: employees report to {manager}; the guide "
                "describes each employee's allocation and reporting manager in prose."
            ),
            "filename": GUIDE_SOURCE,
            "path": f"knowledge_base/{GUIDE_SOURCE}",
            "metadata": {"doc_type": "text", "source_type": "pdf", "filename": GUIDE_SOURCE},
        },
    ]


def _allocation_records() -> list[dict]:
    """The shared allocation fixture plus the rows only this file adds."""
    return allocation_fixtures._fixture_records() + [
        allocation_fixtures._record(
            "structured:fixture_allocations", HEADERS, values, number,
            ALLOCATION_SOURCE, "Project Allocation - Sheet1",
            "Project allocation record.\n"
            + "\n".join(f"{header}: {value}" for header, value in zip(HEADERS, values)),
        )
        for number, values in enumerate(
            ADDED_ALLOCATIONS, start=len(allocation_fixtures.ALLOC_ROWS) + 2
        )
    ]


def _incident_records() -> list[dict]:
    records = [
        allocation_fixtures._schema_record(
            "structured:fixture_incidents", INCIDENT_HEADERS, INCIDENT_SOURCE,
            "Incident Register - Sheet1",
        )
    ]
    for index, values in enumerate(INCIDENT_ROWS, start=2):
        records.append(allocation_fixtures._record(
            "structured:fixture_incidents", INCIDENT_HEADERS, values, index,
            INCIDENT_SOURCE, "Incident Register - Sheet1",
            "Incident record.\n" + "\n".join(f"{h}: {v}" for h, v in zip(INCIDENT_HEADERS, values)),
        ))
    return records


def _most_common_manager() -> str:
    counts = {manager: sum(1 for row in ROWS if row[MANAGER] == manager) for manager in _column(MANAGER)}
    return max(counts, key=lambda manager: counts[manager])


@pytest.fixture()
def service(tmp_path):
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    cache.replace_collection(
        WORKSPACE,
        _allocation_records() + _incident_records() + _prose_records(),
    )
    entity_grounding.clear_relational_store_cache()
    return HybridSearchService(cache)


def _retrieve(service, question: str):
    return service.retrieve(question, collection_id=WORKSPACE, use_semantic=False)


# ── Routing: a modifier between the interrogative and its set noun still asks ──

def test_a_modified_set_noun_reaches_the_record_pass(service):
    severity = "High"
    month, year = "February", "2025"
    question = f"Which {severity.lower()}-severity incidents occurred in {month} {year}?"
    assert detect_structured_intent(question).structured, (
        "the question asks for a filtered record set and must not be answered from a "
        "top-k document sample"
    )

    result = _retrieve(service, question)
    table = extract_authoritative_table(result.context, question)
    assert _table_values(table, "Incident ID") == _incidents_where(
        lambda row: row[INCIDENT_SEVERITY] == severity and _in_month_year(row, month, year)
    )
    assert set(result.citations) == {INCIDENT_SOURCE}, result.citations


def test_a_severity_value_only_matches_the_severity_it_states(service):
    result = _retrieve(service, "Which high-severity incidents occurred in February 2025?")
    table = extract_authoritative_table(result.context, result and "")
    incidents = _table_values(table, "Incident ID")
    critical = _incidents_where(lambda row: row[INCIDENT_SEVERITY] == "Critical")
    assert incidents and incidents.isdisjoint(critical), (
        f"{critical} is recorded with another severity and cannot answer the question"
    )


# ── Predicate binding: a roster named by its relationship column ──────────────

ROSTER_PHRASINGS = [
    "Which employees report to {manager}?",
    "Who reports to {manager}?",
    "List the employees whose reporting manager is {manager}.",
    "Show me the employees whose reporting manager is {manager}.",
]


def test_every_wording_of_a_roster_asks_for_the_same_rows(service):
    manager = _most_common_manager()
    expected = _employees_where(lambda row: str(row[MANAGER]) == manager and row[EMPLOYEE] != manager)
    results = [_retrieve(service, template.format(manager=manager)) for template in ROSTER_PHRASINGS]

    for question, result in zip(ROSTER_PHRASINGS, results):
        table = extract_authoritative_table(result.context, question)
        assert _table_values(table, "Employee ID") == expected, question
        assert _row_locators(result.citation_details, ALLOCATION_SOURCE) == _row_numbers(
            MANAGER, lambda row: str(row[MANAGER]) == manager
        ), question
        # Every cited source has to be a table whose own rows carry the locator of
        # a row in the answer; prose that discusses the manager is never one.
        assert set(result.citations) <= {ALLOCATION_SOURCE, DIRECTORY_SOURCE}, (
            question, result.citations
        )
        for source in result.citations:
            assert _row_locators(result.citation_details, source), (question, source)

    assert len({tuple(sorted(r.citations)) for r in results}) == 1, [r.citations for r in results]


# ── Comparison: a stated range is not the value the question quotes ───────────

COMPARISON_PHRASINGS = [
    "Which employees have allocation below {limit}%?",
    "Show me all allocations below {limit} percent.",
    "List the employees whose allocation is under {limit}%.",
]


def test_a_compared_quantity_filters_the_column_it_names(service):
    limit = int(max(float(row[ALLOCATION]) for row in ROWS))
    expected = _employees_where(lambda row: float(row[ALLOCATION]) < limit)
    results = [_retrieve(service, template.format(limit=limit)) for template in COMPARISON_PHRASINGS]

    for question, result in zip(COMPARISON_PHRASINGS, results):
        table = extract_authoritative_table(result.context, question)
        assert _table_values(table, "Employee ID") == expected, (
            question, result.context[:400]
        )
        assert f"below {limit}" in (result.context or "").lower(), question
        assert set(result.citations) == {ALLOCATION_SOURCE}, result.citations


def test_an_upper_bound_keeps_the_records_at_the_bound(service):
    limit = int(max(float(row[ALLOCATION]) for row in ROWS))
    expected = _employees_where(lambda row: float(row[ALLOCATION]) >= limit)
    result = _retrieve(service, f"Which employees have at least {int(limit)}% allocation?")
    table = extract_authoritative_table(result.context, "")
    assert _table_values(table, "Employee ID") == expected, result.context[:400]


# ── Alternatives: one question, two values, every matching record ─────────────

def test_alternative_values_of_one_column_are_both_applied(service):
    first, second = sorted(_column(PROJECT))[:2]
    expected = _employees_where(lambda row: str(row[PROJECT]) in {first, second})
    result = _retrieve(
        service, f"Which employees are allocated to {first} or {second}?"
    )
    table = extract_authoritative_table(result.context, "")
    assert _table_values(table, "Employee ID") == expected, (
        result.context[:400],
        "the second value the question states cannot be dropped",
    )
    assert _row_locators(result.citation_details, ALLOCATION_SOURCE) == _row_numbers(
        PROJECT, lambda row: str(row[PROJECT]) in {first, second}
    )


def test_two_predicates_on_two_columns_are_both_required(service):
    project = sorted(_column(PROJECT))[0]
    limit = max(float(row[ALLOCATION]) for row in ROWS if str(row[PROJECT]) == project)
    expected = _employees_where(
        lambda row: str(row[PROJECT]) == project and float(row[ALLOCATION]) >= limit
    )
    result = _retrieve(
        service, f"Which employees are allocated to {project} at {int(limit)}%?"
    )
    table = extract_authoritative_table(result.context, "")
    assert _table_values(table, "Employee ID") == expected, result.context[:400]


# ── One condition belongs to one table: the verb never chooses whose rows show ─

ROSTER_VERBS = ("allocated", "assigned")


@pytest.mark.parametrize("verb", ROSTER_VERBS)
def test_a_project_roster_reads_the_allocation_records_whatever_verb_is_used(service, verb):
    """Two verbs for one condition are one record set, not two answers.

    "assigned" also names a column of the incident register, and the lexical
    scoring that picks the table a question is about reads that overlap as a
    subject. Showing the register whole then answers the roster question with
    records no stated condition selected.
    """
    project = sorted(_column(PROJECT))[0]
    expected = _employees_where(lambda row: str(row[PROJECT]) == project)
    result = _retrieve(service, f"Which employees are {verb} to {project}?")
    table = extract_authoritative_table(result.context, "")

    assert _table_values(table, "Employee ID") == expected, (verb, result.context[:400])
    for incident in (row[INCIDENT_ID] for row in INCIDENT_ROWS):
        assert incident not in (table or ""), (verb, incident, "a record the condition never selected")


def test_a_project_recorded_under_more_words_than_the_question_states_is_still_found(service):
    """A project named by several words does not become an absent project.

    The question's own phrasing contributes one word to the comparison, so a
    recorded name of more than one was read as a project the corpus does not
    hold, and the records it does hold were reported as evidence of nothing.
    """
    recorded = {str(row[PROJECT]) for row in ROWS if " " in str(row[PROJECT])}
    assert recorded, "the fixture needs a project recorded under a name of more than one word"
    for project in sorted(recorded):
        expected = _employees_where(lambda row: str(row[PROJECT]) == project)
        question = f"Which employees are assigned to {project}?"
        result = _retrieve(service, question)
        table = extract_authoritative_table(result.context, question)

        assert expected, project
        assert _table_values(table, "Employee ID") == expected, (question, result.context[:400])


# ── Provenance: a record set cites the records it was built from ──────────────

PROVENANCE_PHRASINGS = [
    "Which employees are allocated to {project}?",
    "List all employees allocated to {project}.",
    "Who is working on {project}?",
]


def test_a_project_roster_cites_only_the_tables_its_rows_came_from(service):
    project = sorted(_column(PROJECT))[0]
    expected = _employees_where(lambda row: str(row[PROJECT]) == project)
    for template in PROVENANCE_PHRASINGS:
        question = template.format(project=project)
        result = _retrieve(service, question)
        for source in (MINUTES_SOURCE, GUIDE_SOURCE):
            assert source not in result.citations, (question, result.citations)
        assert ALLOCATION_SOURCE in result.citations, question
        cited = set(result.citations)
        assert cited <= {ALLOCATION_SOURCE, DIRECTORY_SOURCE, INCIDENT_SOURCE}, (
            question, result.citations
        )
        rendered = result.context or ""
        for employee in expected:
            assert employee in rendered, question


def test_a_missing_record_is_reported_against_the_tables_that_could_hold_it(service):
    family = re.match(r"[A-Za-z]+", _most_common_manager()).group(0)
    missing = f"{family}99999"
    result = _retrieve(service, f"Which employees report to {missing}?")

    assert "NOT FOUND" in (result.context or "").upper(), result.context[:400]
    for source in (MINUTES_SOURCE, GUIDE_SOURCE, INCIDENT_SOURCE):
        assert source not in result.citations, (
            source, "records no code of that family, so it was never the record's home"
        )
    assert set(result.citations) <= {ALLOCATION_SOURCE, DIRECTORY_SOURCE}, result.citations
    assert not _table_values(extract_authoritative_table(result.context, ""), "Employee ID")


# ── Execution report: every condition that narrowed the set is stated ─────────

def test_a_scoped_quantity_reports_the_scope_as_well_as_the_quantity(service):
    """A question that both scopes and filters must report narrowing twice.

    "allocated to <project> at <n>%" runs two conditions: the quantity is a value
    filter and the project is a scope the record pass matches itself. Reporting
    only the quantity leaves the check with no way to see the scope, so a result
    that had ignored it would still look like it applied every condition.
    """
    project = sorted(_column(PROJECT))[0]
    limit = max(float(row[ALLOCATION]) for row in ROWS if str(row[PROJECT]) == project)
    kept = _row_numbers(
        PROJECT,
        lambda row: str(row[PROJECT]) == project and float(row[ALLOCATION]) >= limit,
    )
    result = _retrieve(service, f"Which employees are allocated to {project} at {int(limit)}%?")

    recorded = applied_predicates(result.chunks)
    assert recorded, "a filtered record set must report what it ran"
    named = {_norm_structured(item["column"]): item for item in recorded}
    scope = named.get(_norm_structured(HEADERS[PROJECT]))
    quantity = named.get(_norm_structured(HEADERS[ALLOCATION]))
    assert scope is not None, [(item["column"], item["value"]) for item in recorded]
    assert quantity is not None, [(item["column"], item["value"]) for item in recorded]
    # The reported condition is the file's own: every row it claims to have kept
    # states that value in that column, and together the two narrow to the answer.
    for number in scope["row_numbers"]:
        assert str(ROWS[number - 2][PROJECT]).strip() == str(scope["value"]).strip(), (number, scope)
    assert set(scope["row_numbers"]) == kept, (scope, kept)
    assert set(quantity["row_numbers"]) == kept, (quantity, kept)


def test_a_scoped_result_cites_only_the_rows_its_scope_kept(service):
    """A record the scope dropped must not stay in the result's own row set.

    The quantity alone keeps records of other projects and the scope then removes
    them. Leaving those rows allowed meant the answer carried locators for records
    it never used, and a question whose two conditions share no record fell back to
    that unfiltered set instead of reporting it empty.
    """
    project = sorted(_column(PROJECT))[0]
    limit = max(float(row[ALLOCATION]) for row in ROWS if str(row[PROJECT]) == project)
    kept = _row_numbers(
        PROJECT,
        lambda row: str(row[PROJECT]) == project and float(row[ALLOCATION]) >= limit,
    )
    dropped = _row_numbers(
        ALLOCATION,
        lambda row: float(row[ALLOCATION]) >= limit and str(row[PROJECT]) != project,
    )
    assert dropped, "the fixture needs a record the quantity keeps and the scope drops"

    result = _retrieve(service, f"Which employees are allocated to {project} at {int(limit)}%?")
    cited = _row_locators(result.citation_details, ALLOCATION_SOURCE)
    assert cited == kept, (cited, kept, dropped)
    assert not cited & dropped, "the scope dropped these, so the answer cannot cite them"


# ── Relationship direction: the same relationship, worded four ways ──────────

RELATIONSHIP_PHRASINGS = [
    "Who reports directly to {manager}?",
    "Show every employee whose reporting manager ID is {manager}.",
    "Which employees report to {manager}?",
    "List the employees reporting to {manager}.",
]

MANAGERS = sorted({str(row[MANAGER]) for row in ROWS})


def _roster_of(manager: str) -> set[str]:
    return {str(row[EMPLOYEE]) for row in ROWS if str(row[MANAGER]) == manager}


def _rows_of_manager(manager: str) -> set[int]:
    return _row_numbers(MANAGER, lambda row: str(row[MANAGER]) == manager)


def _predicate_triples(recorded: list[dict]) -> set[tuple[str, str, str]]:
    """The conditions the engine says it ran, as (column, operator, value).

    The value is compared in the shape the engine records it in: a relationship
    value keeps the casing the question used while a record key is read from the
    column's own values, so both are matched case-insensitively.
    """
    return {
        (_norm_structured(item["column"]), str(item["operator"]), _norm_structured(item["value"]))
        for item in recorded
    }


@pytest.mark.parametrize("manager", MANAGERS)
def test_every_wording_of_a_reverse_relationship_runs_one_predicate(service, manager):
    """Asking who reports to a code is not asking what that code's own record says.

    The reverse reading binds the code to the relationship column it is a *value*
    of; the identity reading binds it to the column that *keys* the record. Only
    the first answers a roster question, and the wording must not decide which one
    the engine runs.
    """
    expected_employees = _roster_of(manager)
    expected_rows = _rows_of_manager(manager)
    relationship = _norm_structured(HEADERS[MANAGER])
    key_column = _norm_structured(HEADERS[EMPLOYEE])
    results = [
        _retrieve(service, template.format(manager=manager))
        for template in RELATIONSHIP_PHRASINGS
    ]

    for question, result in zip(RELATIONSHIP_PHRASINGS, results):
        table = extract_authoritative_table(result.context, question)
        assert _table_values(table, "Employee ID") == expected_employees, question
        recorded = applied_predicates(result.chunks)
        assert _predicate_triples(recorded) == {(relationship, "=", _norm_structured(manager))}, (
            question, recorded
        )
        assert not any(column == key_column for column, _, _ in _predicate_triples(recorded)), (
            question, "the code was looked up as a record key instead of read as a relationship value"
        )
        assert set(_row_locators(result.citation_details, ALLOCATION_SOURCE)) == expected_rows, question

    # One relationship is one plan: every wording agrees on rows, conditions and
    # the sources those rows came from.
    assert len({tuple(sorted(_table_values(extract_authoritative_table(r.context, ""), "Employee ID")))
                for r in results}) == 1
    assert len({tuple(sorted(_predicate_triples(applied_predicates(r.chunks)))) for r in results}) == 1
    assert len({tuple(sorted(r.citations)) for r in results}) == 1, [r.citations for r in results]


def test_a_manager_lookup_still_reads_the_employee_it_names(service):
    """The forward direction has to keep working: whose manager is X?"""
    manager = _most_common_manager()
    employee = next(
        str(row[EMPLOYEE]) for row in ROWS
        if str(row[MANAGER]) == manager
        and sum(1 for other in ROWS if str(other[EMPLOYEE]) == str(row[EMPLOYEE])) == 1
    )
    question = f"Who is the reporting manager of {employee}?"
    result = _retrieve(service, question)
    recorded = applied_predicates(result.chunks)

    assert _predicate_triples(recorded) == {
        (_norm_structured(HEADERS[EMPLOYEE]), "=", _norm_structured(employee))
    }, recorded
    assert manager in result.context, (question, result.context[:400])
    assert _row_locators(result.citation_details, ALLOCATION_SOURCE) == _row_numbers(
        EMPLOYEE, lambda row: str(row[EMPLOYEE]) == employee
    )


def test_equivalent_relationship_wordings_report_one_contract(service):
    """Paraphrases that run the same predicates get the same evidence contract."""
    manager = _most_common_manager()
    contracts = []
    for template in RELATIONSHIP_PHRASINGS:
        question = template.format(manager=manager)
        result = _retrieve(service, question)
        contract = validate_retrieval(build_contract(question, result), result)
        assert contract.authoritative, question
        assert not contract.problems, (question, contract.problems)
        contracts.append(contract)

    described = [
        tuple(_normalise(getattr(contract, field)) for field in CONTRACT_FIELDS)
        for contract in contracts
    ]
    assert len(set(described)) == 1, described


CONTRACT_FIELDS = (
    "authoritative", "kind", "sources", "predicates", "row_numbers", "rows_by_source",
    "marker_sources", "record_count", "no_record", "complete",
)


def _normalise(value):
    """A contract field in a form two wordings can be compared in."""
    if isinstance(value, list):
        return tuple(sorted(str(item) for item in value))
    if isinstance(value, dict):
        return tuple(sorted((key, _normalise(rows)) for key, rows in value.items()))
    return value


# ── Comparison operators: a bound is executed, not described ─────────────────

COMPARISONS = [
    ("exactly {limit}%", lambda value, limit: value == limit),
    ("below {limit}%", lambda value, limit: value < limit),
    ("above {limit}%", lambda value, limit: value > limit),
    ("at least {limit}%", lambda value, limit: value >= limit),
    ("at most {limit}%", lambda value, limit: value <= limit),
]
COMPARISON_LIMIT = 50


def _quantity_rows(keep) -> set[int]:
    return _row_numbers(ALLOCATION, lambda row: keep(float(row[ALLOCATION]), COMPARISON_LIMIT))


@pytest.mark.parametrize("template,keep", COMPARISONS)
def test_a_stated_bound_filters_by_that_bound(service, template, keep):
    question = f"List the employees whose allocation is {template.format(limit=COMPARISON_LIMIT)}."
    expected_rows = _quantity_rows(keep)
    expected_employees = {str(ROWS[number - 2][EMPLOYEE]) for number in expected_rows}
    result = _retrieve(service, question)
    table = extract_authoritative_table(result.context, question)
    recorded = applied_predicates(result.chunks)
    quantity = next(
        (item for item in recorded if _norm_structured(item["column"]) == _norm_structured(HEADERS[ALLOCATION])),
        None,
    )

    assert _table_values(table, "Employee ID") == expected_employees, (question, result.context[:400])
    assert quantity is not None, (question, recorded)
    assert set(quantity["row_numbers"]) == expected_rows, (question, quantity)
    assert _row_locators(result.citation_details, ALLOCATION_SOURCE) == expected_rows, question
    assert set(result.citations) == {ALLOCATION_SOURCE}, question


def test_each_bound_selects_its_own_records(service):
    """Five wordings of one quantity are five different record sets.

    A bound the engine only *described* would return the same rows for every
    wording, which is how "below 50%" came back as the "= 50" answer.
    """
    retrieved = {}
    for template, keep in COMPARISONS:
        question = f"List the employees whose allocation is {template.format(limit=COMPARISON_LIMIT)}."
        retrieved[template] = _row_locators(
            _retrieve(service, question).citation_details, ALLOCATION_SOURCE
        )

    assert len({frozenset(rows) for rows in retrieved.values()}) == len(retrieved), retrieved
    for template, keep in COMPARISONS:
        assert retrieved[template] == _quantity_rows(keep), template


def test_a_stated_range_keeps_both_of_its_bounds(service):
    question = f"List the employees whose allocation is between 40% and {COMPARISON_LIMIT + 10}%."
    low, high = sorted([40, COMPARISON_LIMIT + 10])
    expected_rows = _row_numbers(
        ALLOCATION,
        lambda row: low <= float(row[ALLOCATION]) <= high,
    )
    result = _retrieve(service, question)
    recorded = applied_predicates(result.chunks)
    bounds = {
        (str(item["operator"]), str(item["value"]))
        for item in recorded
        if _norm_structured(item["column"]) == _norm_structured(HEADERS[ALLOCATION])
    }

    assert _table_values(
        extract_authoritative_table(result.context, question), "Employee ID"
    ) == {str(ROWS[number - 2][EMPLOYEE]) for number in expected_rows}, result.context[:400]
    assert bounds == {(">=", str(low)), ("<=", str(high))}, recorded
    assert all(set(item["row_numbers"]) == expected_rows for item in recorded), recorded
    assert _row_locators(result.citation_details, ALLOCATION_SOURCE) == expected_rows


# ── Compound filters: every stated condition narrows the answer ──────────────

COMPOUND_CASES = [
    ("February", "2025", "High", "Cyber Security"),
    ("March", "2025", "High", "Infrastructure Monitoring"),
    ("April", "2025", "High", "Cloud Engineering"),
    ("March", "2025", "Medium", "Cyber Security"),
    ("January", "2025", "High", "Cyber Security"),
]


def _incidents_where_all(month, year, severity, team) -> set[str]:
    return {
        row[INCIDENT_ID] for row in INCIDENT_ROWS
        if row[INCIDENT_SEVERITY] == severity and row[INCIDENT_TEAM] == team
        and _in_month_year(row, month, year)
    }


def _incidents_where_single(index: int, value) -> set[str]:
    """The records one condition alone would keep, to show what the others remove."""
    return {row[INCIDENT_ID] for row in INCIDENT_ROWS if row[index] == value}


@pytest.mark.parametrize("month,year,severity,team", COMPOUND_CASES)
def test_a_compound_filter_applies_all_three_conditions(service, month, year, severity, team):
    question = (
        f"Which {severity.lower()}-severity incidents occurred in {month} {year} "
        f"and were assigned to {team}?"
    )
    expected = _incidents_where_all(month, year, severity, team)
    expected_rows = {
        index + 2 for index, row in enumerate(INCIDENT_ROWS) if row[INCIDENT_ID] in expected
    }
    result = _retrieve(service, question)
    table = extract_authoritative_table(result.context, question)
    recorded = applied_predicates(result.chunks)
    named = {_norm_structured(item["column"]): item for item in recorded}

    assert _table_values(table, "Incident ID") == expected, (question, result.context[:400])
    for header in (INCIDENT_HEADERS[INCIDENT_SEVERITY], INCIDENT_HEADERS[INCIDENT_TEAM],
                   INCIDENT_HEADERS[INCIDENT_DATE]):
        item = named.get(_norm_structured(header))
        assert item is not None, (question, [(i["column"], i["value"]) for i in recorded])
        # Every condition reports the rows it kept, and the rows it kept are the
        # answer's own: no condition is left describing a wider set than the one
        # the table shows.
        assert set(item["row_numbers"]) == expected_rows, (question, item)

    # The summary describes every filter it ran, including the date condition the
    # reported answer left out.
    heading = "\n".join(
        line for line in (result.context or "").splitlines() if line.strip().startswith("###")
    )
    for stated in (severity, team, month, year):
        assert stated.lower() in heading.lower(), (question, heading)


def test_a_month_filter_reads_the_dates_the_source_records(service):
    """A month-year phrase selects the records whose own date states that month.

    The incident log records its dates as day-month-year with a two-digit year, so
    the filter is checked over that shape rather than over a shape only the test
    writes.
    """
    for month, year, severity, team in COMPOUND_CASES:
        expected_rows = {
            index + 2 for index, row in enumerate(INCIDENT_ROWS)
            if row[INCIDENT_SEVERITY] == severity and row[INCIDENT_TEAM] == team
            and _in_month_year(row, month, year)
        }
        outside = {
            index + 2 for index, row in enumerate(INCIDENT_ROWS)
            if row[INCIDENT_SEVERITY] == severity and row[INCIDENT_TEAM] == team
            and not _in_month_year(row, month, year)
        }
        question = (
            f"Which {severity.lower()}-severity incidents occurred in {month} {year} "
            f"and were assigned to {team}?"
        )
        result = _retrieve(service, question)
        recorded = applied_predicates(result.chunks)
        date_item = next(
            item for item in recorded
            if _norm_structured(item["column"]) == _norm_structured(INCIDENT_HEADERS[INCIDENT_DATE])
        )

        assert set(date_item["row_numbers"]) == expected_rows, (question, date_item)
        assert not set(date_item["row_numbers"]) & outside, (question, date_item, outside)
        assert month.lower() in str(date_item["value"]).lower() or str(year) in str(date_item["value"]), (
            question, date_item
        )


def test_a_condition_the_others_already_satisfied_still_narrows(service):
    """Each single condition keeps strictly more records than all three together."""
    month, year, severity, team = COMPOUND_CASES[0]
    question = (
        f"Which {severity.lower()}-severity incidents occurred in {month} {year} "
        f"and were assigned to {team}?"
    )
    combined = _incidents_where_all(month, year, severity, team)
    result = _retrieve(service, question)

    assert _table_values(extract_authoritative_table(result.context, question), "Incident ID") == combined
    for header, value in (
        (INCIDENT_HEADERS[INCIDENT_SEVERITY], severity),
        (INCIDENT_HEADERS[INCIDENT_TEAM], team),
    ):
        alone = _incidents_where_single(INCIDENT_HEADERS.index(header), value)
        assert alone > combined, (header, alone, combined, "dropping this condition would widen the answer")
    month_alone = {row[INCIDENT_ID] for row in INCIDENT_ROWS if _in_month_year(row, month, year)}
    assert month_alone > combined, (month_alone, combined, "the date condition cannot be the one that is skipped")


def test_a_compound_filter_with_no_matching_record_stays_empty(service):
    month, year, severity, team = "February", "2025", "Critical", "Cyber Security"
    assert _incidents_where_all(month, year, severity, team) == set()
    question = (
        f"Which {severity.lower()}-severity incidents occurred in {month} {year} "
        f"and were assigned to {team}?"
    )
    result = _retrieve(service, question)
    table = extract_authoritative_table(result.context, question)

    assert not _table_values(table, "Incident ID"), result.context[:400]
    assert "no records" in (result.context or "").lower(), result.context[:400]
    assert not _row_locators(result.citation_details, INCIDENT_SOURCE)
    for source in (MINUTES_SOURCE, GUIDE_SOURCE):
        assert source not in result.citations, (
            source, "an empty record set cannot be answered with a document that holds no record of it"
        )
    contract = build_contract(question, result)
    assert contract.no_record or not contract.row_numbers, contract.to_payload()


# ── Joins: the field the question asked for comes from the joined record ─────

_DIRECTORY_BY_ID = {
    str(row[0]): dict(zip(DIRECTORY_HEADERS, row))
    for row in allocation_fixtures.DIRECTORY_ROWS
}
DIRECTORY_DEPARTMENTS = {record["Department"] for record in _DIRECTORY_BY_ID.values()}
# How a rendered record says a field holds no value, rather than leaving the
# reader to guess between an unknown field and an empty one.
UNAVAILABLE_CELLS = {"unknown", "(unknown)", "n/a", "not available", "unavailable", "-", "—", ""}


def _joinable_case():
    """A project and role a question can quote in full, for an employee the directory knows.

    A one-word cell is ambiguous with the question's own scaffolding, so the
    binding path the reported question used — the value stated as its full
    phrase — is the one exercised here.
    """
    for row in ROWS:
        employee = str(row[EMPLOYEE])
        if (
            employee in _DIRECTORY_BY_ID
            and " " in str(row[PROJECT])
            and " " in str(row[ROLE])
        ):
            return str(row[PROJECT]), str(row[ROLE]), employee, _DIRECTORY_BY_ID[employee]
    raise AssertionError("the fixture needs an allocated employee the directory describes")


def _table_cells(table: str | None) -> list[dict[str, str]]:
    if not table:
        return []
    lines = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    if len(lines) < 3:
        return []
    headers = [cell.strip() for cell in lines[0].strip("|").split("|")]
    return [dict(zip(headers, [cell.strip() for cell in line.strip("|").split("|")])) for line in lines[2:]]


def test_a_project_and_role_join_returns_the_requested_directory_fields(service):
    project, role, employee, directory = _joinable_case()
    question = f"What is the name and department of the employee assigned to {project} as a {role}?"
    result = _retrieve(service, question)
    rows = [row for row in _table_cells(extract_authoritative_table(result.context, question))
            if row.get("Employee ID") == employee]
    recorded = applied_predicates(result.chunks)

    assert rows, (question, result.context[:600])
    for row in rows:
        assert row.get("Employee Name") == directory["Employee Name"], row
        assert row.get("Department") == directory["Department"], row
    assert {
        (_norm_structured(item["column"]), str(item["operator"]), str(item["value"]))
        for item in recorded
    } >= {
        (_norm_structured(HEADERS[PROJECT]), "=", project),
        (_norm_structured(HEADERS[ROLE]), "=", role),
    }, recorded
    assert {DIRECTORY_SOURCE, ALLOCATION_SOURCE} <= set(result.citations), result.citations
    assert _row_locators(result.citation_details, ALLOCATION_SOURCE) == _row_numbers(
        PROJECT, lambda row: str(row[PROJECT]) == project and str(row[ROLE]) == role
    )
    assert _row_locators(result.citation_details, DIRECTORY_SOURCE) == {
        index + 2 for index, row in enumerate(allocation_fixtures.DIRECTORY_ROWS)
        if str(row[0]) == employee
    }


def test_a_requested_field_no_source_holds_is_never_invented(service):
    employee = str(UNDOCUMENTED_ALLOCATION[EMPLOYEE])
    project = str(UNDOCUMENTED_ALLOCATION[PROJECT])
    role = str(UNDOCUMENTED_ALLOCATION[ROLE])
    assert employee not in _DIRECTORY_BY_ID, "the fixture employee has no directory record"
    question = f"What is the name and department of the employee assigned to {project} as a {role}?"
    result = _retrieve(service, question)
    rows = [row for row in _table_cells(extract_authoritative_table(result.context, question))
            if row.get("Employee ID") == employee]

    assert rows, (question, result.context[:600])
    for row in rows:
        # The join may only carry a department some source states for this
        # employee; with no directory row there is no such value, and a neighbour's
        # department must not fill the cell.
        assert row.get("Department", "") not in DIRECTORY_DEPARTMENTS, row
        assert row.get("Employee Name", "") not in {
            record["Employee Name"] for record in _DIRECTORY_BY_ID.values()
        }, row
        # The cell is not left blank either: it states that the source holds no
        # value, so the reader can tell an unknown field from an empty one.
        for header in ("Employee Name", "Department"):
            assert row.get(header, "").casefold() in UNAVAILABLE_CELLS, (header, row)
    assert "unknown" in (result.context or "").lower(), result.context[:600]


# ── Cache: one answer never crosses a different set of predicates ────────────

CACHE_VECTORS = [1.0] + [0.0] * 383
QUANTITY_QUESTIONS = [
    "List the employees whose allocation is exactly 50%.",
    "List the employees whose allocation is below 50%.",
    "List the employees whose allocation is above 50%.",
    "List the employees whose allocation is at least 50%.",
    "List the employees whose allocation is at most 50%.",
    "List the employees whose allocation is between 40% and 60%.",
    "List the employees whose allocation is 40% or 60%.",
]


@pytest.fixture()
def cache():
    """A live cache with the response cache switched on for this test only.

    ``settings`` is frozen, so the switch is set directly and restored rather than
    left to the test process.
    """
    previous = settings.semantic_cache_enabled
    object.__setattr__(settings, "semantic_cache_enabled", True)
    try:
        yield SemanticResponseCache()
    finally:
        object.__setattr__(settings, "semantic_cache_enabled", previous)


def test_a_cached_answer_never_answers_a_different_bound(cache, monkeypatch):
    """Two questions differing only in their operator are two record sets."""
    stored = QUANTITY_QUESTIONS[0]
    cache.set(stored, CACHE_VECTORS, f"answer to {stored}")

    for question in QUANTITY_QUESTIONS[1:]:
        hit, _ = cache.get(question, CACHE_VECTORS)
        assert hit is None, (stored, question, "one embedding distance cannot make these the same query")


def test_a_cached_roster_serves_an_equivalent_roster_question(cache):
    manager = _most_common_manager()
    stored = RELATIONSHIP_PHRASINGS[0].format(manager=manager)
    cache.set(stored, CACHE_VECTORS, f"answer to {stored}")

    hit, similarity = cache.get(RELATIONSHIP_PHRASINGS[2].format(manager=manager), CACHE_VECTORS)
    assert hit is not None and similarity >= settings.semantic_cache_threshold

    for other in MANAGERS:
        if other == manager:
            continue
        assert cache.get(RELATIONSHIP_PHRASINGS[0].format(manager=other), CACHE_VECTORS)[0] is None


def test_a_structured_record_question_is_not_answered_from_the_cache(
    cache, service, monkeypatch
):
    """The safer design: record predicates bypass the response cache entirely.

    A predicate is a fact about the corpus rather than about the wording, so the
    guard is checked against the records the answer would have been built from.
    """
    store = entity_grounding.RelationalStore(service._cache, WORKSPACE)
    store._load()
    monkeypatch.setattr(entity_grounding, "get_relational_store", lambda *args, **kwargs: store)

    for question in [
        RELATIONSHIP_PHRASINGS[0].format(manager=_most_common_manager()),
        QUANTITY_QUESTIONS[1],
        "Which high-severity incidents occurred in February 2025 and were assigned to Cyber Security?",
    ]:
        assert is_cacheable(question, workspace=WORKSPACE) is False, question
    assert is_cacheable(
        "How are reporting lines described in the directory guide?", workspace=WORKSPACE
    ) is True, "a question that runs no record predicate still keeps its cached answer"


# ── Unstructured questions keep their own evidence ───────────────────────────

def test_a_conceptual_question_still_retrieves_and_cites_documents(service):
    question = "How are reporting lines and allocations described in the reporting directory guide?"
    result = _retrieve(service, question)

    assert GUIDE_SOURCE in result.citations, (question, result.citations, result.context[:400])
    assert not any(
        _norm_structured(item["column"]) == _norm_structured(HEADERS[MANAGER])
        for item in applied_predicates(result.chunks)
    ), "a question that names no record runs no record predicate"
    assert not _table_values(extract_authoritative_table(result.context, question), "Employee ID")
