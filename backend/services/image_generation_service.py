"""Image generation service — provider-pluggable, configuration-driven.

The application has no built-in image model: generation always happens in an
external provider selected by ``IMAGE_GENERATION_PROVIDER``. A request when no
provider is configured is an error that names the missing configuration, never
a text description dressed up as an image — an assistant that answers "here is
your image" with a paragraph is worse than one that says it cannot draw.

Provider contract: each provider turns a prompt into raw image bytes. Anything
that cannot do that (a chat model, an OCR engine) is not an image-generation
provider and is not registered here.
"""

from __future__ import annotations

import base64
import logging
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from backend.config import settings

logger = logging.getLogger(__name__)

NOT_CONFIGURED = "not_configured"
PROVIDER_FAILED = "provider_failed"
BAD_RESPONSE = "bad_response"

_SIZE_RE = re.compile(r"^\s*(\d{3,5})\s*[xX*]\s*(\d{3,5})\s*$")

# Sizes accepted by the OpenAI images API. Other providers take any size that
# fits the configured edge limit.
_OPENAI_SIZES = ("1024x1024", "1024x1536", "1536x1024", "512x512", "256x256")


class ImageGenerationError(Exception):
    """Raised when an image cannot be produced, with a machine-readable code."""

    def __init__(self, message: str, *, code: str = PROVIDER_FAILED):
        super().__init__(message)
        self.code = code


def _required_env(provider: str) -> str:
    return {
        "openai_images": "IMAGE_GENERATION_PROVIDER, IMAGE_GENERATION_MODEL and IMAGE_GENERATION_API_KEY",
        "gemini_images": "IMAGE_GENERATION_PROVIDER, IMAGE_GENERATION_MODEL and GOOGLE_API_KEY",
        "pollinations": "IMAGE_GENERATION_PROVIDER",
    }.get(provider, "IMAGE_GENERATION_PROVIDER")


def configuration_hint() -> str:
    """The message shown when generation is requested but unavailable.

    It lists every provider the service can talk to and what each one needs, so
    the missing capability is identifiable from the error alone.
    """
    return (
        "No image-generation provider is configured, so this request cannot produce an image. "
        "Set IMAGE_GENERATION_PROVIDER in the backend .env to one of: "
        "'pollinations' (needs nothing further), "
        "'openai_images' (needs IMAGE_GENERATION_MODEL, e.g. 'dall-e-3', plus IMAGE_GENERATION_API_KEY), "
        "'gemini_images' (needs IMAGE_GENERATION_MODEL, e.g. 'gemini-2.0-flash-preview-image-generation', "
        "plus GOOGLE_API_KEY). "
        "Optionally set IMAGE_GENERATION_BASE_URL and IMAGE_GENERATION_SIZE."
    )


def configured_provider() -> str:
    """Return the active provider key, or ``""`` when generation is unusable."""
    key = (settings.image_generation_provider or "none").strip().lower()
    if key in ("", "none", "off", "disabled"):
        return ""
    if key not in _PROVIDERS:
        return ""
    if not _PROVIDERS[key].is_configured():
        return ""
    return key


def generation_available() -> bool:
    return bool(configured_provider())


def parse_size(size: str | None) -> tuple[int, int]:
    """Validate a requested ``WxH`` against the configured edge limit."""
    raw = (size or settings.image_generation_default_size or "1024x1024")
    match = _SIZE_RE.match(str(raw))
    if not match:
        raise ImageGenerationError(
            f"Invalid image size '{raw}'. Use WIDTHxHEIGHT, for example 1024x1024.",
            code=NOT_CONFIGURED,
        )
    width, height = int(match.group(1)), int(match.group(2))
    limit = max(64, int(settings.image_generation_max_edge or 2048))
    if width > limit or height > limit:
        raise ImageGenerationError(
            f"Requested image {width}x{height} exceeds the {limit}px limit "
            f"(IMAGE_GENERATION_MAX_EDGE).",
            code=NOT_CONFIGURED,
        )
    return width, height


def _asset_dir() -> Path:
    directory = Path(settings.generated_image_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return directory.resolve()


def _image_dimensions(data: bytes) -> tuple[int, int] | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    import io

    try:
        with Image.open(io.BytesIO(data)) as image:
            return int(image.width), int(image.height)
        # `with` closes the file; width/height are read before exit.
    except Exception:
        return None


def _sniff_suffix(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    return ".png"


class BaseImageProvider:
    """A provider that can turn a prompt into image bytes."""

    key = ""
    name = ""

    def is_configured(self) -> bool:
        return True

    def generate(self, prompt: str, width: int, height: int) -> bytes:
        raise NotImplementedError

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=settings.image_generation_timeout_seconds)


class OpenAIImagesProvider(BaseImageProvider):
    key = "openai_images"
    name = "openai-images"

    def is_configured(self) -> bool:
        return bool(settings.image_generation_api_key and settings.image_generation_model)

    def generate(self, prompt: str, width: int, height: int) -> bytes:
        base = (settings.image_generation_base_url or "https://api.openai.com/v1").rstrip("/")
        payload: dict[str, Any] = {
            "model": settings.image_generation_model,
            "prompt": prompt,
            "size": _nearest(_OPENAI_SIZES, width, height),
            "n": 1,
        }
        with self._client() as client:
            response = client.post(
                f"{base}/images/generations",
                headers={"Authorization": f"Bearer {settings.image_generation_api_key}"},
                json=payload,
            )
            if response.status_code >= 400:
                raise ImageGenerationError(
                    f"OpenAI image request failed with HTTP {response.status_code}: "
                    f"{response.text[:300]}",
                    code=PROVIDER_FAILED,
                )
            try:
                item = (response.json().get("data") or [{}])[0]
            except (ValueError, AttributeError, IndexError) as exc:
                raise ImageGenerationError(f"Unusable OpenAI image response: {exc}", code=BAD_RESPONSE) from exc
        encoded = item.get("b64_json")
        if not encoded:
            raise ImageGenerationError(
                "OpenAI returned no image bytes"
                + (f" (refusal: {item.get('revised_prompt') or item.get('error')})" if item.get("error") else "."),
                code=BAD_RESPONSE,
            )
        try:
            return base64.b64decode(encoded)
        except Exception as exc:
            raise ImageGenerationError(f"Could not decode OpenAI image payload: {exc}", code=BAD_RESPONSE) from exc


class GeminiImagesProvider(BaseImageProvider):
    key = "gemini_images"
    name = "gemini-images"

    def is_configured(self) -> bool:
        return bool(settings.google_api_key and settings.image_generation_model)

    def generate(self, prompt: str, width: int, height: int) -> bytes:
        base = (settings.image_generation_base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        model = settings.image_generation_model
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE"]},
        }
        with self._client() as client:
            response = client.post(
                f"{base}/models/{model}:generateContent",
                headers={"x-goog-api-key": settings.google_api_key},
                json=payload,
            )
            if response.status_code >= 400:
                raise ImageGenerationError(
                    f"Gemini image request failed with HTTP {response.status_code}: {response.text[:300]}",
                    code=PROVIDER_FAILED,
                )
            data = response.json()
        for candidate in data.get("candidates") or []:
            for part in ((candidate.get("content") or {}).get("parts") or []):
                inline = part.get("inlineData") or part.get("inline_data") or {}
                encoded = inline.get("data")
                if encoded:
                    try:
                        return base64.b64decode(encoded)
                    except Exception as exc:
                        raise ImageGenerationError(f"Could not decode Gemini image payload: {exc}", code=BAD_RESPONSE) from exc
        raise ImageGenerationError("Gemini returned no image part for this prompt.", code=BAD_RESPONSE)


class PollinationsProvider(BaseImageProvider):
    """Hosted text-to-image endpoint; no credential, so no key is stored."""

    key = "pollinations"
    name = "pollinations"

    def is_configured(self) -> bool:
        return True

    def generate(self, prompt: str, width: int, height: int) -> bytes:
        base = (settings.image_generation_base_url or "https://image.pollinations.ai").rstrip("/")
        model = settings.image_generation_model or "flux"
        url = f"{base}/prompt/{quote(prompt[:900], safe='~()')}"
        params = {
            "width": width,
            "height": height,
            "model": model,
            "nologo": "true",
            "enhance": "false",
        }
        with self._client() as client:
            response = client.get(url, params=params)
            if response.status_code >= 400:
                raise ImageGenerationError(
                    f"Pollinations image request failed with HTTP {response.status_code}: {response.text[:300]}",
                    code=PROVIDER_FAILED,
                )
            content_type = response.headers.get("content-type", "")
            data = response.content
        if not data or (content_type and not content_type.startswith("image/")):
            raise ImageGenerationError(
                f"Pollinations returned '{content_type or 'unknown'}', not an image.",
                code=BAD_RESPONSE,
            )
        return data


_PROVIDERS: dict[str, BaseImageProvider] = {
    provider.key: provider
    for provider in (OpenAIImagesProvider(), GeminiImagesProvider(), PollinationsProvider())
}

SUPPORTED_PROVIDERS = tuple(_PROVIDERS)


def _nearest(allowed: tuple[str, ...], width: int, height: int) -> str:
    """Snap a requested size to the closest one the provider accepts."""
    def score(size: str) -> tuple[float, int]:
        candidate_w, candidate_h = (int(part) for part in size.split("x"))
        ratio_gap = abs(candidate_w / candidate_h - width / max(1, height))
        area_gap = abs(candidate_w * candidate_h - width * height)
        return (ratio_gap, area_gap)

    return min(allowed, key=score)


def generate_image(
    prompt: str,
    *,
    size: str | None = None,
    user_id: str | None = None,
    workspace: str = "enterprise",
    conversation_id: str | None = None,
) -> dict:
    """Generate an image and register it as an owned asset.

    Returns the asset record plus what the UI needs to render it. Raises
    :class:`ImageGenerationError` — with :data:`NOT_CONFIGURED` and the full
    configuration path — instead of returning anything that is not an image.
    """
    prompt = (prompt or "").strip()
    if not prompt:
        raise ImageGenerationError("An image prompt is required.", code=NOT_CONFIGURED)

    key = configured_provider()
    if not key:
        raise ImageGenerationError(configuration_hint(), code=NOT_CONFIGURED)
    provider = _PROVIDERS[key]

    width, height = parse_size(size)
    started = time.perf_counter()
    data = provider.generate(prompt, width, height)
    if not data:
        raise ImageGenerationError(f"Provider '{provider.name}' returned an empty image.", code=BAD_RESPONSE)

    from backend.services.storage_service import storage

    path = _write(data, _slug(prompt))
    asset = storage.create_image_asset(
        kind="generated",
        filename=path.name,
        path=str(path),
        user_id=user_id,
        workspace=workspace,
        conversation_id=conversation_id,
        prompt=prompt,
        metadata={
            "provider": provider.name,
            "model": settings.image_generation_model or provider.name,
            "requested_size": f"{width}x{height}",
            "bytes": len(data),
            "time_ms": round((time.perf_counter() - started) * 1000, 1),
        },
    )
    stored = _image_dimensions(data)
    if stored:
        asset["metadata"]["width"], asset["metadata"]["height"] = stored
    logger.info(
        "image_generated",
        extra={"provider": provider.name, "asset_id": asset["asset_id"], "bytes": len(data)},
    )
    return {
        "asset_id": asset["asset_id"],
        "kind": "generated",
        "filename": asset["filename"],
        "url": f"/images/assets/{asset['asset_id']}",
        "prompt": prompt,
        "caption": _caption(prompt),
        "provider": provider.name,
        "width": width,
        "height": height,
        "created_at": asset["created_at"],
        "time_ms": asset["metadata"].get("time_ms"),
    }


def _write(data: bytes, stem: str) -> Path:
    import uuid

    path = _asset_dir() / f"generated-{stem}-{uuid.uuid4().hex[:8]}{_sniff_suffix(data)}"
    path.write_bytes(data)
    return path


def _slug(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return "-".join(words[:8]) or "image"


def _caption(prompt: str) -> str:
    """One-line caption: what was asked for, trimmed to read as a label."""
    clean = re.sub(r"\s+", " ", prompt).strip().rstrip(".")
    return clean[:140] + ("…" if len(clean) > 140 else "")


def status() -> dict:
    """Generation capability, for diagnostics and the 'not configured' path."""
    key = configured_provider()
    return {
        "available": bool(key),
        "provider": key,
        "supported": list(SUPPORTED_PROVIDERS),
        "model": settings.image_generation_model,
        "default_size": settings.image_generation_default_size,
        "message": "" if key else configuration_hint(),
    }
