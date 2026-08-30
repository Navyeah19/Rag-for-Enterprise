"""Shared fixtures.

An autouse fixture installs a deterministic fake vision provider so the unit
suite never depends on a live Ollama server. Real vision runs are exercised
separately by the end-to-end validation script.
"""

import pytest

from backend.services import vision_service


class FakeVisionProvider:
    """Deterministic provider: every image yields the same visual evidence."""

    name = "fake"

    def analyze_image(self, image: bytes, prompt: str) -> str:
        return (
            "A diagram showing an office floor plan with labeled rooms and "
            "walkways. Rooms appear to be arranged around a central corridor."
        )


@pytest.fixture(autouse=True)
def fake_vision_provider(monkeypatch):
    """Force vision 'available' and point it at a fake, cache-free provider."""
    monkeypatch.setattr(vision_service, "_provider", None)
    monkeypatch.setattr(vision_service, "vision_available", lambda: True)
    monkeypatch.setattr(vision_service, "get_vision_provider", lambda: FakeVisionProvider())
    monkeypatch.setattr(vision_service, "_cache", {})
    monkeypatch.setattr(vision_service, "_cache_loaded", True)
    monkeypatch.setattr(vision_service, "_save_cache", lambda: None)
    return FakeVisionProvider()


class FakeCrossEncoder:
    def predict(self, pairs):
        scores = []
        for q, doc in pairs:
            q_tokens = set(q.lower().split())
            doc_tokens = set(doc.lower().split())
            overlap = len(q_tokens & doc_tokens)
            scores.append(float(overlap * 2.0) if overlap > 0 else len(doc) * 0.001)
        return scores


@pytest.fixture(autouse=True)
def fake_reranker(monkeypatch):
    from backend.services.hybrid_search import HybridSearchService
    monkeypatch.setattr(HybridSearchService, "_reranker", lambda *args, **kwargs: FakeCrossEncoder())

