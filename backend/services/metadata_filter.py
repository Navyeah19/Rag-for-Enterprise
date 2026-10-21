"""Safe metadata filter extraction for targeted RAG retrieval.

Inspects user queries for explicit, unambiguous document indicators and maps
them to exact metadata fields stored in Pinecone (e.g. 'filename').
Only applies a filter when the query clearly targets a specific source document.
Never applies an aggressive filter to general or multi-document questions.
"""

import re
from typing import Any

# Canonical mappings from reliable regex triggers to indexed filename metadata
_DOCUMENT_FILTER_PATTERNS: list[tuple[re.Pattern, str]] = [
    (
        re.compile(r"\b(leave\s*policy|global\s*leave|vacation\s*policy|time[- ]off\s*policy|annual\s*leave\s*policy|maternity\s*leave|paternity\s*leave)\b", re.IGNORECASE),
        "leave__policy.pdf",
    ),
    (
        re.compile(r"\b(hr\s*handbook|employee\s*handbook|staff\s*handbook)\b", re.IGNORECASE),
        "hr handbook.pdf",
    ),
    (
        re.compile(r"\b(security\s*policy|infosec\s*policy|password\s*policy|access\s*control\s*policy)\b", re.IGNORECASE),
        "security policy.pdf",
    ),
    (
        re.compile(r"\b(incident\s*log|security\s*incident|breach\s*log|incident_log)\b", re.IGNORECASE),
        "incident_log.csv",
    ),
    (
        re.compile(r"\b(floor\s*plan|office\s*layout|seating\s*chart|floor_plan)\b", re.IGNORECASE),
        "floor_plan.png",
    ),
    (
        re.compile(r"\b(employee\s*directory|staff\s*directory|directory\.xlsx)\b", re.IGNORECASE),
        "Employee_Directory.xlsx",
    ),
    (
        re.compile(r"\b(project\s*portfolio|portfolio\s*presentation|portfolio\s*slides|portfolio\.pptx)\b", re.IGNORECASE),
        "Project Portfolio.pptx",
    ),
    (
        re.compile(r"\b(project\s*allocation|project_allocation|staffing\s*allocation)\b", re.IGNORECASE),
        "project_allocation.xlsx",
    ),
    (
        re.compile(r"\b(sprint\s*meeting\s*minutes|meeting\s*minutes|sprint_meeting_minutes)\b", re.IGNORECASE),
        "Sprint_Meeting_Minutes.md",
    ),
    (
        re.compile(r"\b(software\s*requirements\s*specification|\bsrs\b|requirements\s*spec)\b", re.IGNORECASE),
        "knowledge_base\\Software Requirements Specification.docx",
    ),
    (
        re.compile(r"\b(vendor\s*contract|supplier\s*agreement|vendor_contract)\b", re.IGNORECASE),
        "knowledge_base\\vendor_contract.docx",
    ),
]

# Directive phrases that strongly signal intent to isolate a single document
_DIRECTIVE_PATTERNS = [
    r"\b(?:in|from|according\s+to|as\s+per|check|per|under)\s+(?:the\s+)?",
    r"\b(?:what\s+does\s+the|show\s+me\s+the|find\s+in\s+the)\s+",
]

# An employee identifier does not identify the source on its own. A question that
# also names a project, or asks for a field stored on the allocation record
# (Project Role, Allocation (%), Reporting Manager), is answered from
# project_allocation.xlsx, so narrowing it to the Employee Directory would hide the
# very row that resolves it.
_ALLOCATION_SCOPED_ASK = re.compile(
    r"\b(?:project\s+role|allocated|allocation|manager|report(?:s|ing)?)\b",
    re.IGNORECASE,
)
_NAMED_PROJECT_REFERENCE = re.compile(
    r"\bprojects?\s+[a-z][a-z0-9_]*\b|\bPRJ\d+\b", re.IGNORECASE
)


def spans_allocation_source(query: str) -> bool:
    return bool(
        _ALLOCATION_SCOPED_ASK.search(query) or _NAMED_PROJECT_REFERENCE.search(query)
    )


def extract_metadata_filter(query: str) -> dict[str, Any] | None:
    """Extract a reliable metadata filter if the query unambiguously targets one document.

    Safety guardrails:
    1. If the query matches 0 documents -> return None (normal unfiltered search).
    2. If the query matches 2+ different documents (e.g. comparisons) -> return None.
    3. If query mentions a document title but in a vague/ambiguous context without directive,
       verify the match is strong before applying.
    """
    if not query or not query.strip():
        return None

    # Sprint 2 Phase 4: Entity-ID fast path.
    # When the query contains an explicit structured entity ID, narrow to
    # its authoritative source file immediately. This reduces noise from
    # multi-document semantic search and avoids the CrossEncoder ranking
    # the wrong table first.
    _ENTITY_ID_PATTERNS: list[tuple[re.Pattern, str]] = [
        # Employee IDs → Employee Directory
        (re.compile(r"\bEMP\d+\b", re.IGNORECASE), "Employee_Directory.xlsx"),
        # Incident IDs → incident log
        (re.compile(r"\bINC\d+\b", re.IGNORECASE), "incident_log.csv"),
        # Project IDs (PRJ prefix, not project names) → project allocation
        (re.compile(r"\bPRJ\d+\b", re.IGNORECASE), "project_allocation.xlsx"),
    ]
    entity_matched_files: set[str] = set()
    for eid_pattern, eid_filename in _ENTITY_ID_PATTERNS:
        if eid_pattern.search(query):
            entity_matched_files.add(eid_filename)
    # Only apply a single-file entity filter when exactly one source type matched.
    # If the query mixes e.g. EMP + INC, fall through to the normal logic.
    if len(entity_matched_files) == 1:
        if entity_matched_files == {"Employee_Directory.xlsx"} and spans_allocation_source(query):
            # The employee record is only one side of this ask; the allocation
            # table holds the project-scoped field, so no single file answers it.
            return None
        return {"filename": next(iter(entity_matched_files))}

    matched_filenames: set[str] = set()

    for pattern, filename in _DOCUMENT_FILTER_PATTERNS:
        if pattern.search(query):
            matched_filenames.add(filename)

    # If multiple distinct documents are referenced (e.g. cross-document comparison),
    # do not apply a single-document filter.
    if len(matched_filenames) != 1:
        return None

    target_filename = next(iter(matched_filenames))

    # Check for directive patterns or explicit filename mention
    has_directive = any(
        re.search(f"{directive_prefix}", query, re.IGNORECASE)
        for directive_prefix in _DIRECTIVE_PATTERNS
    )
    is_exact_file_mention = (
        target_filename.lower() in query.lower()
        or target_filename.split("\\")[-1].lower() in query.lower()
    )

    # Apply filter if directive present, exact file mentioned, or concise title match
    if has_directive or is_exact_file_mention or len(query.split()) <= 8:
        return {"filename": target_filename}

    return None
