"""Query intent labels shared by retrieval budgeting and answer prompting.

The classifier is deliberately deterministic and model-free. It describes the
requested answer shape without rewriting the user's query or imposing a fixed
answer length on ordinary factual lookups.
"""

from __future__ import annotations

import re
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class QueryIntent:
    kind: str
    domain: str
    broad: bool


@dataclass(frozen=True)
class ResponseLength:
    words: int | None = None
    unit: str | None = None
    explicit: bool = False


_WORD_LIMIT = re.compile(
    r"\b(?:in|within|approximately|about|around)?\s*(\d+)\s*[- ]?\s*words?\b",
    re.I,
)


def parse_response_length(question: str) -> ResponseLength:
    """Parse explicit response length, with configurable defaults for summaries."""
    text = question or ""
    explicit = _WORD_LIMIT.search(text)
    if explicit:
        return ResponseLength(words=max(1, int(explicit.group(1))), unit="word", explicit=True)
    if classify_query_intent(text).kind == "summary":
        brief_limit = max(1, int(os.getenv("RAG_BRIEF_SUMMARY_WORD_LIMIT", "50")))
        if re.search(r"\b(brief|concise|short)\b", text, re.I):
            return ResponseLength(words=brief_limit, unit="word")
        return ResponseLength(words=100, unit="word")
    other = re.search(r"(\d+)\s*(sentences?|paragraphs?)\b", text, re.I)
    if other:
        return ResponseLength(words=max(1, int(other.group(1))), unit=other.group(2).lower().rstrip("s"))
    return ResponseLength()


def retrieval_query(question: str) -> str:
    """Remove answer-length instructions from retrieval text, retaining intent/topic."""
    query = _WORD_LIMIT.sub(" ", question or "")
    query = re.sub(r"\b(?:approximately|about|around|within)\b", " ", query, flags=re.I)
    query = re.sub(r"\s+", " ", query).strip(" ,.-")
    return query or (question or "")


_SUMMARY = re.compile(r"\b(summar(?:y|ize|ise)|overview|key points|highlights)\b", re.I)
_STRUCTURED = re.compile(
    r"\b(table|spreadsheet|allocation details|roster|rows|records|entries|join|joined)\b",
    re.I,
)
_CROSS_DOCUMENT = re.compile(r"\b(across|both|and|along with|from each|multiple sources?|multiple documents?|compare|comparison|versus|\bvs\b|cross[- ]document)\b", re.I)
_COMPARISON = re.compile(r"\b(compare|comparison|versus|\bvs\b|differences? between)\b", re.I)
_LIST = re.compile(r"\b(list|enumerate|all|every|which items|what are the)\b", re.I)
_PERSON_LOOKUP = re.compile(r"\b(who|employee|person|people|staff|works on|assigned to)\b", re.I)
_BROAD_ASK = re.compile(r"\b(tell me about|describe|explain|overview|summari[sz]e|what is)\b", re.I)
_SPECIFIC_SIGNAL = re.compile(
    r"\b(how many|when|where|which (?:person|employee|project|date|amount)|"
    r"percentage|budget|password|eligibility|deadline|limit|number of)\b",
    re.I,
)


def classify_query_intent(question: str) -> QueryIntent:
    """Classify answer shape and broad domain without question-specific rules."""
    text = " ".join((question or "").strip().split())
    lowered = text.casefold()
    policy = bool(re.search(r"\b(policy|handbook|leave|security guidelines|security rules|procedure|guideline)\b", lowered))
    project = bool(re.search(r"\b(project|portfolio|initiative|allocation)\b", lowered))
    domain = "policy" if policy else "project" if project else "general"

    if _STRUCTURED.search(text):
        return QueryIntent("structured_table", domain, False)
    if _SUMMARY.search(text):
        return QueryIntent("summary", domain, True)
    if _COMPARISON.search(text):
        return QueryIntent("comparison", domain, False)
    if _CROSS_DOCUMENT.search(text):
        return QueryIntent("cross_document", domain, True)
    if _LIST.search(text):
        return QueryIntent("list", domain, False)
    if _PERSON_LOOKUP.search(text):
        return QueryIntent("person_entity_lookup", domain, False)

    broad = bool(_BROAD_ASK.search(text) and not _SPECIFIC_SIGNAL.search(text))
    return QueryIntent("broad_information" if broad else "specific_factual", domain, broad)


def broad_context_limit(question: str, configured_limit: int) -> int:
    """Allow one extra evidence chunk for genuinely broad questions only."""
    intent = classify_query_intent(question)
    if intent.broad or intent.kind in {"cross_document", "comparison"}:
        return configured_limit + 1
    return configured_limit


def answer_shape_directive(question: str) -> str:
    """Prompt guidance matching the requested scope while retaining grounding."""
    intent = classify_query_intent(question)
    if intent.broad and intent.domain == "policy" and intent.kind != "cross_document":
        return (
            "This is a broad policy or handbook request. Give a concise, useful "
            "structured summary of the relevant policy sections. Include the "
            "actual rules, categories, conditions, eligibility, limits, and "
            "exceptions that appear in the supplied evidence. If a detail is "
            "not present, do not imply that it is."
        )
    if intent.kind == "summary":
        length = parse_response_length(question)
        limit = f" Target about {length.words} words." if length.words else ""
        return (
            "This is a document or topic summary request. Synthesize the main "
            "evidence-supported topics and material qualifications across the "
            "supplied sections. Represent distinct sections when evidence is "
            "available; do not focus on one passage or introduce unsupported "
            "facts. Follow the requested summary format and length." + limit
        )
    if intent.broad:
        return (
            "This is a broad information request. Synthesize the relevant "
            "evidence into a concise, informative answer and preserve material "
            "conditions and exceptions."
        )
    if intent.kind == "comparison":
        return "Compare the requested items directly and keep each claim tied to its supporting evidence."
    if intent.kind == "list":
        return "List the relevant evidence-supported items and include material qualifications where supplied."
    if intent.kind == "person_entity_lookup":
        return "Answer the requested person or entity lookup directly, preserving distinct records and fields."
    return "Answer the specific factual question directly with only the details needed to resolve it."
