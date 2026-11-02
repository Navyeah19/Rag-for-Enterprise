"""Image workflow — turns a classified intent into images the chat can show.

``image_intent`` decides *what kind* of visual request a message is; this module
performs it. Everything here runs after text retrieval, citation grounding and
the evidence contract, so visual work can never rewrite or bypass the answer the
documents support. What it adds is an image plus a short note about what that
image is: a new asset, the real knowledge-base file, or an annotated copy of it.

The rule that holds the three apart: a knowledge-base image is *retrieved*, an
annotation is *derived* from it, and a generated image is *invented*. The user
should be able to tell which of those they are looking at, so each payload says
so in ``kind``.
"""

from __future__ import annotations

import logging
import re
from urllib.parse import quote

from backend.services import image_generation_service, kb_service
from backend.services.image_annotation_service import annotate_source_image
from backend.services.image_generation_service import ImageGenerationError, configuration_hint, generate_image
from backend.services.image_intent import (
    IMAGE_ANNOTATION,
    IMAGE_EXPLANATION,
    IMAGE_GENERATION,
    IMAGE_QA,
    IMAGE_RETRIEVAL,
    extract_annotation_target,
)
from backend.services.image_loader import IMAGE_EXTENSIONS

logger = logging.getLogger(__name__)

MAX_IMAGES = 3
_GENERATED = "generated"
_ANNOTATED = "annotated"
_KNOWLEDGE_BASE = "knowledge_base"

_EXPLAIN_PROMPT = """Explain this diagram as it is drawn, for a technical reader.

Work only from what is visible:
1. Name the major components in the order they appear (left to right, then top to bottom).
2. Describe the connections in the order the arrows or lines run, quoting the labels written on them.
3. Note any legend, numbering or grouping boxes that change how the parts should be read.
4. Finish with a short list of what the diagram does NOT show.

Do not add steps, technologies or details that are not visible in the image.
"""

# "Generate an image of X" → X. The artifact phrase is dropped because a
# text-to-image model wants the subject, not the request to draw it.
_PROMPT_STRIP_RE = re.compile(
    r"^\s*(?:please\s+)?(?:generate|create|make|draw|produce|render|design|paint)\s+"
    r"(?:(?:a|an|the|me|my|us|our|new|another|fresh|simple|detailed|nice|realistic|technical|professional)\s+)+"
    r"(?:image|picture|illustration|rendering|graphic|photo|photograph|diagram|mockup|artwork|drawing)s?\b"
    r"\s*(?:of|for|showing|depicting|representing|that\s+shows|with)?\s*",
    re.IGNORECASE,
)


def run_image_intent(
    question: str,
    *,
    intent: str,
    citation_details: list[dict] | None = None,
    user_id: str | None = None,
    workspace: str = "enterprise",
    conversation_id: str | None = None,
) -> dict:
    """Perform ``intent`` against the retrieved evidence and describe the outcome.

    Returns ``{"intent", "images", "note"}``. ``note`` is markdown to append to
    the answer; it is empty when there is nothing to add.
    """
    details = citation_details or []
    images = _knowledge_base_images(details)
    if not images and intent != IMAGE_GENERATION:
        # A picture is often the *subject* of the question rather than a chunk
        # the text retriever happened to cite, so the knowledge-base registry is
        # searched by name before concluding there is no image to show.
        images = _search_kb_images(question)

    if intent == IMAGE_GENERATION:
        return _with(intent, *_generate(question, user_id=user_id, workspace=workspace, conversation_id=conversation_id))
    if intent == IMAGE_ANNOTATION:
        return _with(intent, *_annotate(question, images, user_id=user_id, workspace=workspace, conversation_id=conversation_id))
    if intent in (IMAGE_RETRIEVAL, IMAGE_QA):
        return _with(intent, images, _retrieval_note(question, images))
    if intent == IMAGE_EXPLANATION:
        return _with(intent, images, _explain(question, images))
    return _with(intent, [], "")


def _with(intent: str, images: list[dict], note: str) -> dict:
    return {"intent": intent, "images": images[:MAX_IMAGES], "note": note}


def _knowledge_base_images(details: list[dict]) -> list[dict]:
    """Citation details that point at an actual image file."""
    seen: set[str] = set()
    images: list[dict] = []
    for detail in details:
        filename = _document_of(detail)
        if not filename or filename.lower() in seen:
            continue
        if not _is_image(detail, filename):
            continue
        seen.add(filename.lower())
        images.append(
            {
                "id": f"kb:{filename}",
                "kind": _KNOWLEDGE_BASE,
                "filename": filename,
                "url": f"/knowledge/file/{quote(filename)}",
                "caption": _visual_caption(detail),
                "document": filename,
                "location": detail.get("location"),
                "evidence_type": detail.get("evidenceType") or "visual",
            }
        )
    return images


# Words that describe the request rather than the picture, so they must not
# drag in an image that merely happens to share them.
_REQUEST_WORDS = {
    "show", "please", "image", "images", "picture", "pictures", "diagram", "diagrams",
    "display", "existing", "available", "knowledge", "base", "from", "with", "that",
    "this", "what", "which", "where", "about", "have", "does", "document", "documents",
    "file", "files", "seen", "look", "find", "give", "send", "open", "them",
    "the", "and", "for", "our", "its", "you", "are", "was", "were", "can", "could",
    "want", "need", "tell", "visual", "visuals",
}



def _search_kb_images(question: str, limit: int = MAX_IMAGES) -> list[dict]:
    """Find knowledge-base images whose own filename names what was asked for.

    Retrieval cites *text chunks*; a floor plan is frequently the subject of a
    question without ever being cited by it. This looks only at the registered
    image documents, so nothing outside the knowledge base can be named.
    """
    tokens = {
        token for token in re.findall(r"[a-z0-9]+", (question or "").lower())
        if len(token) > 2 and token not in _REQUEST_WORDS
    }
    if not tokens:
        return []
    try:
        files = kb_service.list_image_files()
    except Exception as error:
        logger.warning("kb_image_search_failed", extra={"error": str(error)[:200]})
        return []

    matches: list[tuple[int, str]] = []
    for path in files:
        filename = path.name
        stem = re.sub(r"\.[a-z0-9]+$", "", filename.lower())
        words = {word for word in re.split(r"[^a-z0-9]+", stem) if word}
        score = len(tokens & words)
        if score:
            matches.append((score, filename))

    matches.sort(key=lambda item: (-item[0], item[1].lower()))
    return [
        {
            "id": f"kb:{filename}",
            "kind": _KNOWLEDGE_BASE,
            "filename": filename,
            "url": f"/knowledge/file/{quote(filename)}",
            "caption": f"{filename} — knowledge-base image",
            "document": filename,
            "evidence_type": "visual",
            "matched_by": "filename",
        }
        for _, filename in matches[:limit]
    ]


def _document_of(detail: dict) -> str:
    for key in ("documentName", "document", "filename", "source_file"):
        value = str(detail.get(key) or "").strip()
        if value:
            return value.split("/")[-1]
    return ""


def _is_image(detail: dict, filename: str) -> bool:
    if filename.lower().rsplit(".", 1)[-1] in {ext.lstrip(".") for ext in IMAGE_EXTENSIONS}:
        return True
    metadata = detail.get("metadata") or {}
    return (
        detail.get("evidenceType") == "visual"
        or metadata.get("source_type") == "image"
        or metadata.get("content_type") == "image"
    )


def _visual_caption(detail: dict) -> str:
    """First sentence of the image's own visual evidence, as its label."""
    metadata = detail.get("metadata") or {}
    text = str(metadata.get("visual_analysis") or metadata.get("ocr_text") or "").strip()
    sentence = re.split(r"(?<=[.!?])\s+", text)[0] if text else ""
    return sentence[:220] or f"{_document_of(detail)} — knowledge-base image"


def _generate(question: str, *, user_id, workspace, conversation_id) -> tuple[list[dict], str]:
    prompt = generation_prompt(question)
    try:
        asset = generate_image(
            prompt,
            user_id=user_id,
            workspace=workspace,
            conversation_id=conversation_id,
        )
    except ImageGenerationError as error:
        logger.warning("workflow_generation_failed", extra={"code": error.code, "error": str(error)[:200]})
        if error.code == image_generation_service.NOT_CONFIGURED:
            return [], configuration_hint()
        return [], f"The image provider could not produce this image: {error}"
    return (
        [
            {
                "id": asset["asset_id"],
                "kind": _GENERATED,
                "filename": asset["filename"],
                "url": asset["url"],
                "caption": asset["caption"],
                "prompt": asset["prompt"],
                "provider": asset["provider"],
                "note": "Generated for this request. Not retrieved from the knowledge base.",
            }
        ],
        "",
    )


def generation_prompt(question: str) -> str:
    """Strip the request to draw something down to what to draw."""
    match = _PROMPT_STRIP_RE.match(question or "")
    remainder = (question or "")[match.end():].strip() if match else ""
    return (remainder or question or "").strip()[:1200]


def _annotate(question: str, images: list[dict], *, user_id, workspace, conversation_id) -> tuple[list[dict], str]:
    target = extract_annotation_target(question)
    source = _pick_source(question, images)
    if source is None:
        return [], (
            "There is no image in the knowledge base for this request, so nothing was annotated. "
            "I have not drawn a replacement."
        )
    result = annotate_source_image(
        source["filename"],
        target,
        user_id=user_id,
        workspace=workspace,
        conversation_id=conversation_id,
    )
    if result.get("status") != "annotated":
        reason = str(result.get("answer") or result.get("reason") or "")
        reference = result.get("source") or {}
        if not reference.get("filename"):
            return [], reason
        # The user asked to see the picture as well as to mark it. The part that
        # can be honoured is shown, clearly labelled as unmarked.
        return [
            {
                "id": f"kb:{reference['filename']}",
                "kind": _KNOWLEDGE_BASE,
                "filename": reference["filename"],
                "url": reference["url"],
                "caption": f"{reference['filename']} — shown unmodified",
                "document": reference["filename"],
                "evidence_type": "visual",
                "note": "Shown without any highlight: the requested area could not be confirmed.",
            }
        ], reason
    return (
        [
            {
                "id": result["asset_id"],
                "kind": _ANNOTATED,
                "filename": result["filename"],
                "url": result["url"],
                "caption": result["caption"],
                "document": result["source"]["filename"],
                "original_url": result["source"]["url"],
                "original_filename": result["source"]["filename"],
                "target": result["target"],
                "label": result["label"],
                "note": f"Annotated copy of {result['source']['filename']}; the original file is unchanged.",
            }
        ],
        "",
    )


def _pick_source(question: str, images: list[dict]) -> dict | None:
    """The image the user means: one named in the question, else the first cited."""
    if not images:
        return None
    lowered = (question or "").lower()
    tokens = {token for token in re.findall(r"[a-z0-9]{3,}", lowered)}
    for image in images:
        stem = re.sub(r"\.[a-z0-9]+$", "", image["filename"].lower())
        name_tokens = {token for token in re.split(r"[-_\s]+", stem) if len(token) > 2}
        if name_tokens & tokens or stem in lowered:
            return image
    return images[0]


def _retrieval_note(question: str, images: list[dict]) -> str:
    if images:
        return ""
    return (
        "No image in the knowledge base matches this request, so nothing is shown. "
        "The text answer above is from the documents that were retrieved."
    )


def _explain(question: str, images: list[dict]) -> str:
    """Read the diagram itself, separately from what the documents say."""
    if not images:
        return (
            "No diagram was retrieved for this request, so the answer above is text evidence only."
        )
    reading = _read_image(images[0]["filename"])
    if not reading:
        return ""
    return (
        "### What the diagram shows\n"
        f"{reading}\n\n"
        f"_Read directly from `{images[0]['filename']}`. Everything above this line comes from the "
        "cited documents, not from the picture._"
    )


def _read_image(filename: str) -> str:
    """Query-time read of the real image, bypassing the ingestion evidence cache."""
    path, reason = kb_service.resolve_source_file(filename)
    if path is None:
        return kb_service.source_unavailable_message(filename, reason)
    try:
        from backend.services import vision_service

        provider = vision_service.get_vision_provider()
        text = provider.analyze_image(path.read_bytes(), _EXPLAIN_PROMPT)
    except Exception as error:
        logger.warning("workflow_explanation_failed", extra={"error": str(error)[:200]})
        cached = _cached_evidence(path)
        return cached or f"The vision model could not be consulted for this image: {error}"
    return str(text or "").strip() or _cached_evidence(path)


def _cached_evidence(path) -> str:
    """Ingestion-time visual evidence, used when a fresh read is impossible."""
    try:
        from backend.services import vision_service

        return str(vision_service.analyze_visual(path.read_bytes(), filename=path.name).get("text") or "").strip()
    except Exception:
        return ""
