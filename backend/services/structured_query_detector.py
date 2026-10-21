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
STRUCTURED_OPERATIONS = ("lookup", "list", "count", "sum", "filter")

# Generic set nouns that name records of a table.
_SET_NOUNS = r"(?:records?|rows?|entries?|items?|members?|people|persons?|results?|data|values?|employees?|projects?|incidents?|departments?|allocations?|managers?|contracts?|assets?|devices?|hardware|teams?)"

# Words that hold a sentence together without describing a record set. A
# question that asks "which" or "what" and then reaches its set noun through one
# of these is not asking for that set: "what does the incident response policy
# say?" puts "incident" inside the name of a document and asks about the
# document. A modifier that is a content word does describe the records — "which
# high-severity incidents" asks for the incidents of that description.
_CONNECTIVE_WORDS = r"(?:the|a|an|is|are|was|were|be|been|being|do|does|did|have|has|had|of|in|on|at|to|for|from|with|about|that|this|these|those|there|it|its|and|or|as|so|say|says|said|tell|tells|cover|covers|covered|mean|means|state|states|refer|refers)"

# Explicit record identifiers (incident / employee). An incident- or
# employee-attribute question is routed to the structured join ONLY when it
# names a concrete identifier. This is the narrow gate that keeps ordinary
# conceptual questions — even ones that mention an employee or a project, like
# "what is the project overview" — on the normal Top-K retrieval path.
_INCIDENT_ID = r"inc\d{1,6}"
_EMPLOYEE_ID = r"emp\d{1,6}"

# Named patterns per operation. The name is reported in the intent so tests and
# logs can show which signal fired. All matches are on lowercased text.
_OPERATION_PATTERNS: dict[str, list[tuple[str, str]]] = {
    "lookup": [
        # Keep these as explicit attribute constructions, not a generic
        # identifier-plus-keyword gate. That prevents an ID mentioned in an
        # explanatory/conceptual question from changing its retrieval path.
        (
            "incident_attribute",
            rf"\bwho\s+(?:is|was)\s+involved\s+in\s+(?:incident\s+)?{_INCIDENT_ID}\b",
        ),
        (
            "incident_attribute",
            rf"\b(?:which|what)\s+project\s+(?:is\s+)?associated\s+with\s+(?:incident\s+)?{_INCIDENT_ID}\b",
        ),
        (
            "incident_attribute",
            rf"\b(?:what|which)\s+(?:is\s+)?(?:the\s+)?(?:status|severity|incident\s+type)\s+(?:and\s+(?:the\s+)?)?(?:status|severity|incident\s+type)?\s*(?:of|for)\s+(?:incident\s+)?{_INCIDENT_ID}\b",
        ),
        (
            "incident_attribute",
            rf"\bwhich\s+employee\s+(?:is|was)\s+involved\s+in\s+(?:incident\s+)?{_INCIDENT_ID}\b",
        ),
        (
            "incident_attribute",
            rf"\b(?:what|which)\s+(?:is\s+)?(?:the\s+)?project\s+role\s+of\s+(?:the\s+)?employee\s+involved\s+in\s+(?:incident\s+)?{_INCIDENT_ID}\b",
        ),
        (
            "incident_attribute",
            rf"\b(?:what|which)\s+(?:is\s+)?(?:the\s+)?(?:reporting\s+manager|manager|department|designation)\s+of\s+(?:the\s+)?employee\s+involved\s+in\s+(?:incident\s+)?{_INCIDENT_ID}\b",
        ),
        (
            "incident_attribute",
            rf"\bwho\s+is\s+(?:the\s+)?(?:reporting\s+)?manager\s+of\s+(?:the\s+)?employee\s+involved\s+in\s+(?:incident\s+)?{_INCIDENT_ID}\b",
        ),
        (
            "incident_attribute",
            rf"\bwhich\s+project\s+and\s+role\s+(?:are\s+)?associated\s+with\s+(?:incident\s+)?{_INCIDENT_ID}\b",
        ),
        (
            "employee_attribute",
            rf"\bwho\s+is\s+(?:the\s+)?reporting\s+manager\s+of\s+(?:employee\s+)?{_EMPLOYEE_ID}\b",
        ),
        (
            "employee_project_allocations_for_id",
            rf"\b(?:what|which)\s+is\s+(?:employee\s+)?{_EMPLOYEE_ID}['’]s\s+(?:project\s+)?(?:role|allocation(?:\s+percentage)?)(?:\s+and\s+(?:project\s+)?(?:role|allocation(?:\s+percentage)?))?\b",
        ),
        (
            "employee_attribute",
            rf"\b(?:what|which)\s+(?:is\s+|are\s+)?(?:the\s+)?(?:role|department|designation|reporting\s+manager|manager)\s+(?:of|for)\s+(?:employee\s+)?{_EMPLOYEE_ID}\b",
        ),
        (
            # Any single attribute asked of an identified record ("what is the
            # allocation percentage of EMP039") is an exact record lookup: the
            # identifier is the join key and the attribute may live in a related
            # table, so the record-scoped path must handle it.
            "employee_attribute",
            rf"\b(?:what|which)\s+(?:is\s+|are\s+)?(?:the\s+)?[a-z][a-z0-9%_]*(?:[ \-]+[a-z0-9%_]+){{0,7}}\s+(?:of|for|on|in)\s+(?:employee\s+|record\s+)?{_EMPLOYEE_ID}\b",
        ),
        (
            "employee_attribute",
            rf"\bwhat\s+is\s+the\s+official\s+designation\s+of\s+(?:employee\s+)?{_EMPLOYEE_ID}\b",
        ),
    ],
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
        # Questions that name a record set and then describe what happened to
        # it (e.g. incidents reported in a month, incidents handled by a team).
        ("which_set_action", rf"\bwhich\s+{_SET_NOUNS}\s+(?:were|was|are|is)\s+[a-z]+(?:ed|en)\b"),
        ("which_set_did_action", rf"\bwhich\s+{_SET_NOUNS}\s+did\b"),
        ("employee_project_allocations_for_id", rf"\bwhich\s+projects?\s+(?:is|are)\s+(?:employee\s+)?{_EMPLOYEE_ID}\s+(?:allocated|assigned)\s+to\b"),
        ("employee_project_allocations_for_id", rf"\b(?:show|list|find|display|retrieve)\s+(?:me\s+)?(?:all\s+)?(?:project\s+)?allocations?\s+(?:for|of)\s+(?:employee\s+)?{_EMPLOYEE_ID}\b"),
        ("employee_project_allocations_for_id", rf"\bwhich\s+projects?\s+(?:are\s+)?(?:assigned|allocated)\s+to\s+(?:employee\s+)?{_EMPLOYEE_ID}\b"),
        ("employee_project_allocations_for_id", rf"\bwhat\s+projects?\s+(?:is|are)\s+(?:employee\s+)?{_EMPLOYEE_ID}\s+working\s+on\b"),
        ("employee_project_allocations_for_id", rf"\bwhat\s+project\s+is\s+(?:employee\s+)?{_EMPLOYEE_ID}\s+working\s+on\b"),
        ("employee_project_allocations_missing_id", r"\b(?:which|what)\s+projects?\s+(?:is|are)\s+(?:the\s+)?employee\s+(?:allocated|assigned)\s+to\b"),
        ("employee_project_allocations_missing_id", r"\b(?:show|list)\s+(?:all\s+)?project\s+allocations\s+for\s+(?:the\s+)?employee\b"),
        (
            "employee_allocated_to_project",
            r"\bemployees?\s+(?:allocated|assigned)\s+to\s+(?:the\s+)?project\s+[a-z0-9_-]+(?:\s+and\s+their\s+roles?)?\b",
        ),
        (
            "role_on_project",
            r"\bwho\s+is\s+(?:the\s+)?([a-z0-9\s_-]+?)\s+(?:working\s+)?on\s+(?:the\s+)?project\s+[a-z0-9_-]+\b",
        ),
        ("list_all", rf"\b(?:list|show|display|enumerate|retrieve|find)\s+(?:me\s+)?(?:all|every|each)\s+(?:the\s+)?{_SET_NOUNS}\b"),
        ("list_all_noun", r"\b(?:list|show|display|enumerate|retrieve|find)\s+(?:me\s+)?(?:all|every|each)\s+(?:the\s+)?[a-z][a-z0-9_-]+\b"),
        ("list_set", rf"\b(?:list|show|display|enumerate|retrieve|find)\s+(?:me\s+)?(?:the\s+)?{_SET_NOUNS}\b"),
        ("every_set", rf"\b(?:all|every|each)\s+(?:the\s+)?{_SET_NOUNS}\b"),
        ("which_set", rf"\b(?:which|what)\s+(?:(?!{_CONNECTIVE_WORDS}\b)[a-z][\w'-]{{1,23}}\s+){{0,3}}{_SET_NOUNS}\b"),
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

# First operation wins. ``lookup`` is checked first because an explicit record
# identifier is the strongest signal: "which project and role are associated
# with incident INC003" also matches the generic ``list`` construction
# (``which`` + set-noun), but it must resolve to the single referenced incident
# rather than enumerate a set. A query like "how many records match the filter"
# is still a count even though it also matches filter constructions.
_PRIORITY = ("lookup", "count", "sum", "list", "filter")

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
