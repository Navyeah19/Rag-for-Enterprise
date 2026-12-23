"""An answer the model ran out of output budget for must not look finished.

Ollama says why decoding stopped in ``done_reason``: "length" means the token
budget ended the answer, not that the answer ended. Covered here: the provider
records that, the chat service continues the answer without discarding the
partial text, the agent path reports it and refuses to cache it, and the
endpoint the UI posts to carries the warning into the persisted conversation.
"""

import threading
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.services import storage_service
from backend.services.agent_service import run_agentic_rag
from backend.services.chat_service import (
    INCOMPLETE_ANSWER_NOTICE,
    _MAX_CONTINUATIONS,
    complete_truncated_answer,
    generate_answer,
)
from backend.services.providers import ollama
from backend.services.providers.base import (
    output_budget_exhausted,
    record_output_budget_exhausted,
)
from backend.services.retrieval_models import RetrievalResult, RetrievedChunk
from backend.services.security_service import get_current_user


class _CannedClient:
    """Stands in for the Ollama HTTP client, replaying one body per request."""

    is_closed = False

    def __init__(self, responses):
        self._responses = list(responses)
        self.prompts = []

    def post(self, url, json=None):
        self.prompts.append(json["prompt"])
        return httpx.Response(200, json=self._responses.pop(0))

    def close(self):
        pass


def _provider(*bodies):
    return ollama.OllamaLLMProvider(client=_CannedClient(bodies))


@pytest.fixture(autouse=True)
def _isolated_output_budget_flag():
    """Hand the truncation signal back as this module found it.

    It is per-request state the provider writes on every generation, so a test
    that sets it must leave it cleared — otherwise the next module's chat call
    reads it as its own cut-off answer and continues generating.
    """
    record_output_budget_exhausted(False)
    yield
    record_output_budget_exhausted(False)


def test_ollama_records_an_answer_cut_off_at_the_output_budget():
    record_output_budget_exhausted(False)
    provider = _provider({"response": "The allocation records list Employee", "done_reason": "length"})
    assert provider.generate_text("prompt") == "The allocation records list Employee"
    assert output_budget_exhausted() is True


def test_ollama_records_a_finished_answer_as_complete():
    # The flag travels with the latest generation, so a previous truncated
    # request in the same worker thread must not brand the next answer partial.
    record_output_budget_exhausted(True)
    provider = _provider({"response": "All 17 records are listed above.", "done_reason": "stop"})
    provider.generate_text("prompt")
    assert output_budget_exhausted() is False


def test_truncated_answer_is_continued_from_exactly_where_it_stopped(monkeypatch):
    calls = []

    def fake_generate_text(prompt):
        calls.append(prompt)
        # The provider owns this signal: the pass that produced the text above
        # was cut off, this continuation is allowed to finish.
        record_output_budget_exhausted(False)
        return "| EMP022 | Analyst |\nAll 17 assignment records are listed."

    monkeypatch.setattr("backend.services.chat_service.generate_text", fake_generate_text)
    record_output_budget_exhausted(True)

    answer, is_incomplete = complete_truncated_answer("ORIGINAL PROMPT", "**Employee ID")

    assert is_incomplete is False
    assert answer.startswith("**Employee ID")          # the partial text survives
    assert "All 17 assignment records" in answer
    assert len(calls) == 1
    assert "ORIGINAL PROMPT" in calls[0]               # the context is kept for the continuation
    assert "Answer so far:\n**Employee ID" in calls[0]
    assert "Do not repeat" in calls[0]


def test_a_continuation_that_restarts_the_answer_does_not_repeat_it(monkeypatch):
    """The model sometimes re-emits the whole answer instead of continuing it.

    Appending that copy showed every incident record and citation twice; the
    re-emission is the answer itself, so it replaces the partial it repeats.
    """
    partial = "### Verified From Records\n" + (
        "- **Incident ID:** INC003, **Severity:** High, **Assigned Team:** Cyber Security\n" * 4
    )
    partial += "- **Status:** Invest"

    def fake_generate_text(prompt):
        record_output_budget_exhausted(False)
        return partial + "igating — `incident_log.csv`, source row 4."

    monkeypatch.setattr("backend.services.chat_service.generate_text", fake_generate_text)
    record_output_budget_exhausted(True)

    answer, is_incomplete = complete_truncated_answer("PROMPT", partial)

    assert is_incomplete is False
    assert answer.count("### Verified From Records") == 1
    assert answer.count("INC003") == 4
    assert answer.endswith("source row 4.")


def test_truncated_answer_is_reported_once_continuations_are_exhausted(monkeypatch):
    calls = []

    def fake_generate_text(prompt):
        calls.append(prompt)
        record_output_budget_exhausted(True)           # every pass hits the budget
        return "and more records follow"

    monkeypatch.setattr("backend.services.chat_service.generate_text", fake_generate_text)
    record_output_budget_exhausted(True)

    answer, is_incomplete = complete_truncated_answer("PROMPT", "**Employee ID")

    assert is_incomplete is True
    assert answer.startswith("**Employee ID")
    assert len(calls) == _MAX_CONTINUATIONS


def test_a_canned_visual_refusal_is_not_reported_as_truncated(monkeypatch):
    """The verdict describes the answer that was cut off, not a canned message.

    Post-processing can replace the generated text entirely. The signal a
    generation left behind must not follow that replacement out of the chat
    service, or the UI warns about an answer that is finished as written.
    """

    def fake_generate_text(prompt):
        record_output_budget_exhausted(True)
        return "The image shows people standing in an office."

    monkeypatch.setattr("backend.services.chat_service.generate_text", fake_generate_text)
    record_output_budget_exhausted(False)

    answer = generate_answer(
        question="Which chart shows the sales trend?",
        context="[Visual Evidence from team_photo.png]\nA group of people in an office.",
    )

    assert answer.startswith("No suitable image")
    assert output_budget_exhausted() is False


def _retrieval_fixture():
    chunk = RetrievedChunk(
        id="c1",
        text="Employees get 20 days PTO, recorded in the leave policy.",
        filename="handbook.pdf",
        path="handbook.pdf",
    )
    return RetrievalResult(
        chunks=[chunk],
        context=chunk.text,
        citations=["handbook.pdf"],
        citation_details=[{"documentName": "handbook.pdf", "chunk_text": chunk.text}],
    )


def _run_agentic_rag(generate_answer_return, truncated):
    """Drive one enterprise chat turn with retrieval, the model and the cache stubbed.

    ``run_agentic_rag`` imports the cache and the embedder inside the call, so
    both are patched at their source modules rather than on this one.
    """
    cache = MagicMock()
    cache.get.return_value = (None, 0.0)

    def fake_generate_answer(*args, **kwargs):
        record_output_budget_exhausted(True if truncated else False)
        return generate_answer_return

    with patch("backend.services.agent_service.AgentOrchestrator.execute_plan", return_value=_retrieval_fixture()), \
         patch("backend.services.semantic_cache.semantic_cache", cache), \
         patch("backend.services.semantic_cache.is_cacheable", return_value=True), \
         patch("backend.services.embedding_service.generate_embedding", return_value=[0.1, 0.2]), \
         patch("backend.services.agent_service.generate_answer", side_effect=fake_generate_answer):
        result = run_agentic_rag(question="What is the employee handbook policy?", workspace="enterprise")
    return result, cache


def test_complete_answer_is_reported_complete_even_if_an_earlier_request_truncated():
    # A worker thread keeps its context across requests, so the chat path must
    # clear the signal before it generates.
    record_output_budget_exhausted(True)
    result, cache = _run_agentic_rag("Employees receive 20 days of paid time off.", truncated=False)
    assert result["incomplete"]["is_incomplete"] is False
    assert cache.set.called is True


def test_incomplete_answer_is_reported_and_never_cached():
    record_output_budget_exhausted(False)
    result, cache = _run_agentic_rag("**Employee ID", truncated=True)
    assert result["incomplete"]["is_incomplete"] is True
    assert result["incomplete"]["reason"] == "output_budget_exhausted"
    assert result["incomplete"]["notice"] == INCOMPLETE_ANSWER_NOTICE
    assert cache.set.called is False


@pytest.fixture()
def route_client(tmp_path, monkeypatch):
    """TestClient over a throwaway conversation database and a stubbed user."""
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
        app.dependency_overrides.clear()


def _post(route_client, question):
    conversation = route_client.post("/workspace/conversations", json={"workspace": "enterprise"})
    assert conversation.status_code == 200
    conversation_id = conversation.json()["id"]
    response = route_client.post(
        f"/workspace/conversations/{conversation_id}/messages",
        json={"question": question, "workspace": "enterprise"},
    )
    assert response.status_code == 200
    return conversation_id, response.json()


def test_messages_endpoint_carries_the_incomplete_warning_and_persists_it(route_client):
    """The UI reads the persisted conversation, so the warning must live on the message."""
    truncated = {
        "question": "What is the handbook policy?",
        "answer": "**Employee ID",
        "citations": ["handbook.pdf"],
        "citation_details": [],
        "agent_action": "agentic_rag",
        "plan": None,
        "confidence": 0.9,
        "relevance": 0.9,
        "workspace": "enterprise",
        "evidence_contract": None,
        "incomplete": {
            "is_incomplete": True,
            "reason": "output_budget_exhausted",
            "notice": INCOMPLETE_ANSWER_NOTICE,
        },
    }
    with patch("backend.routers.workspace_router.run_agentic_rag", return_value=truncated):
        conversation_id, body = _post(route_client, "What is the handbook policy?")

    assert body["answer"] == "**Employee ID"          # partial answer preserved
    assert body["incomplete"]["is_incomplete"] is True

    stored = storage_service.storage.get_messages(conversation_id)
    assistant = [message for message in stored if message["role"] == "assistant"][-1]
    assert assistant["content"] == "**Employee ID"
    assert assistant["metadata"]["incomplete"]["is_incomplete"] is True
    assert assistant["metadata"]["incomplete"]["notice"] == INCOMPLETE_ANSWER_NOTICE


def test_messages_endpoint_marks_a_finished_answer_complete(route_client):
    finished = {
        "question": "What is the handbook policy?",
        "answer": "Employees receive 20 days of paid time off.",
        "citations": ["handbook.pdf"],
        "citation_details": [],
        "agent_action": "agentic_rag",
        "plan": None,
        "confidence": 0.9,
        "relevance": 0.9,
        "workspace": "enterprise",
        "evidence_contract": None,
        "incomplete": {"is_incomplete": False, "reason": None, "notice": ""},
    }
    with patch("backend.routers.workspace_router.run_agentic_rag", return_value=finished):
        conversation_id, body = _post(route_client, "What is the handbook policy?")

    assert body["incomplete"]["is_incomplete"] is False
    stored = storage_service.storage.get_messages(conversation_id)
    assistant = [message for message in stored if message["role"] == "assistant"][-1]
    assert assistant["metadata"]["incomplete"]["is_incomplete"] is False


class _AlwaysTruncatedClient:
    """Replies to every generation with an answer Ollama cut off at its budget."""

    is_closed = False

    def __init__(self):
        self.prompts = []

    def post(self, url, json=None):
        self.prompts.append(json["prompt"])
        return httpx.Response(200, json={"response": "The handbook describes the rotation", "done_reason": "length"})

    def close(self):
        pass


def test_a_generation_cut_off_at_the_budget_surfaces_through_the_endpoint(route_client, monkeypatch):
    """Only Ollama's HTTP reply is stubbed: provider, chat service, agent path, router
    and storage all run exactly as the UI sees them."""
    from backend.services import llm_service

    chunk = RetrievedChunk(
        id="c1",
        text="The handbook describes the on-call rotation for the security team.",
        filename="handbook.pdf",
        path="kb/handbook.pdf",
    )
    retrieval = RetrievalResult(
        chunks=[chunk],
        context=chunk.text,
        citations=["handbook.pdf"],
        citation_details=[{"documentName": "handbook.pdf", "filename": "handbook.pdf", "chunk_text": chunk.text}],
    )
    client = _AlwaysTruncatedClient()
    monkeypatch.setattr(llm_service, "get_llm_provider", lambda: ollama.OllamaLLMProvider(client=client))

    with patch("backend.services.agent_service.AgentOrchestrator.execute_plan", return_value=retrieval), \
         patch("backend.services.semantic_cache.is_cacheable", return_value=False):
        conversation_id, body = _post(route_client, "What does the handbook say about the on-call rotation?")

    assert body["incomplete"]["is_incomplete"] is True
    assert body["incomplete"]["reason"] == "output_budget_exhausted"
    # Every generation this turn stopped at the budget, and each partial piece is kept.
    assert len(client.prompts) == 1 + _MAX_CONTINUATIONS
    assert "The handbook describes the rotation" in body["answer"]

    stored = storage_service.storage.get_messages(conversation_id)
    assistant = [message for message in stored if message["role"] == "assistant"][-1]
    assert assistant["content"] == body["answer"]
    assert assistant["metadata"]["incomplete"]["is_incomplete"] is True
    assert assistant["is_error"] == 0
