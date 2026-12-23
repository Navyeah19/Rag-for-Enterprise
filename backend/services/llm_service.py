"""LLM service — provider-agnostic text generation.

The application talks to the ``generate_text`` entry point; the active
provider is chosen from configuration (``LLM_PROVIDER``). To add a provider,
implement the ``LLMProvider`` protocol and register it in ``_PROVIDERS``.

Reliability policy (see :mod:`backend.services.llm_reliability`):
  * bounded exponential backoff with jitter, honouring ``Retry-After``;
  * one global concurrency gate so live chat and benchmarks cannot open an
    unbounded number of simultaneous provider calls;
  * a per-provider/model circuit breaker that stops hammering a failing target;
  * an optional fallback provider/model, used only for eligible failures.

``parse_json_response`` is the shared JSON extractor used by the planner,
self-RAG and agent services to decode structured model output.
"""

import json
import logging
import re
import time
from contextvars import ContextVar
from pathlib import Path
from threading import RLock

from backend.config import settings
from backend.services import llm_reliability as reliability
from backend.services.llm_reliability import (
    friendly_llm_message,
    get_circuit_breaker,
    get_llm_gate,
    retry_delay_for,
    stats,
)
from backend.services.providers.base import (
    LLMProvider,
    ProviderError,
    ProviderErrorCode,
    clear_provider_usage,
    get_provider_usage,
)
from backend.services.providers.gemini import GeminiLLMProvider
from backend.services.providers.groq import GroqLLMProvider
from backend.services.providers.ollama import OllamaLLMProvider

logger = logging.getLogger(__name__)

# ProviderError is the public exception raised by the LLM service after
# retries are exhausted. Consumers catch it instead of provider-specific errors.
LLMError = ProviderError

_PROVIDERS = {
    "ollama": OllamaLLMProvider,
    "gemini": GeminiLLMProvider,
    "groq": GroqLLMProvider,
}

_provider: LLMProvider | None = None
_fallback_provider: LLMProvider | None = None
_fallback_providers: list[LLMProvider] | None = None
_PROVIDER_LOCK = RLock()
_runtime_selection: dict | None = None

_LLM_RETRY_COUNT: ContextVar[int] = ContextVar("llm_retry_count", default=0)
_LLM_RETRY_TIME_MS: ContextVar[float] = ContextVar("llm_retry_time_ms", default=0.0)
# The provider failure that ended the last generation in this context, if any.
# Callers use it to avoid persisting an error message as a real answer.
_LLM_FAILURE: ContextVar[dict | None] = ContextVar("llm_failure", default=None)
# The ``provider:model`` target that actually produced the last successful
# generation in this context. Recorded so an answer can be attributed to the
# provider that generated it, including when a fallback provider was used.
_LLM_PROVIDER_USED: ContextVar[str | None] = ContextVar("llm_provider_used", default=None)


def increment_llm_retry_count(delta: int = 1) -> None:
    """Increment the per-request LLM retry counter."""
    current = _LLM_RETRY_COUNT.get()
    _LLM_RETRY_COUNT.set(current + delta)


def increment_llm_retry_time_ms(delta_ms: float) -> None:
    """Increment the per-request LLM total retry wait time (ms)."""
    current = _LLM_RETRY_TIME_MS.get()
    _LLM_RETRY_TIME_MS.set(current + delta_ms)


def get_llm_retry_count() -> int:
    """Return the current per-request LLM retry count."""
    return _LLM_RETRY_COUNT.get()


def get_llm_retry_time_ms() -> float:
    """Return the current per-request total LLM retry wait time in ms."""
    return _LLM_RETRY_TIME_MS.get()


def clear_llm_failure() -> None:
    _LLM_FAILURE.set(None)


def get_llm_failure() -> dict | None:
    """Return the provider failure recorded for the last generation, if any."""
    return _LLM_FAILURE.get()


def clear_llm_provider_used() -> None:
    _LLM_PROVIDER_USED.set(None)


def get_llm_provider_used() -> str | None:
    """Return the ``provider:model`` target that produced the last answer."""
    return _LLM_PROVIDER_USED.get()


def get_llm_provider() -> LLMProvider:
    """Return the configured LLM provider (cached)."""
    global _provider, _runtime_selection
    if _provider is None:
        with _PROVIDER_LOCK:
            if _provider is None:
                _runtime_selection = _runtime_selection or _read_runtime_selection()
                key = (_runtime_selection or {}).get("provider") or (settings.llm_provider or "ollama").strip().lower()
                model = (_runtime_selection or {}).get("model")
                _provider = _make_provider(key, model)
                logger.info("llm_provider_selected", extra={"provider": key})
    return _provider


def _make_provider(provider: str, model: str | None = None) -> LLMProvider:
    key = (provider or "").strip().lower()
    provider_cls = _PROVIDERS.get(key)
    if provider_cls is None:
        raise ValueError(f"Unknown LLM provider '{key}'. Supported: {', '.join(_PROVIDERS)}.")
    if key == "ollama":
        return provider_cls(model=model or settings.generation_model)
    if key == "gemini":
        api_key = settings.google_api_key or settings.llm_fallback_api_key
        if not api_key:
            raise ValueError("Google Gemini is not configured with an API key.")
        return provider_cls(model=model or settings.generation_model, api_key=api_key)
    if key == "groq":
        api_key = settings.groq_api_key or settings.llm_fallback_api_key
        if not api_key:
            raise ValueError("Groq is not configured with an API key.")
        return provider_cls(model=model or settings.groq_model, api_key=api_key)
    return provider_cls()


def _runtime_selection_path() -> Path:
    return Path(settings.data_dir) / "llm_runtime_selection.json"


def _read_runtime_selection() -> dict | None:
    try:
        value = json.loads(_runtime_selection_path().read_text(encoding="utf-8"))
        return value if isinstance(value, dict) and value.get("provider") and value.get("model") else None
    except (OSError, ValueError, TypeError):
        return None


def configured_model_options() -> list[dict]:
    """Return configured primary/fallback models without exposing credentials."""
    options: list[dict] = []

    def add(provider: str, model: str | None) -> None:
        if provider not in _PROVIDERS or not model:
            return
        if provider == "gemini" and not settings.google_api_key and not settings.llm_fallback_api_key:
            return
        if provider == "groq" and not (settings.groq_api_key or settings.llm_fallback_api_key):
            return
        item = {"provider": provider, "model": model}
        if item not in options:
            options.append(item)

    primary = (settings.llm_provider or "ollama").strip().lower()
    add(primary, settings.groq_model if primary == "groq" else settings.generation_model)
    chain = (settings.llm_fallback_chain or settings.llm_fallback_provider or "").split(",")
    for raw in chain:
        provider = raw.strip().lower()
        model = settings.groq_model if provider == "groq" else (settings.llm_fallback_model or settings.generation_model)
        add(provider, model)
    current = _runtime_selection or _read_runtime_selection()
    if current:
        add(str(current.get("provider", "")), str(current.get("model", "")))
    return options


def active_model_selection() -> dict:
    provider = get_llm_provider()
    return {"provider": _provider_name(provider), "model": getattr(provider, "model", settings.generation_model)}


def switch_primary_model(provider: str, model: str) -> dict:
    """Switch the primary model to a configured primary or fallback target."""
    global _provider, _runtime_selection
    target = {"provider": (provider or "").strip().lower(), "model": (model or "").strip()}
    if target not in configured_model_options():
        raise ValueError("Choose a model that is already configured as a primary or fallback provider.")
    with _PROVIDER_LOCK:
        candidate = _make_provider(target["provider"], target["model"])
        _runtime_selection = target
        path = _runtime_selection_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(target), encoding="utf-8")
        temp.replace(path)
        _provider = candidate
    return target


def get_fallback_provider() -> LLMProvider | None:
    """Return the configured fallback provider, or ``None`` when unset.

    Fallback is entirely opt-in: without ``LLM_FALLBACK_PROVIDER`` (or
    ``LLM_FALLBACK_CHAIN``) no second model is ever contacted.
    """
    global _fallback_provider
    key = (settings.llm_fallback_provider or "").strip().lower()
    if not key:
        return None
    if _fallback_provider is None:
        with _PROVIDER_LOCK:
            if _fallback_provider is None:
                built = _build_fallback_provider(key)
                if built is None:
                    return None
                _fallback_provider = built
                logger.info("llm_fallback_provider_selected", extra={"provider": key})
    return _fallback_provider


def _build_fallback_provider(key: str) -> LLMProvider | None:
    """Construct one provider from its own configuration block."""
    provider_cls = _PROVIDERS.get(key)
    if provider_cls is None:
        logger.warning(
            "llm_fallback_ignored_unknown_provider",
            extra={"provider": key},
        )
        return None
    if key == "ollama":
        return provider_cls(
            model=settings.llm_fallback_model,
            base_url=settings.llm_fallback_base_url,
        )
    if key == "gemini":
        return provider_cls(
            model=settings.llm_fallback_model,
            api_key=settings.llm_fallback_api_key,
        )
    if key == "groq":
        return provider_cls(
            model=settings.groq_model,
            base_url=settings.groq_base_url,
            api_key=settings.groq_api_key,
        )
    return provider_cls()  # pragma: no cover - future providers


def _fallback_chain_keys() -> list[str]:
    """Return the configured fallback providers in order, de-duplicated.

    ``LLM_FALLBACK_CHAIN`` (e.g. ``groq,gemini``) wins when present. Without
    it the legacy single ``LLM_FALLBACK_PROVIDER`` is honoured so existing
    deployments keep working unchanged.
    """
    raw = (settings.llm_fallback_chain or "").strip()
    if raw:
        keys = [part.strip().lower() for part in raw.split(",") if part.strip()]
    else:
        legacy = (settings.llm_fallback_provider or "").strip().lower()
        keys = [legacy] if legacy else []
    ordered: list[str] = []
    for key in keys:
        if key not in ordered:
            ordered.append(key)
    return ordered


def get_fallback_providers() -> list[LLMProvider]:
    """Return every configured fallback provider, in chain order."""
    global _fallback_providers
    keys = _fallback_chain_keys()
    if not keys:
        return []
    if not (settings.llm_fallback_chain or "").strip():
        # Legacy single-provider mode keeps using ``_fallback_provider`` so
        # existing overrides (and tests) still apply.
        single = get_fallback_provider()
        return [single] if single is not None else []
    if _fallback_providers is None:
        with _PROVIDER_LOCK:
            if _fallback_providers is None:
                built: list[LLMProvider] = []
                for key in keys:
                    provider = _build_fallback_provider(key)
                    if provider is not None:
                        built.append(provider)
                _fallback_providers = built
                logger.info(
                    "llm_fallback_chain_selected",
                    extra={
                        "chain": [_target_key(provider) for provider in built],
                    },
                )
    return list(_fallback_providers)


def _target_key(provider: LLMProvider) -> str:
    model = getattr(provider, "model", None)
    if not isinstance(model, str) or not model:
        model = settings.generation_model
    return f"{getattr(provider, 'name', 'unknown')}:{model}"


def _provider_name(provider: LLMProvider) -> str:
    return str(getattr(provider, "name", "unknown"))


def _record_usage_safely(provider, prompt: str, completion: str = "", *, success: bool) -> None:
    try:
        from backend.services.llm_usage_service import record_call

        record_call(
            _provider_name(provider),
            getattr(provider, "model", "unknown"),
            prompt,
            completion,
            success=success,
            usage=get_provider_usage(),
        )
    except Exception:
        # Usage telemetry must never block a user generation or change retries.
        logger.exception("llm_usage_record_failed")


def _targets() -> list[tuple[bool, LLMProvider]]:
    """Return ``(is_fallback, provider)`` pairs to try, in order."""
    primary = get_llm_provider()
    targets: list[tuple[bool, LLMProvider]] = [(False, primary)]
    seen = {_target_key(primary)}
    for provider in get_fallback_providers():
        target = _target_key(provider)
        if target in seen:
            logger.warning(
                "llm_fallback_matches_primary_ignored",
                extra={"target": target},
            )
            continue
        seen.add(target)
        targets.append((True, provider))
    return targets


# A context overflow is a prompt-shape problem: every provider in the chain
# would reject the same prompt, so the chain stops instead of repeating it.
_CHAIN_TERMINAL_CODES = frozenset({ProviderErrorCode.CONTEXT_TOO_LARGE})


def _can_advance_chain(
    index: int,
    targets: list[tuple[bool, LLMProvider]],
    exc: Exception,
) -> bool:
    """Whether a later provider may still serve after ``exc``.

    The primary keeps the existing policy: fall back only for eligible
    failures (never on authentication / invalid-model errors). A fallback
    provider that fails with a replacement-eligible error advances to the
    next provider in the chain, but is never retried itself.
    """
    if index + 1 >= len(targets):
        return False
    if getattr(exc, "code", None) in _CHAIN_TERMINAL_CODES:
        return False
    if index == 0:
        return bool(getattr(exc, "fallback_eligible", False))
    return True


def _attempts_for(max_retries: int | None) -> int:
    value = max_retries if max_retries is not None else settings.llm_max_retries
    return max(1, int(value))


def _record_failure(exc: Exception, provider_name: str, *, fallback_used: bool) -> dict:
    code = getattr(exc, "code", ProviderErrorCode.APPLICATION_ERROR)
    payload = {
        "code": code,
        "message": friendly_llm_message(code),
        "retryable": bool(getattr(exc, "retryable", False)),
        "provider": provider_name,
        "fallback_used": fallback_used,
        "detail": str(exc)[:300],
    }
    _LLM_FAILURE.set(payload)
    return payload


def _note_failure_stats(exc: Exception) -> None:
    stats.incr("failures")
    code = getattr(exc, "code", ProviderErrorCode.APPLICATION_ERROR)
    if code == ProviderErrorCode.RATE_LIMITED:
        stats.incr("rate_limited")
    elif code == ProviderErrorCode.QUOTA_EXHAUSTED:
        stats.incr("quota_exhausted")


def _run_with_retries(
    provider: LLMProvider,
    prompt: str,
    attempts: int,
    delay: float,
) -> str:
    """Run one provider target with bounded backoff. Raises the last error."""
    breaker = get_circuit_breaker()
    key = _target_key(provider)
    last_exc: Exception | None = None

    for attempt in range(1, attempts + 1):
        if not breaker.allow(key):
            raise ProviderError(
                f"LLM provider {key} is cooling down after repeated failures.",
                code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
                retryable=False,
            )
        entered_gate = False
        try:
            with get_llm_gate().slot(settings.llm_queue_timeout_seconds, label=key):
                entered_gate = True
                stats.incr("calls")
                clear_provider_usage()
                text = provider.generate_text(prompt)
            _record_usage_safely(provider, prompt, text, success=True)
        except Exception as exc:
            last_exc = exc
            if entered_gate:
                _record_usage_safely(provider, prompt, success=False)
            code = getattr(exc, "code", ProviderErrorCode.APPLICATION_ERROR)
            retryable = bool(getattr(exc, "retryable", False))
            _note_failure_stats(exc)
            breaker.record_failure(key)
            logger.warning(
                "llm_generation_failed",
                extra={
                    "provider": _provider_name(provider),
                    "target": key,
                    "attempt": attempt,
                    "code": code,
                    "retryable": retryable,
                    "error": str(exc)[:300],
                },
            )
            # Queue saturation says every slot is busy; another immediate
            # attempt only adds load, so it is not charged against retries.
            if not entered_gate or not retryable or attempt >= attempts:
                raise
            wait_s = retry_delay_for(attempt, exc, delay)
            stats.incr("retries")
            increment_llm_retry_count(1)
            increment_llm_retry_time_ms(wait_s * 1000.0)
            time.sleep(wait_s)
        else:
            breaker.record_success(key)
            stats.incr("successes")
            return text

    raise last_exc or ProviderError("LLM generation failed.")  # pragma: no cover


def _error_from_last(exc: Exception, prefix: str) -> ProviderError:
    return LLMError(
        f"{prefix}: {exc}",
        code=getattr(exc, "code", ProviderErrorCode.APPLICATION_ERROR),
        retryable=bool(getattr(exc, "retryable", False)),
        fallback_eligible=False,
        retry_after=getattr(exc, "retry_after", None),
    )


def generate_text(
    prompt: str,
    *,
    max_retries: int | None = None,
    retry_delay: float | None = None,
) -> str:
    """Generate text with the configured provider, retrying transient failures.

    Only retryable failures (empty responses, provider unavailability, rate
    limits) are retried; permanent failures such as context overflow or
    authentication errors surface immediately. When a fallback provider is
    configured it is tried only for failures marked fallback-eligible.
    Raises ``LLMError`` when every eligible target fails.
    """
    clear_llm_failure()
    clear_llm_provider_used()
    attempts = _attempts_for(max_retries)
    delay = retry_delay if retry_delay is not None else settings.llm_retry_delay_seconds
    targets = _targets()
    fallback_used = False

    for index, (is_fallback, provider) in enumerate(targets):
        try:
            text = _run_with_retries(provider, prompt, attempts, delay)
        except Exception as exc:
            can_fallback = _can_advance_chain(index, targets, exc)
            if can_fallback:
                fallback_used = True
                stats.incr("fallback_used")
                logger.warning(
                    "llm_fallback_activated",
                    extra={
                        "from": _target_key(provider),
                        "to": _target_key(targets[index + 1][1]),
                        "code": getattr(exc, "code", None),
                    },
                )
                continue
            _record_failure(exc, _provider_name(provider), fallback_used=fallback_used)
            raise _error_from_last(exc, "LLM generation failed") from exc
        if is_fallback:
            stats.incr("fallback_success")
        _LLM_PROVIDER_USED.set(_target_key(provider))
        return text

    raise LLMError("LLM generation failed.")  # pragma: no cover


def generate_text_stream(
    prompt: str,
    *,
    max_retries: int | None = None,
    retry_delay: float | None = None,
):
    """Generate text with streaming, yielding chunks as they arrive.

    A failure before the first chunk is retried (and then fall back, if
    configured). Once output has been yielded a retry would duplicate text,
    so the error is surfaced instead.
    """
    clear_llm_failure()
    clear_llm_provider_used()
    attempts = _attempts_for(max_retries)
    delay = retry_delay if retry_delay is not None else settings.llm_retry_delay_seconds
    targets = _targets()

    def _iterate():
        fallback_used = False
        for index, (is_fallback, provider) in enumerate(targets):
            breaker = get_circuit_breaker()
            key = _target_key(provider)
            last_exc: Exception | None = None
            attempt = 1

            while attempt <= attempts:
                if not breaker.allow(key):
                    last_exc = ProviderError(
                        f"LLM provider {key} is cooling down after repeated failures.",
                        code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
                        retryable=False,
                    )
                    break
                produced = False
                entered_gate = False
                streamed_text: list[str] = []
                try:
                    with get_llm_gate().slot(
                        settings.llm_queue_timeout_seconds, label=key
                    ):
                        entered_gate = True
                        stats.incr("calls")
                        clear_provider_usage()
                        for chunk in provider.generate_text_stream(prompt):
                            if not produced:
                                produced = True
                                breaker.record_success(key)
                            streamed_text.append(chunk)
                            yield chunk
                    if not produced:
                        raise ProviderError(
                            f"LLM provider {key} returned an empty stream.",
                            code=ProviderErrorCode.EMPTY_RESPONSE,
                            retryable=True,
                        )
                    _record_usage_safely(provider, prompt, "".join(streamed_text), success=True)
                except Exception as exc:
                    last_exc = exc
                    if entered_gate:
                        _record_usage_safely(provider, prompt, "".join(streamed_text), success=False)
                    code = getattr(exc, "code", ProviderErrorCode.APPLICATION_ERROR)
                    retryable = bool(getattr(exc, "retryable", False))
                    _note_failure_stats(exc)
                    breaker.record_failure(key)
                    logger.warning(
                        "llm_stream_failed",
                        extra={
                            "provider": _provider_name(provider),
                            "target": key,
                            "attempt": attempt,
                            "code": code,
                            "retryable": retryable,
                            "partial_output": produced,
                            "error": str(exc)[:300],
                        },
                    )
                    if produced:
                        _record_failure(
                            exc, _provider_name(provider), fallback_used=fallback_used
                        )
                        raise _error_from_last(exc, "LLM streaming failed") from exc
                    if not entered_gate or not retryable or attempt >= attempts:
                        break
                    wait_s = retry_delay_for(attempt, exc, delay)
                    stats.incr("retries")
                    increment_llm_retry_count(1)
                    increment_llm_retry_time_ms(wait_s * 1000.0)
                    time.sleep(wait_s)
                    attempt += 1
                else:
                    stats.incr("successes")
                    if is_fallback:
                        stats.incr("fallback_success")
                    _LLM_PROVIDER_USED.set(key)
                    return

            can_fallback = _can_advance_chain(index, targets, last_exc)
            if can_fallback:
                fallback_used = True
                stats.incr("fallback_used")
                logger.warning(
                    "llm_fallback_activated",
                    extra={
                        "from": key,
                        "to": _target_key(targets[index + 1][1]),
                        "code": getattr(last_exc, "code", None),
                        "stream": True,
                    },
                )
                continue
            _record_failure(
                last_exc, _provider_name(provider), fallback_used=fallback_used
            )
            raise _error_from_last(last_exc, "LLM streaming failed") from last_exc

        raise LLMError("LLM streaming failed.")  # pragma: no cover

    return _iterate()


def parse_json_response(text: str) -> dict | None:
    """Best-effort extraction of a JSON object from an LLM response.

    Handles responses that contain surrounding prose, code fences or
    reasoning tokens by falling back to a ``{ ... }`` scan.
    """
    if not text:
        return None

    cleaned = text.strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{[\s\S]*\}", cleaned)
    if match:
        try:
            parsed = json.loads(match.group())
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return None
    return None


# Re-exported so callers can inspect counters without importing the private
# reliability module.
def llm_stats_snapshot() -> dict:
    return reliability.snapshot_llm_stats()
