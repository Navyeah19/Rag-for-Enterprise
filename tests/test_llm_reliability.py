"""Reliability tests for the LLM layer.

Covers the provider-failure policy: typed 429 handling (transient vs quota),
Retry-After, bounded backoff, concurrency gating, queue timeouts, the circuit
breaker, optional fallback, streaming behaviour, and failure recording.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from backend.config import settings
from backend.services import llm_reliability as reliability
from backend.services import llm_service
from backend.services.providers.base import ProviderError, ProviderErrorCode


class _Setting:
    """Mutate frozen Settings fields, restoring them afterwards."""

    def __init__(self, monkeypatch):
        self._monkeypatch = monkeypatch
        self._saved: dict = {}

    def __call__(self, name: str, value) -> None:
        if name not in self._saved:
            self._saved[name] = getattr(settings, name)
        object.__setattr__(settings, name, value)

    def restore(self) -> None:
        for name, value in self._saved.items():
            object.__setattr__(settings, name, value)
        self._saved.clear()


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    # The machine's .env may enable a real fallback provider or chain; these
    # tests must never reach one unless they configure it explicitly.
    saved_fallback = settings.llm_fallback_provider
    saved_chain = settings.llm_fallback_chain
    object.__setattr__(settings, "llm_fallback_provider", "")
    object.__setattr__(settings, "llm_fallback_chain", "")
    monkeypatch.setattr(llm_service, "_fallback_provider", None)
    monkeypatch.setattr(llm_service, "_fallback_providers", None)
    reliability.reset_reliability_state()
    sleeps: list[float] = []

    def _sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(llm_service.time, "sleep", _sleep)
    yield SimpleNamespace(sleeps=sleeps)
    object.__setattr__(settings, "llm_fallback_provider", saved_fallback)
    object.__setattr__(settings, "llm_fallback_chain", saved_chain)
    reliability.reset_reliability_state()


@pytest.fixture
def setting(isolated):
    helper = _Setting(None)
    yield helper
    helper.restore()


class _ScriptedProvider:
    """Provider double driven by a script of results or exceptions."""

    name = "ollama"

    def __init__(self, outcomes, model="primary-model"):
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
        item = self._next(prompt)
        for chunk in item:
            yield chunk


def _install(monkeypatch, primary, fallback=None):
    monkeypatch.setattr(llm_service, "_provider", primary)
    if fallback is not None:
        monkeypatch.setattr(llm_service, "_fallback_provider", fallback)


def _rate_limited(retryable=True, retry_after=None, code=ProviderErrorCode.RATE_LIMITED):
    return ProviderError(
        "provider rate limited",
        code=code,
        retryable=retryable,
        retry_after=retry_after,
        fallback_eligible=True,
    )


# ── Error classification ───────────────────────────────────────────────────


def test_transient_429_is_retryable():
    error = reliability.classify_http_failure(429, "rate limited, slow down")
    assert error.code == ProviderErrorCode.RATE_LIMITED
    assert error.retryable is True
    assert error.fallback_eligible is True


def test_monthly_quota_429_is_permanent_but_fallback_eligible():
    body = "you (user) have reached your monthly usage limit, upgrade for higher limits"
    error = reliability.classify_http_failure(429, body)
    assert error.code == ProviderErrorCode.QUOTA_EXHAUSTED
    assert error.retryable is False
    assert error.fallback_eligible is True


def test_authentication_failure_is_not_retryable_or_fallback_eligible():
    error = reliability.classify_http_failure(401, "invalid api key")
    assert error.code == ProviderErrorCode.AUTHENTICATION_ERROR
    assert error.retryable is False
    assert error.fallback_eligible is False


def test_server_error_is_retryable_provider_unavailable():
    error = reliability.classify_http_failure(503, "upstream unavailable")
    assert error.code == ProviderErrorCode.PROVIDER_UNAVAILABLE
    assert error.retryable is True


def test_retired_model_and_payment_required_trigger_fallback():
    gone = reliability.classify_http_failure(410, "model was retired")
    assert gone.code == ProviderErrorCode.PROVIDER_UNAVAILABLE
    assert gone.retryable is False
    assert gone.fallback_eligible is True

    credits = reliability.classify_http_failure(402, "Add usage credits")
    assert credits.code == ProviderErrorCode.QUOTA_EXHAUSTED
    assert credits.retryable is False
    assert credits.fallback_eligible is True


def test_retry_after_header_is_parsed():
    response = httpx.Response(429, headers={"Retry-After": "7"})
    assert reliability.parse_retry_after(response, "") == pytest.approx(7.0)


def test_retry_after_http_date_is_parsed():
    from email.utils import format_datetime
    from datetime import datetime, timezone

    response = httpx.Response(
        429,
        headers={"Retry-After": format_datetime(datetime.now(timezone.utc))},
    )
    parsed = reliability.parse_retry_after(response, "")
    assert parsed is not None
    assert 0 <= parsed <= 5


def test_retry_after_body_hint_is_parsed():
    assert reliability.parse_retry_after(None, "please try again in 30 seconds") == pytest.approx(30.0)


# ── Retry policy ──────────────────────────────────────────────────────────


def test_retry_succeeds_after_transient_failure(monkeypatch, setting):
    provider = _ScriptedProvider([_rate_limited(), "final answer"])
    _install(monkeypatch, provider)
    setting("llm_max_retries", 3)

    assert llm_service.generate_text("q") == "final answer"
    assert provider.calls == 2
    assert llm_service.get_llm_failure() is None


def test_retry_honours_retry_after(monkeypatch, setting, isolated):
    provider = _ScriptedProvider([_rate_limited(retry_after=2.5), "ok"])
    _install(monkeypatch, provider)
    setting("llm_max_retries", 2)
    setting("llm_retry_max_delay_seconds", 30.0)

    assert llm_service.generate_text("q") == "ok"
    assert isolated.sleeps == [pytest.approx(2.5)]


def test_retry_exhaustion_reports_failure(monkeypatch, setting):
    provider = _ScriptedProvider([_rate_limited()])
    _install(monkeypatch, provider)
    setting("llm_max_retries", 2)

    with pytest.raises(llm_service.LLMError) as exc:
        llm_service.generate_text("q")

    assert provider.calls == 2
    assert exc.value.code == ProviderErrorCode.RATE_LIMITED
    failure = llm_service.get_llm_failure()
    assert failure["code"] == ProviderErrorCode.RATE_LIMITED
    assert failure["retryable"] is True
    assert failure["message"] == settings.llm_rate_limit_message


def test_quota_exhaustion_is_not_retried(monkeypatch, setting):
    provider = _ScriptedProvider(
        [
            _rate_limited(
                retryable=False,
                code=ProviderErrorCode.QUOTA_EXHAUSTED,
            )
        ]
    )
    _install(monkeypatch, provider)
    setting("llm_max_retries", 4)

    with pytest.raises(llm_service.LLMError) as exc:
        llm_service.generate_text("q")

    assert provider.calls == 1
    assert exc.value.code == ProviderErrorCode.QUOTA_EXHAUSTED
    assert llm_service.get_llm_failure()["message"] == settings.llm_quota_exhausted_message


def test_authentication_error_is_not_retried(monkeypatch, setting):
    provider = _ScriptedProvider(
        [ProviderError("bad key", code=ProviderErrorCode.AUTHENTICATION_ERROR, retryable=False)]
    )
    _install(monkeypatch, provider)
    setting("llm_max_retries", 4)

    with pytest.raises(llm_service.LLMError):
        llm_service.generate_text("q")
    assert provider.calls == 1


# ── Concurrency gate ──────────────────────────────────────────────────────


def test_concurrency_gate_bounds_simultaneous_calls(monkeypatch, setting):
    setting("llm_max_concurrency", 2)
    reliability.reset_reliability_state()

    state = {"inflight": 0, "max": 0}
    lock = threading.Lock()

    class _SlowProvider:
        name = "ollama"
        model = "slow-model"

        def generate_text(self, prompt):
            with lock:
                state["inflight"] += 1
                state["max"] = max(state["max"], state["inflight"])
            try:
                # ``time.sleep`` is patched to a no-op in these tests, so the
                # overlap window is created with a real event wait instead.
                threading.Event().wait(0.05)
                return "ok"
            finally:
                with lock:
                    state["inflight"] -= 1

        def generate_text_stream(self, prompt):
            yield self.generate_text(prompt)

    _install(monkeypatch, _SlowProvider())

    results: list[str] = []
    threads = [threading.Thread(target=lambda: results.append(llm_service.generate_text("q"))) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert results == ["ok"] * 6
    assert state["max"] <= 2


def test_queue_timeout_raises_and_is_counted():
    gate = reliability.ConcurrencyGate(1)
    reliability.reset_llm_stats()
    with gate.slot(1.0):
        with pytest.raises(ProviderError) as exc:
            with gate.slot(0.01):
                pass
    assert exc.value.code == ProviderErrorCode.PROVIDER_UNAVAILABLE
    assert exc.value.retryable is True
    assert reliability.snapshot_llm_stats()["queue_timeouts"] == 1


# ── Circuit breaker ───────────────────────────────────────────────────────


def test_circuit_breaker_opens_then_probes():
    breaker = reliability.CircuitBreaker(failure_threshold=2, cooldown_seconds=0.05)
    assert breaker.allow("ollama:m") is True
    breaker.record_failure("ollama:m")
    assert breaker.allow("ollama:m") is True
    breaker.record_failure("ollama:m")
    assert breaker.allow("ollama:m") is False

    threading.Event().wait(0.06)
    assert breaker.allow("ollama:m") is True  # single half-open probe
    assert breaker.allow("ollama:m") is False  # probe already in flight
    breaker.record_success("ollama:m")
    assert breaker.allow("ollama:m") is True


def test_open_circuit_skips_provider(monkeypatch, setting):
    setting("llm_circuit_failure_threshold", 1)
    setting("llm_circuit_cooldown_seconds", 60.0)
    reliability.reset_reliability_state()

    provider = _ScriptedProvider([ProviderError("down", code=ProviderErrorCode.PROVIDER_UNAVAILABLE, retryable=False)])
    _install(monkeypatch, provider)
    setting("llm_max_retries", 1)

    with pytest.raises(llm_service.LLMError):
        llm_service.generate_text("q")
    assert provider.calls == 1

    # Circuit is open: the next request must not reach the provider.
    with pytest.raises(llm_service.LLMError):
        llm_service.generate_text("q")
    assert provider.calls == 1
    assert reliability.snapshot_llm_stats()["circuit_rejections"] >= 1


# ── Fallback ──────────────────────────────────────────────────────────────


def _configure_fallback(setting):
    setting("llm_fallback_provider", "ollama")


def test_fallback_serves_quota_failure_with_same_prompt(monkeypatch, setting):
    primary = _ScriptedProvider(
        [_rate_limited(retryable=False, code=ProviderErrorCode.QUOTA_EXHAUSTED)],
        model="primary-model",
    )
    fallback = _ScriptedProvider(["fallback answer"], model="fallback-model")
    _install(monkeypatch, primary, fallback)
    _configure_fallback(setting)

    assert llm_service.generate_text("the exact prompt") == "fallback answer"
    assert primary.prompts == ["the exact prompt"]
    assert fallback.prompts == ["the exact prompt"]
    assert reliability.snapshot_llm_stats()["fallback_used"] == 1
    assert reliability.snapshot_llm_stats()["fallback_success"] == 1
    assert llm_service.get_llm_failure() is None


def test_no_fallback_without_configuration(monkeypatch, setting):
    primary = _ScriptedProvider(
        [_rate_limited(retryable=False, code=ProviderErrorCode.QUOTA_EXHAUSTED)]
    )
    _install(monkeypatch, primary)
    setting("llm_fallback_provider", None)

    with pytest.raises(llm_service.LLMError):
        llm_service.generate_text("q")
    assert primary.calls == 1


def test_fallback_not_used_for_authentication_error(monkeypatch, setting):
    primary = _ScriptedProvider(
        [ProviderError("bad key", code=ProviderErrorCode.AUTHENTICATION_ERROR, retryable=False)]
    )
    fallback = _ScriptedProvider(["should not run"], model="fallback-model")
    _install(monkeypatch, primary, fallback)
    _configure_fallback(setting)

    with pytest.raises(llm_service.LLMError):
        llm_service.generate_text("q")
    assert fallback.calls == 0


def test_fallback_failure_marks_request_failed(monkeypatch, setting):
    primary = _ScriptedProvider(
        [_rate_limited(retryable=False, code=ProviderErrorCode.QUOTA_EXHAUSTED)],
        model="primary-model",
    )
    fallback = _ScriptedProvider(
        [_rate_limited(retryable=False, code=ProviderErrorCode.QUOTA_EXHAUSTED)],
        model="fallback-model",
    )
    _install(monkeypatch, primary, fallback)
    _configure_fallback(setting)

    with pytest.raises(llm_service.LLMError):
        llm_service.generate_text("q")

    failure = llm_service.get_llm_failure()
    assert failure is not None
    assert failure["fallback_used"] is True
    assert failure["provider"] == "ollama"
    assert primary.calls == 1
    assert fallback.calls == 1


# ── Streaming ─────────────────────────────────────────────────────────────


def test_stream_retries_before_first_chunk(monkeypatch, setting):
    provider = _ScriptedProvider([_rate_limited(), ["a", "b"]])
    _install(monkeypatch, provider)
    setting("llm_max_retries", 2)

    assert list(llm_service.generate_text_stream("q")) == ["a", "b"]
    assert provider.calls == 2


def test_stream_does_not_retry_after_partial_output(monkeypatch, setting):
    class _Partial:
        name = "ollama"
        model = "partial-model"

        def __init__(self):
            self.calls = 0

        def generate_text(self, prompt):  # pragma: no cover
            return "ok"

        def generate_text_stream(self, prompt):
            self.calls += 1
            yield "partial"
            raise ProviderError("connection reset", code=ProviderErrorCode.PROVIDER_UNAVAILABLE, retryable=True)

    provider = _Partial()
    _install(monkeypatch, provider)
    setting("llm_max_retries", 3)

    received = []
    with pytest.raises(llm_service.LLMError):
        for chunk in llm_service.generate_text_stream("q"):
            received.append(chunk)

    assert received == ["partial"]
    assert provider.calls == 1
    assert llm_service.get_llm_failure()["code"] == ProviderErrorCode.PROVIDER_UNAVAILABLE


def test_stream_falls_back_when_configured(monkeypatch, setting):
    primary = _ScriptedProvider(
        [_rate_limited(retryable=False, code=ProviderErrorCode.QUOTA_EXHAUSTED)],
        model="primary-model",
    )
    fallback = _ScriptedProvider([["fallback", " stream"]], model="fallback-model")
    _install(monkeypatch, primary, fallback)
    _configure_fallback(setting)

    assert list(llm_service.generate_text_stream("q")) == ["fallback", " stream"]


# ── Success resets failure state ──────────────────────────────────────────


def test_success_clears_previous_failure(monkeypatch, setting):
    provider = _ScriptedProvider(["answer"])
    _install(monkeypatch, provider)
    llm_service._LLM_FAILURE.set({"code": "RATE_LIMITED"})

    assert llm_service.generate_text("q") == "answer"
    assert llm_service.get_llm_failure() is None


def test_ollama_quota_body_classified_through_decode(monkeypatch):
    from backend.services.providers import ollama

    response = httpx.Response(
        429,
        text="you (someone) have reached your monthly usage limit; add usage credits",
    )
    with pytest.raises(ProviderError) as exc:
        ollama.OllamaLLMProvider()._decode_response(response, {})
    assert exc.value.code == ProviderErrorCode.QUOTA_EXHAUSTED
    assert exc.value.retryable is False
