"""Groq provider and fallback-chain tests.

Covers the OpenAI-compatible request shape, non-streaming and streaming
generation, typed HTTP failures (429 daily quota vs burst limit, 401/403,
404, 5xx, timeouts, empty responses), Retry-After handling, retry policy,
the Nemotron -> Groq -> Gemini fallback order, and provider attribution.
"""

from __future__ import annotations

import json

import httpx
import pytest

from backend.config import settings
from backend.services import llm_reliability as reliability
from backend.services import llm_service
from backend.services.providers import groq as groq_module
from backend.services.providers.base import (
    ProviderError,
    ProviderErrorCode,
    output_budget_exhausted,
    record_output_budget_exhausted,
)
from backend.services.providers.groq import GroqLLMProvider

MODEL = "openai/gpt-oss-120b"
KEY = "test-key-not-a-real-secret"


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    reliability.reset_reliability_state()
    monkeypatch.setattr(llm_service.time, "sleep", lambda _s: None)
    record_output_budget_exhausted(False)
    yield
    reliability.reset_reliability_state()
    record_output_budget_exhausted(False)


def _provider(handler, *, key=KEY, model=MODEL):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return GroqLLMProvider(client=client, model=model, api_key=key)


def _json_ok(text="hello world", finish_reason="stop"):
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-test",
            "model": MODEL,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": finish_reason,
                }
            ],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
        },
    )


def _sse(*chunks, done=True):
    lines = []
    for chunk in chunks:
        lines.append(f"data: {json.dumps(chunk)}")
        lines.append("")
    if done:
        lines.append("data: [DONE]")
        lines.append("")
    return "\n".join(lines).encode("utf-8")


def _delta(text, finish_reason=None):
    return {
        "choices": [
            {
                "index": 0,
                "delta": {"content": text},
                "finish_reason": finish_reason,
            }
        ]
    }


# ── Success paths ─────────────────────────────────────────────────────────


def test_generate_text_uses_openai_chat_completions_shape():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["content_type"] = request.headers.get("content-type")
        captured["body"] = json.loads(request.content)
        return _json_ok("The answer.")

    assert _provider(handler).generate_text("exact RAG prompt") == "The answer."
    assert captured["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert captured["auth"] == f"Bearer {KEY}"
    assert captured["content_type"] == "application/json"
    assert captured["body"] == {
        "model": MODEL,
        "messages": [{"role": "user", "content": "exact RAG prompt"}],
        "stream": False,
    }
    assert output_budget_exhausted() is False


def test_generate_text_flags_length_finish_reason():
    provider = _provider(lambda request: _json_ok("cut off", finish_reason="length"))
    assert provider.generate_text("q") == "cut off"
    assert output_budget_exhausted() is True


def test_generate_text_empty_content_raises_empty_response():
    provider = _provider(lambda request: _json_ok("   "))
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.EMPTY_RESPONSE
    assert info.value.retryable is True


def test_generate_text_never_logs_the_api_key(caplog):
    caplog.set_level("DEBUG")
    provider = _provider(lambda request: _json_ok("ok"))
    assert provider.generate_text("q") == "ok"
    assert KEY not in caplog.text


# ── Streaming ─────────────────────────────────────────────────────────────


def test_stream_yields_content_deltas():
    body = _sse(_delta("Hello"), _delta(" world", "stop"))

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["stream"] is True
        assert request.headers.get("accept") == "text/event-stream"
        return httpx.Response(
            200, content=body, headers={"content-type": "text/event-stream"}
        )

    assert list(_provider(handler).generate_text_stream("q")) == ["Hello", " world"]


def test_stream_flags_length_finish_reason():
    body = _sse(_delta("partial", "length"))
    provider = _provider(
        lambda request: httpx.Response(
            200, content=body, headers={"content-type": "text/event-stream"}
        )
    )
    assert list(provider.generate_text_stream("q")) == ["partial"]
    assert output_budget_exhausted() is True


def test_stream_empty_body_raises_empty_response():
    provider = _provider(
        lambda request: httpx.Response(
            200, content=b"", headers={"content-type": "text/event-stream"}
        )
    )
    with pytest.raises(ProviderError) as info:
        list(provider.generate_text_stream("q"))
    assert info.value.code == ProviderErrorCode.EMPTY_RESPONSE
    assert info.value.retryable is True


def test_stream_classifies_http_429_before_first_chunk():
    body = b'{"error": {"message": "Rate limit reached, please try again in 2.5s"}}'
    provider = _provider(
        lambda request: httpx.Response(
            429, content=body, headers={"retry-after": "2.5"}
        )
    )
    with pytest.raises(ProviderError) as info:
        list(provider.generate_text_stream("q"))
    assert info.value.code == ProviderErrorCode.RATE_LIMITED
    assert info.value.retryable is True
    assert info.value.retry_after == pytest.approx(2.5)


# ── Error classification ──────────────────────────────────────────────────


def test_burst_429_is_retryable_with_retry_after():
    body = (
        '{"error": {"message": "Rate limit reached for model on requests per '
        'minute (RPM): Limit 30, Used 30. Please try again in 1.2s."}}'
    )
    provider = _provider(lambda request: httpx.Response(429, content=body))
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.RATE_LIMITED
    assert info.value.retryable is True
    assert info.value.fallback_eligible is True
    assert info.value.retry_after == pytest.approx(1.2)


def test_daily_quota_429_is_permanent_but_fallback_eligible():
    body = (
        '{"error": {"message": "Rate limit reached for model on tokens per day '
        '(TPD): Limit 200000, Used 200000. Please try again in 2h30m."}}'
    )
    provider = _provider(
        lambda request: httpx.Response(429, content=body, headers={"retry-after": "60"})
    )
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.QUOTA_EXHAUSTED
    assert info.value.retryable is False
    assert info.value.fallback_eligible is True
    assert info.value.retry_after == pytest.approx(60.0)


def test_daily_quota_body_duration_parsed_when_header_missing():
    body = b'{"error": {"message": "tokens per day limit reached. Please try again in 2m30s."}}'
    provider = _provider(lambda request: httpx.Response(429, content=body))
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.retry_after == pytest.approx(150.0)


def test_per_minute_413_is_rate_limited_and_hands_off():
    body = (
        '{"error": {"message": "Request too large for model `openai/gpt-oss-120b` '
        'on tokens per minute (TPM): Limit 8000, Requested 8425, please reduce '
        'your message size. Need more tokens? Upgrade at console.groq.com/settings/billing"}}'
    )
    provider = _provider(lambda request: httpx.Response(413, content=body))
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.RATE_LIMITED
    assert info.value.retryable is False
    assert info.value.fallback_eligible is True


def test_per_minute_429_above_limit_is_not_retried():
    body = (
        '{"error": {"message": "Rate limit reached on tokens per minute (TPM): '
        'Limit 8000, Used 0, Requested 9000. Please try again in 30s. Need more '
        'tokens? Upgrade to Dev Tier today at console.groq.com/settings/billing"}}'
    )
    provider = _provider(lambda request: httpx.Response(429, content=body))
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.RATE_LIMITED
    assert info.value.retryable is False
    assert info.value.fallback_eligible is True


def test_per_minute_429_upgrade_wording_is_not_a_quota():
    body = (
        '{"error": {"message": "Rate limit reached on tokens per minute (TPM): '
        'Limit 8000, Used 5687, Requested 3182. Please try again in 6.5s. Need '
        'more tokens? Upgrade to Dev Tier today at console.groq.com/settings/billing"}}'
    )
    provider = _provider(lambda request: httpx.Response(429, content=body))
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.RATE_LIMITED
    assert info.value.retryable is True
    assert info.value.retry_after == pytest.approx(6.5)


@pytest.mark.parametrize("status", [401, 403])
def test_authentication_failure_is_not_retryable_or_fallback_eligible(status):
    provider = _provider(
        lambda request: httpx.Response(status, content=b'{"error": {"message": "invalid api key"}}')
    )
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.AUTHENTICATION_ERROR
    assert info.value.retryable is False
    assert info.value.fallback_eligible is False


def test_unknown_model_is_permanent_and_not_fallback_eligible():
    provider = _provider(
        lambda request: httpx.Response(404, content=b'{"error": {"message": "model not found"}}')
    )
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.INVALID_REQUEST
    assert info.value.retryable is False
    assert info.value.fallback_eligible is False


@pytest.mark.parametrize("status", [500, 502, 503])
def test_server_errors_are_retryable(status):
    provider = _provider(lambda request: httpx.Response(status, content=b"upstream down"))
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.PROVIDER_UNAVAILABLE
    assert info.value.retryable is True


def test_context_overflow_is_terminal():
    body = b'{"error": {"message": "request too large: tokens exceed the maximum context length"}}'
    provider = _provider(lambda request: httpx.Response(400, content=body))
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.CONTEXT_TOO_LARGE
    assert info.value.retryable is False


def test_timeout_is_retryable_provider_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    provider = _provider(handler)
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.PROVIDER_UNAVAILABLE
    assert info.value.retryable is True


def test_missing_api_key_fails_without_a_request():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        calls["n"] += 1
        return _json_ok("should not run")

    provider = _provider(handler, key="")
    provider._api_key = None
    with pytest.raises(ProviderError) as info:
        provider.generate_text("q")
    assert info.value.code == ProviderErrorCode.AUTHENTICATION_ERROR
    assert calls["n"] == 0


def test_retry_after_helper_prefers_header_over_body():
    response = httpx.Response(429, headers={"retry-after": "7"})
    parsed = groq_module._retry_after(response, "please try again in 2m30s")
    assert parsed == pytest.approx(7.0)


# ── Service integration: retries and the fallback chain ───────────────────


class _ScriptedProvider:
    name = "ollama"

    def __init__(self, outcomes, *, name, model):
        self.name = name
        self.model = model
        self._outcomes = list(outcomes)
        self.calls = 0
        self.prompts: list[str] = []

    def _next(self, prompt):
        self.calls += 1
        self.prompts.append(prompt)
        item = self._outcomes.pop(0) if len(self._outcomes) > 1 else self._outcomes[0]
        if isinstance(item, Exception):
            raise item
        return item

    def generate_text(self, prompt):
        return self._next(prompt)

    def generate_text_stream(self, prompt):
        for chunk in self._next(prompt):
            yield chunk


def _quota_error():
    return ProviderError(
        "groq daily limit",
        code=ProviderErrorCode.QUOTA_EXHAUSTED,
        retryable=False,
        fallback_eligible=True,
    )


def _install_chain(monkeypatch, primary, chain):
    monkeypatch.setattr(llm_service, "_provider", primary)
    monkeypatch.setattr(llm_service, "_fallback_providers", list(chain))
    object.__setattr__(settings, "llm_fallback_chain", "groq,gemini")


@pytest.fixture
def chain_isolation(monkeypatch):
    saved = settings.llm_fallback_chain
    object.__setattr__(settings, "llm_fallback_chain", "")
    monkeypatch.setattr(llm_service, "_fallback_providers", None)
    yield
    object.__setattr__(settings, "llm_fallback_chain", saved)
    monkeypatch.setattr(llm_service, "_fallback_providers", None)


def test_chain_skips_nemotron_quota_and_uses_groq(chain_isolation, monkeypatch):
    primary = _ScriptedProvider([_quota_error()], name="ollama", model="nemotron-3-nano:30b-cloud")
    groq = _ScriptedProvider(["groq answer"], name="groq", model=MODEL)
    gemini = _ScriptedProvider(["gemini answer"], name="gemini", model="gemini-3.5-flash-lite")
    _install_chain(monkeypatch, primary, [groq, gemini])

    assert llm_service.generate_text("the exact RAG prompt") == "groq answer"
    assert primary.prompts == ["the exact RAG prompt"]
    assert groq.prompts == ["the exact RAG prompt"]
    assert gemini.calls == 0
    assert llm_service.get_llm_provider_used() == f"groq:{MODEL}"
    snapshot = reliability.snapshot_llm_stats()
    assert snapshot["fallback_used"] == 1
    assert snapshot["fallback_success"] == 1


def test_chain_advances_from_groq_failure_to_gemini(chain_isolation, monkeypatch):
    primary = _ScriptedProvider([_quota_error()], name="ollama", model="nemotron-3-nano:30b-cloud")
    groq = _ScriptedProvider([_quota_error()], name="groq", model=MODEL)
    gemini = _ScriptedProvider(["gemini answer"], name="gemini", model="gemini-3.5-flash-lite")
    _install_chain(monkeypatch, primary, [groq, gemini])

    assert llm_service.generate_text("q") == "gemini answer"
    assert groq.calls == 1
    assert llm_service.get_llm_provider_used() == "gemini:gemini-3.5-flash-lite"
    assert reliability.snapshot_llm_stats()["fallback_used"] == 2


def test_chain_does_not_retry_groq_authentication(chain_isolation, monkeypatch):
    primary = _ScriptedProvider([_quota_error()], name="ollama", model="nemotron-3-nano:30b-cloud")
    groq = _ScriptedProvider(
        [ProviderError("bad groq key", code=ProviderErrorCode.AUTHENTICATION_ERROR, retryable=False)],
        name="groq",
        model=MODEL,
    )
    gemini = _ScriptedProvider(["gemini answer"], name="gemini", model="gemini-3.5-flash-lite")
    _install_chain(monkeypatch, primary, [groq, gemini])
    saved_retries = settings.llm_max_retries
    object.__setattr__(settings, "llm_max_retries", 4)
    try:
        assert llm_service.generate_text("q") == "gemini answer"
    finally:
        object.__setattr__(settings, "llm_max_retries", saved_retries)
    assert groq.calls == 1
    assert llm_service.get_llm_provider_used() == "gemini:gemini-3.5-flash-lite"


def test_chain_streams_from_groq_after_primary_quota(chain_isolation, monkeypatch):
    primary = _ScriptedProvider([_quota_error()], name="ollama", model="nemotron-3-nano:30b-cloud")
    groq = _ScriptedProvider([["groq ", "stream"]], name="groq", model=MODEL)
    gemini = _ScriptedProvider([["unused"]], name="gemini", model="gemini-3.5-flash-lite")
    _install_chain(monkeypatch, primary, [groq, gemini])

    assert list(llm_service.generate_text_stream("q")) == ["groq ", "stream"]
    assert gemini.calls == 0
    assert llm_service.get_llm_provider_used() == f"groq:{MODEL}"


def test_chain_exhaustion_reports_last_provider(chain_isolation, monkeypatch):
    primary = _ScriptedProvider([_quota_error()], name="ollama", model="nemotron-3-nano:30b-cloud")
    groq = _ScriptedProvider([_quota_error()], name="groq", model=MODEL)
    gemini = _ScriptedProvider([_quota_error()], name="gemini", model="gemini-3.5-flash-lite")
    _install_chain(monkeypatch, primary, [groq, gemini])

    with pytest.raises(llm_service.LLMError):
        llm_service.generate_text("q")
    failure = llm_service.get_llm_failure()
    assert failure["code"] == ProviderErrorCode.QUOTA_EXHAUSTED
    assert failure["fallback_used"] is True
    assert llm_service.get_llm_provider_used() is None


def test_fallback_chain_keys_parses_and_deduplicates(chain_isolation):
    object.__setattr__(settings, "llm_fallback_chain", " groq, Gemini ,groq ")
    assert llm_service._fallback_chain_keys() == ["groq", "gemini"]


def test_primary_auth_error_still_blocks_fallback(chain_isolation, monkeypatch):
    primary = _ScriptedProvider(
        [ProviderError("bad key", code=ProviderErrorCode.AUTHENTICATION_ERROR, retryable=False)],
        name="ollama",
        model="nemotron-3-nano:30b-cloud",
    )
    groq = _ScriptedProvider(["should not run"], name="groq", model=MODEL)
    gemini = _ScriptedProvider(["should not run"], name="gemini", model="gemini-3.5-flash-lite")
    _install_chain(monkeypatch, primary, [groq, gemini])

    with pytest.raises(llm_service.LLMError):
        llm_service.generate_text("q")
    assert groq.calls == 0
    assert gemini.calls == 0
