"""Language-agnostic source-code ingestion.

Reads source files as text and returns LangChain Documents with generic
language metadata. No repository, project or file name is hardcoded anywhere;
the language table is a fixed, extension-driven mapping that works for any
codebase.
"""

from __future__ import annotations

from pathlib import Path

from langchain_core.documents import Document

from backend.config import settings

LANGUAGE_BY_EXTENSION = {
    # Python
    ".py": "python",
    ".pyw": "python",
    # JavaScript / TypeScript
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    # Java & JVM
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".scala": "scala",
    ".groovy": "groovy",
    ".gradle": "gradle",
    ".clj": "clojure",
    ".cljs": "clojure",
    # C / C++
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hxx": "cpp",
    # C# & Other systems/backend languages
    ".cs": "csharp",
    ".go": "go",
    ".rs": "rust",
    ".php": "php",
    ".rb": "ruby",
    ".swift": "swift",
    ".dart": "dart",
    ".lua": "lua",
    ".r": "r",
    # Shell and scripting
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".ps1": "powershell",
    ".bat": "batch",
    ".cmd": "batch",
    # Query & Functional/Scripting
    ".sql": "sql",
    ".pl": "perl",
    ".pm": "perl",
    ".ex": "elixir",
    ".exs": "elixir",
    ".erl": "erlang",
    ".hrl": "erlang",
    # Web frameworks
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "scss",
    ".less": "less",
    ".vue": "vue",
    ".svelte": "svelte",
    # Data & Configuration
    ".json": "json",
    ".jsonl": "jsonl",
    ".ipynb": "jupyter",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".xml": "xml",
    ".properties": "properties",
    ".conf": "config",
    ".cfg": "config",
    ".config": "config",
    ".ini": "config",
    # Documentation & Text
    ".md": "markdown",
    ".rst": "markdown",
    ".txt": "text",
}

SPECIAL_FILE_LANGUAGES = {
    "dockerfile": "dockerfile",
    ".dockerfile": "dockerfile",
    "makefile": "makefile",
    "cmakelists.txt": "cmake",
    "requirements.txt": "requirements",
    ".env.example": "dotenv-example",
    "go.mod": "go",
    "go.sum": "go",
}
SPECIAL_FILE_NAMES = set(SPECIAL_FILE_LANGUAGES)
CODE_EXTENSIONS = {ext for ext, lang in LANGUAGE_BY_EXTENSION.items() if lang not in {"markdown", "text"}}
CODE_EXTENSIONS.update({".mjs", ".cjs", ".cxx", ".hxx", ".pyw", ".dockerfile"})

EXCLUDED_DIR_NAMES = {
    ".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv",
    "dist", "build", "target", ".next", ".idea", ".vscode",
}
SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".crt", ".cer"}


def excluded_dir_names() -> set[str]:
    """The built-in dependency/build/cache names plus any deployment additions."""
    return EXCLUDED_DIR_NAMES | set(settings.ingestion_excluded_dirs)


def is_secret_or_excluded_file(path: Path) -> bool:
    """Reject credential files and generated/dependency trees without blocking examples."""
    parts = {part.casefold() for part in path.parts}
    name = path.name.casefold()
    if parts & excluded_dir_names():
        return True
    if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
        return True
    if path.suffix.casefold() in SECRET_SUFFIXES:
        return True
    if name in {"credentials.json", "secrets.json", "service-account.json", "id_rsa", "id_ed25519"}:
        return True
    return False


def is_code_path(path: Path) -> bool:
    return path.suffix.lower() in CODE_EXTENSIONS or path.name.casefold() in SPECIAL_FILE_NAMES


def is_supported_code_or_text_path(path: Path) -> bool:
    """Recognize source and common configuration files with nonstandard suffixes."""
    return is_code_path(path) or path.suffix.lower() in {".md", ".rst", ".txt"}


_DEFAULT_ENCODINGS = ("utf-8-sig", "utf-8", "latin-1")


def _is_binary_bytes(sample: bytes) -> bool:
    """Detect binary content by NUL bytes or an unreasonable control-byte rate."""
    if not sample:
        return False
    if b"\x00" in sample:
        return True
    control = sum(1 for byte in sample if byte < 9 or (13 < byte < 32))
    return (control / len(sample)) > 0.02


def _read_text(file: Path) -> str:
    raw = file.read_bytes()
    if _is_binary_bytes(raw[:8192]):
        raise ValueError(f"File '{file.name}' contains binary data and cannot be parsed as text source.")
    for encoding in _DEFAULT_ENCODINGS:
        try:
            text = raw.decode(encoding)
            # Normalize CRLF / CR to LF without destroying indentation or formatting
            return text.replace("\r\n", "\n").replace("\r", "\n")
        except (UnicodeDecodeError, UnicodeError):
            continue
    # Fallback with replacement only as last resort
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def load_code_file(file: Path, base_dir: Path | None = None) -> Document:
    """Read a single source file as a Document carrying generic metadata."""
    text = _read_text(file)
    relative = file.relative_to(base_dir) if base_dir else file
    language = LANGUAGE_BY_EXTENSION.get(file.suffix.lower()) or SPECIAL_FILE_LANGUAGES.get(file.name.casefold(), "text")
    code_file = is_code_path(file)
    return Document(
        page_content=text,
        metadata={
            "source": str(file),
            "filename": file.name,
            # The path a citation shows is the file's location inside the corpus it
            # was read from, never wherever it happened to sit on this machine — an
            # upload's temporary save path would otherwise surface in every citation.
            "path": str(relative),
            "relative_path": str(relative),
            "language": language,
            "file_type": "code" if code_file else "text",
            "source_type": "code" if code_file else "text",
            "code_file": code_file,
        },
    )


def load_code_files(files: list[Path], base_dir: Path | None = None) -> list[Document]:
    """Load many source files, skipping empty or binary-looking content."""
    documents: list[Document] = []
    for file in files:
        try:
            document = load_code_file(file, base_dir)
        except (OSError, ValueError):
            continue
        if "\x00" in document.page_content:
            continue
        if document.page_content.strip():
            documents.append(document)
    return documents
