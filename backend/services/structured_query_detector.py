"""Detect when a query requires structured-data retrieval.

Most RAG questions are answered from a semantic top-k sample of documents.
Some questions are different in kind: they ask for the *complete set* of
records in a table, or for an aggregate (list/count/sum/filter) over those
records. ``detect_structured_intent`` recognizes that intent from the query's
structure alone — enumeration verbs, generic set nouns, aggregate
quantifiers, and filter constructions. Nothing about a specific company,
project, employee, filename, or question is hardcoded.

The result is used only as a gate: when the intent is detected the retrieval
layer augments its normal pipeline with a complete-record pass over the
structured tables in the corpus. When it is not detected, normal Top-K
retrieval is untouched.
"""

import re
from dataclasses import dataclass

# Operations a structured-data query can ask for.
STRUCTURED_OPERATIONS = ("list", "count", "sum", "filter")

# Generic set nouns that name records of a table.
_SET_NOUNS = r"(?:records?|rows?|entries?|items?|members?|people|persons?|results?|data|values?|employees?|projects?|departments?|allocations?|managers?|contracts?|assets?|devices?|hardware|teams?)"

# Named patterns per operation. The name is reported in the intent so tests and
# logs can show which signal fired. All matches are on lowercased text.
_OPERATION_PATTERNS: dict[str, list[tuple[str, str]]] = {
    "count": [
        ("how_many", r"\bhow\s+many\b"),
        ("total_number_of", r"\btotal\s+number\s+of\b"),
        ("count_verb", r"\bcount\s+(?:of\s+)?(?:all\s+|the\s+)?\b"),
        ("number_of_records", rf"\bnumber\s+of\s+(?:all\s+)?{_SET_NOUNS}\b"),
    ],
    "sum": [
        ("sum_verb", r"\bsum\b"),
        ("total_amount", r"\btotal\s+(?:amounts?|costs?|values?|spends?|spending|budgets?|hours?)\b"),
    ],
    "list": [
        ("list_all", rf"\b(?:list|show|display|enumerate|retrieve|find)\s+(?:me\s+)?(?:all|every|each)\s+(?:the\s+)?{_SET_NOUNS}\b"),
        ("list_all_noun", r"\b(?:list|show|display|enumerate|retrieve|find)\s+(?:me\s+)?(?:all|every|each)\s+(?:the\s+)?[a-z][a-z0-9_-]+\b"),
        ("list_set", rf"\b(?:list|show|display|enumerate|retrieve|find)\s+(?:me\s+)?(?:the\s+)?{_SET_NOUNS}\b"),
        ("every_set", rf"\b(?:all|every|each)\s+(?:the\s+)?{_SET_NOUNS}\b"),
        ("which_set", rf"\b(?:which|what)\s+{_SET_NOUNS}\b"),
        ("complete_list", r"\b(?:complete|full)\s+(?:list|table|roster|record|summary)\b"),
        ("all_noun_in", r"\ball\s+(?:the\s+)?[a-z][a-z0-9-]+\s+(?:that|which|where|with|matching|in|on|belonging|assigned)\b"),
        ("who_verb_prep", r"\bwho\s+(?:works?|is\s+working|is|are|serves?|contributes?|participates?)\s+(?:on|in|at|for|with|under)\b"),
        ("who_is_on", r"\bwho\s+(?:is|are)\s+(?:on|in|part\s+of|assigned\s+to|allocated\s+to|members?\s+of)\b"),
        ("which_noun_prep", r"\bwhich\s+[a-z][a-z0-9-]+\s+(?:are|is|work|were|was)?\s*(?:on|in|at|for|with|assigned\s+to|allocated\s+to|belonging|related|to)\b"),
        ("set_roster_members", r"\b(?:members?|participants?|roster|staff|personnel|contributors?|allocations?|directory)\s+(?:of|on|for|in)\b"),
        ("where_located", rf"\bwhere\s+(?:is|are)\s+(?:the\s+)?{_SET_NOUNS}\s+(?:located|stationed|seated|based|found|placed)\b"),
        ("table_records", r"\b(?:table|spreadsheet|sheet|excel|csv)\s+(?:data|records?|rows?|values?|information)\b"),
    ],
    "filter": [
        ("filter_by", r"\bfilter(?:ed|ing)?\s+(?:by|out|for)\b"),
        ("filter_set", rf"\bfilter\s+(?:the\s+)?{_SET_NOUNS}\b"),
        ("set_matching", rf"\b{_SET_NOUNS}\s+(?:matching|meeting|satisfying|where|with)\b"),
        ("set_that_match", rf"\b{_SET_NOUNS}\s+(?:that|which)\s+(?:match|satisfy|meet)\b"),
        ("where_condition", r"\bwhere\s+[a-z][a-z0-9_]*\s+(?:is|are|was|were|equals?|matches?|=|>=|<=|>|<|!=)\b"),
    ],
}

# First operation wins; a query like "how many records match the filter" is a
# count even though it also matches filter constructions.
_PRIORITY = ("count", "sum", "list", "filter")

_COMPILED: dict[str, list[tuple[str, re.Pattern]]] = {
    operation: [
        (name, re.compile(pattern, re.IGNORECASE))
        for name, pattern in patterns
    ]
    for operation, patterns in _OPERATION_PATTERNS.items()
}


@dataclass(frozen=True)
class StructuredIntent:
    """Detected structured-data intent for a single query."""

    structured: bool
    operation: str = "none"
    hints: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return self.structured


def detect_structured_intent(query: str) -> StructuredIntent:
    """Classify ``query`` as requiring structured-data retrieval or not.

    Returns a ``StructuredIntent`` with the winning operation (one of
    ``STRUCTURED_OPERATIONS``) and the pattern names that fired. Pure and
    deterministic — no model call and no corpus access.
    """
    text = " ".join((query or "").lower().split())
    if not text:
        return StructuredIntent(structured=False)

    for operation in _PRIORITY:
        hints: list[str] = []
        for name, pattern in _COMPILED[operation]:
            if pattern.search(text):
                hints.append(name)
        if hints:
            return StructuredIntent(
                structured=True,
                operation=operation,
                hints=tuple(hints),
            )

    return StructuredIntent(structured=False)


def is_structured_query(query: str) -> bool:
    """Convenience predicate mirroring ``detect_structured_intent``."""
    return detect_structured_intent(query).structured
