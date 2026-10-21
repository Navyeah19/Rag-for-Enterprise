"""Regressions for answering questions about a named source file in the KB.

Guards the failure this suite was written for: a question that names a Python
file ("Explain the code in ``router.py``", "What does ``/send`` do in
``router.py``?") was refused even though the file was indexed. Each test pins one
link of the chain that had to work — ingestion keeping structure and line
numbers, retrieval resolving the name against the indexed corpus, whole-file
coverage staying in source order, and citation and refusal behaviour reporting
the file that was actually read.

External services are mocked: the keyword path is exercised directly, and the
vector path through a stand-in for Pinecone.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.config import settings
from backend.services.cache_service import BM25CorpusCache
from backend.services.chat_service import generate_answer, missing_source_answer
from backend.services.chunking import chunk_documents
from backend.services.code_loader import load_code_file
from backend.services.evidence_filter import filter_by_relevance
from backend.services.hybrid_search import HybridSearchService
from backend.services.query_intent import answer_shape_directive
from backend.services.storage_service import ConversationStore

ROUTER_NAME = "message_router.py"

# A FastAPI router in the shape the reported queries name: module-level imports
# and setup, request models, then decorated endpoints. Line numbers are derived
# from this text at assertion time so a fixture edit cannot silently falsify a
# cited range.
ROUTER_SOURCE = '''from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.services.mail_service import send_mail
from backend.services.security_service import get_current_user

router = APIRouter(prefix="/mail", tags=["Mail"])


class SendRequest(BaseModel):
    to: str
    subject: str
    body: str


class DraftRequest(BaseModel):
    prompt: str
    tone: str = "neutral"


class ScheduleRequest(BaseModel):
    to: str
    subject: str
    send_at: str


@router.post("/send")
def send_message(request: SendRequest, user: dict = Depends(get_current_user)):
    try:
        return send_mail(
            to=request.to,
            subject=request.subject,
            body=request.body,
        )
    except ValueError as error:
        raise HTTPException(status_code=500, detail=str(error))


@router.post("/draft")
def draft_message(request: DraftRequest, user: dict = Depends(get_current_user)):
    """Compose a draft from a prompt without sending it."""
    return {"draft": f"{request.tone}: {request.prompt}"}


@router.post("/schedule")
def schedule_message(request: ScheduleRequest, user: dict = Depends(get_current_user)):
    return {"scheduled_for": request.send_at}


@router.get("/queue")
def list_queue(user: dict = Depends(get_current_user)):
    return {"queued": []}


@router.post("/retry")
def retry_failed(message_id: str, user: dict = Depends(get_current_user)):
    return {"retried": message_id}


@router.get("/template")
def default_template(user: dict = Depends(get_current_user)):
    return {"template": "blank"}


@router.get("/log")
def list_mail_log(user: dict = Depends(get_current_user)):
    return {"entries": []}
'''

NEIGHBOUR_NAME = "mail_service.py"
NEIGHBOUR_SOURCE = '''import smtplib


def send_mail(to, subject, body):
    """Talks to the SMTP host and returns a delivery id."""
    with smtplib.SMTP("localhost", 1025) as client:
        client.sendmail("bot@example.com", [to], f"Subject: {subject}\\n\\n{body}")
    return {"delivered": True}


def smtp_diagnostics():
    return {"host": "localhost"}
'''

# Same stem as the router, different file: the exact-match rule must prefer the
# named file over this one.
LOOKALIKE_NAME = "message_router_legacy.py"
LOOKALIKE_SOURCE = '''from fastapi import APIRouter

legacy_router = APIRouter(prefix="/legacy")


@router.post("/send")
def legacy_send(payload: dict):
    """An older copy of the send endpoint kept for reference."""
    return {"legacy": True}
'''

UNRELATED_NAME = "office_notes.txt"
UNRELATED_SOURCE = (
    "Office closure notice. The building closes at 18:00 on Friday and the "
    "mail room is unavailable during the shutdown window.\n"
)

WHOLE_FILE_QUERY = (
    f"Explain the code in {ROUTER_NAME} step by step. Describe the purpose of each "
    "function and endpoint, explain the request models, identify the imported services "
    f"and dependencies, and trace how a request is processed. Use only {ROUTER_NAME} as "
    "the source and include relevant line numbers."
)
NARROW_QUERY = f"What does /draft do in {ROUTER_NAME}?"
ABSENT_QUERY = "Explain the code in admit_router.py."

SOURCE_LINES = ROUTER_SOURCE.splitlines()


class _RankedReranker:
    """Scores every candidate the same, so retrieval order stays fixture-driven."""

    def predict(self, pairs):
        return [0.9 for _ in pairs]


def _write(name: str, content: str, root):
    path = root / name
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture
def kb(tmp_path):
    """One indexed router, a same-stem lookalike, a service and an unrelated note."""
    root = tmp_path / "knowledge_base"
    root.mkdir()
    store = ConversationStore(str(tmp_path / "registry.db"))
    search = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    search._reranker = lambda: _RankedReranker()

    chunks = []
    for name, content in (
        (ROUTER_NAME, ROUTER_SOURCE),
        (NEIGHBOUR_NAME, NEIGHBOUR_SOURCE),
        (LOOKALIKE_NAME, LOOKALIKE_SOURCE),
        (UNRELATED_NAME, UNRELATED_SOURCE),
    ):
        path = _write(name, content, root)
        document = load_code_file(path, root)
        chunks.extend(chunk_documents([document]))
    for chunk in chunks:
        chunk["embedding"] = [0.01 * (index % 7) for index in range(settings.embedding_dimensions)]
    search.index_chunks("enterprise", chunks)

    return SimpleNamespace(
        root=root,
        search=search,
        store=store,
        chunks=chunks,
        router_chunks=[chunk for chunk in chunks if chunk["filename"] == ROUTER_NAME],
        retrieve=lambda query, **kwargs: search.retrieve(
            query, "enterprise", use_semantic=kwargs.pop("use_semantic", False), **kwargs
        ),
    )


def _routed_source(start: int, end: int) -> str:
    return "\n".join(SOURCE_LINES[start - 1:end])


# ── Requirement 4: the named file is resolved against the indexed corpus ──────

def test_whole_file_question_retrieves_the_named_file_and_nothing_else(kb):
    result = kb.retrieve(WHOLE_FILE_QUERY)

    assert result.chunks, "a whole-file question about an indexed file must retrieve it"
    assert {chunk.filename for chunk in result.chunks} == {ROUTER_NAME}
    assert result.exact_source_file_evidence is True
    assert set(result.citations) == {ROUTER_NAME}


def _generic_refusal(kb) -> str:
    """What the system says when no source at all matches: the baseline a named
    file must be reported differently from."""
    return missing_source_answer("What is the standing lunch subsidy policy?", "enterprise")


def test_absent_named_file_retrieves_no_evidence_and_says_which_one(kb, monkeypatch):
    monkeypatch.setattr("backend.services.hybrid_search.hybrid_search_service", kb.search)
    result = kb.retrieve(ABSENT_QUERY)

    assert result.chunks == []
    assert result.context == ""

    refusal = missing_source_answer(ABSENT_QUERY, "enterprise")
    assert "admit_router.py" in refusal
    assert refusal != _generic_refusal(kb), (
        "a file named by the question is reported by name, not with the generic refusal"
    )


def test_similarly_named_file_is_never_substituted(kb):
    result = kb.retrieve(WHOLE_FILE_QUERY)

    texts = "\n".join(chunk.text for chunk in result.chunks)
    assert all(chunk.filename == ROUTER_NAME for chunk in result.chunks)
    assert "legacy" not in texts
    assert NEIGHBOUR_NAME not in texts


def test_one_file_restriction_keeps_unrelated_documents_out(kb):
    result = kb.retrieve(WHOLE_FILE_QUERY)

    assert "mail room" not in result.context
    assert "Office closure notice" not in result.context
    assert UNRELATED_NAME not in result.context


# ── Requirement 3 and 5: coverage, source order, traceable line ranges ────────

def test_whole_file_coverage_spans_the_file_in_source_order(kb):
    result = kb.retrieve(WHOLE_FILE_QUERY)

    ranges = [(chunk.metadata["line_start"], chunk.metadata["line_end"]) for chunk in result.chunks]
    assert ranges == sorted(ranges), "chunks must be handed over in original line order"
    assert ranges[0][0] == 1, "the module header carries the file's imports and setup"
    assert ranges[-1][1] == len(SOURCE_LINES), "coverage must reach the last line of the file"
    uncovered = [
        line_number
        for line_number in range(1, len(SOURCE_LINES) + 1)
        if not any(start <= line_number <= end for start, end in ranges)
    ]
    assert not [line for line in uncovered if SOURCE_LINES[line - 1].strip()], (
        f"non-blank lines are in no chunk: {uncovered}"
    )


def test_every_chunk_text_matches_the_lines_it_cites(kb):
    result = kb.retrieve(WHOLE_FILE_QUERY)

    for chunk in result.chunks:
        start, end = chunk.metadata["line_start"], chunk.metadata["line_end"]
        cited = _routed_source(start, end)
        assert chunk.text in cited, (
            f"chunk cites lines {start}-{end} but its text is not on those lines"
        )


def test_route_decorators_and_request_models_are_retrievable_evidence(kb):
    result = kb.retrieve(WHOLE_FILE_QUERY)

    text = "\n".join(chunk.text for chunk in result.chunks)
    assert '@router.post("/send")' in text
    assert '@router.get("/log")' in text
    assert "class SendRequest(BaseModel):" in text
    assert "router = APIRouter(prefix=" in text


# ── Requirement 4 and 5: a narrow question stays narrow ───────────────────────

def test_narrow_endpoint_question_returns_the_route_that_declares_it(kb):
    result = kb.retrieve(NARROW_QUERY)

    assert result.chunks
    assert all(chunk.filename == ROUTER_NAME for chunk in result.chunks)
    defining = [chunk for chunk in result.chunks if '@router.post("/draft")' in chunk.text]
    assert defining, "the endpoint's own chunk must be in the evidence"
    assert defining[0].metadata["function_name"] == "draft_message"
    assert len(result.chunks) < len(kb.router_chunks), (
        "one endpoint must not pull the whole file into context"
    )


# ── Requirement 4: both retrieval modes reach the code evidence ───────────────

def test_keyword_only_retrieval_returns_code_evidence(kb):
    result = kb.retrieve(f"What does draft_message do in {ROUTER_NAME}?", use_semantic=False)

    assert result.chunks
    assert any("def draft_message" in chunk.text for chunk in result.chunks)


def test_semantic_retrieval_returns_code_evidence(kb, monkeypatch):
    matches = [
        SimpleNamespace(
            id=chunk["id"],
            score=0.86 - index / 100,
            metadata=dict(
                chunk["metadata"],
                text=chunk["text"],
                id=chunk["id"],
                filename=chunk["filename"],
                path=chunk["path"],
            ),
        )
        for index, chunk in enumerate(kb.router_chunks, start=1)
    ]
    monkeypatch.setattr("backend.services.hybrid_search.search_chunks", lambda *a, **k: matches)

    result = kb.search.retrieve(
        NARROW_QUERY,
        "enterprise",
        use_semantic=True,
        query_embedding=[0.02] * settings.embedding_dimensions,
    )

    assert result.chunks
    assert all(chunk.filename == ROUTER_NAME for chunk in result.chunks)
    assert any(chunk.semantic_rank for chunk in result.chunks), (
        "the vector path must contribute the code evidence, not only the lexical one"
    )
    assert any('@router.post("/draft")' in chunk.text for chunk in result.chunks)


def test_vectors_from_an_older_indexing_generation_are_not_cited(kb, monkeypatch):
    """A rebuild replaces a file's chunks, but vectors the previous chunking wrote
    can outlive the corpus records that describe them. They carry the same
    filename with line ranges the file no longer has, so citing one would point
    the reader at source that isn't there."""
    stale = [
        SimpleNamespace(
            id=f"stale-{index}",
            score=0.9 - index / 100,
            metadata=dict(
                chunk["metadata"],
                text=chunk["text"],
                id=f"stale-{index}",
                filename=chunk["filename"],
                path=chunk["path"],
                line_start=(chunk["metadata"].get("line_start") or 0) + 1,
                line_end=(chunk["metadata"].get("line_end") or 0) + 1,
            ),
        )
        for index, chunk in enumerate(kb.router_chunks, start=1)
    ]
    monkeypatch.setattr("backend.services.hybrid_search.search_chunks", lambda *a, **k: stale)

    result = kb.search.retrieve(
        NARROW_QUERY,
        "enterprise",
        use_semantic=True,
        query_embedding=[0.02] * settings.embedding_dimensions,
    )

    assert result.chunks, "the file's own current chunks still answer the question"
    assert all(chunk.id not in {s.id for s in stale} for chunk in result.chunks)
    assert all(
        (chunk.metadata or {}).get("line_start") is None
        or (chunk.metadata or {}).get("line_end") <= len(SOURCE_LINES)
        for chunk in result.chunks
    )
    for detail in result.citation_details:
        start, end = (int(value) for value in detail["location"].replace("Lines ", "").split("-"))
        assert 1 <= start <= end <= len(SOURCE_LINES)


# ── Requirement 6: citations, filtering and generation honour code evidence ───

def test_citation_locations_are_the_cited_source_lines(kb):
    result = kb.retrieve(WHOLE_FILE_QUERY)

    assert result.citation_details
    for detail in result.citation_details:
        assert detail["filename"] == ROUTER_NAME
        start, end = (int(value) for value in detail["location"].replace("Lines ", "").split("-"))
        assert 1 <= start <= end <= len(SOURCE_LINES)
        assert SOURCE_LINES[start - 1].strip() or SOURCE_LINES[end - 1].strip()


def test_relative_paths_are_used_in_citations_not_host_paths(kb):
    result = kb.retrieve(WHOLE_FILE_QUERY)

    for detail in result.citation_details:
        assert "Temp" not in detail["path"]
        assert str(kb.root) not in detail["path"]


def test_exact_source_file_evidence_survives_the_relevance_floor(kb):
    result = kb.retrieve(WHOLE_FILE_QUERY)
    for chunk in result.chunks:
        chunk.rerank_score = -5.0
        chunk.semantic_score = None

    filtered = filter_by_relevance(result)

    assert len(filtered.chunks) == len(result.chunks), (
        "chunks already matched by exact file name must not be vetted away"
    )


def test_generation_keeps_code_evidence_and_states_the_directive(kb, monkeypatch):
    monkeypatch.setattr("backend.services.hybrid_search.hybrid_search_service", kb.search)
    captured: dict[str, str] = {}

    def _fake_generate(prompt: str) -> str:
        captured["prompt"] = prompt
        return "explained from source"

    monkeypatch.setattr("backend.services.chat_service.generate_text", _fake_generate)
    result = kb.retrieve(WHOLE_FILE_QUERY)

    answer = generate_answer(WHOLE_FILE_QUERY, result.context)

    assert answer == "explained from source"
    assert answer != _generic_refusal(kb), "valid code evidence must not be refused"
    assert ROUTER_NAME in captured["prompt"]

    directive = answer_shape_directive(WHOLE_FILE_QUERY)
    assert "decorator" in directive, "endpoint paths must be read from the route decorator"
    assert "line range" in directive or "line ranges" in directive


def test_narrow_question_still_receives_the_module_header(kb):
    result = kb.retrieve(NARROW_QUERY)

    text = "\n".join(chunk.text for chunk in result.chunks)
    assert "from backend.services.mail_service import send_mail" in text
    assert any(chunk.metadata["code_section"] == "module" for chunk in result.chunks)


def test_whole_file_context_budget_reports_omitted_sections(kb):
    original = settings.code_file_context_max_chunks
    object.__setattr__(settings, "code_file_context_max_chunks", 3)
    try:
        result = kb.retrieve(WHOLE_FILE_QUERY)
    finally:
        object.__setattr__(settings, "code_file_context_max_chunks", original)

    assert len(result.chunks) <= 3
    assert "RETRIEVAL COVERAGE NOTE" in result.context
    assert "not retrieved" in result.context
