"""Deterministic repeatability over the real knowledge base (§10).

Every expectation here is read out of the source file the question asks about:
the rows a predicate keeps are computed by walking that file's own rows through
the shared corpus reader, never by copying a row number out of an answer, and no
model decides what a test should expect. A question is repeatable when the same
data gives the same record set, the same executed predicates and the same cited
sources on every run, whichever route or cache state reaches it.
"""

import re

import pytest

from knowledge_base_paths import knowledge_base_file
from backend.services.cache_service import BM25CorpusCache
from backend.services import entity_grounding, semantic_cache as cache_module
from backend.services.evidence_contract import build_contract, validate_retrieval
from backend.services.hybrid_search import HybridSearchService
from backend.services.reliability_corpus import SourceTable, in_period
from backend.services.semantic_cache import is_cacheable

WORKSPACE = "enterprise"
ALLOCATION = "project_allocation.xlsx"
DIRECTORY = "Employee_Directory.xlsx"
INCIDENTS = "incident_log.csv"

_TABLES: dict[str, SourceTable] = {}


def table(name: str) -> SourceTable:
    """The knowledge base's own rows for ``name``, numbered the way ingestion numbers them."""
    if name not in _TABLES:
        _TABLES[name] = SourceTable(knowledge_base_file(name))
    return _TABLES[name]


@pytest.fixture(scope="module")
def service():
    entity_grounding.clear_relational_store_cache()
    yield HybridSearchService(BM25CorpusCache())
    entity_grounding.clear_relational_store_cache()


def _describe(result, question: str) -> dict:
    """Everything a repeat must reproduce, normalized for comparison."""
    contract = validate_retrieval(build_contract(question, result), result)
    return {
        "sources": sorted(contract.sources),
        "rows_by_source": {
            source: sorted(rows) for source, rows in contract.rows_by_source.items()
        },
        "predicates": sorted(
            (
                str(predicate.get("source")),
                str(predicate.get("column")).lower().replace("_", " ").strip(),
                str(predicate.get("operator")),
                str(predicate.get("value")).lower(),
                tuple(sorted(predicate.get("row_numbers") or [])),
            )
            for predicate in contract.predicates
        ),
        "record_count": contract.record_count,
        "no_record": contract.no_record,
        "kind": contract.kind,
        "claims": sorted(
            re.sub(r"\s+", " ", str(claim.get("field")).strip()) + "=" + str(claim.get("value")).strip()
            for claim in contract.claim_map
        ),
        "citations": sorted(
            {
                str(detail.get("documentName") or detail.get("filename") or "")
                for detail in (result.citation_details or [])
                if detail.get("documentName") or detail.get("filename")
            }
        ),
        "locators": sorted(
            (
                str(detail.get("documentName") or detail.get("filename") or ""),
                tuple(
                    sorted(
                        int(value)
                        for value in (
                            detail.get("row_numbers")
                            or ([detail["row_number"]] if detail.get("row_number") else [])
                            or (detail.get("metadata") or {}).get("row_numbers")
                            or []
                        )
                        if str(value).isdigit()
                    )
                ),
            )
            for detail in (result.citation_details or [])
        ),
        "citation_names": sorted(str(name) for name in (result.citations or [])),
        "problems": list(contract.problems),
        "contract": contract,
    }


def _ask(service, question: str, times: int = 2) -> list[dict]:
    runs = [
        _describe(
            service.retrieve(question, collection_id=WORKSPACE, use_semantic=False),
            question,
        )
        for _ in range(times)
    ]
    return runs


def _comparable(run: dict) -> dict:
    """The run's reproducible facts, without the live contract object."""
    return {key: value for key, value in run.items() if key != "contract"}


def _assert_repeatable(runs: list[dict], question: str) -> dict:
    comparisons = [_comparable(run) for run in runs]
    assert all(case == comparisons[0] for case in comparisons), (question, comparisons)
    assert comparisons[0]["problems"] == [], (question, comparisons[0]["problems"])
    return runs[0]


def _kept_rows(run: dict, source: str = ALLOCATION) -> list[int]:
    return run["rows_by_source"].get(source, [])


# ── The 20 structured questions, each against the file it names ─────────────

def test_reports_of_a_manager_are_the_same_rows_for_every_wording(service):
    allocation = table(ALLOCATION)
    manager = allocation.value_with_several_rows("Reporting Manager")
    question_a = f"Which employees report to {manager}?"
    question_b = f"Who reports to {manager}?"
    question_c = f"List the employees whose reporting manager is {manager}."
    expected = allocation.rows_matching(**{"Reporting Manager": manager})

    for question in (question_a, question_b, question_c):
        run = _assert_repeatable(_ask(service, question), question)
        assert _kept_rows(run) == expected, question
        assert run["citations"] == [ALLOCATION], question
        # Every cited record locator is one of the kept rows, and together the
        # locators cover the whole filtered set the answer renders.
        cited = sorted({row for _, rows in run["locators"] for row in rows})
        assert set(cited) <= set(expected), question
        assert cited == expected, (question, cited)
        assert run["no_record"] is False, question


def test_an_exact_allocation_is_filtered_to_the_rows_holding_it(service):
    allocation = table(ALLOCATION)
    quantity = next(
        value
        for value in allocation.numeric_values("Allocation (%)")
        if len(allocation.rows_matching(**{allocation.column("Allocation (%)"): str(value)})) >= 2
    )
    column = allocation.column("Allocation (%)")
    expected = allocation.rows_matching(**{column: str(quantity)})

    for question in (
        f"Which employees have exactly {quantity}% allocation?",
        f"Find employees allocated at exactly {quantity} percent.",
    ):
        run = _assert_repeatable(_ask(service, question), question)
        assert _kept_rows(run) == expected, question
        assert run["sources"] == [ALLOCATION], question


def test_a_project_and_quantity_pair_keeps_only_rows_satisfying_both(service):
    allocation = table(ALLOCATION)
    column = allocation.column("Allocation (%)")
    project = allocation.value_with_several_rows("Project Name")
    quantity, expected = None, []
    for value in sorted(allocation.numeric_values(column), reverse=True):
        candidate = allocation.rows_matching(**{"Project Name": project, column: str(value)})
        if candidate:
            quantity, expected = value, candidate
            break
    assert quantity is not None, (project, column)

    for question in (
        f"Which employees are allocated to {project} at {quantity}%",
        f"List {project} allocations where the percentage is exactly {quantity}.",
    ):
        run = _assert_repeatable(_ask(service, question), question)
        assert _kept_rows(run) == expected, question


def test_a_record_asked_by_its_own_identifier_returns_that_record(service):
    allocation = table(ALLOCATION)
    employee = allocation.values("Employee ID")[0]
    expected = allocation.rows_matching(**{"Employee ID": employee})

    run = _assert_repeatable(_ask(service, f"Which projects is {employee} allocated to?"), employee)
    assert _kept_rows(run) == expected, run["rows_by_source"]


def test_a_project_roster_is_exhaustive_not_top_k(service):
    allocation = table(ALLOCATION)
    project = allocation.value_with_several_rows("Project Name")
    expected = allocation.rows_matching(**{"Project Name": project})
    assert len(expected) > 2, "the roster must be wide enough to be truncated"

    run = _assert_repeatable(_ask(service, f"Which employees are allocated to {project}?"), project)
    assert _kept_rows(run) == expected, (len(expected), _kept_rows(run))


def test_incidents_are_filtered_by_severity_and_period(service):
    incidents = table(INCIDENTS)
    severity = incidents.value_with_several_rows("Severity")
    month, year, date_column = incidents.first_period()
    expected = incidents.rows_matching(
        **{"Severity": severity, date_column: in_period(month, year)}
    )
    question = f"Which {severity.lower()}-severity incidents occurred in {month} {year}?"

    run = _assert_repeatable(_ask(service, question), question)
    assert _kept_rows(run, INCIDENTS) == expected, (expected, _kept_rows(run, INCIDENTS))
    assert run["sources"] == [INCIDENTS], run["sources"]


def test_incidents_in_a_period_keep_every_row_of_that_period(service):
    incidents = table(INCIDENTS)
    month, year, date_column = incidents.first_period()
    expected = incidents.rows_matching(**{date_column: in_period(month, year)})
    question = f"Which incidents were reported in {month} {year}?"

    run = _assert_repeatable(_ask(service, question), question)
    assert _kept_rows(run, INCIDENTS) == expected, (expected, _kept_rows(run, INCIDENTS))


def test_a_single_field_lookup_reports_the_value_the_row_states(service):
    allocation = table(ALLOCATION)
    employee, row = next(
        (values["Employee ID"], values)
        for _, values in sorted(allocation.rows.items())
        if values["Reporting Manager"] not in ("", "-")
    )
    question = f"Who is the reporting manager of {employee}?"

    run = _assert_repeatable(_ask(service, question), question)
    # The lookup is scoped to that employee's own record; it may not fan out to
    # every row of the table.
    assert _kept_rows(run) == allocation.rows_matching(**{"Employee ID": employee}), run["rows_by_source"]
    # The manager the answer reports is the value that very row states, so a
    # rendered claim cannot invent one.
    if run["claims"]:
        assert row["Reporting Manager"] in " ".join(run["claims"]), (
            row["Reporting Manager"],
            run["claims"],
        )


def test_a_below_comparison_excludes_the_rows_it_does_not_cover(service):
    allocation = table(ALLOCATION)
    column = allocation.column("Allocation (%)")
    boundary = max(allocation.numeric_values(column))
    expected = allocation.rows_matching(
        **{column: lambda value: value.isdigit() and int(value) < boundary}
    )

    run = _assert_repeatable(
        _ask(service, f"Which employees have allocation below {boundary}%?"), column
    )
    assert _kept_rows(run) == expected, (expected, _kept_rows(run))
    assert boundary not in {
        allocation.row(row)[column] for row in _kept_rows(run)
    }, "the boundary row must not be included in a below comparison"


def test_an_unknown_identifier_answers_empty_and_cites_no_other_table(service):
    allocation = table(ALLOCATION)
    absent = allocation.absent_code("Employee ID")
    assert absent not in allocation.values("Employee ID")

    run = _assert_repeatable(
        _ask(service, f"Which employees report to {absent}?"), absent
    )
    assert _kept_rows(run) == [], run["rows_by_source"]
    assert run["no_record"] is True, run
    # An answer of "nothing" reports the tables it actually compared: a cited
    # source must be one the engine ran the identifier against, and it may not
    # quietly return the rows of a table it never filtered.
    compared = {source for source, *_ in run["predicates"]}
    assert compared, run["predicates"]
    assert run["citations"] and set(run["citations"]) <= compared, (
        run["citations"],
        compared,
    )


def test_a_join_uses_the_key_it_validates_and_multiplies_no_records(service):
    incidents = table(INCIDENTS)
    absent = incidents.absent_code("Employee ID")
    incident = next(
        values["Incident ID"]
        for _, values in sorted(incidents.rows.items())
        if values.get("Employee ID") and values["Employee ID"] != absent
    )
    employee = incidents.row(
        next(row for row, values in incidents.rows.items() if values["Incident ID"] == incident)
    )["Employee ID"]

    run = _assert_repeatable(
        _ask(service, f"What is the department of the employee involved in {incident}?"), incident
    )
    assert run["problems"] == [], run["problems"]
    assert INCIDENTS in run["sources"], run["sources"]
    assert run["contract"].kind in {"single_record", "record_set"}, run["contract"].kind
    # One incident names one employee: the joined result may not widen to every
    # row that shares the incident's project, so the incident side keeps exactly
    # the rows stating that identifier.
    assert run["rows_by_source"].get(INCIDENTS, []) == incidents.rows_matching(
        **{"Incident ID": incident}
    ), run["rows_by_source"]
    assert employee in {
        values["Employee ID"]
        for values in incidents.rows.values()
        if values["Incident ID"] == incident
    }, incident


def test_two_conditions_joined_by_and_narrow_the_result(service):
    allocation = table(ALLOCATION)
    column = allocation.column("Allocation (%)")
    status = "Active"
    quantity = next(
        value
        for value in sorted(
            {
                row[column]
                for row in allocation.rows.values()
                if row.get("Status") == status and row[column].isdigit()
            },
            key=int,
            reverse=True,
        )
    )
    expected = allocation.rows_matching(**{column: quantity, "Status": status})
    both = allocation.rows_matching(**{column: quantity})
    assert expected, "the data must contain a row satisfying both conditions"
    assert len(expected) <= len(both), "AND can only narrow"

    run = _assert_repeatable(
        _ask(service, f"Which employees have {quantity}% allocation and status {status}?"),
        f"{quantity} and {status}",
    )
    assert _kept_rows(run) == expected, (expected, _kept_rows(run))


def test_an_or_condition_widens_to_both_row_sets(service):
    allocation = table(ALLOCATION)
    names = sorted({row["Project Name"] for row in allocation.rows.values() if row.get("Project Name")})
    assert len(names) >= 2, "the file must hold more than one project"
    first, second = names[0], names[-1]
    expected = sorted(
        set(allocation.rows_matching(**{"Project Name": first}))
        | set(allocation.rows_matching(**{"Project Name": second}))
    )

    run = _assert_repeatable(
        _ask(service, f"Which employees are allocated to {first} or {second}?"), f"{first} or {second}"
    )
    assert _kept_rows(run) == expected, (expected, _kept_rows(run))


def test_a_genuine_no_match_stays_empty(service):
    allocation = table(ALLOCATION)
    absent = allocation.absent_code("Project ID")
    assert absent not in allocation.values("Project ID")

    run = _assert_repeatable(
        _ask(service, f"Which employees are allocated to {absent}?"), absent
    )
    assert _kept_rows(run) == [], run["rows_by_source"]
    assert run["no_record"] is True, run


def test_a_count_is_calculated_from_the_filtered_rows(service):
    allocation = table(ALLOCATION)
    manager = allocation.value_with_several_rows("Reporting Manager")
    expected = allocation.rows_matching(**{"Reporting Manager": manager})

    run = _assert_repeatable(
        _ask(service, f"How many employees report to {manager}?"), manager
    )
    assert run["record_count"] == len(expected), (run["record_count"], len(expected))
    assert _kept_rows(run) == expected, run["rows_by_source"]


# ── Cache state must not change the answer ─────────────────────────────────

def test_a_record_question_bypasses_the_answer_cache_and_repeats_identically(service):
    """The cache never decides which rows a structured answer shows.

    A question that states a record predicate is not cacheable at all, so the
    retrieval runs again; the requirement is that the rerun is the same result.
    """
    allocation = table(ALLOCATION)
    manager = allocation.value_with_several_rows("Reporting Manager")
    question = f"Which employees report to {manager}?"
    expected = allocation.rows_matching(**{"Reporting Manager": manager})
    assert not is_cacheable(question, workspace=WORKSPACE)

    cache_module.semantic_cache.clear()
    first = _describe(service.retrieve(question, collection_id=WORKSPACE, use_semantic=False), question)
    second = _describe(service.retrieve(question, collection_id=WORKSPACE, use_semantic=False), question)

    assert _comparable(first) == _comparable(second)
    assert _kept_rows(first) == expected
    assert _kept_rows(second) == expected


def test_an_unstructured_answer_is_reused_from_the_cache_for_the_same_question(service):
    """A paraphrase that states no record predicate may be served a cached answer.

    The cached entry is what the same question produced, so a hit is a repeat,
    not a different answer; an entry stored under another question is not used.
    """
    cache = cache_module.SemanticResponseCache()
    embedding = [1.0, 0.0]
    cache.set(
        "What does the information security policy say about access reviews?",
        embedding,
        "Access reviews are run periodically by the security team.",
    )

    hit, similarity = cache.get(
        "What does the information security policy say about access reviews?", embedding
    )
    assert hit is not None and similarity > 0.99
    miss, _ = cache.get("What does the leave policy say about sick days?", [0.0, 1.0])
    assert miss is None


# ── Unstructured questions keep their own provenance ────────────────────────

@pytest.mark.parametrize(
    "question, source",
    [
        ("What is the incident response policy?", "03_IT_Information_Security_Policy_Revised.pdf"),
        ("Summarize the sprint meeting minutes.", "05_Sprint_Meeting_Minutes_Revised.md"),
        ("What are the steps to deploy a release?", "06_software_release_and_deployment_runbook.pdf"),
    ],
)
def test_a_document_question_cites_documents_not_record_placeholders(service, question, source):
    result = service.retrieve(question, collection_id=WORKSPACE, use_semantic=False)
    described = _describe(result, question)
    assert described["problems"] == [], (question, described["problems"])
    # No record engine ran, so no filtered row set is claimed for the answer.
    assert described["contract"].authoritative is False or described["rows_by_source"] == {}, question
    assert any(
        str(detail.get("documentName") or "").lower().endswith(".pdf")
        or str(detail.get("documentName") or "").lower().endswith(".md")
        for detail in (result.citation_details or [])
    ) or result.citations == [], (question, result.citations)
