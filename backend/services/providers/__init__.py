"""Provider implementations for LLM generation and embeddings.

Each provider implements the protocols in ``base`` so the rest of the
application only talks to the service interfaces in ``llm_service`` and
``embedding_service``.
"""

from backend.services.providers.sentence_transformers import (
    SentenceTransformersEmbeddingProvider,
)

__all__ = ["SentenceTransformersEmbeddingProvider"]

