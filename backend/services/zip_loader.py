"""Safe, bounded ZIP ingestion for text documents and source code.

Archive members are copied only into a temporary directory after path and size
checks. Nothing from an archive is ever executed: members are read as bytes and
handed to the shared document dispatcher, which only parses declarative
formats. The ZIP container itself is never returned as an indexed document.

Every safety bound lives in ``Settings`` (see ``ZIP_*`` environment variables)
so a deployment can tighten or relax them without editing this module.
"""

from __future__ import annotations

import hashlib
import stat
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from langchain_core.documents import Document

from backend.config import settings
from backend.services.code_loader import CODE_EXTENSIONS, is_secret_or_excluded_file

ENCRYPTED_MEMBER_FLAG = 0x1


@dataclass(frozen=True)
class ZipLimits:
    archive_bytes: int
    extracted_bytes: int
    file_bytes: int
    max_files: int
    max_depth: int
    max_compression_ratio: float
    copy_block_bytes: int


def _limits() -> ZipLimits:
    return ZipLimits(
        archive_bytes=settings.zip_max_archive_bytes,
        extracted_bytes=settings.zip_max_extracted_bytes,
        file_bytes=settings.zip_max_file_bytes,
        max_files=settings.zip_max_files,
        max_depth=settings.zip_max_depth,
        max_compression_ratio=settings.zip_max_compression_ratio,
        copy_block_bytes=settings.zip_copy_block_bytes,
    )


@dataclass
class ZipExtractionResult:
    documents: list[Document] = field(default_factory=list)
    report: dict = field(default_factory=dict)


def project_identity(archive_name: str) -> tuple[str, str]:
    """Stable project name/id for an archive, independent of where it was uploaded."""
    stem = Path(archive_name).stem.strip().casefold() or "project"
    project_id = hashlib.sha256(f"project|{stem}".encode("utf-8")).hexdigest()[:16]
    return project_id, Path(archive_name).stem


def _member_path(name: str, max_depth: int) -> PurePosixPath:
    """Validate an archive member name and return its normalized relative path."""
    if not name or "\x00" in name:
        raise ValueError("ZIP contains an invalid path.")
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if normalized.startswith("/") or path.is_absolute() or any(part in {"..", ""} for part in path.parts):
        raise ValueError("ZIP contains an unsafe absolute or traversal path.")
    if path.parts and ":" in path.parts[0]:
        raise ValueError("ZIP contains an unsafe drive-qualified path.")
    if len(path.parts) > max_depth:
        raise ValueError("ZIP contains a path deeper than the allowed limit.")
    return path


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK((info.external_attr >> 16) & 0xFFFF)


def _is_encrypted(info: zipfile.ZipInfo) -> bool:
    return bool(info.flag_bits & ENCRYPTED_MEMBER_FLAG)


def _is_archive_binary(path: Path) -> bool:
    return path.suffix.lower() in {
        ".exe", ".dll", ".so", ".dylib", ".bin", ".class", ".jar", ".pyc",
        ".pyo", ".o", ".obj", ".a", ".lib", ".wasm", ".zip", ".7z", ".rar",
    }


_TEXT_LIKE_SUFFIXES = {ext.lower() for ext in CODE_EXTENSIONS} | {
    ".html", ".htm", ".css", ".scss", ".less", ".json", ".jsonl", ".yaml", ".yml",
    ".xml", ".md", ".markdown", ".rst", ".txt", ".log", ".csv", ".tsv", ".toml",
    ".rtf", ".example", ".config", ".conf", ".cfg", ".ini", ".properties", ".gradle",
}


def _looks_binary(payload: bytes) -> bool:
    """Detect binary content by NUL bytes or an unreasonable control-byte rate."""
    if not payload:
        return False
    if b"\x00" in payload:
        return True
    control = sum(1 for byte in payload if byte < 9 or (13 < byte < 32))
    return (control / len(payload)) > 0.02


def _member_is_supported(path: Path, allowed_extensions: set[str]) -> bool:
    from backend.services.ingestion_service import is_supported

    if allowed_extensions and path.suffix.lower() not in allowed_extensions:
        return False
    return is_supported(path) or path.name.casefold() in {"dockerfile", "makefile"}


def extract_zip_archive(archive: str | Path, *, workspace: str = "upload") -> ZipExtractionResult:
    """Safely extract supported text members and load them through the shared dispatcher.

    Returns the loaded documents plus an ingestion report describing every member
    that was indexed, skipped, excluded or failed, so no file vanishes silently.
    """
    from backend.services.ingestion_service import load_file

    limits = _limits()
    archive = Path(archive)
    if archive.stat().st_size > limits.archive_bytes:
        raise ValueError(f"ZIP exceeds the maximum archive size ({limits.archive_bytes} bytes).")

    allowed_extensions = set(settings.zip_allowed_extensions)
    project_id, project_name = project_identity(archive.name)
    report: dict = {
        "archive_name": archive.name,
        "project_id": project_id,
        "project_name": project_name,
        "discovered": 0,
        "indexed": 0,
        "skipped": 0,
        "excluded": 0,
        "failed": 0,
        "languages": {},
        "entries": [],
        "entries_limit": settings.zip_report_entry_limit,
        "entries_truncated": False,
    }

    def note(relative_path: str, status: str, reason: str = "", *, chunks: int = 0, language: str = "") -> None:
        if status in {"indexed", "skipped", "excluded", "failed"}:
            report[status] = report.get(status, 0) + 1
        if len(report["entries"]) < report["entries_limit"]:
            report["entries"].append({
                "path": relative_path,
                "status": status,
                "reason": reason,
                "chunks": chunks,
                "language": language,
            })
        else:
            report["entries_truncated"] = True

    documents: list[Document] = []
    extracted_total = 0
    try:
        zipped = zipfile.ZipFile(archive)
    except zipfile.BadZipFile as exc:
        raise ValueError("ZIP is corrupted or is not a valid archive.") from exc

    with zipped, tempfile.TemporaryDirectory(prefix="rag-zip-") as temp_dir:
        root = Path(temp_dir).resolve()
        members = [info for info in zipped.infolist() if not info.is_dir()]
        report["discovered"] = len(members)
        if len(members) > limits.max_files:
            raise ValueError(f"ZIP exceeds the maximum file count ({limits.max_files}).")

        validated: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        seen_paths: set[str] = set()
        for info in members:
            relative = _member_path(info.filename, limits.max_depth)
            normalized_name = relative.as_posix().casefold()
            if normalized_name in seen_paths:
                raise ValueError(f"ZIP contains duplicate file paths: {relative.as_posix()}")
            seen_paths.add(normalized_name)
            if _is_symlink(info):
                raise ValueError("ZIP contains a symbolic link; archive rejected for safety.")
            if _is_encrypted(info):
                raise ValueError(f"ZIP contains an encrypted member and cannot be processed: {relative.name}")
            if info.file_size < 0:
                raise ValueError(f"ZIP member has an invalid declared size: {relative.name}")
            if info.file_size and info.compress_size == 0:
                raise ValueError(f"ZIP member has an invalid compression size: {relative.name}")
            ratio = info.file_size / max(info.compress_size, 1)
            if ratio > limits.max_compression_ratio:
                raise ValueError(f"ZIP member exceeds the allowed compression ratio: {relative.name}")
            extracted_total += info.file_size
            if extracted_total > limits.extracted_bytes:
                raise ValueError("ZIP exceeds the maximum extracted size.")
            if info.file_size > limits.file_bytes:
                note(relative.as_posix(), "excluded", "exceeds the per-file size limit")
                continue
            validated.append((info, relative))

        extracted_items: list[tuple[Path, PurePosixPath, str]] = []
        for info, relative in validated:
            member = Path(*relative.parts)
            original_path = relative.as_posix()
            if is_secret_or_excluded_file(member):
                note(original_path, "excluded", "secret, credential or generated dependency path")
                continue
            if _is_archive_binary(member):
                note(original_path, "excluded", "compiled or binary artifact")
                continue
            if not _member_is_supported(member, allowed_extensions):
                note(original_path, "skipped", "unsupported file type")
                continue

            destination = (root / member).resolve()
            if root not in destination.parents:
                raise ValueError("ZIP member resolves outside the extraction directory.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            try:
                with zipped.open(info, "r") as source, destination.open("wb") as output:
                    while True:
                        block = source.read(limits.copy_block_bytes)
                        if not block:
                            break
                        written += len(block)
                        if written > limits.file_bytes or written + (extracted_total - info.file_size) > limits.extracted_bytes:
                            raise ValueError("ZIP expanded beyond its declared safety limits.")
                        output.write(block)
            except ValueError as exc:
                destination.unlink(missing_ok=True)
                raise
            except Exception as exc:
                destination.unlink(missing_ok=True)
                note(original_path, "failed", f"unreadable member: {exc}")
                continue

            text_like = destination.suffix.lower() in _TEXT_LIKE_SUFFIXES or destination.name.casefold() in {"dockerfile", "makefile"}
            sample = destination.read_bytes()[:8192] if text_like else b""
            if text_like and _looks_binary(sample):
                destination.unlink(missing_ok=True)
                note(original_path, "skipped", "binary content in a text-format file")
                continue

            extracted_items.append((destination, relative, original_path))

        def _load_member(item: tuple[Path, PurePosixPath, str]):
            destination, relative, original_path = item
            try:
                loaded = load_file(destination, base_dir=root, workspace=workspace)
                return destination, relative, original_path, loaded, None
            except UnicodeDecodeError as exc:
                return destination, relative, original_path, [], ("failed", f"undecodable text: {exc.reason}")
            except Exception as exc:
                return destination, relative, original_path, [], ("failed", f"ingestion error: {exc}")

        if len(extracted_items) > 1:
            with ThreadPoolExecutor(max_workers=min(4, len(extracted_items))) as pool:
                loaded_results = list(pool.map(_load_member, extracted_items))
        else:
            loaded_results = [_load_member(item) for item in extracted_items]

        for destination, relative, original_path, loaded, err in loaded_results:
            if err is not None:
                note(original_path, err[0], err[1])
                continue

            member_documents = 0
            for document in loaded:
                metadata = dict(document.metadata)
                language = metadata.get("language", "")
                source_type = metadata.get("source_type", "code" if metadata.get("file_type") == "code" else "document")
                metadata.update({
                    "source": archive.name,
                    "source_file": archive.name,
                    "source_name": archive.name,
                    "source_type": source_type,
                    "connector": "upload",
                    "file_name": relative.name,
                    "filename": relative.name,
                    "file_extension": destination.suffix.lower(),
                    "path": original_path,
                    "relative_path": original_path,
                    "original_path": original_path,
                    "folder_path": str(relative.parent) if str(relative.parent) != "." else "",
                    "workspace": workspace,
                    "workspace_id": workspace,
                    "document_title": metadata.get("document_title") or relative.stem,
                    "code_file": source_type == "code",
                    "language": language,
                    "source_archive": archive.name,
                    "archive_name": archive.name,
                    "project_id": project_id,
                    "project_name": project_name,
                })
                documents.append(Document(page_content=document.page_content, metadata=metadata))
                member_documents += 1

            if not member_documents:
                note(original_path, "skipped", "no extractable text content")
                continue
            language = documents[-1].metadata.get("language") or destination.suffix.lower()
            if language:
                report["languages"][str(language)] = report["languages"].get(str(language), 0) + 1
            note(original_path, "indexed", "", chunks=member_documents, language=str(language))

    report["languages"] = dict(sorted(report["languages"].items()))
    return ZipExtractionResult(documents=documents, report=report)


def load_zip_archive(archive: str | Path, *, workspace: str = "upload") -> list[Document]:
    """Documents-only view of a safe archive extraction, for existing callers."""
    return extract_zip_archive(archive, workspace=workspace).documents
