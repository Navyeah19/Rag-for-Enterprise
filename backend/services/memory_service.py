"""Long-term semantic conversation memory.

Every conversation contributes a single, continuously-refreshed memory entry:
a compact digest of the conversation (title + first user question + recent
exchanges) embedded with the same embedding service used for retrieval. When a
user refers to earlier work ("continue yesterday's discussion", "what were we
discussing about leave policy?"), the query is embedded and matched against
memory entries by cosine similarity — no conversation ids are ever hardcoded.

``build_memory_context`` returns a bounded "previous context" block that is
folded into the RAG prompt so memory integrates with freshly retrieved
enterprise and uploaded-document evidence.
"""

from __future__ import annotations

import logging
import math
import re
from typing import Any

from backend.config import settings
from backend.services.embedding_service import generate_embedding
from backend.services.storage_service import storage

logger = logging.getLogger(__name__)

# Generic phrases that signal a query is about previous work rather than fresh
# enterprise knowledge. Data-driven: nothing references a specific id or name.
_MEMORY_INTENT_PATTERNS = (
    re.compile(r"\b(continue|resume|follow.?up)\b.*\b(discussion|chat|conversation|work|session)\b", re.I),
    re.compile(r"\b(discussion|conversation|chat|work)\b.*\b(yesterday|previous|earlier|before|last)\b", re.I),
    re.compile(r"\b(remember|recall|memory|memories)\b", re.I),
    re.compile(r"\bwhat were we\b", re.I),
    re.compile(r"\bsummar(?:y|ize|ise)?\b.*\b(yesterday|last (?:week|session|time|weekend)|previous|earlier)\b", re.I),
    re.compile(r"\bshow\b.*\b(previous|last|earlier)\b.*\b(discussion|chat|conversation)\b", re.I),
    re.compile(r"\bcompare\b.*\b(today|yesterday)\b", re.I),
    re.compile(r"\bwhere (?:did|do) we (?:stop|leave\s+off)\b", re.I),
)

_CHAR_LIMIT = 2400


def has_memory_intent(query: str) -> bool:
    """Generic, data-driven detection of memory-retrieval intent."""
    if not query or not query.strip():
        return False
    return any(pattern.search(query) for pattern in _MEMORY_INTENT_PATTERNS)


def build_memory_text(conversation: dict, messages: list[dict]) -> str:
    """Build a compact, self-contained memory digest for a conversation."""
    title = (conversation or {}).get("title", "New Chat")
    lines = [f"Conversation title: {title}"]
    lines.append(f"Workspace: {(conversation or {}).get('workspace', 'enterprise')}")

    user_turns = [m for m in messages if m.get("role") == "user"]
    if user_turns:
        lines.append(f"Started with: {user_turns[0].get('content', '')[:300]}")

    digest_lines = []
    for message in messages[-6:]:
        role = "User" if message.get("role") == "user" else "Assistant"
        content = (message.get("content") or "").strip()
        if not content:
            continue
        digest_lines.append(f"{role}: {content[:400]}")
    if digest_lines:
        lines.append("Recent exchanges:")
        lines.extend(digest_lines)

    return "\n".join(lines)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a)) or 1.0
    norm_b = math.sqrt(sum(x * x for x in b)) or 1.0
    return dot / (norm_a * norm_b)


def _is_expired(updated_at: str) -> bool:
    """True when a memory entry is older than the configured expiry window."""
    if not settings.memory_expiry_days or settings.memory_expiry_days <= 0:
        return False
    import datetime
    try:
        updated = datetime.datetime.fromisoformat(updated_at)
    except (ValueError, TypeError):
        return False
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=datetime.timezone.utc)
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=settings.memory_expiry_days)
    return updated < cutoff


def _similarity_dedup(scored: list[dict], threshold: float = 0.95) -> list[dict]:
    """Drop near-duplicate entries so a search returns distinct conversations."""
    accepted: list[dict] = []
    for candidate in scored:
        if any(_cosine_similarity(candidate["embedding"], other["embedding"]) >= threshold for other in accepted):
            continue
        accepted.append(candidate)
    return accepted


def prune_expired_memory() -> int:
    """Delete memory entries that have expired; returns the count removed."""
    if not settings.memory_expiry_days or settings.memory_expiry_days <= 0:
        return 0
    removed = 0
    for entry in storage.list_memory_entries():
        if _is_expired(entry.get("updated_at", "")):
            if storage.delete_memory_entry(entry["conversation_id"]):
                removed += 1
    return removed


def record_memory(conversation_id: str) -> dict | None:
    """(Re)compute and store the memory entry for a conversation.

    Near-identical refreshes are skipped so unchanged conversations do not
    churn embeddings (dedup without any manual rules).
    """
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        return None
    messages = storage.get_messages(conversation_id)
    text = build_memory_text(conversation, messages)
    if not text.strip():
        return None
    try:
        embedding = generate_embedding(text)
    except Exception as exc:  # pragma: no cover - provider outage
        logger.warning("memory_embedding_failed", extra={"conversation_id": conversation_id, "error": str(exc)})
        return None
    existing = storage.get_memory_entry(conversation_id)
    if existing and _cosine_similarity(embedding, existing["embedding"]) >= 0.985:
        return existing
    entry = storage.save_memory_entry(conversation_id, text, embedding)
    return entry


def search_memory(
    query: str,
    top_k: int | None = None,
    user_id: str | None = None,
    workspace: str | None = None,
) -> list[dict]:
    """Return the most semantically related memory entries for a query.

    Expired entries are ignored, low-similarity matches are discarded, and
    near-duplicate entries are collapsed so the result surfaces distinct
    conversations. User and workspace isolation are strictly enforced.
    """
    limit = top_k or settings.memory_intent_top_k
    entries = [e for e in storage.list_memory_entries() if not _is_expired(e.get("updated_at", ""))]
    if not entries:
        return []
    query_embedding = generate_embedding(query)
    scored = []
    for entry in entries:
        conversation = storage.get_conversation(entry["conversation_id"])
        if not conversation:
            continue
        if user_id and conversation.get("user_id") != user_id:
            continue
        if workspace and conversation.get("workspace") != workspace:
            continue
        score = _cosine_similarity(query_embedding, entry["embedding"])
        if score < settings.memory_min_score:
            continue
        scored.append(
            {
                "conversation_id": entry["conversation_id"],
                "conversation_title": conversation.get("title", "Unknown"),
                "workspace": conversation.get("workspace", "enterprise"),
                "updated_at": entry["updated_at"],
                "text": entry["text"][:_CHAR_LIMIT],
                "score": round(score, 4),
                "embedding": entry["embedding"],
            }
        )
    scored.sort(key=lambda item: item["score"], reverse=True)
    scored = _similarity_dedup(scored)
    for item in scored:
        item.pop("embedding", None)
    return scored[:limit]


def _history_context(conversation_id: str) -> str:
    """Build a bounded recent-history block from the current conversation."""
    history = storage.get_recent_history(conversation_id, settings.history_turns)
    if not history:
        return ""
    lines = []
    for message in history:
        role = "User" if message.get("role") == "user" else "Assistant"
        content = (message.get("content") or "").strip()
        if not content:
            continue
        lines.append(f"{role}: {content[:500]}")
    if not lines:
        return ""
    return "\n".join(lines[-6:])


def build_memory_context(
    query: str,
    conversation_id: str | None,
    user_id: str | None = None,
    workspace: str | None = None,
) -> dict[str, Any]:
    """Assemble the "previous context" for a RAG turn.

    Returns:
        {
            "memory_intent": bool,
            "memory_matches": [memory dicts],
            "history": str,          # recent messages in this conversation
            "memory_context": str,   # combined, prompt-ready block or ""
        }
    """
    memory_intent = has_memory_intent(query) if query else False
    memory_matches: list[dict] = []
    history = _history_context(conversation_id) if conversation_id else ""

    if memory_intent:
        try:
            memory_matches = search_memory(query, user_id=user_id, workspace=workspace)
        except Exception as exc:  # pragma: no cover - embedding outage
            logger.warning("memory_search_failed", extra={"error": str(exc)})
            memory_matches = []

    blocks = []
    if history:
        blocks.append("Recent conversation in this workspace:\n" + history)
    if memory_matches:
        mem_lines = []
        for match in memory_matches[: settings.memory_top_k]:
            mem_lines.append(f"Previous conversation ({match['conversation_title']}, {match['workspace']}):")
            mem_lines.append(match["text"])
        blocks.append("Relevant previous conversations:\n" + "\n\n".join(mem_lines))

    memory_context = "\n\n".join(blocks)
    return {
        "memory_intent": memory_intent,
        "memory_matches": memory_matches,
        "history": history,
        "memory_context": memory_context,
    }
