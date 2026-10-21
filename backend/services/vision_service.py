"""Vision service — provider-agnostic visual evidence extraction.

The application talks to the ``analyze_visual`` entry point; the active
provider is chosen from configuration (``VISION_PROVIDER``). Visual
understanding runs at *ingestion* time only — Qwen2.5-VL is never invoked for
text-only user queries. Results are cached by image content hash so unchanged
images are never re-analyzed.

Fallback contract (see requirement 15):
  - vision model unavailable -> ``status: "unavailable"``, ingestion continues
    with OCR / metadata only, never crashing;
  - OCR fails -> vision is still attempted;
  - both fail -> metadata-only ingestion is acceptable.

Everything here is generic — no image, person, or location is hardcoded, and
the prompt forbids fabrication.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from pathlib import Path

from backend.config import settings
from backend.services.providers.ollama import OllamaVisionProvider

logger = logging.getLogger(__name__)

VISION_PROMPT = """Analyze this enterprise image and produce a concise visual-evidence report.

Describe only information that is actually visible in the image. Do not infer unsupported facts.

Include, when visible and relevant:
- visible text and labels
- objects and their labels
- spatial relationships and relative positions
- diagram structure and connections
- chart information (axes, values, trends actually shown)
- table information (rows and columns actually visible)
- layout and major areas
- any other relevant visual context

If text is present, transcribe it accurately.
If something is not visible or not legible, state that explicitly rather than guessing.
"""


class VisionError(Exception):
    """Raised when the vision provider is unavailable or misconfigured."""


_PROVIDERS = {
    "ollama": OllamaVisionProvider,
}

_provider = None
_provider_lock = threading.Lock()

_cache: dict[str, dict] = {}
_cache_loaded = False
_cache_lock = threading.Lock()
_cache_dirty = False


def get_vision_provider():
    """Return the configured vision provider (cached)."""
    global _provider
    if _provider is None:
        with _provider_lock:
            if _provider is None:
                key = (settings.vision_provider or "ollama").strip().lower()
                provider_cls = _PROVIDERS.get(key)
                if provider_cls is None:
                    raise VisionError(
                        f"Unknown VISION_PROVIDER: {key}. Supported: {', '.join(_PROVIDERS)}."
                    )
                logger.info("vision_provider_selected", extra={"provider": key, "model": settings.vision_model})
                _provider = provider_cls()
    return _provider


def vision_available() -> bool:
    """Return True only when visual understanding is enabled and configured."""
    if not settings.vision_enabled:
        return False
    try:
        get_vision_provider()
        return True
    except Exception:
        return False


def _cache_path() -> Path:
    return Path(settings.vision_cache_path)


def _load_cache() -> None:
    global _cache, _cache_loaded
    with _cache_lock:
        if _cache_loaded:
            return
        try:
            path = _cache_path()
            if path.exists():
                _cache = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # pragma: no cover - cache is best-effort
            logger.warning("vision_cache_load_failed", extra={"error": str(exc)})
            _cache = {}
        _cache_loaded = True


def _save_cache() -> None:
    global _cache_dirty
    with _cache_lock:
        if not _cache_dirty:
            return
        try:
            path = _cache_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(_cache), encoding="utf-8")
            _cache_dirty = False
        except Exception as exc:  # pragma: no cover - cache is best-effort
            logger.warning("vision_cache_save_failed", extra={"error": str(exc)})


def content_hash(image_data: bytes) -> str:
    """SHA-256 of the raw image bytes — the vision cache key."""
    return hashlib.sha256(image_data).hexdigest()


def _analyze_with_provider(image_data: bytes, prompt: str) -> str:
    provider = get_vision_provider()
    attempts = max(1, settings.vision_max_retries + 1)
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return provider.analyze_image(image_data, prompt)
        except Exception as exc:
            logger.warning(
                "vision_call_failed",
                extra={"provider": getattr(provider, "name", "unknown"), "attempt": attempt, "error": str(exc)},
            )
            last_error = exc
            if attempt < attempts:
                time.sleep(0.5 * attempt)
    raise VisionError(f"Vision analysis failed after {attempts} attempt(s): {last_error}")


def analyze_visual(
    image_data: bytes,
    *,
    filename: str = "",
    prompt: str | None = None,
) -> dict:
    """Analyze image bytes and return safe processing metadata + evidence.

    Returns a JSON-friendly dict:
      {
        "status": "ok" | "unavailable" | "error",
        "text": str,            # visual-evidence text ("" unless status == "ok")
        "model": str,
        "time_ms": float,
        "cached": bool,
        "error": str | None,
      }
    Never raises — callers continue ingestion on any failure.
    """
    if not vision_available():
        return {
            "status": "unavailable",
            "text": "",
            "model": settings.vision_model,
            "time_ms": 0.0,
            "cached": False,
            "error": "vision_disabled_or_misconfigured",
        }

    image_hash = content_hash(image_data)
    _load_cache()
    with _cache_lock:
        hit = _cache.get(image_hash)
    if hit and hit.get("text"):
        return {
            "status": "ok",
            "text": hit["text"],
            "model": hit.get("model", settings.vision_model),
            "time_ms": 0.0,
            "cached": True,
            "error": None,
        }

    started = time.perf_counter()
    try:
        text = _analyze_with_provider(image_data, prompt or VISION_PROMPT)
    except VisionError as exc:
        logger.error("vision_analysis_failed", extra={"file_name": filename, "error": str(exc)})
        return {
            "status": "error",
            "text": "",
            "model": settings.vision_model,
            "time_ms": round((time.perf_counter() - started) * 1000, 1),
            "cached": False,
            "error": str(exc),
        }

    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    with _cache_lock:
        _cache[image_hash] = {
            "text": text,
            "model": settings.vision_model,
            "cached_at": time.time(),
        }
        global _cache_dirty
        _cache_dirty = True
    _save_cache()

    return {
        "status": "ok",
        "text": text,
        "model": settings.vision_model,
        "time_ms": elapsed_ms,
        "cached": False,
        "error": None,
    }


def cache_stats() -> dict:
    """Public cache statistics (size, hits tracked by cached flag)."""
    _load_cache()
    return {"entries": len(_cache), "enabled": settings.vision_enabled}
