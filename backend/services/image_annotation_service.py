"""Image annotation service — draws on the *real* knowledge-base image.

A user asking "highlight the Engineering section" means that floor plan, not a
plausible-looking replacement. So the pipeline is: resolve the cited file inside
the knowledge base, ask the vision model where the named region is, confirm the
region against the evidence already extracted for that image, and only then draw
on a copy of the original bytes.

Two rules drive the design:

1. The original file is never modified — output is a new asset in
   ``ANNOTATED_IMAGE_DIR``.
2. A location that cannot be grounded is reported, not guessed. Drawing a box
   somewhere and labelling it "Engineering" teaches the user to distrust the
   diagram; saying "I can see the plan but not that section" leaves them able to
   act.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

from backend.config import settings
from backend.services import kb_service, vision_service
from backend.services.image_loader import IMAGE_EXTENSIONS

logger = logging.getLogger(__name__)

ANNOTATED = "annotated"
UNRESOLVED = "unresolved"
SOURCE_UNAVAILABLE = "source_unavailable"
DISABLED = "disabled"

# A region covering most of the picture is not a highlight, and one smaller than
# a few pixels cannot be seen. Both are treated as a failed localisation.
_MAX_AREA_FRACTION = 0.72
_MIN_AREA_FRACTION = 0.0015
_MIN_CONFIDENCE = 0.35

GROUNDING_PROMPT = """Locate one region in this image.

Target: "{target}"

Reply with ONLY a JSON object and nothing else:
{{"found": true or false, "label": "<text exactly as it appears in the image>", "box": [x1, y1, x2, y2], "confidence": 0.0 to 1.0}}

Rules:
- x1, y1, x2, y2 are positions as a fraction of the image, where 0.0 is the left/top edge and 1.0 is the right/bottom edge.
- "box" must bound only the target region, not the whole image.
- Use the text written on or beside the region to confirm you found the right one.
- If the target is not visibly present, or you cannot tell where it is, reply {{"found": false}}.
- Never estimate a position you cannot see.
"""

# The grounding model is asked for a box, and a box is a claim about *where*.
# The only honest way to test that claim is to cut the region out and read what
# is actually written inside it, so a second, independent vision call
# transcribes the crop. If the requested label is not in that transcription, the
# location is wrong (the model repeats the target back in its label field far
# more often than it reads it off the picture).
TRANSCRIPTION_PROMPT = """Transcribe every piece of text visible in this image, exactly as written.

Reply with ONLY a JSON array of strings, for example ["Reception", "Room 101"].
If no text is legible, reply [].
"""

# Only the middle of the located box is read back. A box wide enough to touch a
# legend would otherwise be 'confirmed' by an entry that names every department
# in the picture rather than the part actually highlighted.
_CROP_INSET = 0.8

# A crop smaller than this is unreadable after the vision model downsamples it,
# so the region is grown outward before transcription.
_MIN_CROP_EDGE = 320
_MAX_CROP_EDGE = 1024

# A first box that reads back wrong is worth one more question — the model often
# finds the right area once it is told what it actually pointed at. More than
# two tries is latency the user did not ask for.
_LOCATION_ATTEMPTS = 2


class AnnotationError(Exception):
    """Raised when annotation cannot run at all (Pillow missing, disk failure)."""


def _asset_dir() -> Path:
    directory = Path(settings.annotated_image_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return directory.resolve()


def annotation_available() -> bool:
    if not settings.annotation_enabled:
        return False
    try:
        import PIL  # noqa: F401
    except ImportError:
        return False
    return vision_service.vision_available()


def _load_source(filename: str) -> tuple[Path | None, str, str]:
    """Return ``(path, message, status)`` for the image the user means."""
    path, reason = kb_service.resolve_source_file(filename)
    if path is None:
        return None, kb_service.source_unavailable_message(filename, reason), SOURCE_UNAVAILABLE
    if path.suffix.lower() not in IMAGE_EXTENSIONS:
        return (
            None,
            f"'{path.name}' is not an image, so it cannot be annotated.",
            SOURCE_UNAVAILABLE,
        )
    return path, "", ANNOTATED


def _ground(data: bytes, target: str, width: int, height: int, hint: str = "") -> dict:
    """Ask the vision model for the target's box, bypassing the evidence cache.

    ``vision_service.analyze_visual`` caches by content hash and ignores the
    prompt, which is right for ingestion evidence and wrong here: a grounding
    question is a different question about the same image.
    """
    prompt = GROUNDING_PROMPT.format(target=target)
    if hint:
        prompt += f"\nHint from a previous attempt: {hint}\n"
    provider = vision_service.get_vision_provider()
    attempts = max(1, int(settings.vision_max_retries or 0) + 1)
    deadline = time.perf_counter() + max(10, int(settings.annotation_timeout_seconds or 180))
    last_error: Exception | None = None
    raw = ""
    for attempt in range(1, attempts + 1):
        if time.perf_counter() > deadline:
            break
        try:
            raw = provider.analyze_image(data, prompt) or ""
            if raw.strip():
                break
        except Exception as exc:
            last_error = exc
            logger.warning(
                "annotation_grounding_failed",
                extra={"target": target, "attempt": attempt, "error": str(exc)[:200]},
            )
        if attempt < attempts:
            time.sleep(0.5 * attempt)
    else:
        if last_error is not None:
            return {"found": False, "reason": f"The vision model could not be reached: {last_error}"}

    parsed = _parse_grounding(raw)
    if not parsed:
        return {"found": False, "reason": "The vision model did not return a usable location."}
    box = _normalize_box(parsed.get("box"), width, height)
    if box is None:
        return {"found": False, "reason": "The location the vision model gave is not a valid region."}
    parsed["box"] = box
    return parsed


def _parse_grounding(text: str) -> dict | None:
    """Pull the first JSON object out of a model reply that may include prose."""
    match = re.search(r"\{[\s\S]*\}", text or "")
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _normalize_box(values, width: int, height: int) -> tuple[float, float, float, float] | None:
    """Accept fractions or pixels, clamp, and reject degenerate regions."""
    if isinstance(values, dict):
        values = [values.get("x1"), values.get("y1"), values.get("x2"), values.get("y2")]
    if not isinstance(values, (list, tuple)) or len(values) != 4:
        return None
    try:
        numbers = [float(value) for value in values]
    except (TypeError, ValueError):
        return None
    if any(number != number for number in numbers):
        return None

    if all(0.0 <= number <= 1.0 for number in numbers):
        x1, y1, x2, y2 = numbers
    elif max(numbers) <= max(width, height) * 1.5:
        x1, x2 = numbers[0] / width, numbers[2] / width
        y1, y2 = numbers[1] / height, numbers[3] / height
    else:
        return None

    x1, x2 = sorted((max(0.0, min(1.0, x1)), max(0.0, min(1.0, x2))))
    y1, y2 = sorted((max(0.0, min(1.0, y1)), max(0.0, min(1.0, y2))))
    if x2 - x1 <= 0.01 or y2 - y1 <= 0.01:
        return None
    area = (x2 - x1) * (y2 - y1)
    if area > _MAX_AREA_FRACTION or area < _MIN_AREA_FRACTION:
        return None
    return x1, y1, x2, y2


def _confirm(target: str, evidence: str, label: str) -> dict:
    """Check the requested region against what is known to be visible.

    Confirmation is textual on purpose: the ingestion evidence for the image
    lists the labels that appear in it, so a box is backed by a visible label
    rather than by the model's confidence alone.
    """
    haystack = f"{evidence}\n{label}".lower()
    for token in _target_tokens(target):
        if token in haystack:
            return {"confirmed": True, "matched": token, "source": "visible-label"}
    return {"confirmed": False, "matched": "", "source": "none"}


def _crop_bytes(source, box: tuple[float, float, float, float]):
    """Cut the interior of the located region out of the image, enlarged to read.

    Only the middle of the box is taken: a region that reaches a legend listing
    every department would otherwise be 'confirmed' by a label that describes
    the whole plan rather than the part highlighted.
    """
    width, height = source.size
    x1, y1, x2, y2 = (box[0] * width, box[1] * height, box[2] * width, box[3] * height)
    centre_x, centre_y = (x1 + x2) / 2, (y1 + y2) / 2
    half_x, half_y = (x2 - x1) * _CROP_INSET / 2, (y2 - y1) * _CROP_INSET / 2
    x1, y1 = max(0, int(centre_x - half_x)), max(0, int(centre_y - half_y))
    x2, y2 = min(width, int(centre_x + half_x)), min(height, int(centre_y + half_y))
    crop = source.crop((x1, y1, x2, y2))
    longest = max(crop.size)
    if longest < _MIN_CROP_EDGE:
        crop = crop.resize(
            (max(1, round(crop.width * _MIN_CROP_EDGE / longest)), max(1, round(crop.height * _MIN_CROP_EDGE / longest))),
        )
        longest = max(crop.size)
    if longest > _MAX_CROP_EDGE:
        crop = crop.resize((max(1, round(crop.width * _MAX_CROP_EDGE / longest)), max(1, round(crop.height * _MAX_CROP_EDGE / longest))))
    return crop


def _transcribe(crop) -> list[str]:
    """Ask the vision model what text the crop contains, as an independent check."""
    from io import BytesIO

    buffer = BytesIO()
    crop.save(buffer, format="PNG")
    try:
        reply = vision_service.get_vision_provider().analyze_image(buffer.getvalue(), TRANSCRIPTION_PROMPT) or ""
    except Exception as exc:
        logger.warning("annotation_verification_failed", extra={"error": str(exc)[:200]})
        return []
    match = re.search(r"\[[\s\S]*?\]", reply)
    if not match:
        return [reply.strip()[:200]] if reply.strip() else []
    try:
        values = json.loads(match.group(0))
    except ValueError:
        return [reply.strip()[:200]]
    return [str(value).strip() for value in values if str(value).strip()]


def _verify_crop(target: str, crop: list[str]) -> dict:
    """Require the requested label to be readable *inside* the proposed region."""
    haystack = " ".join(crop).lower()
    tokens = _target_tokens(target)
    if not tokens:
        return {"confirmed": False, "matched": "", "visible": crop}
    if all(token in haystack for token in tokens):
        return {"confirmed": True, "matched": " ".join(tokens), "visible": crop}
    for token in tokens:
        if token in haystack:
            return {"confirmed": True, "matched": token, "visible": crop}
    return {"confirmed": False, "matched": "", "visible": crop}


def _target_tokens(target: str) -> list[str]:
    words = re.findall(r"[a-z0-9][a-z0-9'&.-]*", (target or "").lower())
    stop = {"the", "section", "area", "region", "part", "zone", "room", "on", "in", "of", "show", "highlight"}
    return [word for word in words if word not in stop and len(word) > 2]


def _font(size: int):
    from PIL import ImageFont

    for name in ("DejaVuSans-Bold.ttf", "segoeui.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1 has no sized default font
        return ImageFont.load_default()


def _draw(image, box: tuple[float, float, float, float], label: str):
    """Return a new image with the region highlighted, outlined and labelled."""
    from PIL import Image, ImageDraw, ImageFilter

    base = image.convert("RGB")
    width, height = base.size
    x1, y1, x2, y2 = (int(box[0] * width), int(box[1] * height), int(box[2] * width), int(box[3] * height))

    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    stroke = max(3, min(width, height) // 160)

    draw.rectangle([x1, y1, x2, y2], fill=(255, 196, 0, 46))
    draw.rectangle([x1, y1, x2, y2], outline=(255, 71, 71, 255), width=stroke)

    text = (label or "").strip() or "Highlighted region"
    font = _font(max(15, min(width, height) // 34))
    pad = max(6, stroke * 2)
    tag_width = int(draw.textlength(text, font=font)) + pad * 2
    tag_height = int(getattr(font, "size", 16)) + pad * 2
    tag_box = _tag_position((x1, y1, x2, y2), tag_width, tag_height, width, height)

    draw.rounded_rectangle([*tag_box[:2], *tag_box[2:]], radius=stroke + 3, fill=(17, 17, 17, 226))
    draw.text((tag_box[0] + pad, tag_box[1] + pad), text, font=font, fill=(255, 255, 255, 255))
    _leader(draw, tag_box, (x1, y1, x2, y2), stroke)

    composed = Image.alpha_composite(base.convert("RGBA"), overlay)
    composed = Image.alpha_composite(composed, overlay.filter(ImageFilter.GaussianBlur(0.6)))
    return composed.convert("RGB")


def _intersects(a, b) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _tag_position(region, tag_width, tag_height, width, height) -> tuple[int, int, int, int]:
    """Put the label beside the region, clear of it and inside the image."""
    x1, y1, x2, y2 = region
    gap = max(6, tag_height // 3)
    candidates = [
        (x1, y1 - tag_height - gap),
        (x1, y2 + gap),
        (x2 + gap, y1),
        (x1 - tag_width - gap, y1),
    ]
    for left, top in candidates:
        left = max(2, min(left, width - tag_width - 2))
        top = max(2, min(top, height - tag_height - 2))
        box = (left, top, left + tag_width, top + tag_height)
        if not _intersects(box, region):
            return box
    # No free space beside it: sit the label inside the region's top edge.
    left = min(x1 + 2, max(2, width - tag_width - 2))
    top = min(y1 + 2, max(2, height - tag_height - 2))
    return left, top, left + tag_width, top + tag_height


def _leader(draw, tag_box, region, stroke) -> None:
    """Join the label to the region so the two cannot be misread."""
    x1, y1, x2, y2 = region
    tx = (tag_box[0] + tag_box[2]) // 2
    ty = (tag_box[1] + tag_box[3]) // 2
    if tag_box[3] <= y1:
        point = ((x1 + x2) // 2, y1)
    elif tag_box[1] >= y2:
        point = ((x1 + x2) // 2, y2)
    elif tag_box[2] <= x1:
        point = (x1, (y1 + y2) // 2)
    elif tag_box[0] >= x2:
        point = (x2, (y1 + y2) // 2)
    else:
        return
    draw.line([(tx, ty), point], fill=(255, 71, 71, 255), width=max(2, stroke))
    head = max(4, stroke)
    draw.ellipse([point[0] - head, point[1] - head, point[0] + head, point[1] + head], fill=(255, 71, 71, 255))


def annotate_source_image(
    filename: str,
    target: str,
    *,
    user_id: str | None = None,
    workspace: str = "enterprise",
    conversation_id: str | None = None,
) -> dict:
    """Highlight ``target`` on the knowledge-base image named ``filename``.

    Always returns a dict with a ``status`` — never raises for an ordinary miss
    — so the chat layer can explain the outcome instead of inventing one.
    """
    if not settings.annotation_enabled:
        return _failure(DISABLED, "Image annotation is disabled (set IMAGE_ANNOTATION_ENABLED=true).")
    target = (target or "").strip()
    if not target:
        return _failure(UNRESOLVED, "No region was named, so there is nothing to highlight.")

    path, message, status = _load_source(filename)
    if path is None:
        return _failure(status, message)

    try:
        from PIL import Image
    except ImportError:
        return _failure(DISABLED, "Image annotation needs Pillow, which is not installed.")

    if not vision_service.vision_available():
        return _failure(
            DISABLED,
            "Locating a region needs the vision model; enable it with VISION_ENABLED=true.",
        )

    data = path.read_bytes()
    try:
        with Image.open(path) as handle:
            handle.load()
            source = handle.convert("RGB")
            width, height = source.size
    except Exception as exc:
        return _failure(SOURCE_UNAVAILABLE, f"'{path.name}' could not be opened as an image: {exc}")

    grounded = _ground(data, target, width, height)
    evidence = _stored_evidence(data, path)
    confirmation = _confirm(target, evidence, str(grounded.get("label") or ""))

    if not grounded.get("found"):
        return _unresolved(path, target, grounded.get("reason") or _no_region_reason(target, confirmation))

    box = grounded["box"]
    confidence = _confidence(grounded.get("confidence"))
    if confidence is not None and confidence < _MIN_CONFIDENCE:
        return _unresolved(
            path,
            target,
            f"The model could point somewhere for '{target}', but was not confident enough "
            f"(reported {confidence:.2f}) to mark it as fact.",
        )
    if not confirmation["confirmed"]:
        return _unresolved(
            path,
            target,
            f"A region was found, but no visible label in '{path.name}' confirms it is '{target}', "
            "so it is not marked.",
        )

    # The label the grounding model returns is usually just the target echoed
    # back, so it proves nothing about position. Reading the text inside the
    # proposed region is what turns a guess into a located area, and telling the
    # model what it landed on is what gives it a chance to correct itself.
    hint = ""
    verification: dict = {}
    for _ in range(_LOCATION_ATTEMPTS):
        try:
            visible = _transcribe(_crop_bytes(source, box))
        except Exception as exc:
            logger.warning("annotation_crop_check_failed", extra={"error": str(exc)[:200]})
            visible = []
        verification = _verify_crop(target, visible)
        if verification["confirmed"]:
            break
        seen = ", ".join(f"`{item}`" for item in verification["visible"][:6]) if verification["visible"] else "no legible text"
        hint = (
            f"The last box you gave covers an area labelled {seen}, which is not "
            f"'{target}'. Give the box of the area where '{target}' is actually written."
        )
        retry = _ground(data, target, width, height, hint=hint)
        if not retry.get("found"):
            return _unresolved(path, target, retry.get("reason") or _no_region_reason(target, confirmation))
        retry_box = retry["box"]
        retry_confidence = _confidence(retry.get("confidence"))
        if retry_confidence is not None and retry_confidence < _MIN_CONFIDENCE:
            return _unresolved(
                path, target,
                f"A second look found another region but only at confidence "
                f"{retry_confidence:.2f}, which is not enough to mark it as fact.",
            )
        if retry_box == box:
            break
        box, confidence, grounded = retry_box, retry_confidence, retry

    if not verification["confirmed"]:
        return _unresolved(
            path,
            target,
            f"The region suggested for '{target}' is labelled "
            f"{', '.join(f'`{item}`' for item in verification['visible'][:6]) or 'no legible text'} "
            "— that is not the part you asked about, so it is not marked.",
        )
    confirmation = {"confirmed": True, "matched": verification["matched"], "source": "region-text", "visible": verification["visible"]}

    try:
        annotated = _draw(source, box, str(grounded.get("label") or target))
    except Exception as exc:
        logger.error("annotation_draw_failed", extra={"error": str(exc)[:200]})
        return _failure(UNRESOLVED, f"Could not draw on '{path.name}': {exc}")
    out = _asset_dir() / f"annotated-{path.stem}-{int(time.time())}.png"
    try:
        annotated.save(out, format="PNG")
    except Exception as exc:
        return _failure(UNRESOLVED, f"Could not save the annotated copy of '{path.name}': {exc}")

    from backend.services.storage_service import storage

    display_label = str(grounded.get("label") or "").strip() or target
    asset = storage.create_image_asset(
        kind="annotated",
        filename=out.name,
        path=str(out),
        user_id=user_id,
        workspace=workspace,
        conversation_id=conversation_id,
        source_filename=path.name,
        prompt=target,
        metadata={
            "box": [round(value, 4) for value in box],
            "label": display_label,
            "confidence": confidence,
            "confirmed_by": confirmation["source"],
            "matched_label": confirmation["matched"],
            "bytes": out.stat().st_size,
        },
    )
    logger.info(
        "image_annotated",
        extra={"asset_id": asset["asset_id"], "source": path.name, "target": target},
    )
    return {
        "status": ANNOTATED,
        "kind": "annotated",
        "asset_id": asset["asset_id"],
        "filename": asset["filename"],
        "url": f"/images/assets/{asset['asset_id']}",
        "caption": f"{path.name} — {display_label} highlighted",
        "source": _source_reference(path),
        "target": target,
        "label": asset["metadata"]["label"],
        "box": [round(value, 4) for value in box],
        "confidence": confidence,
        "evidence": confirmation,
        "answer": (
            f"Highlighted **{display_label}** on `{path.name}` "
            f"(the outline and label mark the region that was located; the original file is unchanged)."
        ),
    }


def _stored_evidence(data: bytes, path: Path) -> str:
    """The visual/OCR evidence already extracted for this image, as text."""
    try:
        result = vision_service.analyze_visual(data, filename=path.name)
        return str(result.get("text") or "")
    except Exception as exc:  # corroboration is best-effort, never fatal
        logger.warning("annotation_evidence_failed", extra={"error": str(exc)[:200]})
        return ""


def _source_reference(path: Path) -> dict:
    return {
        "filename": path.name,
        "url": f"/knowledge/file/{path.name}",
        "kind": "knowledge_base_image",
        "note": "The annotated copy is derived from this knowledge-base file; the original was not modified.",
    }


def _confidence(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number > 1.0:
        number /= 100.0
    return round(max(0.0, min(1.0, number)), 3)


def _no_region_reason(target: str, confirmation: dict) -> str:
    if not confirmation["confirmed"]:
        return (
            f"'{target}' is not visible in this image, so no region was highlighted. "
            "Name the label exactly as it appears, or ask about a different image."
        )
    return f"The region '{target}' could not be located in this image."


def _unresolved(path: Path, target: str, reason: str) -> dict:
    return {
        "status": UNRESOLVED,
        "kind": "annotated",
        "filename": None,
        "url": None,
        "caption": None,
        "source": _source_reference(path),
        "target": target,
        "reason": reason,
        "answer": (
            f"I retrieved `{path.name}` but could not mark `{target}` on it. {reason} "
            "I have not drawn a guessed location."
        ),
    }


def _failure(status: str, message: str) -> dict:
    return {
        "status": status,
        "kind": "annotated",
        "filename": None,
        "url": None,
        "caption": None,
        "source": None,
        "reason": message,
        "answer": message,
    }


def status() -> dict:
    return {
        "available": annotation_available(),
        "enabled": bool(settings.annotation_enabled),
        "vision": vision_service.vision_available(),
        "output_dir": str(Path(settings.annotated_image_dir)),
    }
