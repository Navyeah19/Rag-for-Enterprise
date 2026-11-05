"""Markdown (.md) ingestion.

Splits a markdown document into heading-delimited sections so each section
carries its own ``section`` metadata for section-aware citations. A section with
no text is skipped; content is never rewritten. No document name is hardcoded.
"""

from __future__ import annotations

import re
from pathlib import Path

from langchain_core.documents import Document

MARKDOWN_EXTENSIONS = {".md", ".markdown"}

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_CODE_FENCE_RE = re.compile(r"^```|^~~~")


def load_markdown(file: Path) -> list[Document]:
    """Load a markdown file as one Document per heading section."""
    file = Path(file)
    text = file.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        return []

    lines = text.splitlines()
    sections: list[dict] = [{"heading": None, "body": []}]
    in_fence = False
    for line in lines:
        if _CODE_FENCE_RE.match(line):
            in_fence = not in_fence
        if not in_fence:
            match = _HEADING_RE.match(line)
            if match:
                sections.append({"heading": match.group(2).strip(), "body": []})
                continue
        sections[-1]["body"].append(line)

    documents: list[Document] = []
    for section in sections:
        body = "\n".join(section["body"]).strip()
        if not body and not section["heading"]:
            continue
        content = f"{section['heading']}\n\n{body}".strip() if section["heading"] else body
        documents.append(
            Document(
                page_content=content,
                metadata={
                    "source": str(file),
                    "filename": file.name,
                    "path": str(file),
                    "document_title": file.stem,
                    "content_type": "markdown",
                    "source_type": "markdown",
                    "file_extension": ".md",
                    "section": section["heading"],
                },
            )
        )
    return documents
