"""Citations for an authoritative record table name the records it was built from.

The reported failure: "Which employees report to EMP021?" and "Who reports to
EMP021?" render the same eight allocation rows, but the second wording also
presented sprint meeting minutes and reporting-directory guides as sources.
Those documents share an employee code and the word "reporting" with the rows,
which is a similarity signal, not provenance — and which rows appeared depended
on how the question happened to be phrased.

Expectations here are read out of the fixture rows and the source workbook, never
from a production answer or a row number copied out of a log.
"""

import json
import threading
from collections import Counter

import pytest
from fastapi.testclient import TestClient

import test_allocation_schema_driven as allocation_fixtures
from backend.app import app
from backend.config import settings
from backend.services import entity_grounding, hybrid_search, storage_service
from backend.services.cache_service import BM25CorpusCache
from backend.services.chat_service import extract_authoritative_table
from backend.services.hybrid_search import HybridSearchService
from backend.services.retrieval_models import CROSS_TABLE_RECORD_SET_MARKER, RetrievalResult, RetrievedChunk
from knowledge_base_paths import knowledge_base_file

WORKSPACE = "enterprise"
ALLOCATION_SOURCE = "project_allocation.xlsx"
DIRECTORY_SOURCE = "Employee_Directory.xlsx"
MINUTES_SOURCE = "Sprint_Meeting_Minutes.md"
GUIDE_SOURCE = "organization_reporting_directory_guide.pdf"

REPORTING_MANAGER_COLUMN = allocation_fixtures.ALLOC_HEADERS.index("Reporting Manager")
EMPLOYEE_COLUMN = allocation_fixtures.ALLOC_HEADERS.index("Employee ID")


def _manager_of_several_rows() -> str:
    counts = Counter(str(row[REPORTING_MANAGER_COLUMN]) for row in allocation_fixtures.ALLOC_ROWS)
    return next(row for row, count in counts.most_common() if count > 1)


def _reports_of(manager: str) -> set[str]:
    return {
        str(row[EMPLOYEE_COLUMN]) for row in allocation_fixtures.ALLOC_ROWS
        if str(row[REPORTING_MANAGER_COLUMN]) == manager
    }


def _fixture_rows_of_manager(manager: str) -> set[int]:
    """The sheet row numbers the fixture gives the manager's report rows.

    ``_fixture_records`` numbers the first data row 2, the header row being 1.
    """
    return {
        index + 2 for index, row in enumerate(allocation_fixtures.ALLOC_ROWS)
        if str(row[REPORTING_MANAGER_COLUMN]) == manager
    }


def _document_records(manager: str) -> list[dict]:
    """Prose that talks about the same manager without holding any of the records.

    These are the sources that contaminated the citation list: they are retrieved
    because the question's own words appear in them, not because they answer it.
    """
    return [
        {
            "id": f"{MINUTES_SOURCE}:1",
            "text": (
                f"Sprint meeting minutes: {manager} confirmed the reporting line for the "
                "current sprint and reviewed the open allocation risks with the team."
            ),
            "filename": MINUTES_SOURCE,
            "path": f"knowledge_base/{MINUTES_SOURCE}",
            "metadata": {"doc_type": "text", "source_type": "text", "filename": MINUTES_SOURCE},
        },
        {
            "id": f"{GUIDE_SOURCE}:1",
            "text": (
                f"Reporting directory guide: employees report to {manager} for day to day "
                "escalations; the directory lists each team's reporting manager."
            ),
            "filename": GUIDE_SOURCE,
            "path": f"knowledge_base/{GUIDE_SOURCE}",
            "metadata": {"doc_type": "text", "source_type": "pdf", "filename": GUIDE_SOURCE},
        },
    ]


def _polluted_records() -> list[dict]:
    return allocation_fixtures._fixture_records() + _document_records(_manager_of_several_rows())


def _service(tmp_path) -> HybridSearchService:
    cache = BM25CorpusCache(str(tmp_path / "bm25.json"))
    cache.replace_collection(WORKSPACE, _polluted_records())
    entity_grounding.clear_relational_store_cache()
    return HybridSearchService(cache)


def _empty_service(tmp_path) -> HybridSearchService:
    """A service over a corpus holding no records, for direct narrowing calls."""
    return HybridSearchService(BM25CorpusCache(str(tmp_path / "empty.json")))


def _table_employees(table: str | None) -> set[str]:
    if not table:
        return set()
    lines = [line.strip() for line in table.splitlines() if line.strip().startswith("|")]
    if len(lines) < 3:
        return set()
    headers = [cell.strip() for cell in lines[0].strip("|").split("|")]
    index = headers.index("Employee ID")
    return {line.strip("|").split("|")[index].strip() for line in lines[2:]}


def _row_locators(details: list[dict], filename: str) -> set[int]:
    """Every sheet row the citation metadata for ``filename`` points at."""
    rows: set[int] = set()
    for detail in details:
        if detail.get("documentName") != filename and detail.get("filename") != filename:
            continue
        for value in [detail.get("row_number"), *(detail.get("row_numbers") or [])]:
            if isinstance(value, int):
                rows.add(value)
    return rows


BOTH_PHRASINGS = [
    "Which employees report to {manager}?",
    "Who reports to {manager}?",
    # The two wordings reported as disagreeing: one asks the relationship in
    # reverse, the other states the same relationship as a column's value.
    "Who reports directly to {manager}?",
    "Show every employee whose reporting manager ID is {manager}.",
]


# ── Retrieval: the table's own rows are its only sources ────────────────────

def test_equivalent_phrasings_of_a_roster_cite_the_same_authoritative_source(tmp_path):
    manager = _manager_of_several_rows()
    service = _service(tmp_path)
    results = [
        service.retrieve(template.format(manager=manager), collection_id=WORKSPACE, use_semantic=False)
        for template in BOTH_PHRASINGS
    ]

    for result in results:
        table = extract_authoritative_table(result.context)
        assert _table_employees(table) == _reports_of(manager)
        # The documents that merely discuss the manager are not sources of the table.
        assert MINUTES_SOURCE not in result.citations
        assert GUIDE_SOURCE not in result.citations
        # and the record they describe is, with its rows.
        assert ALLOCATION_SOURCE in result.citations

    assert len({tuple(result.citations) for result in results}) == 1, \
        [result.citations for result in results]
    locators = [_row_locators(result.citation_details, ALLOCATION_SOURCE) for result in results]
    assert locators[0] == locators[1] == _fixture_rows_of_manager(manager)


def test_a_record_table_cites_only_the_sources_its_rows_came_from(tmp_path):
    manager = _manager_of_several_rows()
    result = _service(tmp_path).retrieve(
        f"Who reports to {manager}?", collection_id=WORKSPACE, use_semantic=False
    )
    table_sources = {
        (chunk.filename or "").rsplit("/", 1)[-1]
        for chunk in result.chunks
        if (chunk.metadata or {}).get("doc_type") in hybrid_search.RECORD_ENGINE_DOC_TYPES
    }
    assert set(result.citations) == table_sources
    # Every cited document is a table the record engine read, so each carries a
    # sheet locator rather than a bare filename.
    for detail in result.citation_details:
        assert detail.get("location"), detail
        assert str(detail.get("metadata", {}).get("sheet") or ""), detail


# ── The guards: unstructured answers and named sources keep their citations ──

def test_an_unstructured_answer_keeps_its_document_citations(tmp_path):
    service = _service(tmp_path)
    result = service.retrieve(
        "What did the sprint meeting minutes say about allocation risks?",
        collection_id=WORKSPACE,
        use_semantic=False,
    )
    assert extract_authoritative_table(result.context) is None, result.context
    assert MINUTES_SOURCE in result.citations


def test_a_record_question_that_names_a_document_keeps_that_document(tmp_path):
    manager = _manager_of_several_rows()
    asked = f"Who reports to {manager}? Also cover what {GUIDE_SOURCE} says about it."
    result = _service(tmp_path).retrieve(asked, collection_id=WORKSPACE, use_semantic=False)

    table = extract_authoritative_table(result.context, asked)
    assert _table_employees(table) == _reports_of(manager)
    assert ALLOCATION_SOURCE in result.citations
    assert GUIDE_SOURCE in result.citations
    assert MINUTES_SOURCE not in result.citations


def test_a_join_over_several_tables_keeps_every_joined_source_cited(tmp_path):
    """Narrowing follows provenance, so a multi-source answer stays multi-source."""
    notes = RetrievedChunk(
        id="join:1",
        text=f"{CROSS_TABLE_RECORD_SET_MARKER}:\n| Employee ID |\n|---|\n| EMP501 |\n",
        filename=ALLOCATION_SOURCE,
        path=ALLOCATION_SOURCE,
        metadata={"doc_type": "table_join", "requirement": "structured", "sheet": "Sheet1",
                  "row_numbers": [4]},
    )
    chunks = [
        notes,
        RetrievedChunk(id="r1", text="Employee ID: EMP501", filename=ALLOCATION_SOURCE,
                       path=ALLOCATION_SOURCE,
                       metadata={"doc_type": "table_row", "requirement": "structured",
                                 "sheet": "Sheet1", "row": 4}),
        RetrievedChunk(id="r2", text="Employee ID: EMP501, Employee Name: Ada",
                       filename=DIRECTORY_SOURCE, path=DIRECTORY_SOURCE,
                       metadata={"doc_type": "table_row", "requirement": "structured",
                                 "sheet": "Sheet", "row": 2}),
        RetrievedChunk(id="p1", text="Escalation ladder.", filename=MINUTES_SOURCE,
                       path=MINUTES_SOURCE, metadata={"doc_type": "text"}),
    ]
    service = _empty_service(tmp_path)
    scoped = service._cite_authoritative_table_provenance(
        f"Which employees report to {_manager_of_several_rows()}?",
        RetrievalResult(
            chunks=chunks,
            context="\n".join(chunk.text for chunk in chunks),
            citations=[ALLOCATION_SOURCE, DIRECTORY_SOURCE, MINUTES_SOURCE],
            citation_details=[],
        ),
    )

    assert set(scoped.citations) == {ALLOCATION_SOURCE, DIRECTORY_SOURCE}
    assert MINUTES_SOURCE not in scoped.citations


def test_an_answer_with_no_authoritative_table_is_left_untouched(tmp_path):
    """An unstructured answer keeps citing the documents it was written from."""
    chunks = [
        RetrievedChunk(id="p1", text="Leave accrues monthly.", filename="handbook.pdf",
                       path="handbook.pdf", metadata={"doc_type": "text"}),
    ]
    result = RetrievalResult(
        chunks=chunks, context="Leave accrues monthly.", citations=["handbook.pdf"], citation_details=[],
    )
    assert _empty_service(tmp_path)._cite_authoritative_table_provenance(
        "Explain the reporting culture of the organisation.", result
    ) is result


# ── Routes: normal chat, streaming and workspace all present the same evidence ─

@pytest.fixture()
def route_client(tmp_path, monkeypatch):
    cache_path = str(tmp_path / "bm25_corpus.json")
    cache = BM25CorpusCache(cache_path)
    cache.replace_collection(WORKSPACE, _polluted_records())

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

    from backend.services.security_service import get_current_user
    app.dependency_overrides[get_current_user] = lambda: {
        "id": "citation-tester", "username": "citation-tester", "role": "user"}
    try:
        with TestClient(app) as client:
            yield client
    finally:
        for name, value in previous.items():
            object.__setattr__(settings, name, value)
        app.dependency_overrides.clear()
        hybrid_search.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()


def _workspace_message(client, question: str) -> dict:
    conversation = client.post("/workspace/conversations", json={"workspace": WORKSPACE})
    conversation_id = conversation.json()["id"]
    response = client.post(
        f"/workspace/conversations/{conversation_id}/messages",
        json={"question": question, "workspace": WORKSPACE},
    )
    assert response.status_code == 200
    return response.json()


def _chat_payload(client, question: str, monkeypatch) -> dict:
    monkeypatch.setattr("backend.routers.knowledge_chat.capture_live_evaluation_artifacts",
                        lambda *args, **kwargs: None)
    monkeypatch.setattr("backend.routers.knowledge_chat.schedule_live_evaluation",
                        lambda *args, **kwargs: None)
    response = client.post("/knowledge/chat", json={"question": question})
    assert response.status_code == 200
    return response.json()


def _stream_payload(client, question: str) -> dict:
    response = client.post("/knowledge/chat/stream", json={"question": question})
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    metadata = next(event for event in events if event.get("type") == "metadata")
    done = next(event for event in events if event.get("type") == "done")
    streamed = "".join(event.get("content") or "" for event in events if event.get("type") == "chunk")
    return {
        "answer": streamed,
        "citations": metadata["citations"],
        "citation_details": metadata["citation_details"],
        "done_citations": done.get("citations"),
        "evidence_contract": done.get("evidence_contract"),
    }


def _route_payloads(client, monkeypatch, question: str) -> dict[str, dict]:
    return {
        "chat": _chat_payload(client, question, monkeypatch),
        "stream": _stream_payload(client, question),
        "workspace": _workspace_message(client, question),
    }


def test_every_route_cites_the_same_source_for_both_phrasings(route_client, monkeypatch):
    manager = _manager_of_several_rows()
    expected = _reports_of(manager)
    by_route: dict[str, list] = {}

    for template in BOTH_PHRASINGS:
        payloads = _route_payloads(route_client, monkeypatch, template.format(manager=manager))
        for route, payload in payloads.items():
            rows = _table_employees(extract_authoritative_table(payload["answer"],
                                                                template.format(manager=manager)))
            assert rows == expected, (route, payload["answer"])
            assert ALLOCATION_SOURCE in payload["citations"], route
            assert MINUTES_SOURCE not in payload["citations"], route
            assert GUIDE_SOURCE not in payload["citations"], route
            assert _row_locators(payload["citation_details"], ALLOCATION_SOURCE) == \
                _fixture_rows_of_manager(manager), route
            by_route.setdefault(route, []).append(tuple(payload["citations"]))

    for route, citations in by_route.items():
        assert len(set(citations)) == 1, (route, citations)


def test_the_stream_done_event_agrees_with_the_metadata_event(route_client, monkeypatch):
    manager = _manager_of_several_rows()
    payload = _stream_payload(route_client, f"Who reports to {manager}?")
    assert set(payload["done_citations"]) == set(payload["citations"])


# The part of the contract the retrieval decides. Whether the generated prose
# satisfies a claim is judged per answer, so it is deliberately not compared
# between routes here.
RETRIEVAL_DECIDED_FIELDS = (
    "authoritative",
    "kind",
    "sources",
    "predicates",
    "row_numbers",
    "rows_by_source",
    "marker_sources",
    "displayed_rows",
    "displayed_row_count",
    "record_count",
    "no_record",
    "complete",
)


def test_every_route_reports_one_retrieval_contract(route_client, monkeypatch):
    """One answer's row set is described by one contract, not three derivations.

    Streaming, non-streaming and workspace routes each emit the contract built
    from their retrieval, so the evidence panel and the preview cannot agree with
    one transport and contradict another.
    """
    manager = _manager_of_several_rows()
    question = f"Who reports to {manager}?"
    payloads = _route_payloads(route_client, monkeypatch, question)

    contracts = {route: payload.get("evidence_contract") for route, payload in payloads.items()}
    assert all(contracts.values()), contracts

    expected_rows = sorted(_fixture_rows_of_manager(manager))
    for route, contract in contracts.items():
        assert contract["authoritative"] is True, route
        assert sorted(contract["rows_by_source"][ALLOCATION_SOURCE]) == expected_rows, (
            route,
            contract["rows_by_source"],
        )

    described = {
        route: {field: contract[field] for field in RETRIEVAL_DECIDED_FIELDS}
        for route, contract in contracts.items()
    }
    assert len({json.dumps(value, sort_keys=True) for value in described.values()}) == 1, described


# ── The reported case, against the real knowledge base ──────────────────────

def _source_rows():
    from openpyxl import load_workbook

    worksheet = load_workbook(knowledge_base_file(ALLOCATION_SOURCE), read_only=True, data_only=True).active
    rows = list(worksheet.iter_rows(values_only=True))
    headers = [str(value).strip() for value in rows[0]]
    return headers, list(zip(range(2, len(rows) + 1), rows[1:]))


def test_the_reported_phrasings_cite_the_allocation_rows_they_render():
    headers, source = _source_rows()
    manager_column = headers.index("Reporting Manager")
    employee_column = headers.index("Employee ID")
    manager = "EMP021"
    expected_employees = {
        str(row[employee_column]).strip() for _, row in source
        if str(row[manager_column]).strip() == manager
    }
    expected_rows = {
        number for number, row in source
        if str(row[manager_column]).strip() == manager
    }
    # The reported symptom was a roster of eight rows, so the fixture data that
    # the citation must point at is eight rows wide.
    assert len(expected_employees) == 8 == len(expected_rows)

    service = HybridSearchService(BM25CorpusCache())
    entity_grounding.clear_relational_store_cache()
    results = [
        service.retrieve(template.format(manager=manager), collection_id=WORKSPACE, use_semantic=False)
        for template in BOTH_PHRASINGS
    ]

    from backend.services.evidence_filter import filter_by_grounding

    for template, result in zip(BOTH_PHRASINGS, results):
        question = template.format(manager=manager)
        table = extract_authoritative_table(result.context, question)
        assert _table_employees(table) == expected_employees
        verified = filter_by_grounding(result, table, query=question)
        assert set(verified.citations) == {ALLOCATION_SOURCE}, verified.citations
        assert _row_locators(verified.citation_details, ALLOCATION_SOURCE) == expected_rows
        # Row locators point at the rows that state this manager, no more.
        for detail in verified.citation_details:
            for row in [detail.get("row_number"), *(detail.get("row_numbers") or [])]:
                if isinstance(row, int):
                    assert str(source[row - 2][1][manager_column]).strip() == manager

    assert tuple(results[0].citations) == tuple(results[1].citations)
    assert results[0].citation_details == results[1].citation_details
