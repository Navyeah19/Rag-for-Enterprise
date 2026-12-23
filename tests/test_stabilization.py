"""Stabilization sprint regression tests.

Covers the pre-Sprint-6 fixes:
  * Generation hardening — the reasoning model no longer burns its output
    budget on ``thinking``; empty/context-overflow/rate-limit failures carry a
    typed, retryable code so the pipeline retries only transient errors.
  * Requirement-aware retrieval — multi-source questions retrieve each required
    source, and visual routes keep their image evidence.
  * Evidence filtering — visual evidence is judged on the relaxed semantic
    floor instead of the cross-encoder's unreliable logits.
  * Word-count directives and deterministic no-source replies.
"""

import httpx
import pytest

from backend.config import settings
from backend.services.providers.base import ProviderError, ProviderErrorCode


@pytest.fixture
def setting(monkeypatch):
    """Mutate a frozen Settings field, restoring it afterwards."""
    saved: dict = {}

    def _set(name: str, value) -> None:
        saved[name] = getattr(settings, name)
        object.__setattr__(settings, name, value)

    yield _set
    for name, value in saved.items():
        object.__setattr__(settings, name, value)


# ── Generation hardening (Phases 1/2/13) ───────────────────────────────────


def test_ollama_payload_disables_think_and_floors_budget(monkeypatch, setting):
    from backend.services.providers import ollama

    captured: dict = {}

    class _Client:
        response = httpx.Response(200, json={"response": "ok"})

        def __init__(self, *, timeout=None, **kwargs):
            self.timeout = timeout
            self.limits = kwargs.get("limits")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None):
            captured["url"] = url
            captured["payload"] = json
            return self.response

    monkeypatch.setattr(ollama.httpx, "Client", _Client)
    setting("ollama_num_predict", None)
    setting("ollama_think_enabled", False)

    provider = ollama.OllamaLLMProvider()
    assert provider.generate_text("hi") == "ok"
    assert captured["payload"]["think"] is False
    assert captured["payload"]["options"]["num_predict"] == settings.ollama_max_num_predict
    assert captured["payload"]["options"]["num_predict"] >= 512


def test_ollama_configured_budget_respected_with_floor(monkeypatch, setting):
    from backend.services.providers import ollama

    captured: dict = {}

    class _Client:
        response = httpx.Response(200, json={"response": "ok"})

        def __init__(self, *, timeout=None, **kwargs):
            self.timeout = timeout
            self.limits = kwargs.get("limits")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None):
            captured["payload"] = json
            return self.response

    monkeypatch.setattr(ollama.httpx, "Client", _Client)
    setting("ollama_num_predict", 600)
    ollama.OllamaLLMProvider().generate_text("hi")
    assert captured["payload"]["options"]["num_predict"] >= 512


def test_ollama_empty_response_typed_retryable(monkeypatch):
    from backend.services.providers import ollama

    class _Client:
        response = httpx.Response(200, json={"response": "", "done_reason": "length"})

        def __init__(self, *, timeout=None, **kwargs):
            self.timeout = timeout
            self.limits = kwargs.get("limits")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None):
            return self.response

    monkeypatch.setattr(ollama.httpx, "Client", _Client)
    with pytest.raises(ProviderError) as exc:
        ollama.OllamaLLMProvider().generate_text("hi")
    assert exc.value.code == ProviderErrorCode.EMPTY_RESPONSE
    assert exc.value.retryable is True


def test_ollama_context_overflow_typed_not_retryable():
    from backend.services.providers import ollama

    response = httpx.Response(400, text="prompt is too long: exceeds context length")
    with pytest.raises(ProviderError) as exc:
        ollama.OllamaLLMProvider()._decode_response(response, {})
    assert exc.value.code == ProviderErrorCode.CONTEXT_TOO_LARGE
    assert exc.value.retryable is False


def test_ollama_rate_limit_typed_retryable():
    from backend.services.providers import ollama

    response = httpx.Response(429, text="rate limited")
    with pytest.raises(ProviderError) as exc:
        ollama.OllamaLLMProvider()._decode_response(response, {})
    assert exc.value.code == ProviderErrorCode.RATE_LIMITED
    assert exc.value.retryable is True


def test_llm_service_retries_transient_failures(monkeypatch, setting):
    from backend.services import llm_service
    from backend.services.llm_service import LLMError

    calls = {"n": 0}

    class _Flaky:
        name = "flaky"

        def generate_text(self, prompt):
            calls["n"] += 1
            raise ProviderError(
                "empty response", code=ProviderErrorCode.EMPTY_RESPONSE, retryable=True
            )

    monkeypatch.setattr(llm_service, "_provider", _Flaky())
    setting("llm_max_retries", 2)
    setting("llm_retry_delay_seconds", 0.001)
    with pytest.raises(LLMError):
        llm_service.generate_text("hi")
    assert calls["n"] == 2


def test_llm_service_does_not_retry_permanent_failure(monkeypatch, setting):
    from backend.services import llm_service
    from backend.services.llm_service import LLMError

    calls = {"n": 0}

    class _Fatal:
        name = "fatal"

        def generate_text(self, prompt):
            calls["n"] += 1
            raise ProviderError(
                "context too large",
                code=ProviderErrorCode.CONTEXT_TOO_LARGE,
                retryable=False,
            )

    monkeypatch.setattr(llm_service, "_provider", _Fatal())
    setting("llm_max_retries", 3)
    setting("llm_retry_delay_seconds", 0.001)
    with pytest.raises(LLMError):
        llm_service.generate_text("hi")
    assert calls["n"] == 1


# ── Requirement-aware retrieval (Phases 4/5) ───────────────────────────────


def test_analyze_query_multi_source_requirements():
    from backend.services.query_requirements import analyze_query

    requirements = analyze_query("Which employee works on which project?").requirements
    keys = {req.key for req in requirements}
    assert "employees" in keys
    assert "projects" in keys


def test_analyze_query_visual_route_marks_floor_plan_visual():
    from backend.services.query_requirements import analyze_query

    requirements = analyze_query("What does the floor plan show?").requirements
    floor_plan = next(req for req in requirements if req.key == "floor_plan")
    assert floor_plan.visual is True


def test_analyze_query_general_fallback():
    from backend.services.query_requirements import analyze_query

    requirements = analyze_query("Tell me about the quarterly outlook.").requirements
    assert requirements[0].key == "general"


def _hybrid_service(tmp_path):
    from backend.services.cache_service import BM25CorpusCache
    from backend.services.hybrid_search import HybridSearchService

    class _FakeReranker:
        def predict(self, pairs):
            return [len(document) for _, document in pairs]

    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    return service


def test_retrieve_requirements_pull_each_source(tmp_path):
    from backend.services.query_requirements import analyze_query

    service = _hybrid_service(tmp_path)
    service.index_chunks(
        "enterprise",
        [
            {
                "id": "emp1",
                "text": "Employees are listed here. EMP001 Priya Sharma works in Engineering.",
                "filename": "Employee_Directory.xlsx",
                "path": "Employee_Directory.xlsx",
                "metadata": {"content_type": "data"},
            },
            {
                "id": "proj1",
                "text": "Projects portfolio: Project Orion has a team of four engineers.",
                "filename": "Project_Portfolio.pptx",
                "path": "Project_Portfolio.pptx",
                "metadata": {"content_type": "presentation"},
            },
            {
                "id": "fill1",
                "text": "Quarterly budget approved for the next fiscal year.",
                "filename": "Budget.xlsx",
                "path": "Budget.xlsx",
                "metadata": {"content_type": "data"},
            },
        ],
    )
    requirements = analyze_query("Which employee works on which project?").requirements
    result = service.retrieve(
        "Which employee works on which project?",
        use_semantic=False,
        requirements=requirements,
    )
    filenames = {chunk.filename for chunk in result.chunks}
    assert "Employee_Directory.xlsx" in filenames
    assert "Project_Portfolio.pptx" in filenames


def test_build_context_guarantees_visual_chunk(tmp_path, setting):
    """A visual chunk is admitted even when budget and chunk cap are exhausted."""
    from backend.services.retrieval_models import RetrievedChunk

    setting("context_character_limit", 80)
    setting("context_max_chunks", 1)

    service = _hybrid_service(tmp_path)
    big_image = RetrievedChunk(
        id="img1",
        text="[Visual Evidence] Floor plan showing the IT help desk next to the north stairwell of the office.",
        filename="Office_Floor_Map.png",
        path="Office_Floor_Map.png",
        metadata={"source_type": "image", "content_type": "image", "text_origin": "vision"},
    )
    other = RetrievedChunk(
        id="txt1",
        text="The IT help desk supports employee laptops and peripherals.",
        filename="IT_Handbook.docx",
        path="IT_Handbook.docx",
        metadata={"content_type": "document"},
    )
    result = service._build_context([other, big_image], guarantee_visual=True)
    assert {chunk.filename for chunk in result.chunks} == {"IT_Handbook.docx", "Office_Floor_Map.png"}
    assert "Office_Floor_Map.png" in result.citations


# ── Evidence filtering (Phase 9) ───────────────────────────────────────────


def test_evidence_filter_keeps_semantically_strong_visual_evidence(tmp_path):
    from backend.services.evidence_filter import filter_by_relevance
    from backend.services.retrieval_models import RetrievedChunk, RetrievalResult

    service = _hybrid_service(tmp_path)
    visual = RetrievedChunk(
        id="img1",
        text="[Visual Evidence] Floor plan showing the IT help desk near the north stairwell.",
        filename="Office_Floor_Map.png",
        path="Office_Floor_Map.png",
        metadata={"source_type": "image", "content_type": "image", "text_origin": "vision"},
        semantic_score=0.52,
        rerank_score=-8.0,
    )
    weak_text = RetrievedChunk(
        id="txt1",
        text="Quarterly budget approved for the next fiscal year.",
        filename="Budget.xlsx",
        path="Budget.xlsx",
        metadata={"content_type": "data"},
        semantic_score=0.20,
        rerank_score=-9.0,
    )
    result = RetrievalResult(
        chunks=[weak_text, visual],
        context="\n\n".join(chunk.text for chunk in [weak_text, visual]),
        citations=["Budget.xlsx", "Office_Floor_Map.png"],
        citation_details=[],
    )
    filtered = filter_by_relevance(result)
    assert "Office_Floor_Map.png" in {chunk.filename for chunk in filtered.chunks}
    assert "Budget.xlsx" not in {chunk.filename for chunk in filtered.chunks}


# ── Word counts and no-source replies (Phases 12/13) ───────────────────────


def test_length_directive_for_word_request():
    from backend.services.chat_service import _length_directive

    directive = _length_directive("Explain the leave policy in 200 words")
    assert "200 words" in directive


def test_length_directive_absent_for_plain_question():
    from backend.services.chat_service import _length_directive

    assert _length_directive("Who is the CEO?") == ""


def test_generate_answer_no_context_returns_not_found(monkeypatch):
    from backend.services import chat_service

    called = {"n": 0}

    def _fail(prompt):
        called["n"] += 1
        raise AssertionError("generate_text must not be called with no context")

    monkeypatch.setattr(chat_service, "generate_text", _fail)
    answer = chat_service.generate_answer("Who is the CEO?", "   ")
    assert answer == chat_service._NOT_FOUND
    assert called["n"] == 0
