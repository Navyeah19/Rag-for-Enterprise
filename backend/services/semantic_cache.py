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
from backend.services.query_intent import number_key, range_relations

logger = logging.getLogger(__name__)
# Bumped whenever retrieval/join logic changes the grounding a cached answer was
# generated from, so stale pre-change responses are dropped on the next lookup
# even inside a long-lived (hot-reloaded) process. v3 fixed composite joins;
# v4 fixes exact-ID attribute routing, manager verification, and source-level
# structured evidence retention; v5 fixes date and relationship predicates and
# exact-ID allocation-set retrieval; v6 adds schema-planned record retrieval and
# refuses to store a "not found" reply; v7 keeps any question that states a
# record predicate out of the cache entirely and compares the quantities, dates
# and identifiers a question states, not only its record codes; v8 changes how
# record questions are routed and how comparison and alternative-value
# predicates are executed, so an answer stored before it was filtered by rules
# that no longer apply.
RAG_RESPONSE_CACHE_VERSION = 8

# A cached answer may only be served to a question that asks about the same
# records. Reworded lookups embed almost identically ("Which projects is
# EMP021 allocated to?" and "…EMP022…" measure 0.96 apart), so the identifiers
# a question states are compared exactly, on their whole token, which also keeps
# EMP021 from being served EMP0210's answer. The same holds for the quantities
# and periods it states: "…at 40%?" and "…at 100%?" differ by three characters
# and ask about different rows.
_RECORD_CODE = re.compile(
    r"\b(?=[a-z0-9_.-]{3,24}\b)(?=[a-z0-9_.-]*[a-z])(?=[a-z0-9_.-]*\d)[a-z0-9_.-]+\b",
    re.IGNORECASE,
)
_STATED_QUANTITY = re.compile(
    # A ``\b`` cannot follow a bare ``%``: ``%`` and the character after it are
    # both non-word characters, so the boundary never exists and "40%" went unmatched.
    r"(?<![\w.])(\d{1,4}(?:[.,]\d{1,3})?)\s*(%|percent)(?!\w)",
    re.IGNORECASE,
)
_STATED_MONTH = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(\d{4})\b",
    re.IGNORECASE,
)

# How a stated quantity is bounded. Two questions that name the same number on
# opposite sides of it ask about disjoint record sets ("below 100%" and "at
# least 100%"), so the relation is part of what must match, not decoration.
_QUANTITY_RELATIONS = (
    ("=", r"\bexact(?:ly|l)?\b|\b(?:is|equals?|=)\s*$"),
    ("<=", r"\bat\s+most\b|\bno\s+more\s+than\b|\bnot\s+more\s+than\b|\bup\s+to\b|<=|=<"),
    (">=", r"\bat\s+least\b|\bno\s+less\s+than\b|\bnot\s+less\s+than\b|>=|=>"),
    ("<", r"\bbelow\b|\bunder\b|\bless\s+than\b|\blower\s+than\b|\bfewer\s+than\b|<"),
    (">", r"\babove\b|\bover\b|\bmore\s+than\b|\bgreater\s+than\b|\bhigher\s+than\b|>"),
)

# What the question asks the result to be. A stored count cannot answer a roster
# of the same records, and a stored roster cannot answer a count.
_STATED_OPERATION = (
    ("count", r"^\s*how\s+many\b|\bnumber\s+of\b"),
    ("sum", r"\bwhat\s+is\s+the\s+total\b|\btotal\s+of\b|\bsum\s+of\b"),
    ("extreme", r"\bhighest\b|\blowest\b|\blargest\b|\bsmallest\b|\bmost\b|\bfewest\b|\bmaximum\b|\bminimum\b"),
    ("list", r"\bwhich\b|\bwho\b|\blist\b|\bshow\b|\bfind\b|\benumerate\b"),
)


# How far a bounding phrase may sit from the number it bounds and still count as
# *its* relation. "at least 40% and at most 60%" states two relations for two
# numbers; taking the phrase nearest each number keeps them from both reading as
# whichever phrase the list of relations happens to test first.
_RELATION_PROXIMITY = 40


def _stated_quantity_relation(text: str, quantity: str, ranges: dict[str, str] | None = None) -> str:
    """The comparison a question applies to ``quantity``, as a canonical operator.

    Read from the words around the number itself, so the relation travels with
    the value it bounds. A number that is an endpoint of a stated range takes that
    range's bound, since the words naming the span ("between", "and") sit with both
    ends rather than beside either. ``=`` is the default: a question that merely
    states a value asks for the records holding it.
    """
    lowered = (text or "").lower()
    key = number_key(quantity)
    if ranges is None:
        ranges = range_relations(lowered)
    bound = ranges.get(key)
    if bound:
        return bound
    numbers = [
        (match.start(), match.end())
        for match in re.finditer(rf"(?<![\w.]){re.escape(quantity)}(?![\w.])", lowered)
    ]
    if not numbers:
        return "="
    best: tuple[int, str] | None = None
    for operator, pattern in _QUANTITY_RELATIONS:
        for phrase in re.finditer(pattern, lowered):
            distance = min(
                min(abs(phrase.end() - start), abs(phrase.start() - end))
                for start, end in numbers
            )
            if distance > _RELATION_PROXIMITY:
                continue
            if best is None or distance < best[0]:
                best = (distance, operator)
    return best[1] if best else "="


def _stated_operation(text: str) -> str:
    """The shape of result the question asks for, from its own request words."""
    lowered = (text or "").strip().lower()
    for name, pattern in _STATED_OPERATION:
        if re.search(pattern, lowered):
            return name
    return "other"


def _stated_constraints(query: str) -> frozenset[str]:
    """Every record code, quantity, period and requested result the question states.

    Two questions may only share a cached answer when they constrain the same
    records and ask for the same shape of result; a bare number that is part of
    an identifier is not also a quantity.
    """
    text = query or ""
    codes = {match.group(0).casefold() for match in _RECORD_CODE.finditer(text)}
    ranges = range_relations(text.lower())
    quantities = {
        f"{_stated_quantity_relation(text, match.group(1), ranges)}:{match.group(1)}%"
        for match in _STATED_QUANTITY.finditer(text)
        if match.group(0).casefold() not in codes
    }
    periods = {
        f"{match.group(1).casefold()}-{match.group(2)}"
        for match in _STATED_MONTH.finditer(text)
    }
    return frozenset(codes | quantities | periods | {_stated_operation(text)})


def is_refusal_answer(answer: str) -> bool:
    """True when ``answer`` reports that nothing was found.

    Such a reply only records the state of one retrieval attempt, so it must not
    outlive the fix that made the record reachable.
    """
    from backend.services.evaluation_metrics import is_refusal_answer as _matches_refusal

    if not (answer or "").strip():
        return True
    return _matches_refusal(answer)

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
            query_codes = _stated_constraints(query)

            for entry in self._entries:
                # Similarity alone cannot tell "…EMP021…" from "…EMP022…": those
                # questions embed almost identically. A cached answer belongs to
                # the records its own question named.
                if _stated_constraints(entry.query) != query_codes:
                    continue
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
        evidence_contract: dict[str, Any] | None = None,
    ) -> None:
        """Store a new query answer and embedding in the semantic cache."""
        if not settings.semantic_cache_enabled:
            return

        if is_refusal_answer(answer):
            # "Nothing was found" describes one retrieval attempt, not the
            # knowledge base. Persisting it would keep refusing a question whose
            # record became reachable after this reply was produced.
            logger.info("semantic_cache_refusal_not_stored", extra={"query": query})
            return

        if evidence_contract and (
            evidence_contract.get("problems")
            or (evidence_contract.get("authoritative") and not evidence_contract.get("complete"))
        ):
            # An answer the evidence contract flagged is not a settled result: it
            # was built on a predicate the engine did not execute, on citations
            # that contributed nothing, or on a record set it did not render.
            # Serving it again would make one unstable retrieval permanent.
            logger.info(
                "semantic_cache_incomplete_not_stored",
                extra={"query": query, "problems": evidence_contract.get("problems")},
            )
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
                metadata={
                    **(metadata or {}),
                    "pipeline_version": RAG_RESPONSE_CACHE_VERSION,
                    "evidence_contract": evidence_contract,
                },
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


def states_record_predicate(question: str, workspace: str = "enterprise") -> bool:
    """True when the corpus turns ``question`` into a column=value or date predicate.

    A stored answer cannot be revalidated against rows the cache never reads, so
    a question with a record predicate is answered from retrieval every time.
    This is decided against the schema rather than by wording so that a paraphrase
    no phrase list has been shown is still caught.
    """
    from backend.services.entity_grounding import get_relational_store
    from backend.services.hybrid_search import (
        structured_date_filters,
        structured_value_filters,
    )

    try:
        tables = get_relational_store(collection_id=workspace).tables()
    except Exception:  # pragma: no cover - corpus unavailable leaves other guards in place
        return False
    if not tables:
        return False
    sids = list(tables)
    return bool(
        structured_value_filters(question, tables, sids)
        or structured_date_filters(question, tables, sids)
    )


def is_cacheable(
    question: str,
    workspace: str = "enterprise",
    session_id: str | None = None,
    memory_context: str = "",
    uploaded_files: list[str] | None = None,
    metadata_filter: dict[str, Any] | None = None,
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

    # Cached answers carry old citations and cannot prove that the current
    # image was retrieved or processed. Always re-run visual retrieval so an
    # image question cannot be answered from a text-only cached response.
    from backend.services.query_routing import classify_query
    if classify_query(question) != "text_only":
        return False

    # An image action produces something per request — a new asset, an annotated
    # copy, a query-time look at the picture. A cached text answer cannot show
    # that work, so image intents always take the live path.
    from backend.services.image_intent import classify_image_intent, involves_image_work
    if involves_image_work(classify_image_intent(question)):
        return False

    # A semantic answer cache cannot validate row predicates or scoped source
    # filters without re-running retrieval. Keep structured queries and
    # metadata-scoped requests on the authoritative retrieval path.
    if metadata_filter:
        return False
    from backend.services.structured_query_planner import is_record_query
    if is_record_query(question):
        return False
    from backend.services.chat_service import is_structured_data_query
    if is_structured_data_query(question):
        return False
    if states_record_predicate(question, workspace):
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
