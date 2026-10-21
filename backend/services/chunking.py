"""Metadata-preserving document chunking.

Splits documents into chunks while carrying forward every piece of evidence
metadata (page, page_index, section, bbox, preview, document title, etc.) so
the retrieval and citation layers can generate dynamic, location-aware
citations without any hardcoding.
"""

import hashlib
import ast
import re
from pathlib import Path

from langchain_text_splitters import RecursiveCharacterTextSplitter

from backend.config import settings

text_splitter = RecursiveCharacterTextSplitter(
    chunk_size=settings.chunk_size,
    chunk_overlap=settings.chunk_overlap,
)

# Chunk windows differ by document type: a spreadsheet row block, a slide and a
# prose paragraph are not the same shape. ``CHUNK_SIZE_OVERRIDES`` configures
# them; unconfigured types fall through to the global chunk size and overlap.
_configured_splitters: dict[tuple[int, int], RecursiveCharacterTextSplitter] = {}


def chunk_window(source_type: str | None) -> tuple[int, int]:
    """The (chunk_size, chunk_overlap) configured for one document type."""
    override = settings.chunk_size_overrides.get((source_type or "").casefold())
    if override:
        return override
    return settings.chunk_size, settings.chunk_overlap


def splitter_for(source_type: str | None) -> RecursiveCharacterTextSplitter:
    size, overlap = chunk_window(source_type)
    if (size, overlap) == (settings.chunk_size, settings.chunk_overlap):
        return text_splitter
    splitter = _configured_splitters.get((size, overlap))
    if splitter is None:
        splitter = RecursiveCharacterTextSplitter(chunk_size=size, chunk_overlap=overlap)
        _configured_splitters[(size, overlap)] = splitter
    return splitter


def _preview(text: str, limit: int = 220) -> str:
    """Short, whitespace-normalised preview of a chunk."""
    normalized = " ".join(text.split())
    if len(normalized) <= limit:
        return normalized
    return normalized[:limit].rstrip() + "…"


def _safe_metadata(metadata: dict) -> dict:
    """Keep only JSON-friendly metadata values for storage."""
    return {
        key: value
        for key, value in metadata.items()
        if isinstance(value, (str, int, float, bool, list))
    }


_DECLARATION = re.compile(
    r"^\s*(?:(?:export|public|private|protected|static|async|final|abstract|override|virtual|inline|explicit|constexpr|func|def|fn|function|class|interface|struct|enum|trait|type|namespace|module)\s+)+([A-Za-z_$][\w$]*)|"
    r"^\s*(?:CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW|FUNCTION|PROCEDURE|INDEX|TRIGGER)\s+)([A-Za-z0-9_.\"']+)|"
    r"^\s*(?:[A-Za-z_][\w:*&<>]*\s+)+([A-Za-z_][\w]*)\s*\([^;]*\)\s*(?:const\s*)?(?:noexcept\s*)?(?:->\s*[^;{]+)?\s*\{|"
    r"^\s*(?:async\s+)?([A-Za-z_$][\w$]*)\s*\([^;]*\)\s*(?:\{|:|$)",
    re.MULTILINE | re.IGNORECASE,
)
_IMPORT_LINE = re.compile(
    r"^\s*(?:import\s|from\s+\S+\s+import\s|using\s+|package\s|require\s*\(|#include\s|use\s+|extern\s+crate\s+)[^\n]*",
    re.MULTILINE,
)


def _attached_start(lines: list[str], declaration_line: int) -> int:
    """Walk up from a declaration to the comments written directly above it.

    A comment or decorator sitting on the lines before a ``def`` is part of
    what a reader needs to explain that definition, and the route path a
    FastAPI decorator carries is the endpoint's identity, so the span has to
    begin at those lines and report them in its range.
    """
    index = declaration_line - 2
    start = declaration_line - 1
    indent = len(lines[start]) - len(lines[start].lstrip()) if 0 <= start < len(lines) else 0
    while index >= 0:
        line = lines[index]
        stripped = line.lstrip()
        is_comment = stripped.startswith("#") and len(line) - len(stripped) == indent
        is_decorator = stripped.startswith("@") and len(line) - len(stripped) == indent
        if not (is_comment or is_decorator):
            break
        start = index
        index -= 1
    return start + 1


def _definition_start(node) -> int:
    """The first source line of a definition, including its decorators."""
    lines = [node.lineno] + [decorator.lineno for decorator in node.decorator_list]
    return min(lines)


def _python_declarations(source: str) -> list[tuple[str, str | None, str | None, int, int]]:
    """Extract independently searchable Python definitions with real source lines.

    Module-level statements that no definition owns — imports, router and
    client construction, constants, configuration calls — are emitted as their
    own spans. Without them a whole-file explanation would never see the file's
    dependencies, and duplicating the import block into every definition would
    make each chunk's text disagree with the line range it cites.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    lines = source.splitlines()
    spans: list[tuple[str, str | None, str | None, int, int]] = []

    def _flush_module_run(run: list) -> None:
        if not run:
            return
        start = _attached_start(lines, run[0].lineno)
        end = max(node.end_lineno or node.lineno for node in run)
        text = "\n".join(lines[start - 1:end])
        if text.strip():
            spans.append((text, None, None, start, end))

    pending: list = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _flush_module_run(pending)
            pending = []
            start = _attached_start(lines, _definition_start(node))
            spans.append(("\n".join(lines[start - 1:node.end_lineno]), node.name, None, start, node.end_lineno))
        elif isinstance(node, ast.ClassDef):
            _flush_module_run(pending)
            pending = []
            start = _attached_start(lines, _definition_start(node))
            methods = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            if methods:
                header_end = _definition_start(methods[0]) - 1
                spans.append((
                    "\n".join(lines[start - 1:header_end]), None, node.name, start, max(start, header_end)
                ))
                for method in methods:
                    method_start = _attached_start(lines, _definition_start(method))
                    spans.append((
                        "\n".join(lines[method_start - 1:method.end_lineno]),
                        method.name,
                        node.name,
                        method_start,
                        method.end_lineno,
                    ))
            else:
                spans.append((
                    "\n".join(lines[start - 1:node.end_lineno]), None, node.name, start, node.end_lineno
                ))
        else:
            pending.append(node)
    _flush_module_run(pending)
    return spans


def _line_batches(lines: list[str], start_line: int, max_characters: int) -> list[tuple[str, int, int]]:
    """Split source lines into bounded pieces that keep their own line ranges.

    A character splitter with overlap emits pieces whose text is not the range
    they are labelled with, so a citation could point at lines the reader will
    not find in the chunk. Grouping whole lines keeps every piece traceable.
    """
    if not lines:
        return []
    batches: list[tuple[str, int, int]] = []
    group: list[str] = []
    group_start = start_line
    size = 0
    for offset, line in enumerate(lines):
        length = len(line) + 1
        if group and size + length > max_characters:
            batches.append(("\n".join(group), group_start, start_line + offset - 1))
            group = []
            group_start = start_line + offset
            size = 0
        group.append(line)
        size += length
    if group:
        batches.append(("\n".join(group), group_start, start_line + len(lines) - 1))
    return batches



def _generic_declarations(source: str) -> list[tuple[str, str | None, str | None, int, int]]:
    """Best-effort declaration segmentation for non-Python source languages."""
    lines = source.splitlines()
    matches: list[tuple[int, str, int]] = []
    class_name = None
    class_indent = 0
    keywords_to_ignore = {
        "if", "for", "while", "switch", "catch", "return", "throw", "await", "new", "else",
        "select", "insert", "update", "delete", "from", "where", "case", "when", "then", "end",
    }
    for index, line in enumerate(lines):
        match = _DECLARATION.match(line)
        if not match:
            continue
        name = match.group(1) or match.group(2) or match.group(3) or match.group(4)
        if not name:
            continue
        indent = len(line) - len(line.lstrip())
        prefix = line.lstrip()
        if re.match(r"(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\b", prefix, re.I):
            class_name, class_indent = name, indent
            matches.append((index, "class:" + name, indent))
        elif name.lower() not in keywords_to_ignore:
            if indent <= class_indent and indent == 0:
                class_name = None
            matches.append((index, name, indent))
    if not matches:
        return []
    spans: list[tuple[str, str | None, str | None, int, int]] = []
    for position, (start, name, indent) in enumerate(matches):
        is_class = name.startswith("class:")
        end = len(lines)
        if is_class:
            for next_start, next_name, next_indent in matches[position + 1:]:
                if next_indent > indent:
                    end = next_start
                    break
                end = next_start
                break
        else:
            for next_start, _, next_indent in matches[position + 1:]:
                if next_indent <= indent:
                    end = next_start
                    break
        if end <= start:
            end = min(start + 1, len(lines))
        owner = None
        for prior_start, prior_name, prior_indent in reversed(matches[:position + 1]):
            if prior_name.startswith("class:") and prior_indent < indent:
                owner = prior_name.split(":", 1)[1]
                break
            if prior_indent == 0 and not prior_name.startswith("class:"):
                break
        function_name = None if is_class else name
        declared_class = name.split(":", 1)[1] if is_class else owner
        spans.append(("\n".join(lines[start:end]), function_name, declared_class, start + 1, end))
    return spans


def _code_spans(document):
    source = document.page_content
    language = str(document.metadata.get("language", "")).lower()
    if language == "python":
        spans = _python_declarations(source)
        if spans:
            return spans
    spans = _generic_declarations(source)
    if spans:
        return spans
    lines = source.splitlines()
    return [
        (text, None, None, batch_start, batch_end)
        for text, batch_start, batch_end in _line_batches(lines, 1, chunk_window("code")[0])
    ]


def _split_code_document(document, source: str, filename: str, path: str, chunk_start_index: int):
    """Yield bounded code chunks and carry structural identity into retrieval metadata."""
    if not document.page_content or not document.page_content.strip():
        return
    code_chunk_size = chunk_window("code")[0]
    lines = document.page_content.splitlines()
    imports = _IMPORT_LINE.findall(document.page_content)[:80]
    chunk_index = chunk_start_index
    for body, function_name, class_name, line_start, line_end in _code_spans(document):
        text = body.strip()
        if not text:
            continue
        # A span that fits the window is one chunk citing its own lines; a longer
        # one is cut on line boundaries so each piece still cites what it holds.
        span_lines = "\n".join(lines[line_start - 1:line_end]).splitlines()
        pieces = (
            _line_batches(span_lines, line_start, code_chunk_size)
            if len(text) > code_chunk_size
            else [(text, line_start, line_end)]
        )
        for piece, piece_start, piece_end in pieces:
            if not piece.strip():
                continue
            chunk_id = hashlib.sha256(f"{source}|{path}|{piece_start}|{piece_end}|{piece}".encode("utf-8")).hexdigest()
            metadata = dict(document.metadata)
            metadata.update({
                "source_type": "google_drive" if metadata.get("connector") == "google_drive" else "code",
                "content_type": "code",
                "code_file": True,
                "language": metadata.get("language", "text"),
                "file_name": filename,
                "filename": filename,
                "file_path": path,
                "original_path": metadata.get("original_path") or path,
                "module": Path(path).stem,
                "function_name": function_name or "",
                "class_name": class_name or "",
                "code_section": (
                    "module" if not function_name and not class_name else "definition"
                ),
                "line_start": piece_start,
                "line_end": piece_end,
                "start_line": piece_start,
                "end_line": piece_end,
                "line_number": piece_start,
                "chunk_index": chunk_index,
                "content_hash": chunk_id,
                "imports": imports,
            })
            yield {
                "id": chunk_id,
                "filename": filename,
                "path": path,
                "page": document.metadata.get("page"),
                "page_index": document.metadata.get("page_index"),
                "chunk_id": chunk_index,
                "chunk_index": chunk_index,
                "section": document.metadata.get("section"),
                "document_title": document.metadata.get("document_title"),
                "text": piece,
                "preview": _preview(piece),
                "bbox": document.metadata.get("bbox"),
                "metadata": _safe_metadata(metadata),
            }
            chunk_index += 1
    if chunk_index == chunk_start_index:
        # A source file with no recognized declarations still gets line-aware fallback chunks.
        for piece, piece_start, piece_end in _line_batches(lines, 1, code_chunk_size):
            if not piece.strip():
                continue
            chunk_id = hashlib.sha256(f"{source}|{path}|fallback|{piece_start}|{piece}".encode("utf-8")).hexdigest()
            metadata = dict(document.metadata)
            metadata.update({"source_type": "code", "code_file": True, "file_name": filename, "file_path": path, "code_section": "module", "line_start": piece_start, "line_end": piece_end, "start_line": piece_start, "end_line": piece_end, "line_number": piece_start, "content_hash": chunk_id, "imports": imports})
            yield {
                "id": chunk_id,
                "filename": filename, "path": path, "page": None, "page_index": None,
                "chunk_id": chunk_index, "chunk_index": chunk_index, "section": None,
                "document_title": document.metadata.get("document_title"), "text": piece,
                "preview": _preview(piece), "bbox": None, "metadata": _safe_metadata(metadata),
            }
            chunk_index += 1


def chunk_documents(documents):
    """Chunk documents preserving evidence metadata in every chunk.

    Chunk ids are content-addressed, so a source that carries the same record
    twice (a duplicated spreadsheet row, the same image twice on one slide)
    yields the same id twice. Keeping both would leave the keyword index ahead
    of the vector index, because the vector store upserts by id.
    """
    chunks = []
    seen_ids: set[str] = set()

    def _register(chunk: dict) -> None:
        if chunk["id"] not in seen_ids:
            seen_ids.add(chunk["id"])
            chunks.append(chunk)

    for document in documents:
        source = document.metadata.get("source", "Unknown")
        filename = document.metadata.get("filename", source)
        path = document.metadata.get("path", source)
        page = document.metadata.get("page")
        page_index = document.metadata.get("page_index")
        section = document.metadata.get("section")
        document_title = document.metadata.get("document_title")
        bbox = document.metadata.get("bbox")

        if document.metadata.get("code_file") or document.metadata.get("file_type") == "code" or document.metadata.get("source_type") == "code":
            for chunk in _split_code_document(document, source, filename, path, len(chunks)):
                _register(chunk)
            continue

        split_texts = splitter_for(document.metadata.get("source_type")).split_text(document.page_content)

        for index, chunk in enumerate(split_texts):
            # Row-per-record loaders emit one document per row, so the per-document
            # counter alone cannot separate two rows that carry the same values.
            # Without the row in the id the second row would overwrite the first in
            # the vector index and the stored count would understate the records.
            row = document.metadata.get("row")
            stable_key = f"{source}|{page}|{index}|{row}|{chunk}" if row is not None else f"{source}|{page}|{index}|{chunk}"
            _register({
                "id": hashlib.sha256(stable_key.encode("utf-8")).hexdigest(),
                "filename": filename,
                "path": path,
                "page": page,
                "page_index": page_index,
                "chunk_id": index,
                "chunk_index": len(chunks),
                "section": section,
                "document_title": document_title,
                "text": chunk,
                "preview": _preview(chunk),
                "bbox": bbox,
                "metadata": _safe_metadata(document.metadata),
            })

    return chunks
