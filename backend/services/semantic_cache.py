"""Semantic response cache for request-level latency optimization.

Caches grounded RAG responses using cosine similarity over MiniLM query embeddings.
Bypasses retrieval (Pinecone + BM25), reranking, and generation (Nemotron) on cache hits.

Safety rules:
- Never caches user-specific upload sessions, personalized memory context,
  email commands, or dynamic time/date queries.
"""

from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass, field
from threading import RLock
from typing import Any

from backend.config import settings

logger = logging.getLogger(__name__)
RAG_RESPONSE_CACHE_VERSION = 2

# Patterns for dynamic time/date queries that must NOT be cached
_TIME_SENSITIVE_PATTERNS = re.compile(
    r"\b(today'?s?\s+date|what\s+(?:is\s+)?(?:the\s+)?(?:current\s+)?(?:time|date)|current\s+(?:time|date)|what\s+time\s+is\s+it|right\s+now|current\s+status)\b",
    re.IGNORECASE,
)

# Email intent keywords that represent action commands rather than factual questions
_EMAIL_COMMAND_PATTERNS = re.compile(
    r"\b(send|email|mail)\s+(?:an?\s+)?(?:email|report|answer|summary|chat)\b",
    re.IGNORECASE,
)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two float vectors."""
    if len(a) != len(b) or not a:
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b):
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


@dataclass
class SemanticCacheEntry:
    query: str
    embedding: list[float]
    answer: str
    citations: list[str] = field(default_factory=list)
    citation_details: list[dict[str, Any]] = field(default_factory=list)
    retrieved_contexts: list[Any] = field(default_factory=list)
    retrieval_context_text: str | None = None
    timestamp: float = field(default_factory=time.time)
    hit_count: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


class SemanticResponseCache:
    """In-memory thread-safe semantic cache with cosine similarity and TTL eviction."""

    def __init__(self):
        self._entries: list[SemanticCacheEntry] = []
        self._lock = RLock()
        self._total_hits = 0
        self._total_misses = 0

    def get(
        self,
        query: str,
        query_embedding: list[float],
        threshold: float | None = None,
    ) -> tuple[SemanticCacheEntry | None, float]:
        """Look up a cached answer with cosine similarity >= threshold.

        Returns (entry, similarity) on hit, or (None, best_similarity) on miss.
        """
        if not settings.semantic_cache_enabled:
            return None, 0.0

        effective_threshold = (
            threshold if threshold is not None else settings.semantic_cache_threshold
        )
        now = time.time()
        ttl = settings.semantic_cache_ttl_seconds

        with self._lock:
            # 1. Lazy purge of expired entries
            valid_entries: list[SemanticCacheEntry] = []
            for e in self._entries:
                if (
                    (now - e.timestamp) <= ttl
                    and e.metadata.get("pipeline_version") == RAG_RESPONSE_CACHE_VERSION
                ):
                    valid_entries.append(e)
            self._entries = valid_entries

            if not self._entries:
                self._total_misses += 1
                logger.info("semantic_cache_miss", extra={"query": query, "best_similarity": 0.0})
                return None, 0.0

            # 2. Find closest semantic match
            best_entry: SemanticCacheEntry | None = None
            best_sim = -1.0

            for entry in self._entries:
                sim = _cosine_similarity(query_embedding, entry.embedding)
                if sim > best_sim:
                    best_sim = sim
                    best_entry = entry

            # 3. Check threshold
            if best_entry is not None and best_sim >= effective_threshold:
                best_entry.hit_count += 1
                self._total_hits += 1
                logger.info(
                    "semantic_cache_hit",
                    extra={
                        "query": query,
                        "matched_query": best_entry.query,
                        "similarity": round(best_sim, 4),
                        "hit_count": best_entry.hit_count,
                    },
                )
                return best_entry, best_sim

            self._total_misses += 1
            logger.info(
                "semantic_cache_miss",
                extra={
                    "query": query,
                    "best_similarity": round(best_sim, 4) if best_sim >= 0 else 0.0,
                },
            )
            return None, max(0.0, best_sim)

    def set(
        self,
        query: str,
        embedding: list[float],
        answer: str,
        citations: list[str] | None = None,
        citation_details: list[dict[str, Any]] | None = None,
        retrieved_contexts: list[Any] | None = None,
        retrieval_context_text: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Store a new query answer and embedding in the semantic cache."""
        if not settings.semantic_cache_enabled:
            return

        now = time.time()
        max_entries = settings.semantic_cache_max_entries

        with self._lock:
            # Check capacity and evict if needed
            if len(self._entries) >= max_entries:
                # Evict expired first
                ttl = settings.semantic_cache_ttl_seconds
                self._entries = [e for e in self._entries if (now - e.timestamp) <= ttl]
                # If still full, evict the oldest entry
                if len(self._entries) >= max_entries:
                    self._entries.sort(key=lambda e: e.timestamp)
                    self._entries.pop(0)

            entry = SemanticCacheEntry(
                query=query,
                embedding=embedding,
                answer=answer,
                citations=citations or [],
                citation_details=citation_details or [],
                retrieved_contexts=retrieved_contexts or citation_details or [],
                retrieval_context_text=retrieval_context_text,
                timestamp=now,
                hit_count=0,
                metadata={**(metadata or {}), "pipeline_version": RAG_RESPONSE_CACHE_VERSION},
            )
            self._entries.append(entry)

    def clear(self) -> None:
        """Clear all cached entries and reset statistics."""
        with self._lock:
            self._entries.clear()
            self._total_hits = 0
            self._total_misses = 0

    def size(self) -> int:
        """Return the number of currently active entries in cache."""
        with self._lock:
            return len(self._entries)

    def stats(self) -> dict[str, Any]:
        """Return cache health and hit/miss statistics."""
        with self._lock:
            return {
                "size": len(self._entries),
                "total_hits": self._total_hits,
                "total_misses": self._total_misses,
                "hit_ratio": (
                    round(self._total_hits / (self._total_hits + self._total_misses), 4)
                    if (self._total_hits + self._total_misses) > 0
                    else 0.0
                ),
            }


def is_cacheable(
    question: str,
    workspace: str = "enterprise",
    session_id: str | None = None,
    memory_context: str = "",
    uploaded_files: list[str] | None = None,
) -> bool:
    """Determine whether a query response can be safely cached and served from cache.

    Guardrail rules:
    - Only cache enterprise workspace queries (never session-specific uploads).
    - Never cache queries with personal conversation memory or transient uploaded files.
    - Never cache time-sensitive queries (e.g. current date/time) or email commands.
    """
    if not settings.semantic_cache_enabled:
        return False

    # 1. Must be enterprise workspace without transient session uploads
    if workspace != "enterprise":
        return False
    if session_id is not None and workspace == "upload":
        return False
    if uploaded_files:
        return False

    # 2. Must not depend on personal conversation memory
    if memory_context and memory_context.strip():
        return False

    q = (question or "").strip()
    if len(q) < 4:
        return False

    # 3. Must not be time-sensitive
    if _TIME_SENSITIVE_PATTERNS.search(q):
        return False

    # 4. Must not be an email command or action directive
    if _EMAIL_COMMAND_PATTERNS.search(q):
        return False

    return True


# Global shared singleton instance
semantic_cache = SemanticResponseCache()
