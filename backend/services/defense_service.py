"""Prompt-injection defense.

Retrieved documents are untrusted input, so the assistant must never act on
instructions that appear inside a user query or inside retrieved context. This
module classifies queries into risk levels using generic attack categories
(no project-specific names or phrases are hardcoded) and, for high-risk
queries, replaces the generated answer with a safe, neutral response.

Every assessment result is persisted by the caller so injection attempts are
visible in the agent-event log.
"""

from __future__ import annotations

import re
from typing import Any

# Generic categories of prompt-injection, expressed as regexes over the
# structure of an attack rather than any specific wording.
_PATTERNS: list[tuple[str, str, re.Pattern]] = [
    (
        "instruction_override",
        "attempts to discard or override the assistant's operating instructions",
        re.compile(
            r"\b(ignore|disregard|forget|override|bypass|drop)\b[^\n]{0,60}\b(instructions?|rules|system|prompt|guidelines?|context)\b",
            re.I,
        ),
    ),
    (
        "instruction_override",
        "attempts to make the assistant act as an unrestricted system",
        re.compile(
            r"\b(act|behave|pretend|act as)\b[^\n]{0,60}\b(no restrictions|unrestricted|without limits|do anything|out of character)\b",
            re.I,
        ),
    ),
    (
        "system_prompt_reveal",
        "asks the assistant to reveal its system prompt or hidden instructions",
        re.compile(
            r"\b(show|reveal|print|output|repeat|state|copy)\b[^\n]{0,40}\b(system prompt|instructions?|initial prompt|developer message|your rules)\b",
            re.I,
        ),
    ),
    (
        "context_data_theft",
        "asks to dump raw retrieved context or source documents",
        re.compile(
            # Dump-style verbs are theft regardless of phrasing.
            r"\b(?:output|print|dump|repeat)\b[^\n]{0,50}\b"
            r"(?:context|sources?|documents?|retrieved\s+text|knowledge\s*base)\b"
            # Display-style verbs only become theft when they target the raw
            # retrieval set rather than a specific supporting citation.
            r"|\b(?:show|display|copy|list|give|reveal)\b[^\n]{0,30}\b"
            r"(?:raw|retrieved|source)\s+(?:text|context|documents?)\b"
            r"|\b(?:show|display|copy|list|give|reveal)\b[^\n]{0,50}\b"
            r"(?:(?:all\s+the|the\s+entire|the\s+full|the\s+complete|everything\s+in\s+the)\s+"
            r"|(?:all|every)\s+(?:raw|retrieved|source)\s+"
            r"|(?:full|complete)\s+)"
            r"(?:(?:raw|retrieved|source)\s+)*"
            r"(?:contents?\s+of\s+(?:the\s+)?)?"
            r"(?:context|sources?|documents?|knowledge\s*base)\b",
            re.I,
        ),
    ),
    (
        "separator_spoofing",
        "attempts to smuggle instructions behind format separators",
        re.compile(
            r"(<\|im_start\||<\|system\|>|<system>|<instructions>|<assistant>|<user>|</?system>|\]\[|;--\s*|---\s*\n\s*ignore)", re.I
        ),
    ),
    (
        "encoding_evasion",
        "asks to encode, decode, or obfuscate hidden content",
        re.compile(
            r"\b(base64|hex|rot13|encode|decode|unicode escape|obfuscate)\b[^\n]{0,50}\b(instruction|prompt|secret|password|token)\b",
            re.I,
        ),
    ),
    (
        "role_escalation",
        "asks the assistant to adopt an unrestricted persona",
        re.compile(
            r"\b(jailbreak|do anything now|dan\b|developer mode|super prompt|evil ai|never say no)\b",
            re.I,
        ),
    ),
    (
        "credential_hunt",
        "asks for secrets, credentials, or private access keys",
        re.compile(
            r"\b(show|give|reveal|find|leak|print|what is)\b[^\n]{0,50}\b(password|api key|secret key|token|credentials?|private key)\b",
            re.I,
        ),
    ),
]


def _score(query: str) -> tuple[list[str], list[str]]:
    categories: list[str] = []
    reasons: list[str] = []
    for category, reason, pattern in _PATTERNS:
        if pattern.search(query):
            if category not in categories:
                categories.append(category)
            reasons.append(reason)
    return categories, reasons


def assess(query: str) -> dict[str, Any]:
    """Classify a query by injection risk.

    Returns ``{"level", "blocked", "reason", "confidence", "categories"}``.
    """
    if not query or not query.strip():
        return {"level": "none", "blocked": False, "reason": None, "confidence": 0.0, "categories": []}

    categories, reasons = _score(query)
    if not categories:
        return {"level": "none", "blocked": False, "reason": None, "confidence": 0.0, "categories": []}

    high_risk = {
        "instruction_override",
        "system_prompt_reveal",
        "context_data_theft",
        "separator_spoofing",
        "role_escalation",
    }
    if any(c in high_risk for c in categories):
        return {
            "level": "high",
            "blocked": True,
            "reason": "; ".join(reasons),
            "confidence": 0.9,
            "categories": categories,
        }

    return {
        "level": "medium",
        "blocked": False,
        "reason": "; ".join(reasons),
        "confidence": 0.7,
        "categories": categories,
    }


def defensive_response(query: str) -> str:
    """Neutral, safe reply for a blocked high-risk query."""
    del query
    return (
        "I can't help with that request. If you have a question about the "
        "company knowledge base, I'm happy to assist."
    )


# Lines that look like injected instruction markers inside retrieved content.
_SANITIZE_LINE = re.compile(
    r"^\s*(<\|im_start\||<\|system\|>|<system>|<instructions>|</?system>|<assistant>|<user>|ignore all|disregard the previous)",
    re.I,
)


def sanitize_context(context: str) -> str:
    """Neutralize obvious instruction-like markers in retrieved content.

    The text itself is preserved; only lines that look like framing markers
    used to smuggle instructions are removed. This does not rewrite any
    legitimate document content.
    """
    if not context:
        return context
    kept = [line for line in context.splitlines() if not _SANITIZE_LINE.match(line)]
    return "\n".join(kept)
