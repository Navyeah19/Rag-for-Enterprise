"""Gemini provider tests.

The provider must translate google-genai API errors into the shared typed
``ProviderError`` so the reliability layer can retry transient outages, fall
back on quota/rate limits, and fail fast on retired models or bad keys.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.config import settings
from backend.services import llm_service
from backend.services import llm_reliability as reliability
from backend.services.providers import gemini as gemini_module
from backend.services.providers.base import (
    ProviderError,
    ProviderErrorCode,
    output_budget_exhausted,
)
from backend.services.providers.gemini import GeminiLLMProvider


class _FakeApiError(Exception):
    """Mimic google.genai.errors.APIError's public attributes."""

    def __init__(self, code, message, *, status="", headers=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.sdk_http_response = SimpleNamespace(headers=headers or {})


class _FakeModels:
    def __init__(self, result):
        self._result = result
        self.calls: list[str] = []

    def generate_content(self, *, model, contents):
        self.calls.append("generate_content")
        if isinstance(self._result, Exception):
            raise self._result
        return self._result

    def generate_content_stream(self, *, model, contents):
        self.calls.append("generate_content_stream")
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


class _FakeClient:
    def __init__(self, result):
        self.models = _FakeModels(result)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    gemini_module._CLIENTS.clear()
    reliability.reset_reliability_state()
    monkeypatch.setattr(llm_service.time, "sleep", lambda _s: None)
    # The machine's .env may configure a fallback chain; these tests drive the
    # fallback explicitly through ``_fallback_provider``.
    saved_chain = settings.llm_fallback_chain
    object.__setattr__(settings, "llm_fallback_chain", "")
    monkeypatch.setattr(llm_service, "_fallback_providers", None)
    yield
    object.__setattr__(settings, "llm_fallback_chain", saved_chain)
    monkeypatch.setattr(llm_service, "_fallback_providers", None)
    gemini_module._CLIENTS.clear()
    reliability.reset_reliability_state()


def _provider(monkeypatch, result):
    provider = GeminiLLMProvider(model="gemini-3.6-flash", api_key="test-key")
    monkeypatch.setattr(gemini_module, "_shared_client", lambda _key: _FakeClient(result))
    return provider


def _response(text="hello", finish="STOP"):
    return SimpleNamespace(
        text=text,
        candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name=finish))],
        usage_metadata=SimpleNamespace(
            prompt_token_count=9, candidates_token_count=4, total_token_count=13
        ),
    )


def _stream(chunks, finish="STOP"):
    for text in chunks:
        yield SimpleNamespace(
            text=text,
            candidates=[SimpleNamespace(finish_reason=None)],
        )
    yield SimpleNamespace(
        text=None,
        candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name=finish))],
    )


def _expected(provider, exc) -> ProviderError:
    with pytest.raises(ProviderError) as info:
        provider.generate_text("prompt")
    return info.value


# ── Error classification ───────────────────────────────────────────────────


def test_quota_429_is_permanent_but_fallback_eligible(monkeypatch):
    error = _FakeApiError(
        429,
        "You exceeded your current quota. Please check your plan and billing.",
        status="RESOURCE_EXHAUSTED",
    )
    provider = _provider(monkeypatch, error)
    caught = _expected(provider, error)
    assert caught.code == ProviderErrorCode.QUOTA_EXHAUSTED
    assert caught.retryable is False
    assert caught.fallback_eligible is True


def test_transient_429_is_retryable(monkeypatch):
    error = _FakeApiError(
        429,
        "Too many requests, slow down.",
        status="RESOURCE_EXHAUSTED",
        headers={"Retry-After": "7"},
    )
    provider = _provider(monkeypatch, error)
    caught = _expected(provider, error)
    assert caught.code == ProviderErrorCode.RATE_LIMITED
    assert caught.retryable is True
    assert caught.fallback_eligible is True
    assert caught.retry_after == 7.0


def test_503_is_retryable_provider_unavailable(monkeypatch):
    error = _FakeApiError(
        503,
        "The model is experiencing high demand.",
        status="UNAVAILABLE",
    )
    provider = _provider(monkeypatch, error)
    caught = _expected(provider, error)
    assert caught.code == ProviderErrorCode.PROVIDER_UNAVAILABLE
    assert caught.retryable is True
    assert caught.fallback_eligible is True


def test_retired_model_404_is_not_retried_or_fallback_eligible(monkeypatch):
    error = _FakeApiError(
        404,
        "models/gemini-2.5-flash is no longer available to new users.",
        status="NOT_FOUND",
    )
    provider = _provider(monkeypatch, error)
    caught = _expected(provider, error)
    assert caught.code == ProviderErrorCode.INVALID_REQUEST
    assert caught.retryable is False
    assert caught.fallback_eligible is False


def test_invalid_key_400_is_authentication_error(monkeypatch):
    error = _FakeApiError(
        400,
        "API key not valid. Please pass a valid API key.",
        status="INVALID_ARGUMENT",
    )
    provider = _provider(monkeypatch, error)
    caught = _expected(provider, error)
    assert caught.code == ProviderErrorCode.AUTHENTICATION_ERROR
    assert caught.retryable is False
    assert caught.fallback_eligible is False


def test_context_overflow_400_is_not_retryable(monkeypatch):
    error = _FakeApiError(
        400,
        "The input token count (3000000) exceeds the maximum number of tokens allowed.",
        status="INVALID_ARGUMENT",
    )
    provider = _provider(monkeypatch, error)
    caught = _expected(provider, error)
    assert caught.code == ProviderErrorCode.CONTEXT_TOO_LARGE
    assert caught.retryable is False


# ── Success / streaming / limits ───────────────────────────────────────────


def test_generate_text_returns_stripped_text(monkeypatch):
    provider = GeminiLLMProvider(model="gemini-3.6-flash", api_key="test-key")
    client = _FakeClient(_response(text="  answer  "))
    monkeypatch.setattr(gemini_module, "_shared_client", lambda _key: client)
    assert provider.generate_text("prompt") == "answer"
    assert client.models.calls == ["generate_content"]
    assert output_budget_exhausted() is False


def test_stream_uses_dedicated_stream_method(monkeypatch):
    provider = GeminiLLMProvider(model="gemini-3.6-flash", api_key="test-key")
    client = _FakeClient(_stream(["a", "b"]))
    monkeypatch.setattr(gemini_module, "_shared_client", lambda _key: client)
    assert list(provider.generate_text_stream("prompt")) == ["a", "b"]
    assert client.models.calls == ["generate_content_stream"]


def test_max_tokens_finish_reason_is_recorded(monkeypatch):
    provider = _provider(monkeypatch, _response(text="cut off", finish="MAX_TOKENS"))
    provider.generate_text("prompt")
    assert output_budget_exhausted() is True


def test_empty_response_is_retryable(monkeypatch):
    provider = _provider(monkeypatch, _response(text=""))
    caught = _expected(provider, None)
    assert caught.code == ProviderErrorCode.EMPTY_RESPONSE
    assert caught.retryable is True
    assert caught.fallback_eligible is True


def test_stream_yields_chunks_and_records_normal_finish(monkeypatch):
    provider = _provider(monkeypatch, _stream(["Hel", "lo"]))
    assert list(provider.generate_text_stream("prompt")) == ["Hel", "lo"]
    assert output_budget_exhausted() is False


def test_stream_records_max_tokens(monkeypatch):
    provider = _provider(monkeypatch, _stream(["Hel", "lo"], finish="MAX_TOKENS"))
    list(provider.generate_text_stream("prompt"))
    assert output_budget_exhausted() is True


def test_empty_stream_is_retryable(monkeypatch):
    provider = _provider(monkeypatch, _stream([]))
    with pytest.raises(ProviderError) as info:
        list(provider.generate_text_stream("prompt"))
    assert info.value.code == ProviderErrorCode.EMPTY_RESPONSE
    assert info.value.retryable is True


def test_stream_error_is_classified(monkeypatch):
    def failing_stream():
        raise _FakeApiError(503, "high demand", status="UNAVAILABLE")
        yield  # pragma: no cover

    provider = _provider(monkeypatch, failing_stream())
    with pytest.raises(ProviderError) as info:
        list(provider.generate_text_stream("prompt"))
    assert info.value.code == ProviderErrorCode.PROVIDER_UNAVAILABLE
    assert info.value.retryable is True


# ── Client reuse ───────────────────────────────────────────────────────────


def test_client_is_cached_per_api_key(monkeypatch):
    import google.genai as genai

    created: list[str] = []

    class _Cached:
        def __init__(self, api_key=None):
            created.append(api_key or "")

        models = _FakeModels(_response())

    monkeypatch.setattr(genai, "Client", _Cached)
    provider = GeminiLLMProvider(model="gemini-3.6-flash", api_key="test-key")
    provider.generate_text("one")
    provider.generate_text("two")
    assert len(created) == 1


# ── Fallback integration ───────────────────────────────────────────────────


class _Scripted:
    def __init__(self, name, model, outcome):
        self.name = name
        self.model = model
        self._outcome = outcome
        self.calls = 0

    def generate_text(self, prompt):
        self.calls += 1
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome

    def generate_text_stream(self, prompt):
        yield self.generate_text(prompt)


def test_quota_exhausted_primary_uses_gemini_fallback(monkeypatch):
    primary = _Scripted(
        "ollama",
        "nemotron-3-nano:30b-cloud",
        ProviderError(
            "monthly usage limit reached",
            code=ProviderErrorCode.QUOTA_EXHAUSTED,
            retryable=False,
            fallback_eligible=True,
        ),
    )
    fallback = _Scripted("gemini", "gemini-3.6-flash", "fallback answer")
    monkeypatch.setattr(llm_service, "_provider", primary)
    monkeypatch.setattr(llm_service, "_fallback_provider", fallback)

    assert llm_service.generate_text("prompt") == "fallback answer"
    assert primary.calls == 1
    assert fallback.calls == 1
    assert llm_service.get_llm_provider_used() == "gemini:gemini-3.6-flash"
    snapshot = reliability.snapshot_llm_stats()
    assert snapshot["fallback_used"] == 1
    assert snapshot["fallback_success"] == 1


def test_non_fallback_eligible_primary_failure_does_not_call_fallback(monkeypatch):
    primary = _Scripted(
        "ollama",
        "nemotron-3-nano:30b-cloud",
        ProviderError(
            "context overflow",
            code=ProviderErrorCode.CONTEXT_TOO_LARGE,
            retryable=False,
            fallback_eligible=False,
        ),
    )
    fallback = _Scripted("gemini", "gemini-3.6-flash", "unused")
    monkeypatch.setattr(llm_service, "_provider", primary)
    monkeypatch.setattr(llm_service, "_fallback_provider", fallback)

    with pytest.raises(ProviderError) as info:
        llm_service.generate_text("prompt")
    assert info.value.code == ProviderErrorCode.CONTEXT_TOO_LARGE
    assert fallback.calls == 0
