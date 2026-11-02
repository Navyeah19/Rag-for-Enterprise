"""Image-intent detection — decides *what to do* with a picture.

``query_routing.classify_query`` already answers a different question (does this
query need visual evidence for retrieval?). This module answers the action
question and is deliberately a separate axis, so the retrieval route, the
confidence calibration and the cache guards keep behaving exactly as before:

  - ``text_rag``            — ordinary text answer, no image work;
  - ``image_retrieval``     — show an image that already exists in the KB;
  - ``image_generation``    — make a brand-new image from a description;
  - ``image_annotation``    — mark up an existing image (highlight/arrow/label);
  - ``image_explanation``   — display an existing diagram and explain it;
  - ``image_qa``            — answer from what is visible in an image.

Everything here is deterministic pattern matching: no model call, and no
document, room or company name is hardcoded. "image" appearing in a sentence is
never by itself a generation request — generation needs a creation verb applied
to the picture, while references to an existing artifact route to retrieval.
"""

from __future__ import annotations

import re

TEXT_RAG = "text_rag"
IMAGE_RETRIEVAL = "image_retrieval"
IMAGE_GENERATION = "image_generation"
IMAGE_ANNOTATION = "image_annotation"
IMAGE_EXPLANATION = "image_explanation"
IMAGE_QA = "image_qa"

IMAGE_INTENTS = (
    IMAGE_RETRIEVAL,
    IMAGE_GENERATION,
    IMAGE_ANNOTATION,
    IMAGE_EXPLANATION,
    IMAGE_QA,
)

# Anything that denotes a picture the assistant can show, mark up, or explain.
_VISUAL_ARTIFACT = (
    r"(?:image|images|picture|pictures|photo|photos|photograph|photographs|screenshot|screenshots"
    r"|diagram|diagrams|illustration|illustrations|graphic|graphics|artwork|poster|banner|mockup"
    r"|chart|charts|graph|graphs|dashboard|dashboards|floor\s+plan|floor\s+map|floorplan|map|maps"
    r"|architecture\s+diagram|system\s+diagram|flow\s*chart|flowchart|org\s*chart|organization\s*chart"
    r"|drawing|drawings|sketch|render|visual|visuals|infographic)"
)

_CREATE_VERB = r"(?:generate|create|make|draw|render|produce|design|synthesi[sz]e|build|paint|compose)"

# A creation verb only asks for a *new* picture when it governs the artifact
# itself ("generate an image of X"), not when it governs text about a picture
# ("create a summary of the floor plan") and not when the artifact is already
# identified as existing ("generate a description of the existing diagram").
_GENERATION_RE = re.compile(
    rf"\b(?:{_CREATE_VERB})\b[^?.;]{{0,40}}?\b(?:a|an|the|some|one|me)?\s*"
    rf"(?:new|fresh|custom|original)?\s*{_VISUAL_ARTIFACT}\b",
    re.IGNORECASE,
)

# ...unless the request points at material that already exists.
_EXISTING_SOURCE_RE = re.compile(
    r"\b(?:the|this|our|my|an?\s)?\s*(?:existing|current|uploaded|indexed|attached|linked)\s+"
    rf"(?:{_VISUAL_ARTIFACT}|image|file|document|png|jpg|jpeg|webp)\b"
    r"|\b(?:from|in)\s+(?:our|the|my)\s+(?:knowledge\s*base|kb|documents?|uploads?)\b",
    re.IGNORECASE,
)

_ANNOTATION_VERB = (
    r"(?:highlight|highlights?ed|mark|marks?ed|outline|outlines?d|circle|circles?d|box(?:\s+in)?"
    r"|annotate|annotations?|label|labels?ed|arrow|arrows|point\s+to|call\s+out|underline|strike\s*out)"
)
_ANNOTATION_RE = re.compile(
    rf"\b(?:{_ANNOTATION_VERB})\b[^?.;]{{0,80}}\b(?:{_VISUAL_ARTIFACT}|floor\s*plan|plan|section|area|zone|room|rooms|wing|corridor|department|team|component|module)\b",
    re.IGNORECASE,
)
_ANNOTATION_REVERSE_RE = re.compile(
    rf"\b(?:{_VISUAL_ARTIFACT})\b[^?.;]{{0,40}}\b(?:and|,)\s*(?:{_ANNOTATION_VERB})\b",
    re.IGNORECASE,
)

_EXPLAIN_VERB = (
    r"(?:explain|explains?|describes?|describe|walk\s+me\s+through|break\s+down"
    r"|tell\s+me\s+(?:about|where|what|which|how)|interpret)"
)
_EXPLANATION_RE = re.compile(
    rf"(?:\b(?:{_EXPLAIN_VERB})\b[^?.;]{{0,60}}\b{_VISUAL_ARTIFACT}\b)"
    rf"|(?:\b{_VISUAL_ARTIFACT}\b[^?.;]{{0,60}}\b(?:{_EXPLAIN_VERB})\b)"
    rf"|(?:\b(?:with|using|alongside|against)\s+(?:the\s+)?(?:image|diagram|picture|floor\s*plan|chart|it)\b)",
    re.IGNORECASE,
)

# Reading values off a picture, or comparing two of them, is visual QA: the
# answer is only defensible by looking at the image.
_QA_RE = re.compile(
    rf"\b(?:compare|contrast|read|what\s+does|what\s+do|what(?:'s| is| are)\s+shown|which|how\s+many)\b"
    rf"[^.?;]{{0,80}}\b{_VISUAL_ARTIFACT}\b"
    rf"|\b{_VISUAL_ARTIFACT}\b[^.?;]{{0,40}}\b(?:show|shows|showing|read|reads|display|displays)\b[^.?;]{{0,40}}\b"
    r"(?:metrics?|values?|numbers?|labels?|legends?|axes|axis|data|percentages?|scores?)\b",
    re.IGNORECASE,
)

_SHOW_VERB = r"(?:show|display|retrieve|find|open|pull\s+up|locate|fetch|bring\s+up|view|see)"
_RETRIEVAL_RE = re.compile(
    rf"\b(?:{_SHOW_VERB})\b[^?.;]{{0,50}}\b{_VISUAL_ARTIFACT}\b",
    re.IGNORECASE,
)

# Asking whether a picture exists, or where it is, is also retrieval: the work
# is to surface the stored file, not to read values off it or draw a new one.
_LOCATION_RE = re.compile(
    rf"\b(?:do|does|did)\b[^?.;]{{0,24}}\b(?:we|i|you|they)\b[^?.;]{{0,24}}\b(?:have|had|keep|kept|store|stored)\b"
    rf"[^?.;]{{0,40}}\b{_VISUAL_ARTIFACT}\b"
    rf"|\b(?:have|has)\s+(?:we|you)\s+(?:got\s+)?[^?.;]{{0,30}}\b{_VISUAL_ARTIFACT}\b"
    rf"|\b(?:is|are|was|were)\s+(?:there\s+)?(?:any|an?)\b[^?.;]{{0,40}}\b{_VISUAL_ARTIFACT}\b"
    rf"|\bwhere\s+(?:is|are|can\s+(?:i|we)\s+(?:find|see))\b[^?.;]{{0,50}}\b{_VISUAL_ARTIFACT}\b"
    rf"|\b(?:which|what)\s+(?:document|docs?|file|folder|page)\b[^?.;]{{0,30}}\b(?:has|have|contain|includes?)\b"
    rf"[^?.;]{{0,40}}\b{_VISUAL_ARTIFACT}\b"
    rf"|\b{_VISUAL_ARTIFACT}\b[^?.;]{{0,40}}\b(?:in|inside|within)\s+(?:the|our|my)\s+"
    rf"(?:knowledge\s*base|kb|documents?|uploads?|corpus)\b",
    re.IGNORECASE,
)

# The phrase a marker should be aimed at: "highlight the Engineering section"
# -> "Engineering section". Trailing plan references are stripped so the target
# is the region, not the document name.
_TARGET_STOP = re.compile(
    r"\b(?:on|in|of|over|within|from)\s+(?:the\s+)?(?:existing|attached|uploaded|indexed|"
    r"knowledge\s*base|floor\s*plan|floor\s*map|image|picture|diagram|map|plan|chart|photo|screenshot)\b.*$",
    re.IGNORECASE | re.DOTALL,
)
_TARGET_RE = re.compile(
    rf"\b(?:{_ANNOTATION_VERB})\s+(?:the\s+|a\s+|an\s+|all\s+)?([^?.;,]{{2,90}})",
    re.IGNORECASE,
)
# "Annotate the floor plan to show the Server Room" names the sheet first, so
# the region the marker wants is what comes after the pivot, not before it.
_TARGET_PIVOT_RE = re.compile(
    r"\s+\bto\s+(?:show|mark|highlight|indicate|label|call\s+out|point(?:\s+out)?(?:\s+to)?|name)\s+"
    r"(?:the\s+|a\s+|an\s+|its\s+)?(.{2,90})$",
    re.IGNORECASE,
)

_VISUAL_ARTIFACT_RE = re.compile(_VISUAL_ARTIFACT, re.IGNORECASE)


def classify_image_intent(question: str) -> str:
    """Return one of the ``IMAGE_INTENTS`` labels or ``TEXT_RAG``."""
    text = (question or "").strip()
    if not text:
        return TEXT_RAG

    mentions_artifact = bool(_VISUAL_ARTIFACT_RE.search(text))
    if not mentions_artifact and not _ANNOTATION_RE.search(text):
        return TEXT_RAG

    # Generation wins only when nothing in the request points at existing
    # material; "generate a caption for the existing diagram" is not a new image.
    if _GENERATION_RE.search(text) and not _EXISTING_SOURCE_RE.search(text):
        return IMAGE_GENERATION

    if _ANNOTATION_RE.search(text) or _ANNOTATION_REVERSE_RE.search(text):
        return IMAGE_ANNOTATION

    # Existence and location come before visual QA: "Do we have a diagram of X"
    # asks whether a file is there, and answering it means finding it, not
    # reading numbers off it.
    if mentions_artifact and _LOCATION_RE.search(text):
        return IMAGE_RETRIEVAL

    if mentions_artifact and _QA_RE.search(text):
        return IMAGE_QA

    if mentions_artifact and _EXPLANATION_RE.search(text):
        return IMAGE_EXPLANATION

    if mentions_artifact and _RETRIEVAL_RE.search(text):
        return IMAGE_RETRIEVAL

    # A visual noun with no actionable verb is still an image question.
    return IMAGE_QA if mentions_artifact else TEXT_RAG


def involves_image_work(intent: str) -> bool:
    """True when the turn must not be served from the text-answer cache."""
    return intent in IMAGE_INTENTS


def extract_annotation_target(question: str) -> str:
    """Best-effort region label the user wants marked on the image."""
    match = _TARGET_RE.search(question or "")
    if not match:
        return ""
    target = _TARGET_STOP.sub("", match.group(1)).strip(" .,;:")
    pivot = _TARGET_PIVOT_RE.search(target)
    if pivot:
        target = pivot.group(1)
    # Keep the noun phrase readable: cap it and drop leading verbs.
    return re.sub(r"\s{2,}", " ", target).strip(" .,;:")[:120]


def artifact_keywords(question: str) -> list[str]:
    """Visual artifact nouns named in the question, for source selection."""
    return [m.group(0).lower() for m in _VISUAL_ARTIFACT_RE.finditer(question or "")]
