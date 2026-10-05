"""Gemini (Google AI) provider — kept for configuration flexibility.

This provider lazy-imports ``google-genai`` so the application can run
without the SDK when an Ollama (or other) provider is configured. It is only
active when ``LLM_PROVIDER=gemini`` / ``EMBEDDING_PROVIDER=gemini``.
"""

import logging

from backend.config import settings

logger = logging.getLogger(__name__)


def _google_client():
    from google import genai

    return genai.Client(api_key=settings.google_api_key)


class GeminiLLMProvider:
    """Text generation through the Google GenAI SDK."""

    name = "gemini"

    def generate_text(self, prompt: str) -> str:
        client = _google_client()
        response = client.models.generate_content(
            model=settings.generation_model,
            contents=prompt,
        )
        text = (response.text or "").strip()
        if not text:
            raise RuntimeError(
                f"Gemini model '{settings.generation_model}' returned an empty response."
            )
        return text

    def generate_text_stream(self, prompt: str):
        """Generate text with streaming, yielding chunks as they arrive."""
        client = _google_client()
        response = client.models.generate_content(
            model=settings.generation_model,
            contents=prompt,
            stream=True,
        )
        full_text = ""
        for chunk in response:
            if chunk.text:
                full_text += chunk.text
                yield chunk.text

        if not full_text.strip():
            raise RuntimeError(
                f"Gemini model '{settings.generation_model}' returned an empty streamed response."
            )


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
