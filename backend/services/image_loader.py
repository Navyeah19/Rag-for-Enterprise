"""Image ingestion for PNG / JPG / JPEG / WEBP knowledge sources.

Sprint 5 adds TRUE multimodal understanding on top of the Sprint 4 OCR/metadata
pipeline. Every image is processed with both signals when available:

  - OCR text extraction (``pytesseract``) — unchanged Sprint 4 pipeline;
  - visual understanding (``qwen2.5vl:3b`` through the vision provider) which
    describes text, objects, labels, spatial relationships, diagram/chart/
    table structure and layout.

The unified evidence is stored in a single document with generic metadata
(``visual_analysis``, ``ocr_text``, ``text_origin``, ``vision_status``, ...)
and passes through the existing chunking / embedding / Pinecone pipeline. When
vision is unavailable the loader degrades to OCR, then to metadata-only —
ingestion never crashes. Everything here is generic — no image, person, or
location is hardcoded.
"""

from __future__ import annotations

import logging
from pathlib import Path

from langchain_core.documents import Document

from backend.services import vision_service
from backend.services.storage_service import file_path_hash

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

# text_origin values introduced by the multimodal pipeline.
VISION_ORIGINS = {"vision", "ocr_and_vision"}
OCR_ORIGINS = {"ocr", "ocr_and_vision"}


def tesseract_available() -> bool:
    """Return True only when an OCR binary is actually usable on this host."""
    try:
        import pytesseract
        pytesseract.get_tesseract_version()
        return True
    except Exception:  # pragma: no cover - depends on host tooling
        return False


def _exif_metadata(image) -> dict:
    """Best-effort EXIF metadata as a flat, JSON-friendly dict."""
    metadata: dict[str, object] = {}
    try:
        exif = image.getexif()
        if not exif:
            return metadata
        from PIL.ExifTags import TAGS

        for tag_id, value in exif.items():
            name = TAGS.get(tag_id, str(tag_id))
            if isinstance(value, (int, float, str)):
                metadata[name] = value
            elif isinstance(value, (list, tuple)):
                metadata[name] = [str(item) for item in value]
    except Exception as exc:  # pragma: no cover - metadata is best-effort
        logger.debug("exif_extract_failed", extra={"error": str(exc)})
    return metadata


def _ocr_text(file: Path) -> tuple[str, bool]:
    """OCR a raster image. Returns (text, used_ocr). Never raises."""
    if not tesseract_available():
        return "", False
    try:
        from PIL import Image
        import pytesseract

        with Image.open(file) as image:
            text = (pytesseract.image_to_string(image) or "").strip()
        return text, True
    except Exception as exc:  # pragma: no cover - OCR is best-effort
        logger.warning("image_ocr_failed", extra={"file_name": file.name, "error": str(exc)})
        return "", False


def _basic_properties(image) -> dict:
    try:
        return {
            "width": image.width,
            "height": image.height,
            "mode": image.mode,
            "format": image.format or "",
        }
    except Exception:  # pragma: no cover
        return {}


def _merge_evidence(
    *,
    visual: dict,
    ocr_text: str,
    used_ocr: bool,
    filename: str,
    image_data: bytes | None = None,
) -> dict:
    """Combine OCR + vision output into one unified evidence record.

    Never raises. ``visual`` is the dict returned by
    ``vision_service.analyze_visual`` (status/text/model/time_ms/cached).
    """
    vision_text = (visual or {}).get("text") or ""
    vision_status = (visual or {}).get("status", "unavailable")

    if vision_text and ocr_text:
        origin = "ocr_and_vision"
    elif vision_text:
        origin = "vision"
    elif ocr_text:
        origin = "ocr"
    else:
        origin = "image_metadata"

    if origin == "image_metadata":
        base = (
            f"Image source: {filename}.\n"
            "No visual description or OCR text was produced for this image "
            "(vision model unavailable and/or no recognizable text). "
            "The following image metadata was indexed: "
        )
        content = base
        suffix = ""
    else:
        parts: list[str] = []
        if vision_text:
            parts.append(f"[Visual Evidence]\n{vision_text}")
        if ocr_text:
            parts.append(f"[OCR Text]\n{ocr_text}")
        content = "\n\n".join(parts)
        suffix = ""

    return {
        "content": content,
        "suffix": suffix,
        "origin": origin,
        "ocr_text": ocr_text,
        "visual_analysis": vision_text,
        "vision_status": vision_status,
        "vision_model": (visual or {}).get("model"),
        "vision_cached": bool((visual or {}).get("cached")),
        "vision_time_ms": (visual or {}).get("time_ms", 0.0),
        "ocr_available": used_ocr or bool(ocr_text),
        "image_data": image_data,
    }


def _metadata_content(properties: dict, exif: dict, filename: str) -> str:
    return (
        f"Image source: {filename}.\n"
        "No text was extracted from this image (OCR unavailable or no "
        "recognizable text). The following image metadata was indexed: "
        + ", ".join(
            f"{key}: {value}" for key, value in sorted({**properties, **exif}.items())
        )
        + "."
    )


def load_image(file: Path) -> list[Document]:
    """Load a single image as a unified OCR + vision evidence Document.

    Returns one Document whose content combines visual understanding and OCR
    (whichever succeeded) and whose metadata records the processing status,
    timings, and provenance. Falls back to metadata-only when both signals are
    unavailable.
    """
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - Pillow is required
        raise ValueError(f"Image support unavailable: {exc}") from exc

    file = Path(file)
    with Image.open(file) as image:
        properties = _basic_properties(image)
        exif = _exif_metadata(image)
        # Vision providers commonly reject GIF containers. Convert the first
        # frame to PNG for OCR/vision while keeping the original upload intact.
        if image.format == "GIF":
            import io

            image.seek(0)
            converted = image.convert("RGB")
            encoded = io.BytesIO()
            converted.save(encoded, format="PNG")
            vision_data = encoded.getvalue()
        else:
            vision_data = None

    data = vision_data or file.read_bytes()
    image_hash = file_path_hash(file)

    import time
    ocr_t0 = time.perf_counter()
    ocr_text, used_ocr = _ocr_text(file)
    ocr_time_ms = round((time.perf_counter() - ocr_t0) * 1000, 1)

    visual = vision_service.analyze_visual(data, filename=file.name)

    merged = _merge_evidence(
        visual=visual,
        ocr_text=ocr_text,
        used_ocr=used_ocr,
        filename=file.name,
        image_data=data,
    )

    if merged["origin"] == "image_metadata":
        content = _metadata_content(properties, exif, file.name)
    else:
        content = merged["content"]

    metadata = {
        "source": str(file),
        "filename": file.name,
        "path": str(file),
        "document_title": file.stem,
        "content_type": "image",
        "source_type": "image",
        "file_extension": file.suffix.lower(),
        "image_width": properties.get("width"),
        "image_height": properties.get("height"),
        "image_mode": properties.get("mode"),
        "image_format": properties.get("format"),
        "text_origin": merged["origin"],
        "ocr_text": merged["ocr_text"],
        "visual_analysis": merged["visual_analysis"],
        "ocr_available": merged["ocr_available"],
        "vision_status": merged["vision_status"],
        "vision_model": merged["vision_model"],
        "vision_cached": merged["vision_cached"],
        "vision_time_ms": merged["vision_time_ms"],
        "ocr_time_ms": ocr_time_ms,
        "content_hash": image_hash,
        **exif,
    }
    return [Document(page_content=content, metadata=metadata)]


def load_images(files: list[Path]) -> list[Document]:
    """Load many images, skipping any that fail to open."""
    documents: list[Document] = []
    for file in files:
        try:
            documents.extend(load_image(file))
        except Exception as exc:  # one bad image must not abort the batch
            logger.warning("image_load_failed", extra={"file_name": file.name, "error": str(exc)})
    return documents


def extract_image_bytes_evidence(data: bytes, filename: str) -> dict:
    """Unified OCR + vision evidence for embedded image bytes.

    Used by the PDF / DOCX / PPTX embedded-image extraction paths. Returns a
    dict with ``text`` (the combined evidence content), ``content``,
    ``ocr_text``, ``visual_analysis``, ``text_origin``, ``vision_status``,
    ``vision_model``, ``vision_cached`` and processing timings. Never raises.
    """
    import time

    if not data:
        return _merge_evidence(
            visual={"status": "unavailable", "text": ""},
            ocr_text="",
            used_ocr=False,
            filename=filename,
        )

    ocr_t0 = time.perf_counter()
    ocr_text, used_ocr = _ocr_bytes(data, filename)
    ocr_time_ms = round((time.perf_counter() - ocr_t0) * 1000, 1)

    visual = vision_service.analyze_visual(data, filename=filename)
    merged = _merge_evidence(
        visual=visual,
        ocr_text=ocr_text,
        used_ocr=used_ocr,
        filename=filename,
        image_data=data,
    )
    merged["ocr_time_ms"] = ocr_time_ms
    merged["text"] = merged["content"]
    merged["text_origin"] = merged["origin"]
    return merged


def _ocr_bytes(data: bytes, filename: str = "") -> tuple[str, bool]:
    """OCR raw image bytes. Returns (text, used_ocr). Never raises."""
    if not data or not tesseract_available():
        return "", False
    try:
        from PIL import Image
        import io
        import pytesseract

        with Image.open(io.BytesIO(data)) as image:
            text = (pytesseract.image_to_string(image) or "").strip()
        return text, True
    except Exception as exc:  # pragma: no cover
        logger.warning("embedded_image_ocr_failed", extra={"file_name": filename, "error": str(exc)})
        return "", False


def ocr_image_bytes(data: bytes, filename: str) -> tuple[str, bool]:
    """OCR image bytes (used for embedded images). Returns (text, used_ocr).

    Backward-compatible Sprint 4 helper — still returns OCR text only.
    """
    return _ocr_bytes(data, filename)
