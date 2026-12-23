"""Provider contracts shared by all LLM / embedding implementations."""

from contextvars import ContextVar
from typing import Protocol, runtime_checkable


# Set by a provider on every generation so the caller can tell an answer the
# model finished from one the output budget cut off mid-sentence. Providers
# write it unconditionally (True or False) because a server reuses one worker
# thread across requests, and a stale flag would brand the next answer
# incomplete.
_OUTPUT_BUDGET_EXHAUSTED: ContextVar[bool] = ContextVar(
    "llm_output_budget_exhausted", default=False
)
_PROVIDER_USAGE: ContextVar[dict | None] = ContextVar("llm_provider_usage", default=None)


def record_output_budget_exhausted(exhausted: bool) -> None:
    """Record whether the latest generation stopped because its output budget ran out."""
    _OUTPUT_BUDGET_EXHAUSTED.set(bool(exhausted))


def output_budget_exhausted() -> bool:
    """True when the most recent generation in this context hit its output limit."""
    return _OUTPUT_BUDGET_EXHAUSTED.get()


def clear_provider_usage() -> None:
    _PROVIDER_USAGE.set(None)


def record_provider_usage(prompt_tokens=None, completion_tokens=None) -> None:
    """Capture provider-reported token counts for the active generation call."""
    if prompt_tokens is None and completion_tokens is None:
        return
    _PROVIDER_USAGE.set({
        "input_tokens": max(0, int(prompt_tokens or 0)),
        "output_tokens": max(0, int(completion_tokens or 0)),
        "source": "provider",
    })


def get_provider_usage() -> dict | None:
    return _PROVIDER_USAGE.get()


class ProviderErrorCode(str):
    """Categories for provider failures so callers can react precisely."""

    # The service is reachable but returned nothing usable (empty response,
    # malformed JSON). Safe to retry with a bounded budget.
    EMPTY_RESPONSE = "EMPTY_RESPONSE"
    # The provider accepted the request but aborted because the context or
    # output budget was exceeded.
    CONTEXT_TOO_LARGE = "CONTEXT_TOO_LARGE"
    # The provider was unreachable or timed out.
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    # The provider returned a 4xx error other than rate limiting.
    INVALID_REQUEST = "INVALID_REQUEST"
    # The provider rejected the request due to rate limits.
    RATE_LIMITED = "RATE_LIMITED"
    # The provider's plan/quota is exhausted (e.g. a monthly usage cap). This
    # does not clear on a short retry window, so it must not be hammered.
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    # Credentials were rejected. Retrying or switching models cannot fix it.
    AUTHENTICATION_ERROR = "AUTHENTICATION_ERROR"
    # The provider returned an unparsable / invalid response.
    INVALID_RESPONSE = "INVALID_RESPONSE"
    # Any other failure (HTTP 5xx, unexpected exceptions).
    APPLICATION_ERROR = "APPLICATION_ERROR"


# Failures that another provider/model may be able to serve. Context overflow,
# invalid requests, and authentication errors repeat on any backend.
FALLBACK_ELIGIBLE_CODES = frozenset(
    {
        ProviderErrorCode.EMPTY_RESPONSE,
        ProviderErrorCode.PROVIDER_UNAVAILABLE,
        ProviderErrorCode.RATE_LIMITED,
        ProviderErrorCode.QUOTA_EXHAUSTED,
        ProviderErrorCode.INVALID_RESPONSE,
        ProviderErrorCode.APPLICATION_ERROR,
    }
)


class ProviderError(Exception):
    """Raised when a provider call fails after retries are exhausted."""

    def __init__(
        self,
        message: str,
        *,
        code: str = ProviderErrorCode.APPLICATION_ERROR,
        retryable: bool = False,
        retry_after: float | None = None,
        fallback_eligible: bool | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after
        self.fallback_eligible = (
            fallback_eligible
            if fallback_eligible is not None
            else code in FALLBACK_ELIGIBLE_CODES
        )


@runtime_checkable
class LLMProvider(Protocol):
    """Generates a text completion for a prompt."""

    def generate_text(self, prompt: str) -> str:
        """Return the model's text completion for ``prompt``."""
        ...

    def generate_text_stream(self, prompt: str):
        """Generate text with streaming, yielding chunks as they arrive."""
        ...


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Generates embedding vectors for a batch of texts."""

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Return one embedding vector per input text, preserving order."""
        ...


@runtime_checkable
class VisionProvider(Protocol):
    """Analyzes a raster image and returns textual visual evidence.

    The provider is model-agnostic; the active vision model is chosen from
    configuration (``VISION_MODEL``). Implementations communicate with the
    same Ollama server used by the other providers.
    """

    name: str

    def analyze_image(self, image: bytes, prompt: str) -> str:
        """Return the visual-evidence text describing ``image``."""
        ...
