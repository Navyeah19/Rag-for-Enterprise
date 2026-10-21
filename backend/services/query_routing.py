"""Lightweight query routing — decides whether a question needs visual evidence.

Qwen2.5-VL is only invoked at *ingestion* time, never per-query, so routing is
cheap and deterministic: a keyword/pattern scan classifies the question into

  - ``text_only`` — existing text RAG pipeline, no visual evidence needed;
  - ``visual`` — asks about what is visible in an image, map, chart, etc.;
  - ``mixed`` — needs text sources AND visual evidence (e.g. "which employees
    work in team X and where is their office located?").

The route is recorded on the retrieval plan and used to annotate evidence; it
never adds model calls. Everything here is generic — no company, department,
image, or document names are hardcoded.
"""

from __future__ import annotations

import re

# Signals that the question is about something visible in an image.
_VISUAL_HINTS = (
    r"\bfloor\s+plan\b",
    r"\bfloor\s+map\b",
    r"\bmap\b",
    r"\bdiagram\b",
    # These terms commonly refer to a visual artifact even when the user does
    # not explicitly say "image" or "diagram".
    r"\barchitecture\b",
    r"\bdashboards?\b",
    r"\billustrated\b",
    r"\bpipeline\b",
    r"\bvisual(?:ly)?\b",
    r"\b(?:png|jpeg|jpg|webp)\b",
    r"\bchart\b",
    r"\bgraphs?\b",
    r"\bscreenshot\b",
    r"\bsnapshot\b",
    r"\bimage\b",
    r"\bpictures?\b",
    r"\bphotos?\b",
    r"\bslides?\b",
    r"\bvisible\b",
    r"\blayout\b",
    r"\borganization(?:al)?\s+chart\b",
    r"\bsignage\b",
    r"\bposter\b",
    r"\bwhere (?:is|are|are the)\b",
    r"\blocated\b",
    r"\bposition(?:ed)?\b",
    r"\blocation\b",
    r"\barea(?:s)?\b",
    r"\bregion(?:s)?\b",
    r"\bnext to\b",
    r"\bnear\b",
    r"\badjacent\b",
    r"\bopposite\b",
    r"\btop(?:-|\s)?floor\b",
    r"\b(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)\s+floor\b",
    r"\bfloor\s+\d\b",
    r"\bwing\b",
    r"\bzones?\b",
)

# Signals that the question also needs people/entities/text data.
_TEXT_HINTS = (
    r"\bhow many\b",
    r"\bcount\b",
    r"\bemployees?\b",
    r"\bteam(?:s)?\b",
    r"\bdepartment(?:s)?\b",
    r"\bpeople\b",
    r"\bstaff\b",
    r"\bnames?\b",
    r"\bemail\b",
    r"\bpolicy\b",
    r"\breport\b",
    r"\bworked?\b",
    r"\bmanaged?\b",
    r"\bresponsible\b",
    r"\bassigned\b",
    r"\bproject allocation\b",
    # A question about written or code sources can use a spatial idiom ("where is
    # the login endpoint") without asking about a picture. Naming the text it
    # wants keeps the route off the image-only path, which discards every
    # non-image chunk it retrieves.
    r"\bfiles?\b",
    r"\bfilenames?\b",
    r"\b(?:code|script|scripts|module|modules|function|functions|"
    r"class|classes|endpoint|endpoints|api|apis|repository|readme)\b",
    # "Data Sources" is a common heading inside architecture diagrams, not a
    # request for text retrieval. Treat source as a text-route signal only when
    # the question identifies written/source material explicitly.
    r"\b(?:text\s+sources?|source\s+(?:files?|documents?))\b",
    r"\b(?:doc|docs|document|documents|paragraph|sentence|wording|text)\b",
)

_VISUAL_RE = re.compile("|".join(_VISUAL_HINTS), re.IGNORECASE)
_TEXT_RE = re.compile("|".join(_TEXT_HINTS), re.IGNORECASE)


def classify_query(question: str) -> str:
    """Classify a question as ``text_only``, ``visual``, or ``mixed``."""
    text = (question or "").strip()
    if not text:
        return "text_only"
    has_visual = _VISUAL_RE.search(text) is not None
    if not has_visual:
        return "text_only"
    has_text = _TEXT_RE.search(text) is not None
    return "mixed" if has_text else "visual"


def annotate_plan(plan: dict, question: str) -> dict:
    """Attach the route to a retrieval plan dict without changing the plan."""
    plan = dict(plan or {})
    plan["query_route"] = classify_query(question)
    return plan
