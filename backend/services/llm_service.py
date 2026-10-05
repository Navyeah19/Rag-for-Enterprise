"""LLM service — provider-agnostic text generation.

The application talks to the ``generate_text`` entry point; the active
provider is chosen from configuration (``LLM_PROVIDER``). To add a provider,
implement the ``LLMProvider`` protocol and register it in ``_PROVIDERS``.

``parse_json_response`` is the shared JSON extractor used by the planner,
self-RAG and agent services to decode structured model output.
"""

import json
import logging
import re
import time
from threading import RLock

from backend.config import settings
from backend.services.providers.base import LLMProvider, ProviderError, ProviderErrorCode
from backend.services.providers.gemini import GeminiLLMProvider
from backend.services.providers.ollama import OllamaLLMProvider

logger = logging.getLogger(__name__)

# ProviderError is the public exception raised by the LLM service after
# retries are exhausted. Consumers catch it instead of provider-specific errors.
LLMError = ProviderError

_PROVIDERS = {
    "ollama": OllamaLLMProvider,
    "gemini": GeminiLLMProvider,
}

_provider: LLMProvider | None = None
_PROVIDER_LOCK = RLock()


def get_llm_provider() -> LLMProvider:
    """Return the configured LLM provider (cached)."""
    global _provider
    if _provider is None:
        with _PROVIDER_LOCK:
            if _provider is None:
                key = (settings.llm_provider or "ollama").strip().lower()
                provider_cls = _PROVIDERS.get(key)
                if provider_cls is None:
                    raise ValueError(
                        f"Unknown LLM_PROVIDER: {key}. Supported: {', '.join(_PROVIDERS)}."
                    )
                logger.info("llm_provider_selected", extra={"provider": key})
                _provider = provider_cls()
    return _provider


def generate_text(
    prompt: str,
    *,
    max_retries: int | None = None,
    retry_delay: float | None = None,
) -> str:
    """Generate text with the configured provider, retrying transient failures.

    Only retryable failures (empty responses, provider unavailability, rate
    limits) are retried; permanent failures such as context overflow surface
    immediately. Raises ``LLMError`` when the provider fails on every attempt.
    """
    provider = get_llm_provider()
    attempts = max_retries if max_retries is not None else settings.llm_max_retries
    delay = retry_delay if retry_delay is not None else settings.llm_retry_delay_seconds

    for attempt in range(1, attempts + 1):
        try:
            return provider.generate_text(prompt)
        except Exception as exc:
            code = getattr(exc, "code", ProviderErrorCode.APPLICATION_ERROR)
            retryable = bool(getattr(exc, "retryable", False))
            logger.warning(
                "llm_generation_failed",
                extra={
                    "provider": getattr(provider, "name", "unknown"),
                    "attempt": attempt,
                    "code": code,
                    "retryable": retryable,
                    "error": str(exc),
                },
            )
            if attempt >= attempts or not retryable:
                raise LLMError(
                    f"LLM generation failed after {attempt} attempt(s): {exc}"
                ) from exc
            time.sleep(delay * attempt)

    raise LLMError("LLM generation failed.")  # pragma: no cover


def generate_text_stream(
    prompt: str,
    *,
    max_retries: int | None = None,
    retry_delay: float | None = None,
):
    """Generate text with streaming, yielding chunks as they arrive.

    Only retryable failures are retried; permanent failures surface immediately.
    Raises ``LLMError`` when the provider fails on every attempt.
    """
    provider = get_llm_provider()
    attempts = max_retries if max_retries is not None else settings.llm_max_retries
    delay = retry_delay if retry_delay is not None else settings.llm_retry_delay_seconds

    for attempt in range(1, attempts + 1):
        try:
            return provider.generate_text_stream(prompt)
        except Exception as exc:
            code = getattr(exc, "code", ProviderErrorCode.APPLICATION_ERROR)
            retryable = bool(getattr(exc, "retryable", False))
            logger.warning(
                "llm_stream_failed",
                extra={
                    "provider": getattr(provider, "name", "unknown"),
                    "attempt": attempt,
                    "code": code,
                    "retryable": retryable,
                    "error": str(exc),
                },
            )
            if attempt >= attempts or not retryable:
                raise LLMError(
                    f"LLM streaming failed after {attempt} attempt(s): {exc}"
                ) from exc
            time.sleep(delay * attempt)

    raise LLMError("LLM streaming failed.")  # pragma: no cover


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
