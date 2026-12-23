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
from backend.services.llm_reliability import (
    classify_http_failure,
    classify_rate_limited_response,
    looks_like_quota_exhaustion,
    parse_retry_after,
)
from backend.services.providers.base import (
    ProviderError,
    ProviderErrorCode,
    record_provider_usage,
    record_output_budget_exhausted,
)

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

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        model: str | None = None,
        base_url: str | None = None,
    ):
        self.model = model or settings.generation_model
        self._base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self._client = client or httpx.Client(
            timeout=settings.ollama_timeout_seconds,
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

    def generate_text(self, prompt: str) -> str:
        num_predict = settings.ollama_num_predict
        if num_predict is None:
            num_predict = settings.ollama_max_num_predict
        # Even reasoning models must emit a usable answer; never allow a
        # configured budget small enough to guarantee mid-answer truncation.
        num_predict = max(int(num_predict), 512)

        payload = {
            "model": self.model,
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
            response = self._client.post(
                f"{self._base_url}/api/generate",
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
        record_provider_usage(data.get("prompt_eval_count"), data.get("eval_count"))
        # ``done_reason`` is Ollama's own statement about why decoding ended.
        # "length" means generation stopped at ``num_predict``, not at a
        # finished answer, so the caller must not treat the text as complete.
        record_output_budget_exhausted(str(data.get("done_reason") or "").casefold() == "length")
        if not text:
            raise ProviderError(
                f"Ollama model '{self.model}' returned an empty response.",
                code=ProviderErrorCode.EMPTY_RESPONSE,
                retryable=True,
            )

        logger.info(
            "ollama_generate_completed",
            extra={
                "model": self.model,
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

    def generate_text_stream(self, prompt: str):
        """Generate text with streaming, yielding chunks as they arrive."""
        num_predict = settings.ollama_num_predict
        if num_predict is None:
            num_predict = settings.ollama_max_num_predict
        num_predict = max(int(num_predict), 512)

        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": True,
            "think": settings.ollama_think_enabled,
            "options": {
                "num_ctx": settings.ollama_num_ctx,
                "num_predict": num_predict,
            },
        }
        if settings.ollama_temperature is not None:
            payload["options"]["temperature"] = settings.ollama_temperature

        try:
            with self._client.stream(
                "POST",
                f"{self._base_url}/api/generate",
                json=payload,
                timeout=settings.ollama_timeout_seconds,
            ) as response:
                status_code = getattr(response, "status_code", 200)
                if isinstance(status_code, int) and status_code >= 400:
                    # ``raise_for_status`` cannot read the body inside a stream
                    # context; read it so the quota/rate markers can be parsed.
                    response.read()
                    raise _stream_http_error(response)
                full_text = ""
                for line in response.iter_lines():
                    if not line:
                        continue
                    try:
                        chunk_data = self._decode_stream_line(line)
                        if chunk_data:
                            chunk = chunk_data.get("response", "")
                            if chunk:
                                full_text += chunk
                                yield chunk
                            if chunk_data.get("done"):
                                record_provider_usage(chunk_data.get("prompt_eval_count"), chunk_data.get("eval_count"))
                                logger.info(
                                    "ollama_stream_completed",
                                    extra={
                                        "model": self.model,
                                        "prompt_eval_count": chunk_data.get("prompt_eval_count"),
                                        "eval_count": chunk_data.get("eval_count"),
                                        "done_reason": chunk_data.get("done_reason"),
                                        "num_predict": num_predict,
                                        "total_duration_s": round((chunk_data.get("total_duration") or 0) / 1e9, 2),
                                    },
                                )
                                break
                    except ProviderError:
                        raise
                    except Exception as exc:
                        logger.warning("ollama_stream_chunk_error", extra={"error": str(exc)})
                        continue

                if not full_text.strip():
                    raise ProviderError(
                        f"Ollama model '{self.model}' returned an empty streamed response.",
                        code=ProviderErrorCode.EMPTY_RESPONSE,
                        retryable=True,
                    )

        except ProviderError:
            raise
        except httpx.HTTPStatusError as exc:
            raise _stream_http_error(exc.response) from exc
        except Exception as exc:
            raise ProviderError(
                f"Ollama streaming failed: {exc}",
                code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            ) from exc

    def _decode_stream_line(self, line: bytes) -> dict | None:
        """Decode a single streaming response line."""
        try:
            import json
            data = json.loads(line)
            error = data.get("error")
            if error:
                raise _in_body_error(str(error))
            return data
        except json.JSONDecodeError:
            return None
        except ProviderError:
            raise
        except Exception:
            return None

    def _decode_response(self, response: httpx.Response, payload: dict) -> dict:
        """Turn an HTTP response into parsed JSON, with typed errors."""
        if response.status_code >= 400:
            detail = response.text[:400]
            # Context overflow is a prompt-shape problem the caller can act on,
            # so it keeps precedence over the generic HTTP classification.
            if _looks_like_context_overflow(detail):
                raise ProviderError(
                    f"Ollama HTTP {response.status_code}: {detail}",
                    code=ProviderErrorCode.CONTEXT_TOO_LARGE,
                    retryable=False,
                )
            if response.status_code == 429:
                raise classify_rate_limited_response(response, detail)
            raise classify_http_failure(response.status_code, detail)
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
            raise _in_body_error(str(error))
        return data


def _stream_http_error(response) -> ProviderError:
    try:
        text = response.text
        body = text[:400] if isinstance(text, str) else ""
    except Exception:
        body = ""
    code = getattr(response, "status_code", None)
    if code == 429:
        return classify_rate_limited_response(response, body)
    return classify_http_failure(int(code), body)


def _in_body_error(message: str) -> ProviderError:
    """Classify an ``{"error": ...}`` payload returned with HTTP 200."""
    if _looks_like_context_overflow(message):
        return ProviderError(
            f"Ollama context overflow: {message}",
            code=ProviderErrorCode.CONTEXT_TOO_LARGE,
            retryable=False,
        )
    if looks_like_quota_exhaustion(message):
        return ProviderError(
            f"Ollama error: {message}",
            code=ProviderErrorCode.QUOTA_EXHAUSTED,
            retryable=False,
            retry_after=parse_retry_after(None, message),
            fallback_eligible=True,
        )
    if "rate limit" in message.lower() or "429" in message:
        return ProviderError(
            f"Ollama error: {message}",
            code=ProviderErrorCode.RATE_LIMITED,
            retryable=True,
            retry_after=parse_retry_after(None, message),
            fallback_eligible=True,
        )
    return ProviderError(
        f"Ollama error: {message}",
        code=ProviderErrorCode.INVALID_REQUEST,
        retryable=False,
    )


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

    def __init__(self, client: httpx.Client | None = None):
        self._client = client or httpx.Client(
            timeout=settings.ollama_timeout_seconds,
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

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        try:
            response = self._client.post(
                f"{settings.ollama_base_url}/api/embed",
                json={
                    "model": settings.embedding_model,
                    "input": texts,
                },
            )
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            raise RuntimeError(f"Ollama embedding request failed: {exc}") from exc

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

    def __init__(self, client: httpx.Client | None = None):
        self._client = client or httpx.Client(
            timeout=settings.vision_timeout_seconds,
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

        try:
            response = self._client.post(
                f"{settings.ollama_base_url}/api/generate",
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            raise RuntimeError(f"Ollama vision request failed: {exc}") from exc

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
