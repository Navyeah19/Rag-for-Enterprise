"""Ollama provider — talks to a local Ollama server over its HTTP API.

Configuration (see ``backend.config.Settings``):
  - OLLAMA_BASE_URL        e.g. http://localhost:11434
  - LLM_MODEL              e.g. nemotron-3-nano:30b-cloud
  - EMBEDDING_MODEL        e.g. nomic-embed-text
  - OLLAMA_NUM_CTX         context window for generation
  - OLLAMA_NUM_PREDICT     optional bound on decode length
  - OLLAMA_TEMPERATURE     optional sampling temperature

The provider is model-agnostic: no per-model markers, sanitization or
generation tuning lives here. Model selection is configuration-only.
"""

import logging

import httpx

from backend.config import settings
from backend.services.providers.base import ProviderError, ProviderErrorCode

logger = logging.getLogger(__name__)

# Models whose ``thinking`` budget consumed the whole generation budget on
# shorter prompts. Known behaviour: reasoning tokens are spent even for
# routine questions when ``think`` is enabled.
_REASONING_MODELS = ("nemotron-3-nano:30b-cloud",)


def _is_reasoning_model(model: str) -> bool:
    return any(marker in model for marker in _REASONING_MODELS)


class OllamaLLMProvider:
    """Text generation through Ollama's ``/api/generate`` endpoint."""

    name = "ollama"

    def generate_text(self, prompt: str) -> str:
        num_predict = settings.ollama_num_predict
        if num_predict is None:
            num_predict = settings.ollama_max_num_predict
        # Even reasoning models must emit a usable answer; never allow a
        # configured budget small enough to guarantee mid-answer truncation.
        num_predict = max(int(num_predict), 512)

        payload = {
            "model": settings.generation_model,
            "prompt": prompt,
            "stream": False,
            # Reasoning models (e.g. nemotron-3-nano) burn the output budget
            # on ``thinking``. Disable that chain-of-thought unless explicitly
            # enabled so the answer itself gets the budget.
            "think": settings.ollama_think_enabled,
            "options": {
                "num_ctx": settings.ollama_num_ctx,
                "num_predict": num_predict,
            },
        }
        if settings.ollama_temperature is not None:
            payload["options"]["temperature"] = settings.ollama_temperature

        try:
            with httpx.Client(timeout=settings.ollama_timeout_seconds) as client:
                response = client.post(
                    f"{settings.ollama_base_url}/api/generate",
                    json=payload,
                )
            data = self._decode_response(response, payload)
        except ProviderError:
            raise
        except Exception as exc:  # httpx timeouts, connection errors, ...
            raise ProviderError(
                f"Ollama generation failed: {exc}",
                code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            ) from exc

        text = (data.get("response") or "").strip()
        if not text:
            raise ProviderError(
                f"Ollama model '{settings.generation_model}' returned an empty response.",
                code=ProviderErrorCode.EMPTY_RESPONSE,
                retryable=True,
            )

        logger.info(
            "ollama_generate_completed",
            extra={
                "model": settings.generation_model,
                "prompt_eval_count": data.get("prompt_eval_count"),
                "eval_count": data.get("eval_count"),
                "done_reason": data.get("done_reason"),
                "num_predict": num_predict,
                "prompt_eval_duration_s": round((data.get("prompt_eval_duration") or 0) / 1e9, 2),
                "eval_duration_s": round((data.get("eval_duration") or 0) / 1e9, 2),
                "total_duration_s": round((data.get("total_duration") or 0) / 1e9, 2),
            },
        )
        return text

    def _decode_response(self, response: httpx.Response, payload: dict) -> dict:
        """Turn an HTTP response into parsed JSON, with typed errors."""
        if response.status_code == 429:
            raise ProviderError(
                "Ollama returned HTTP 429 (rate limited).",
                code=ProviderErrorCode.RATE_LIMITED,
                retryable=True,
            )
        if response.status_code >= 400:
            detail = response.text[:400]
            if _looks_like_context_overflow(detail):
                raise ProviderError(
                    f"Ollama HTTP {response.status_code}: {detail}",
                    code=ProviderErrorCode.CONTEXT_TOO_LARGE,
                    retryable=False,
                )
            raise ProviderError(
                f"Ollama HTTP {response.status_code}: {detail}",
                code=ProviderErrorCode.INVALID_REQUEST
                if 400 <= response.status_code < 500
                else ProviderErrorCode.APPLICATION_ERROR,
                retryable=False,
            )
        try:
            data = response.json()
        except Exception as exc:
            raise ProviderError(
                f"Ollama returned an unparsable response: {exc}",
                code=ProviderErrorCode.INVALID_RESPONSE,
                retryable=True,
            ) from exc
        error = data.get("error")
        if error:
            if _looks_like_context_overflow(str(error)):
                raise ProviderError(
                    f"Ollama context overflow: {error}",
                    code=ProviderErrorCode.CONTEXT_TOO_LARGE,
                    retryable=False,
                )
            raise ProviderError(
                f"Ollama error: {error}",
                code=ProviderErrorCode.INVALID_REQUEST,
                retryable=False,
            )
        return data


def _looks_like_context_overflow(message: str) -> bool:
    lowered = message.lower()
    return any(
        marker in lowered
        for marker in (
            "context length",
            "context overflow",
            "context window",
            "too long",
            "prompt is too long",
            "exceeds",
        )
    )


class OllamaEmbeddingProvider:
    """Embeddings through Ollama's ``/api/embed`` endpoint (native batching)."""

    name = "ollama"

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        with httpx.Client(timeout=settings.ollama_timeout_seconds) as client:
            response = client.post(
                f"{settings.ollama_base_url}/api/embed",
                json={
                    "model": settings.embedding_model,
                    "input": texts,
                },
            )
            response.raise_for_status()
            data = response.json()

        embeddings = data.get("embeddings")
        if embeddings is None:
            single = data.get("embedding")
            embeddings = [single] if single is not None else None
        if not embeddings:
            raise RuntimeError(
                f"Ollama model '{settings.embedding_model}' returned no embeddings "
                f"for {len(texts)} input(s)."
            )

        vectors = [list(map(float, vector)) for vector in embeddings]
        if len(vectors) != len(texts):
            raise RuntimeError(
                f"Ollama embedding count mismatch: expected {len(texts)}, got {len(vectors)}."
            )
        return vectors


class OllamaVisionProvider:
    """Visual understanding through Ollama's ``/api/generate`` endpoint.

    The image is base64-encoded and attached to the request body; the vision
    model (``VISION_MODEL``, e.g. ``qwen2.5vl:3b``) returns textual visual
    evidence. No per-model logic is hardcoded — model selection is
    configuration-only.
    """

    name = "ollama"

    def analyze_image(self, image: bytes, prompt: str) -> str:
        import base64

        payload = {
            "model": settings.vision_model,
            "prompt": prompt,
            "images": [base64.b64encode(image).decode("ascii")],
            "stream": False,
            "options": {
                "num_ctx": settings.ollama_num_ctx,
            },
        }
        if settings.vision_num_predict is not None:
            payload["options"]["num_predict"] = settings.vision_num_predict

        with httpx.Client(timeout=settings.vision_timeout_seconds) as client:
            response = client.post(
                f"{settings.ollama_base_url}/api/generate",
                json=payload,
            )
            response.raise_for_status()
            data = response.json()

        text = (data.get("response") or "").strip()
        if not text:
            raise RuntimeError(
                f"Vision model '{settings.vision_model}' returned an empty response."
            )

        logger.info(
            "ollama_vision_completed",
            extra={
                "model": settings.vision_model,
                "prompt_eval_count": data.get("prompt_eval_count"),
                "eval_count": data.get("eval_count"),
                "done_reason": data.get("done_reason"),
                "total_duration_s": round((data.get("total_duration") or 0) / 1e9, 2),
            },
        )
        return text
