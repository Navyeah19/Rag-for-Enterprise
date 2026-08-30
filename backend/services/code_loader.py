"""Language-agnostic source-code ingestion.

Reads source files as text and returns LangChain Documents with generic
language metadata. No repository, project or file name is hardcoded anywhere;
the language table is a fixed, extension-driven mapping that works for any
codebase.
"""

from __future__ import annotations

from pathlib import Path

from langchain_core.documents import Document

LANGUAGE_BY_EXTENSION = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".go": "go",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".swift": "swift",
    ".kt": "kotlin",
    ".scala": "scala",
    ".sql": "sql",
    ".sh": "shell",
    ".bash": "shell",
    ".ps1": "powershell",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".xml": "xml",
    ".html": "html",
    ".css": "css",
    ".scss": "scss",
    ".vue": "vue",
    ".md": "markdown",
    ".rst": "markdown",
    ".txt": "text",
}

CODE_EXTENSIONS = {ext for ext, lang in LANGUAGE_BY_EXTENSION.items() if lang not in {"markdown", "text"}}

_DEFAULT_ENCODINGS = ("utf-8", "utf-8-sig", "latin-1")


def _read_text(file: Path) -> str:
    for encoding in _DEFAULT_ENCODINGS:
        try:
            return file.read_text(encoding=encoding)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return file.read_text(encoding="utf-8", errors="replace")


def load_code_file(file: Path, base_dir: Path | None = None) -> Document:
    """Read a single source file as a Document carrying generic metadata."""
    text = _read_text(file)
    relative = file.relative_to(base_dir) if base_dir else file
    return Document(
        page_content=text,
        metadata={
            "source": str(file),
            "filename": file.name,
            "path": str(file),
            "relative_path": str(relative),
            "language": LANGUAGE_BY_EXTENSION.get(file.suffix.lower(), "text"),
            "file_type": "code" if file.suffix.lower() in CODE_EXTENSIONS else "text",
        },
    )


def load_code_files(files: list[Path], base_dir: Path | None = None) -> list[Document]:
    """Load many source files, skipping empty or binary-looking content."""
    documents: list[Document] = []
    for file in files:
        try:
            document = load_code_file(file, base_dir)
        except OSError:
            continue
        if "\x00" in document.page_content:
            continue
        if document.page_content.strip():
            documents.append(document)
    return documents
