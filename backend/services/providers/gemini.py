"""Gemini (Google AI) provider — kept for configuration flexibility.

This provider lazy-imports ``google-genai`` so the application can run
without the SDK when an Ollama (or other) provider is configured. It is only
active when ``LLM_PROVIDER=gemini`` / ``EMBEDDING_PROVIDER=gemini``, or when it
is selected as the fallback provider.

Failures are translated into :class:`ProviderError` so the reliability layer
can retry transient outages, surface a permanent quota/authentication failure
without hammering the API, and fall back only when another target could serve
the request. Model selection stays configuration-only.
"""

import logging
from threading import RLock

from backend.config import settings
from backend.services.llm_reliability import (
    looks_like_auth_failure,
    looks_like_quota_exhaustion,
    parse_retry_after,
)
from backend.services.providers.base import (
    ProviderError,
    ProviderErrorCode,
    record_output_budget_exhausted,
    record_provider_usage,
)

logger = logging.getLogger(__name__)

_CLIENTS: dict[str, object] = {}
_CLIENT_LOCK = RLock()

_CONTEXT_MARKERS = (
    "input token count",
    "exceeds the maximum number of tokens",
    "context window",
    "prompt is too long",
    "input is too long",
)

_AUTH_MARKERS = (
    "api key not valid",
    "api_key_invalid",
    "api key expired",
)


def _google_client(api_key: str | None = None):
    from google import genai

    return genai.Client(api_key=api_key or settings.google_api_key)


def _shared_client(api_key: str | None):
    """Return a cached GenAI client so its HTTP transport is reused."""
    resolved = api_key or settings.google_api_key
    cache_key = resolved or ""
    client = _CLIENTS.get(cache_key)
    if client is None:
        with _CLIENT_LOCK:
            client = _CLIENTS.get(cache_key)
            if client is None:
                from google import genai

                client = genai.Client(api_key=resolved)
                _CLIENTS[cache_key] = client
    return client


def _error_status(exc: Exception) -> int | None:
    code = getattr(exc, "code", None)
    if isinstance(code, bool):
        return None
    if isinstance(code, int):
        return code
    if isinstance(code, str) and code.isdigit():
        return int(code)
    return None


def _error_text(exc: Exception) -> str:
    message = getattr(exc, "message", None)
    if isinstance(message, str) and message:
        return message
    return str(exc)


def _error_headers(exc: Exception):
    """Adapt the SDK's HTTP metadata so ``Retry-After`` can be parsed."""
    response = getattr(exc, "sdk_http_response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None

    class _Headers:
        pass

    shim = _Headers()
    shim.headers = headers
    return shim


def _looks_like_auth(exc: Exception, text: str) -> bool:
    lowered = text.lower()
    return looks_like_auth_failure(text) or any(
        marker in lowered for marker in _AUTH_MARKERS
    )


def _looks_like_context_overflow(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _CONTEXT_MARKERS)


def _classify_api_error(exc: Exception) -> ProviderError:
    """Translate a google-genai API error into the shared typed error."""
    text = _error_text(exc)
    detail = f"{text[:400]}"
    status = _error_status(exc)
    retry_after = parse_retry_after(_error_headers(exc), detail)

    if status == 429:
        if looks_like_quota_exhaustion(detail):
            return ProviderError(
                f"Gemini quota exhausted (HTTP 429): {detail}",
                code=ProviderErrorCode.QUOTA_EXHAUSTED,
                retryable=False,
                retry_after=retry_after,
                fallback_eligible=True,
            )
        return ProviderError(
            f"Gemini rate limited (HTTP 429): {detail}",
            code=ProviderErrorCode.RATE_LIMITED,
            retryable=True,
            retry_after=retry_after,
            fallback_eligible=True,
        )
    if status in (401, 403) or _looks_like_auth(exc, detail):
        return ProviderError(
            f"Gemini authentication failed (HTTP {status}): {detail}",
            code=ProviderErrorCode.AUTHENTICATION_ERROR,
            retryable=False,
            fallback_eligible=False,
        )
    if status == 404:
        # A retired/unknown model id cannot be fixed by retrying or by
        # switching provider, so it fails fast with a configuration error.
        return ProviderError(
            f"Gemini model unavailable (HTTP 404): {detail}",
            code=ProviderErrorCode.INVALID_REQUEST,
            retryable=False,
            fallback_eligible=False,
        )
    if status == 400 and _looks_like_context_overflow(detail):
        return ProviderError(
            f"Gemini context overflow (HTTP 400): {detail}",
            code=ProviderErrorCode.CONTEXT_TOO_LARGE,
            retryable=False,
            fallback_eligible=False,
        )
    if status is not None and status >= 500:
        return ProviderError(
            f"Gemini unavailable (HTTP {status}): {detail}",
            code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
            retryable=True,
        )
    return ProviderError(
        f"Gemini request failed (HTTP {status}): {detail}",
        code=ProviderErrorCode.INVALID_REQUEST,
        retryable=False,
        fallback_eligible=False,
    )


def _as_provider_error(exc: Exception) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    status = _error_status(exc)
    if status is not None or getattr(exc, "status", None):
        return _classify_api_error(exc)
    return ProviderError(
        f"Gemini request failed: {str(exc)[:400]}",
        code=ProviderErrorCode.APPLICATION_ERROR,
        retryable=False,
        fallback_eligible=True,
    )


def _finish_reason_names(response) -> list[str]:
    names: list[str] = []
    for candidate in getattr(response, "candidates", None) or []:
        reason = getattr(candidate, "finish_reason", None)
        if reason is None:
            continue
        name = getattr(reason, "name", None) or str(reason)
        names.append(str(name).upper())
    return names


def _record_finish_reason(response) -> None:
    record_output_budget_exhausted(
        any("MAX_TOKENS" in name for name in _finish_reason_names(response))
    )


def _usage_extra(response) -> dict:
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return {}
    return {
        "prompt_token_count": getattr(usage, "prompt_token_count", None),
        "candidates_token_count": getattr(usage, "candidates_token_count", None),
        "total_token_count": getattr(usage, "total_token_count", None),
    }


class GeminiLLMProvider:
    """Text generation through the Google GenAI SDK."""

    name = "gemini"

    def __init__(self, *, model: str | None = None, api_key: str | None = None):
        self.model = model or settings.generation_model
        self._api_key = api_key or settings.google_api_key

    def generate_text(self, prompt: str) -> str:
        client = _shared_client(self._api_key)
        try:
            response = client.models.generate_content(
                model=self.model,
                contents=prompt,
            )
        except Exception as exc:
            raise _as_provider_error(exc) from exc

        _record_finish_reason(response)
        usage = getattr(response, "usage_metadata", None)
        if usage is not None:
            record_provider_usage(
                getattr(usage, "prompt_token_count", None),
                getattr(usage, "candidates_token_count", None),
            )
        text = (getattr(response, "text", None) or "").strip()
        if not text:
            raise ProviderError(
                f"Gemini model '{self.model}' returned an empty response.",
                code=ProviderErrorCode.EMPTY_RESPONSE,
                retryable=True,
            )

        logger.info(
            "gemini_generate_completed",
            extra={"model": self.model, **_usage_extra(response)},
        )
        return text

    def generate_text_stream(self, prompt: str):
        """Generate text with streaming, yielding chunks as they arrive."""
        client = _shared_client(self._api_key)
        full_text = ""
        finish_reasons: list[str] = []
        try:
            # google-genai exposes streaming as a separate method; passing
            # ``stream=True`` to ``generate_content`` raises TypeError.
            response = client.models.generate_content_stream(
                model=self.model,
                contents=prompt,
            )
            for chunk in response:
                chunk_text = getattr(chunk, "text", None)
                if chunk_text:
                    full_text += chunk_text
                    yield chunk_text
                for candidate in getattr(chunk, "candidates", None) or []:
                    reason = getattr(candidate, "finish_reason", None)
                    if reason is not None:
                        finish_reasons.append(
                            str(getattr(reason, "name", None) or reason).upper()
                        )
        except Exception as exc:
            raise _as_provider_error(exc) from exc

        record_output_budget_exhausted(
            any("MAX_TOKENS" in name for name in finish_reasons)
        )
        if not full_text.strip():
            raise ProviderError(
                f"Gemini model '{self.model}' returned an empty streamed response.",
                code=ProviderErrorCode.EMPTY_RESPONSE,
                retryable=True,
            )

        logger.info("gemini_stream_completed", extra={"model": self.model})


class GeminiEmbeddingProvider:
    """Embeddings through the Google GenAI SDK."""

    name = "gemini"

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        client = _google_client()
        response = client.models.embed_content(
            model=settings.embedding_model,
            contents=texts,
            config={"output_dimensionality": settings.embedding_dimensions},
        )
        return [list(map(float, emb.values)) for emb in response.embeddings]
