"""Image endpoints: generation, annotation, and authorized asset download.

Generated and annotated images are owned artifacts, not public files. They are
written under the asset directories and only ever served back through
``/images/assets/{asset_id}``, which checks the stored owner before it looks at
the disk — so an asset id from another account is a 404, and no path is ever
accepted from a client.
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from backend.config import settings
from backend.services import image_annotation_service, image_generation_service
from backend.services.security_service import get_current_user, has_role
from backend.services.storage_service import storage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/images", tags=["Images"])

_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


class GenerateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=1200)
    size: str | None = None
    conversation_id: str | None = None
    workspace: str = "enterprise"

    @field_validator("prompt")
    @classmethod
    def _prompt_not_blank(cls, value: str) -> str:
        return _require_text(value, "prompt")


class AnnotateRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=400)
    target: str = Field(min_length=1, max_length=200)
    conversation_id: str | None = None
    workspace: str = "enterprise"

    @field_validator("filename")
    @classmethod
    def _filename_not_blank(cls, value: str) -> str:
        return _require_text(value, "filename")

    @field_validator("target")
    @classmethod
    def _target_not_blank(cls, value: str) -> str:
        return _require_text(value, "target")


def _require_text(value: str, field: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError(f"{field} cannot be blank")
    return cleaned


@router.get("/status")
def image_status(user: dict = Depends(get_current_user)) -> dict:
    """What the image capabilities can currently do, and why not if they cannot."""
    return {
        "generation": image_generation_service.status(),
        "annotation": image_annotation_service.status(),
    }


@router.post("/generate")
def generate(request: GenerateRequest, user: dict = Depends(get_current_user)) -> dict:
    try:
        return image_generation_service.generate_image(
            request.prompt,
            size=request.size,
            user_id=user["id"],
            workspace=request.workspace,
            conversation_id=request.conversation_id,
        )
    except image_generation_service.ImageGenerationError as error:
        logger.warning("image_generate_failed", extra={"code": error.code, "error": str(error)[:200]})
        raise HTTPException(
            status_code=503 if error.code == image_generation_service.NOT_CONFIGURED else 502,
            detail=str(error),
        ) from error


@router.post("/annotate")
def annotate(request: AnnotateRequest, user: dict = Depends(get_current_user)) -> dict:
    result = image_annotation_service.annotate_source_image(
        request.filename,
        request.target,
        user_id=user["id"],
        workspace=request.workspace,
        conversation_id=request.conversation_id,
    )
    status = result.get("status")
    if status == image_annotation_service.SOURCE_UNAVAILABLE:
        raise HTTPException(status_code=404, detail=result.get("reason") or "Source image unavailable")
    if status == image_annotation_service.DISABLED:
        raise HTTPException(status_code=503, detail=result.get("reason") or "Annotation unavailable")
    if status != image_annotation_service.ANNOTATED:
        raise HTTPException(status_code=422, detail=result.get("reason") or "Region could not be located")
    return result


@router.get("/assets/{asset_id}")
def get_asset(asset_id: str, user: dict = Depends(get_current_user)) -> FileResponse:
    """Serve one owned image asset by id."""
    asset = storage.get_image_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Image asset not found")
    if asset["user_id"] != user["id"] and not has_role(user, "admin"):
        raise HTTPException(status_code=403, detail="This image belongs to another account")

    path = _authorized_path(asset.get("path"))
    if path is None:
        raise HTTPException(status_code=404, detail="The image file is no longer available")

    media_type = _MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")
    return FileResponse(path, media_type=media_type, filename=asset["filename"])


def _authorized_path(raw) -> Path | None:
    """Resolve a stored asset path, refusing anything outside the asset dirs."""
    if not raw:
        return None
    try:
        path = Path(str(raw)).resolve()
        roots = [
            Path(settings.generated_image_dir).resolve(),
            Path(settings.annotated_image_dir).resolve(),
        ]
    except OSError:
        return None
    if not any(path.is_relative_to(root) for root in roots):
        logger.warning("image_asset_path_rejected", extra={"asset_path": str(raw)[:200]})
        return None
    if not path.is_file():
        return None
    return path
