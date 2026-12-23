"""Groq provider — OpenAI-compatible Chat Completions over HTTP.

Configuration (see ``backend.config.Settings``):
  - GROQ_API_KEY       required to call the API
  - GROQ_MODEL         e.g. openai/gpt-oss-120b
  - GROQ_BASE_URL      e.g. https://api.groq.com/openai/v1
  - GROQ_TIMEOUT_SECONDS

The provider speaks the standard ``/chat/completions`` shape (non-streaming
JSON or ``text/event-stream`` chunks), so it can also serve any other
OpenAI-compatible endpoint configured through these settings.

Failures are translated into :class:`ProviderError` so the reliability layer
can retry burst rate limits, surface permanent authentication / model errors
without hammering the API, and move to the next provider in the chain only
when another backend could serve the same prompt.
"""

import json
import logging
import re

import httpx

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

# A daily token/request cap does not clear on a short retry window, so it is
# treated like an exhausted quota. Per-minute limits stay retryable.
_DAILY_LIMIT_PATTERNS = (
    r"\btokens? per day\b",
    r"\brequests? per day\b",
    r"\(tpd\)",
    r"\(rpd\)",
    r"\bdaily (?:token|request)",
)

# Groq reports per-minute limits as 429, and as 413 when the request alone
# exceeds the per-minute budget. Both mention TPM/RPM; neither is a context
# overflow, and the upgrade link in the same body must not read as a quota.
_BURST_LIMIT_RE = re.compile(
    r"(?:tokens?|requests?)\s+per\s+minute|\((?:tpm|rpm)\)"
)

_LIMIT_VALUES_RE = re.compile(
    r"limit\s+(\d+),?\s*used\s+(\d+),?\s*requested\s+(\d+)",
    re.IGNORECASE,
)

_CONTEXT_MARKERS = (
    "context length",
    "context window",
    "maximum context",
    "too many tokens",
    "prompt is too long",
    "reduce the length",
)

_DURATION_RE = re.compile(
    r"try again in\s+(?:(\d+(?:\.\d+)?)h)?\s*(?:(\d+(?:\.\d+)?)m)?\s*(?:(\d+(?:\.\d+)?)s)?"
)


def _looks_like_daily_limit(text: str) -> bool:
    lowered = (text or "").lower()
    return any(re.search(pattern, lowered) for pattern in _DAILY_LIMIT_PATTERNS)


def _looks_like_burst_limit(text: str) -> bool:
    return bool(_BURST_LIMIT_RE.search(text or ""))


def _request_exceeds_limit(text: str) -> bool:
    """True when the request alone is larger than the per-minute budget."""
    match = _LIMIT_VALUES_RE.search(text or "")
    if not match:
        return False
    limit, _used, requested = (int(value) for value in match.groups())
    return requested > limit


def _looks_like_context_overflow(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _CONTEXT_MARKERS)


def _duration_from_body(body: str) -> float | None:
    """Parse Groq's ``try again in 2h30m`` style hint into seconds."""
    match = _DURATION_RE.search((body or "").lower())
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    if hours is None and minutes is None and seconds is None:
        return None
    total = (
        float(hours or 0) * 3600.0
        + float(minutes or 0) * 60.0
        + float(seconds or 0)
    )
    return max(0.0, min(total, 900.0))


def _retry_after(response, body: str) -> float | None:
    """Honour the header first, then fall back to the documented body hint."""
    hinted = parse_retry_after(response, body)
    if hinted is not None:
        return hinted
    return _duration_from_body(body)


def _classify_failure(
    status_code: int,
    body: str,
    *,
    response=None,
) -> ProviderError:
    detail = (body or "")[:400]
    retry_after = _retry_after(response, detail)

    # Per-minute limits are checked first: Groq's body also links to billing,
    # which would otherwise be mistaken for an exhausted quota.
    if status_code in (413, 429) and _looks_like_burst_limit(detail):
        # A request that on its own exceeds the per-minute budget can never
        # succeed by waiting, so it fails fast and hands off to the next
        # provider instead of burning the retry budget.
        retryable = status_code != 413 and not _request_exceeds_limit(detail)
        return ProviderError(
            f"Groq rate limited (HTTP {status_code}): {detail}",
            code=ProviderErrorCode.RATE_LIMITED,
            retryable=retryable,
            retry_after=retry_after,
            fallback_eligible=True,
        )
    if status_code == 429:
        if _looks_like_daily_limit(detail) or looks_like_quota_exhaustion(detail):
            return ProviderError(
                f"Groq quota exhausted (HTTP 429): {detail}",
                code=ProviderErrorCode.QUOTA_EXHAUSTED,
                retryable=False,
                retry_after=retry_after,
                fallback_eligible=True,
            )
        return ProviderError(
            f"Groq rate limited (HTTP 429): {detail}",
            code=ProviderErrorCode.RATE_LIMITED,
            retryable=True,
            retry_after=retry_after,
            fallback_eligible=True,
        )
    if status_code in (401, 403) or looks_like_auth_failure(detail):
        return ProviderError(
            f"Groq authentication failed (HTTP {status_code}): {detail}",
            code=ProviderErrorCode.AUTHENTICATION_ERROR,
            retryable=False,
            fallback_eligible=False,
        )
    if status_code == 404:
        # An unknown or retired model id cannot be fixed by retrying.
        return ProviderError(
            f"Groq model unavailable (HTTP 404): {detail}",
            code=ProviderErrorCode.INVALID_REQUEST,
            retryable=False,
            fallback_eligible=False,
        )
    if status_code in (400, 413, 422) and _looks_like_context_overflow(detail):
        return ProviderError(
            f"Groq context overflow (HTTP {status_code}): {detail}",
            code=ProviderErrorCode.CONTEXT_TOO_LARGE,
            retryable=False,
            fallback_eligible=False,
        )
    if status_code >= 500:
        return ProviderError(
            f"Groq unavailable (HTTP {status_code}): {detail}",
            code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
            retryable=True,
        )
    return ProviderError(
        f"Groq request failed (HTTP {status_code}): {detail}",
        code=ProviderErrorCode.INVALID_REQUEST,
        retryable=False,
        fallback_eligible=False,
    )


def _error_from_body(data: dict) -> ProviderError | None:
    """Classify an ``{"error": {...}}`` payload surfaced with HTTP 200."""
    error = data.get("error")
    if not error:
        return None
    if isinstance(error, dict):
        message = str(error.get("message") or error)
        status = error.get("code") or error.get("status")
    else:
        message = str(error)
        status = None
    try:
        status_code = int(status)
    except (TypeError, ValueError):
        status_code = 400
    return _classify_failure(status_code, message)


class GroqLLMProvider:
    """Text generation through Groq's OpenAI-compatible Chat Completions API."""

    name = "groq"

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float | None = None,
    ):
        self.model = model or settings.groq_model
        self._base_url = (base_url or settings.groq_base_url).rstrip("/")
        self._api_key = api_key or settings.groq_api_key
        self._timeout = timeout if timeout is not None else settings.groq_timeout_seconds
        self._client = client or httpx.Client(
            timeout=self._timeout,
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
        )

    def close(self) -> None:
        if self._client and not self._client.is_closed:
            self._client.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def _headers(self, *, stream: bool = False) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key or ''}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
        }

    def _require_key(self) -> None:
        if not self._api_key:
            raise ProviderError(
                "Groq API key is not configured.",
                code=ProviderErrorCode.AUTHENTICATION_ERROR,
                retryable=False,
                fallback_eligible=False,
            )

    def _payload(self, prompt: str, *, stream: bool) -> dict:
        return {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": stream,
        }

    def _decode_response(self, response: httpx.Response) -> dict:
        if response.status_code >= 400:
            body = response.text[:400]
            raise _classify_failure(response.status_code, body, response=response)
        try:
            data = response.json()
        except Exception as exc:
            raise ProviderError(
                f"Groq returned an unparsable response: {exc}",
                code=ProviderErrorCode.INVALID_RESPONSE,
                retryable=True,
            ) from exc
        if not isinstance(data, dict):
            raise ProviderError(
                "Groq returned an unexpected response shape.",
                code=ProviderErrorCode.INVALID_RESPONSE,
                retryable=True,
            )
        body_error = _error_from_body(data)
        if body_error is not None:
            raise body_error
        return data

    def generate_text(self, prompt: str) -> str:
        self._require_key()
        try:
            response = self._client.post(
                f"{self._base_url}/chat/completions",
                headers=self._headers(),
                json=self._payload(prompt, stream=False),
            )
            data = self._decode_response(response)
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"Groq request timed out: {exc}",
                code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Groq request failed: {exc}",
                code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            ) from exc

        choices = data.get("choices") or []
        choice = choices[0] if choices else {}
        message = choice.get("message") or {}
        text = (message.get("content") or "").strip()
        finish_reason = choice.get("finish_reason")
        # ``length`` means decoding stopped at the output budget, not at a
        # finished answer, so the caller must not treat the text as complete.
        record_output_budget_exhausted(
            str(finish_reason or "").casefold() == "length"
        )
        if not text:
            raise ProviderError(
                f"Groq model '{self.model}' returned an empty response.",
                code=ProviderErrorCode.EMPTY_RESPONSE,
                retryable=True,
            )

        usage = data.get("usage") or {}
        record_provider_usage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
        logger.info(
            "groq_generate_completed",
            extra={
                "model": self.model,
                "finish_reason": finish_reason,
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "total_tokens": usage.get("total_tokens"),
            },
        )
        return text

    def generate_text_stream(self, prompt: str):
        """Generate text with streaming, yielding content deltas as they arrive."""
        self._require_key()
        finish_reason: str | None = None
        full_text = ""
        try:
            with self._client.stream(
                "POST",
                f"{self._base_url}/chat/completions",
                headers=self._headers(stream=True),
                json=self._payload(prompt, stream=True),
                timeout=self._timeout,
            ) as response:
                if response.status_code >= 400:
                    # The body must be read inside the stream context before
                    # the quota / auth markers can be classified.
                    response.read()
                    body = response.text[:400]
                    raise _classify_failure(
                        response.status_code, body, response=response
                    )

                for line in response.iter_lines():
                    chunk = self._decode_stream_line(line)
                    if chunk is None:
                        continue
                    if chunk == "__DONE__":
                        break
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    delta = choice.get("delta") or {}
                    piece = delta.get("content")
                    if piece:
                        full_text += piece
                        yield piece
                    if choice.get("finish_reason"):
                        finish_reason = choice.get("finish_reason")

        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"Groq streaming timed out: {exc}",
                code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Groq streaming failed: {exc}",
                code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            ) from exc

        record_output_budget_exhausted(
            str(finish_reason or "").casefold() == "length"
        )
        if not full_text.strip():
            raise ProviderError(
                f"Groq model '{self.model}' returned an empty streamed response.",
                code=ProviderErrorCode.EMPTY_RESPONSE,
                retryable=True,
            )

        logger.info(
            "groq_stream_completed",
            extra={"model": self.model, "finish_reason": finish_reason},
        )

    @staticmethod
    def _decode_stream_line(line) -> dict | str | None:
        """Decode one SSE line into a chunk dict, ``"__DONE__"``, or ``None``."""
        if isinstance(line, bytes):
            text = line.decode("utf-8", errors="replace")
        else:
            text = str(line or "")
        text = text.strip()
        if not text or not text.startswith("data:"):
            return None
        payload = text[len("data:"):].strip()
        if payload == "[DONE]":
            return "__DONE__"
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        body_error = _error_from_body(data)
        if body_error is not None:
            raise body_error
        return data
