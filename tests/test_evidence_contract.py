"""The evidence contract: one statement of what the retrieved records permit.

The failure this closes is the family of cases where the same record set was
described differently depending on the path that answered it — citations that
named documents which contributed nothing, a filtered question answered from the
unfiltered table, a streamed turn carrying locators the non-streamed turn did
not, and a row count checked against row numbers from two different sheets.

Expectations are derived from the fixture rows themselves. No employee ID,
column, filename, row number or question string from a production answer is
used as a constant, and no model decides what the correct result is.
"""

import copy
from collections import Counter
from types import SimpleNamespace

import test_allocation_schema_driven as fx
from backend.services import entity_grounding
from backend.services.cache_service import BM25CorpusCache
from backend.services.evidence_contract import (
    ANSWER_COUNT_MISMATCH,
    ANSWERED_WITHOUT_RECORDS,
    ANSWER_ROW_MISMATCH,
    FOREIGN_CITATION,
    MISSING_ROW_LOCATOR,
    NO_CONTRIBUTING_SOURCE,
    UNEXECUTED_PREDICATE,
    build_contract,
    validate_answer,
    validate_retrieval,
)
from backend.services.hybrid_search import HybridSearchService
from backend.services.retrieval_models import APPLIED_PREDICATES_KEY, RetrievedChunk

WORKSPACE = "enterprise"
ALLOCATION_SOURCE = "project_allocation.xlsx"
DIRECTORY_SOURCE = "Employee_Directory.xlsx"
NOTES_SOURCE = "platform_team_notes.md"

ALLOC_HEADERS = fx.ALLOC_HEADERS
ALLOC_ROWS = fx.ALLOC_ROWS

MANAGER_COLUMN = ALLOC_HEADERS.index("Reporting Manager")
EMPLOYEE_COLUMN = ALLOC_HEADERS.index("Employee ID")
STATUS_COLUMN = ALLOC_HEADERS.index("Status")
ALLOCATION_COLUMN = ALLOC_HEADERS.index("Allocation (%)")


def _manager_of_several_rows() -> str:
    counts = Counter(str(row[MANAGER_COLUMN]) for row in ALLOC_ROWS)
    return next(row for row, count in counts.most_common() if count > 1)


def _rows_of(predicate_column: int, value: str) -> list[int]:
    """The sheet rows the fixture gives the records holding ``value``."""
    return [
        index + 2 for index, row in enumerate(ALLOC_ROWS)
        if str(row[predicate_column]) == value
    ]


def _a_shared_quantity() -> str:
    """An allocation the fixture records more than once, so a count means something."""
    counts = Counter(str(row[ALLOCATION_COLUMN]) for row in ALLOC_ROWS)
    return next(value for value, count in counts.most_common() if count > 1)


def _fixture_table(rows: list[list]) -> str:
    lines = ["| " + " | ".join(ALLOC_HEADERS) + " |", "|" + "---|" * len(ALLOC_HEADERS)]
    lines += ["| " + " | ".join(str(value) for value in row) + " |" for row in rows]
    return "\n".join(lines)


def _absent_quantity() -> str:
    """A quantity of the allocation column that no fixture row records.

    Derived from the column's own values, so the test still states a value the
    table cannot match if the fixture changes.
    """
    recorded = {str(row[ALLOCATION_COLUMN]) for row in ALLOC_ROWS}
    candidate = max(int(float(value)) for value in recorded) + 1
    while str(candidate) in recorded:
        candidate += 1
    return str(candidate)


def _absent_status() -> str:
    recorded = {str(row[STATUS_COLUMN]) for row in ALLOC_ROWS}
    return next(word for word in ("Archived", "Cancelled", "Paused") if word not in recorded)


def _prose_records() -> list[dict]:
    return [
        {
            "id": f"{NOTES_SOURCE}:1",
            "text": "Platform team notes: the team reviewed open allocation risks and "
                    "confirmed the escalation path for release blockers.",
            "filename": NOTES_SOURCE,
            "path": NOTES_SOURCE,
            "metadata": {"doc_type": "text", "source_type": "text", "filename": NOTES_SOURCE},
        }
    ]


def _service(tmp_path, records=None) -> HybridSearchService:
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    cache.replace_collection(WORKSPACE, records or (fx._fixture_records() + _prose_records()))
    entity_grounding.clear_relational_store_cache()
    return HybridSearchService(cache)


def _contract(service: HybridSearchService, question: str):
    result = service.retrieve(question, collection_id=WORKSPACE, use_semantic=False)
    contract = build_contract(question, result)
    validate_retrieval(contract, result)
    validate_answer(contract, result.context, citations=result.citations)
    return result, contract


# ── One result, one description, whichever way it is asked ─────────────────

def test_equivalent_phrasings_build_the_same_contract(tmp_path):
    manager = _manager_of_several_rows()
    service = _service(tmp_path)
    payloads = [
        _contract(service, question)[1].to_payload()
        for question in (
            f"Which employees report to {manager}?",
            f"Who reports to {manager}?",
            f"List the employees whose reporting manager is {manager}.",
        )
    ]
    for payload in payloads:
        assert payload["authoritative"] is True
        assert payload["sources"] == [ALLOCATION_SOURCE]
        assert payload["problems"] == []
        assert payload["record_count"] == len(_rows_of(MANAGER_COLUMN, manager))
    # Every field but the question the payload echoes is identical: the evidence
    # description cannot depend on how the same records were asked for.
    without_question = [{k: v for k, v in payload.items() if k != "question"} for payload in payloads]
    assert without_question[0] == without_question[1] == without_question[2], payloads


def test_the_contract_records_the_predicate_and_the_rows_it_kept(tmp_path):
    manager = _manager_of_several_rows()
    _, contract = _contract(_service(tmp_path), f"Who reports to {manager}?")

    assert len(contract.predicates) == 1, contract.predicates
    predicate = contract.predicates[0]
    assert predicate["column"] == "Reporting Manager"
    assert predicate["operator"] == "="
    assert predicate["value"].upper() == manager
    assert predicate["row_numbers"] == _rows_of(MANAGER_COLUMN, manager)
    assert contract.rows_by_source == {ALLOCATION_SOURCE: _rows_of(MANAGER_COLUMN, manager)}


def test_an_identifier_lookup_records_the_equality_that_keyed_it(tmp_path):
    code = str(ALLOC_ROWS[0][EMPLOYEE_COLUMN])
    _, contract = _contract(_service(tmp_path), f"Who is the manager of {code}?")

    keyed = [
        predicate for predicate in contract.predicates
        if predicate["operator"] == "=" and predicate["value"].upper() == code
    ]
    assert keyed, contract.predicates
    assert all(predicate["row_numbers"] for predicate in keyed), keyed


def test_a_related_record_does_not_enlarge_the_rows_the_answer_may_show(tmp_path):
    """Row numbers are only meaningful inside the sheet that holds them.

    A lookup that verifies a second table renders one record from each; holding
    the answer to the union of both sheets' row numbers would report a mismatch
    the evidence does not contain.
    """
    code = str(ALLOC_ROWS[0][EMPLOYEE_COLUMN])
    _, contract = _contract(_service(tmp_path), f"Who is the manager of {code}?")

    if len(contract.marker_sources) > 1:
        assert contract.displayed_row_count == sum(
            len(contract.rows_by_source.get(source, [])) for source in contract.marker_sources
        )
        assert contract.displayed_row_count != len(contract.row_numbers)
    assert not any(ANSWER_ROW_MISMATCH in problem for problem in contract.problems), contract.problems


# ── The checks that keep an answer inside its evidence ─────────────────────

def test_a_citation_that_did_not_contribute_is_reported(tmp_path):
    manager = _manager_of_several_rows()
    question = f"Who reports to {manager}?"
    result, contract = _contract(_service(tmp_path), question)

    # A clean result credits exactly its contributing sources and says nothing.
    assert set(result.citations) == set(contract.sources)
    assert contract.problems == []

    table = _fixture_table([
        row for row in ALLOC_ROWS if str(row[MANAGER_COLUMN]) == manager
    ])
    credited = validate_answer(contract, table, citations=[*result.citations, NOTES_SOURCE])
    assert any(FOREIGN_CITATION in problem for problem in credited.problems), credited.problems
    # The check reports the foreign source; it never deletes the valid citation.
    assert ALLOCATION_SOURCE in result.citations


def test_missing_row_locators_are_reported(tmp_path):
    manager = _manager_of_several_rows()
    question = f"Who reports to {manager}?"
    result, contract = _contract(_service(tmp_path), question)
    assert contract.problems == []

    stripped = copy.deepcopy(result)
    for detail in stripped.citation_details:
        detail["row_numbers"] = []
        detail["row_number"] = None
    checked = validate_retrieval(build_contract(question, stripped), stripped)
    assert MISSING_ROW_LOCATOR in " ".join(checked.problems), checked.problems


def test_a_stated_count_must_equal_the_filtered_rows(tmp_path):
    manager = _manager_of_several_rows()
    question = f"How many employees report to {manager}?"
    service = _service(tmp_path)
    _, contract = _contract(service, question)
    matching = len(_rows_of(MANAGER_COLUMN, manager))
    assert contract.record_count == matching

    wrong = validate_answer(contract, f"The count is {matching + 1}.")
    assert any(ANSWER_COUNT_MISMATCH in problem for problem in wrong.problems), wrong.problems

    fresh = build_contract(
        question, service.retrieve(question, collection_id=WORKSPACE, use_semantic=False)
    )
    right = validate_answer(fresh, f"The count is {matching}.")
    assert not any(ANSWER_COUNT_MISMATCH in problem for problem in right.problems), right.problems


def test_a_count_is_the_filtered_rows_not_every_record_a_join_touched():
    """A second table's record is a field of the answer, not another answer.

    An enrichment lookup keyed on a column the directory repeats reads more rows
    than the filtered set has records, and one workbook's row 6 is a different
    record from another's row 6. Counting the union of both sheets' row numbers
    would state a total the filtered rows do not hold.
    """
    filtered_rows = _rows_of(ALLOCATION_COLUMN, _a_shared_quantity())
    # Rows the directory holds for keys the filtered set also names: the same
    # records again, plus one more because that key is repeated in the directory.
    enriched_rows = sorted({*[row + 1 for row in filtered_rows], max(filtered_rows) + 2})
    chunks = [
        RetrievedChunk(
            id="row:filtered",
            text="",
            filename=ALLOCATION_SOURCE,
            path=ALLOCATION_SOURCE,
            metadata={
                "doc_type": "table_row",
                "requirement": "structured",
                "structured_id": "sid:allocation",
                "row_numbers": filtered_rows,
                APPLIED_PREDICATES_KEY: [
                    {
                        "column": ALLOC_HEADERS[ALLOCATION_COLUMN],
                        "operator": "=",
                        "value": _a_shared_quantity(),
                        "structured_id": "sid:allocation",
                        "source": ALLOCATION_SOURCE,
                        "row_numbers": filtered_rows,
                    }
                ],
            },
        ),
        RetrievedChunk(
            id="row:enriched",
            text="",
            filename=DIRECTORY_SOURCE,
            path=DIRECTORY_SOURCE,
            metadata={
                "doc_type": "table_row",
                "requirement": "structured",
                "structured_id": "sid:directory",
                "row_numbers": enriched_rows,
            },
        ),
    ]
    contract = build_contract(
        f"How many employees have exactly {_a_shared_quantity()}% allocation?",
        SimpleNamespace(chunks=chunks, context="", citations=[], citation_details=[]),
    )

    assert contract.rows_by_source == {
        ALLOCATION_SOURCE: filtered_rows,
        DIRECTORY_SOURCE: enriched_rows,
    }
    assert contract.record_count == len(filtered_rows), contract.record_count
    # The row set the answer may render still describes both tables it read.
    assert contract.row_numbers == sorted(set(filtered_rows) | set(enriched_rows))


def test_a_planned_predicate_that_was_not_executed_is_reported(tmp_path):
    manager = _manager_of_several_rows()
    question = f"Who reports to {manager}?"
    result, _ = _contract(_service(tmp_path), question)
    contract = build_contract(question, result)

    planned = [{"column": ALLOC_HEADERS[STATUS_COLUMN], "operator": "=", "value": _absent_status()}]
    checked = validate_retrieval(contract, result, planned_predicates=planned)
    assert any(UNEXECUTED_PREDICATE in problem for problem in checked.problems), checked.problems


def test_a_source_the_engine_never_read_cannot_be_claimed(tmp_path):
    manager = _manager_of_several_rows()
    question = f"Who reports to {manager}?"
    result, _ = _contract(_service(tmp_path), question)
    contract = build_contract(question, result)
    contract.sources.append("Unindexed_Workbook.xlsx")

    checked = validate_retrieval(contract, result)
    assert any(NO_CONTRIBUTING_SOURCE in problem for problem in checked.problems), checked.problems


# ── Empty results stay empty, and a state note is not a source ─────────────

def test_a_stated_quantity_the_table_cannot_match_filters_to_empty(tmp_path):
    """No silent unfiltered fallback.

    A quantity the question states as a measurement must be executed even when
    no cell holds it: binding nothing would render every record as a match.
    """
    absent = _absent_quantity()
    question = f"Which employees have exactly {absent}% allocation?"
    service = _service(tmp_path)
    result, contract = _contract(service, question)

    assert contract.authoritative is True
    assert contract.no_record is True
    assert contract.kind == "no_record"
    assert contract.row_numbers == []
    assert contract.problems == []
    assert any(
        predicate["value"] == absent and predicate["row_numbers"] == []
        for predicate in contract.predicates
    ), contract.predicates

    checked = validate_answer(contract, _fixture_table(ALLOC_ROWS), citations=result.citations)
    assert any(ANSWERED_WITHOUT_RECORDS in problem for problem in checked.problems), checked.problems

    # The same quantity, recorded by the table, still returns its rows.
    recorded = str(ALLOC_ROWS[0][ALLOCATION_COLUMN])
    _, other = _contract(service, f"Which employees have exactly {recorded}% allocation?")
    assert other.no_record is False
    assert other.row_numbers


def test_a_record_question_over_a_prose_corpus_cites_no_placeholder(tmp_path):
    """A note about the engine's own state names no document."""
    manager = _manager_of_several_rows()
    result, contract = _contract(
        _service(tmp_path, records=_prose_records()), f"Who reports to {manager}?"
    )

    assert "Unknown" not in result.citations
    assert contract.authoritative is False
    assert contract.problems == []


def test_an_unstructured_answer_is_left_alone(tmp_path):
    result, contract = _contract(
        _service(tmp_path), "What do the platform team notes say about release blockers?"
    )
    assert contract.authoritative is False
    assert contract.problems == []
    assert contract.claim_map == []
    assert NOTES_SOURCE in result.citations
    assert result.citation_details, "document evidence keeps its citations"


# ── One payload for every transport ────────────────────────────────────────

def test_the_payload_is_deterministic_for_the_same_evidence(tmp_path):
    manager = _manager_of_several_rows()
    question = f"Who reports to {manager}?"
    service = _service(tmp_path)
    first = build_contract(
        question, service.retrieve(question, collection_id=WORKSPACE, use_semantic=False)
    )
    second = build_contract(
        question, service.retrieve(question, collection_id=WORKSPACE, use_semantic=False)
    )

    assert first.to_payload() == second.to_payload()
    payload = first.to_payload()
    for key in (
        "question", "authoritative", "kind", "sources", "predicates", "row_numbers",
        "rows_by_source", "marker_sources", "record_count", "no_record", "complete",
        "claim_map", "problems",
    ):
        assert key in payload, payload.keys()
