"""DOCX document loader with full heading, paragraph, and table extraction."""

from pathlib import Path
from typing import Any
import docx
from langchain_core.documents import Document


def extract_table_text(table: docx.table.Table) -> str:
    rows = []
    for row in table.rows:
        row_cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
        if any(row_cells):
            rows.append(" | ".join(row_cells))
    if not rows:
        return ""
    header = rows[0]
    separator = " | ".join(["---"] * len(rows[0].split(" | ")))
    data = rows[1:]
    return "\n".join([f"| {header} |", f"| {separator} |"] + [f"| {r} |" for r in data])


def read_docx(file_path: str | Path) -> str:
    """Read a .docx file including paragraphs and tables."""
    doc = docx.Document(str(file_path))
    content_parts: list[str] = []

    for block in doc.element.body:
        tag = block.tag.split("}")[-1] if "}" in block.tag else block.tag
        if tag == "p":
            p = docx.text.paragraph.Paragraph(block, doc)
            text = p.text.strip()
            if text:
                content_parts.append(text)
        elif tag == "tbl":
            table = docx.table.Table(block, doc)
            table_md = extract_table_text(table)
            if table_md:
                content_parts.append(table_md)

    return "\n\n".join(content_parts)


def load_docx_documents(file_path: Path) -> list[Document]:
    """Load docx file into LangChain Document instances with section and table metadata."""
    doc = docx.Document(str(file_path))
    docs: list[Document] = []
    current_heading = file_path.stem.replace("_", " ").title()
    current_elements: list[str] = []

    for block in doc.element.body:
        tag = block.tag.split("}")[-1] if "}" in block.tag else block.tag
        if tag == "p":
            p = docx.text.paragraph.Paragraph(block, doc)
            text = p.text.strip()
            if not text:
                continue
            if p.style and p.style.name.startswith("Heading"):
                if current_elements:
                    docs.append(
                        Document(
                            page_content="\n\n".join(current_elements),
                            metadata={
                                "source": str(file_path),
                                "filename": file_path.name,
                                "section": current_heading,
                                "document_title": file_path.stem,
                                "content_type": "document",
                                "source_type": "document",
                                "file_extension": ".docx",
                            },
                        )
                    )
                    current_elements = []
                current_heading = text
            else:
                current_elements.append(text)
        elif tag == "tbl":
            table = docx.table.Table(block, doc)
            table_md = extract_table_text(table)
            if table_md:
                current_elements.append(table_md)

    if current_elements:
        docs.append(
            Document(
                page_content="\n\n".join(current_elements),
                metadata={
                    "source": str(file_path),
                    "filename": file_path.name,
                    "section": current_heading,
                    "document_title": file_path.stem,
                    "content_type": "document",
                    "source_type": "document",
                    "file_extension": ".docx",
                },
            )
        )

    if not docs:
        docs.append(
            Document(
                page_content=read_docx(file_path),
                metadata={
                    "source": str(file_path),
                    "filename": file_path.name,
                    "section": current_heading,
                    "document_title": file_path.stem,
                    "content_type": "document",
                    "source_type": "document",
                    "file_extension": ".docx",
                },
            )
        )
    return docs