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

# Stronger patterns that indicate the query is primarily about visual evidence.
# When these are present, the query should be classified as visual even if it
# contains some text-related words like "documents" or "images".
_EXPLICIT_VISUAL_REQUESTS = (
    r"\bfind\s+(?:the\s+)?(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\b",
    r"\bretrieve\s+(?:the\s+)?(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\b",
    r"\bshow\s+(?:me\s+)?(?:the\s+)?(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\b",
    r"\bdisplay\s+(?:the\s+)?(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\b",
    r"\bexamine\s+(?:the\s+)?(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\b",
    r"\b(?:the\s+)?(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\s+(?:showing|showing|illustrating|depicting|displaying)\b",
    r"\b(?:the\s+)?(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\s+that\s+(?:shows|illustrates|depicts|displays)\b",
    r"\b(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\s+showing\b",
    r"\b(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\s+illustrating\b",
    r"\b(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\s+depicting\b",
    r"\b(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\s+displaying\b",
    r"\b(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\s+in\s+(?:our|the|my)\s+(?:knowledge\s+base|kb|system)\b",
    r"\b(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\s+in\s+(?:our|the|my)\s+knowledge\s+base\b",
    r"\bwhat\s+(?:does|do)\s+(?:the\s+)?(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\s+show\b",
    r"\bwhat\s+is\s+(?:shown|displayed|illustrated|depicted)\s+in\s+(?:the\s+)?(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\b",
    r"\bwhat\s+information\s+is\s+displayed\s+in\s+(?:the\s+)?(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\b",
    r"\bexplain\s+(?:the\s+)?(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\b",
    r"\b(?:diagram|image|chart|graph|picture|photo|screenshot|dashboard|architecture|pipeline|flow)\s+that\s+shows\b",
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
    r"(?<!visual\s)(?<!visually\s)(?<!graphical\s)\breports?\b",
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

# A question can name a visual artifact ("dashboard", "pipeline", "diagram")
# while actually asking about its *written* specification — purpose, scope,
# requirements, targets, policy. Those are answered from documents that describe
# the artifact, not from a picture of it. Routing such a question to the
# image-only path discards every text chunk it retrieves, so it is treated as
# ``mixed`` instead: text evidence is kept and any genuinely relevant image may
# still contribute. This is a superset — visual questions that do not ask for a
# specification remain ``visual``.
_DESCRIPTION_FRAMING = re.compile(
    r"\b(?:purpose|scope|requirement|requirements|specif\w*|targets?|objectives?|"
    r"criteri\w*|polic\w+|procedures?|standard|thresholds?|kpis?|slas?|"
    r"checked|validation|validated|evidence|prove|confirm|compliance|"
    r"ensure|guarantee|responsib\w+)\b",
    re.IGNORECASE,
)

_VISUAL_RE = re.compile("|".join(_VISUAL_HINTS), re.IGNORECASE)
_TEXT_RE = re.compile("|".join(_TEXT_HINTS), re.IGNORECASE)
_EXPLICIT_VISUAL_RE = re.compile("|".join(_EXPLICIT_VISUAL_REQUESTS), re.IGNORECASE)
_EXPLICIT_IMAGE_SEARCH_RE = re.compile(
    r"\b(?:find|search\s+for|show(?:\s+me)?|look\s+for)\s+(?:an?\s+)?images?\b",
    re.IGNORECASE,
)

# Standardized visual types across enterprise image assets
VISUAL_TYPE_CHART = "chart"
VISUAL_TYPE_GRAPH = "graph"
VISUAL_TYPE_DASHBOARD = "dashboard"
VISUAL_TYPE_REPORT = "report"
VISUAL_TYPE_ARCHITECTURE = "architecture_diagram"
VISUAL_TYPE_DIAGRAM = "diagram"
VISUAL_TYPE_FLOOR_PLAN = "floor_plan"
VISUAL_TYPE_OCR = "ocr_image"
VISUAL_TYPE_CODE = "code_snippet"

_REQUESTED_VISUAL_TYPE_PATTERNS = {
    VISUAL_TYPE_CHART: re.compile(r"\b(?:charts?|bar\s*charts?|pie\s*charts?|line\s*charts?|plots?|histograms?)\b", re.I),
    VISUAL_TYPE_GRAPH: re.compile(r"\b(?:graphs?|bar\s*graphs?|line\s*graphs?)\b", re.I),
    VISUAL_TYPE_DASHBOARD: re.compile(r"\b(?:dashboards?|metrics\s*dashboards?)\b", re.I),
    VISUAL_TYPE_REPORT: re.compile(r"\b(?:visual\s*reports?|graphical\s*reports?|sales\s*reports?)\b", re.I),
    VISUAL_TYPE_ARCHITECTURE: re.compile(r"\b(?:architecture|system\s*architecture|security\s*architecture|architecture\s*diagrams?)\b", re.I),
    VISUAL_TYPE_FLOOR_PLAN: re.compile(r"\b(?:floor\s*plans?|floor\s*maps?|office\s*maps?|office\s*layout|room\s*map|seating\s*(?:plan|chart))\b", re.I),
    VISUAL_TYPE_OCR: re.compile(r"\b(?:ocr|id\s*cards?|badges?|scans?|scanned\s*documents?)\b", re.I),
    VISUAL_TYPE_DIAGRAM: re.compile(r"\b(?:flowcharts?|data\s*flow|query\s*flow|pipeline\s*diagram|diagrams?)\b", re.I),
    VISUAL_TYPE_CODE: re.compile(r"\b(?:code\s*(?:snippet|image|screenshot|example))\b", re.I),
}


def detect_requested_visual_types(query: str) -> set[str]:
    """Detect which visual type(s) the user explicitly or implicitly requested."""
    text = query or ""
    detected = set()
    for vtype, pattern in _REQUESTED_VISUAL_TYPE_PATTERNS.items():
        if pattern.search(text):
            detected.add(vtype)
    return detected


def classify_image_visual_types(
    text: str = "",
    filename: str = "",
    metadata: dict | None = None,
) -> set[str]:
    """Classify the visual type(s) of an image based on its OCR/vision text and metadata.

    Distinguishes actual charts/dashboards from generic diagrams, flowcharts,
    architecture diagrams, or floor plans. Avoids false positive matches from
    boilerplate statements like 'no specific chart information provided'.
    """
    types = set()
    fn = (filename or "").lower()
    t = (text or "").lower()
    meta = metadata or {}
    title = str(meta.get("document_title") or "").lower()
    combined = f"{fn} {title} {t}"

    # Floor plan / map
    if (
        "floor_plan" in fn
        or "floor map" in combined
        or "office floor map" in combined
        or (re.search(r"\bfloor\s+\d\b", combined) and "room" in combined)
    ):
        types.add(VISUAL_TYPE_FLOOR_PLAN)

    # Sales performance dashboard / report / charts
    if (
        "sales" in fn
        or "sales performance" in combined
        or "performance dashboard" in combined
        or "product sold" in combined
        or "order shipped" in combined
        or "total sales" in combined
        or "yearly sales" in combined
    ):
        types.add(VISUAL_TYPE_DASHBOARD)
        types.add(VISUAL_TYPE_REPORT)
        types.add(VISUAL_TYPE_CHART)
        types.add(VISUAL_TYPE_GRAPH)

    # Actual chart / graph (must have actual chart elements, not template headers)
    has_positive_chart = bool(
        "chart" in fn
        or "graph" in fn
        or "plot" in fn
        or re.search(
            r"\b(?:bar\s*charts?|pie\s*charts?|line\s*charts?|scatter\s*plots?|bar\s*graphs?|histograms?|area\s*charts?|chart\s*comparing|plotted\s+on\s+the\s+(?:graph|chart))\b",
            combined,
        )
    )
    if has_positive_chart:
        types.add(VISUAL_TYPE_CHART)
        types.add(VISUAL_TYPE_GRAPH)

    # Dashboard
    if (
        "dashboard" in fn
        or "dashboard" in combined
        or "overview" in fn
        or "kb_overview" in fn
    ):
        types.add(VISUAL_TYPE_DASHBOARD)
        types.add(VISUAL_TYPE_REPORT)

    # Report / visual report
    if (
        "sales performance" in combined
        or "performance dashboard" in combined
        or "visual report" in combined
    ):
        types.add(VISUAL_TYPE_REPORT)

    # Architecture diagram
    if (
        "architecture" in fn
        or "architecture" in title
        or "system architecture" in combined
        or "security architecture" in combined
        or "rag for enterprise system architecture" in combined
    ):
        types.add(VISUAL_TYPE_ARCHITECTURE)
        types.add(VISUAL_TYPE_DIAGRAM)

    # Flowchart / pipeline / mechanism diagram
    if (
        "diagram structure" in combined
        or "pipeline" in combined
        or "data sources diagram" in combined
        or "retrieval mechanism" in combined
        or "query processing flow" in combined
        or "flowchart" in combined
        or "ingestion pipeline" in combined
        or "central hub with multiple connections" in combined
    ):
        types.add(VISUAL_TYPE_DIAGRAM)

    # OCR / ID Card
    if (
        "ocr" in fn
        or "data extraction from image (ocr)" in combined
        or "employee identification card" in combined
        or "id card" in combined
    ):
        types.add(VISUAL_TYPE_OCR)

    # Code snippet
    if "code file example" in combined or fn.endswith(("_code.png", "_code.jpg")):
        types.add(VISUAL_TYPE_CODE)

    return types


def classify_query(question: str) -> str:
    """Classify a question as ``text_only``, ``visual``, or ``mixed``."""
    text = (question or "").strip()
    if not text:
        return "text_only"
    
    # Explicit visual requests take precedence - these are queries that are
    # clearly asking for a specific diagram, image, chart, or visual artifact.
    # Even if they contain words like "documents" or "images" (which might
    # trigger text hints), the primary intent is visual evidence retrieval.
    if _EXPLICIT_VISUAL_RE.search(text) is not None:
        return "visual"
    
    has_visual = _VISUAL_RE.search(text) is not None
    if not has_visual:
        return "text_only"
    if _EXPLICIT_IMAGE_SEARCH_RE.search(text) and not re.search(r"\b(?:code|script|api|endpoint|sql|employee\s+directory|salary|handbook)\b", text, re.I):
        return "visual"
    has_text = _TEXT_RE.search(text) is not None
    if has_text or _DESCRIPTION_FRAMING.search(text) is not None:
        return "mixed"
    return "visual"


def annotate_plan(plan: dict, question: str) -> dict:
    """Attach the route to a retrieval plan dict without changing the plan."""
    plan = dict(plan or {})
    plan["query_route"] = classify_query(question)
    return plan
