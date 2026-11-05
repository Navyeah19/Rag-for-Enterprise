"""Rich Text Format (.rtf) ingestion.

RTF is a declarative, markup-only container, so it can be parsed as text
without any converter or macro execution. The extractor below walks the
group structure, drops non-visible destinations (font/colour/style tables,
embedded pictures, metadata), and keeps the visible text with paragraph and
tab breaks preserved. Nothing in the file is ever evaluated or executed.
"""

from __future__ import annotations

import re
from pathlib import Path

from langchain_core.documents import Document

RTF_EXTENSIONS = {".rtf"}

# Destinations that carry metadata/binary payloads rather than visible text.
_IGNORABLE_DESTINATIONS = {
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "objdata",
    "header", "footer", "headerl", "headerr", "footerl", "footerr",
    "footnote", "filetbl", "revtbl", "listtable", "listoverridetable",
    "rsidtbl", "generator", "themedata", "colorschememapping",
}
_DESTINATION_RE = re.compile(r"\\([a-zA-Z]+)")
_CONTROL_WORD_RE = re.compile(r"\\[a-zA-Z]+-?\d*[ ]?")
_HEX_ESCAPE_RE = re.compile(r"\\'([0-9a-fA-F]{2})")
_UNICODE_RE = re.compile(r"\\u(-?\d+) ?")
_PARAGRAPH_CONTROLS = {"par", "line", "sect", "page"}


def rtf_to_text(raw: bytes) -> str:
    """Convert RTF bytes to plain text with a bounded, non-executing scanner."""
    # RTF is a 7-bit format; decode leniently so non-ASCII bytes survive.
    source = raw.decode("latin-1", errors="replace")
    out: list[str] = []
    stack: list[bool] = []
    index = 0
    length = len(source)

    def visible() -> bool:
        return all(stack)

    while index < length:
        char = source[index]

        if char == "{":
            rest = source[index + 1:]
            ignorable = bool(re.match(r"\\\*", rest))
            if not ignorable:
                match = _DESTINATION_RE.match(rest)
                if match and match.group(1).lower() in _IGNORABLE_DESTINATIONS:
                    ignorable = True
            stack.append(visible() and not ignorable)
            index += 1
            continue

        if char == "}":
            if stack:
                stack.pop()
            index += 1
            continue

        if char == "\\":
            control = _CONTROL_WORD_RE.match(source, index)
            if control:
                if visible():
                    name = _DESTINATION_RE.match(control.group(0))
                    if name and name.group(1).lower() in _PARAGRAPH_CONTROLS:
                        out.append("\n")
                    elif name and name.group(1).lower() == "tab":
                        out.append("\t")
                index = control.end()
                continue

            hex_escape = _HEX_ESCAPE_RE.match(source, index)
            if hex_escape:
                if visible():
                    out.append(bytes([int(hex_escape.group(1), 16)]).decode("cp1252", errors="replace"))
                index = hex_escape.end()
                continue

            unicode_escape = _UNICODE_RE.match(source, index)
            if unicode_escape:
                if visible():
                    out.append(chr(int(unicode_escape.group(1)) % 65536))
                    index = unicode_escape.end()
                    if index < length and source[index] == "?":
                        index += 1
                    continue
                index = unicode_escape.end()
                continue

            if index + 1 < length:
                next_char = source[index + 1]
                if next_char in "{}\\":
                    if visible():
                        out.append(next_char)
                    index += 2
                    continue
                if next_char == "~":
                    if visible():
                        out.append(" ")
                    index += 2
                    continue
            index += 1
            continue

        if char in "\r\n":
            index += 1
            continue

        if visible():
            out.append(char)
        index += 1

    text = "".join(out)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def load_rtf(file: Path) -> list[Document]:
    """Load an RTF document as a single plain-text Document."""
    file = Path(file)
    text = rtf_to_text(file.read_bytes())
    if not text:
        return []
    return [
        Document(
            page_content=text,
            metadata={
                "source": str(file),
                "filename": file.name,
                "path": str(file),
                "document_title": file.stem,
                "content_type": "document",
                "source_type": "document",
                "file_extension": ".rtf",
            },
        )
    ]
