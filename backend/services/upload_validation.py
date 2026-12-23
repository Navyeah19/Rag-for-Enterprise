"""Shared validation for every upload route.

Checks the filename, extension allowlist, size cap and content signature before
bytes reach disk or the ingestion pipeline. Text-like formats are additionally
rejected when they contain NUL bytes, which catches renamed binaries.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

from backend.config import settings
from backend.services.code_loader import is_code_path, is_secret_or_excluded_file
from backend.services.ingestion_service import SUPPORTED_EXTENSIONS


class UploadValidationError(ValueError):
    """Raised when an uploaded file fails type, size or content validation."""


_OFFICE_MARKERS = {
    ".docx": "word/",
    ".xlsx": "xl/",
    ".pptx": "ppt/",
    ".zip": None,
}


def _normalize_filename(filename: str) -> str:
    name = (filename or "").strip()
    if not name or "\x00" in name:
        raise UploadValidationError("Invalid filename")
    if "/" in name or "\\" in name:
        raise UploadValidationError("Filename must not contain path separators")
    if name in {".", ".."} or name.startswith("~$"):
        raise UploadValidationError("Invalid filename")
    if len(name) > 255:
        raise UploadValidationError("Filename is too long")
    return name


def _sniff(suffix: str, content: bytes) -> bool:
    if suffix == ".pdf":
        return content.startswith(b"%PDF-")
    if suffix == ".png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return content.startswith(b"\xff\xd8\xff")
    if suffix == ".gif":
        return content.startswith((b"GIF87a", b"GIF89a"))
    if suffix == ".webp":
        return content.startswith(b"RIFF") and content[8:12] == b"WEBP"
    if suffix == ".parquet":
        # Parquet is a binary columnar format; applying the text-file NUL-byte
        # check below rejects valid datasets. Its standard file markers provide
        # a lightweight structural check without reading the whole table.
        return len(content) >= 8 and content[:4] == b"PAR1" and content[-4:] == b"PAR1"
    if suffix in _OFFICE_MARKERS:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                names = archive.namelist()
        except (zipfile.BadZipFile, OSError, ValueError):
            return False
        marker = _OFFICE_MARKERS[suffix]
        if marker and not any(name.startswith(marker) for name in names):
            return False
        return True
    # Text-like formats: a NUL byte means binary content behind a text extension.
    return b"\x00" not in content


def validate_upload(filename: str, content: bytes) -> tuple[str, bytes]:
    """Return ``(safe_filename, content)`` or raise ``UploadValidationError``."""
    name = _normalize_filename(filename)
    if is_secret_or_excluded_file(Path(name)):
        raise UploadValidationError(
            "Credential and secret files cannot be uploaded for indexing."
        )
    suffix = Path(name).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS and not is_code_path(Path(name)):
        raise UploadValidationError(f"Unsupported file type: {suffix or name}")
    if not content:
        raise UploadValidationError("Uploaded file is empty")
    if len(content) > settings.upload_max_bytes:
        raise UploadValidationError("Uploaded file exceeds the maximum allowed size")
    if not _sniff(suffix, content):
        if suffix in _OFFICE_MARKERS:
            raise UploadValidationError(
                "Uploaded archive is corrupted or does not match the file extension"
            )
        raise UploadValidationError("Uploaded content does not match the file extension")
    return name, content


async def read_validated_upload(file: Any) -> tuple[str, bytes]:
    """Read an ``UploadFile`` with a hard size cap and validate it."""
    limit = settings.upload_max_bytes
    content = await file.read(limit + 1)
    return validate_upload(getattr(file, "filename", "") or "", content)
