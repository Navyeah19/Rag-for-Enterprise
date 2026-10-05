"""Provider contracts shared by all LLM / embedding implementations."""

from typing import Protocol, runtime_checkable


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
    # The provider returned an unparsable / invalid response.
    INVALID_RESPONSE = "INVALID_RESPONSE"
    # Any other failure (HTTP 5xx, unexpected exceptions).
    APPLICATION_ERROR = "APPLICATION_ERROR"


class ProviderError(Exception):
    """Raised when a provider call fails after retries are exhausted."""

    def __init__(
        self,
        message: str,
        *,
        code: str = ProviderErrorCode.APPLICATION_ERROR,
        retryable: bool = False,
    ):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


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
