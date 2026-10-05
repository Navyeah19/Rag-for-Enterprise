"""Enterprise document loader (legacy facade over the central dispatcher).

Kept for backwards compatibility with existing endpoints. All format routing now
lives in ``ingestion_service``; this module delegates to it so PDF, DOCX, TXT,
CSV, XLSX, PPTX, Markdown, source code and images are all loaded through one
pipeline. PDFs keep the PyMuPDF evidence extraction so every document preserves
page, section, bounding box and title metadata for dynamic citations.
"""

from pathlib import Path
from langchain_core.documents import Document

from backend.config import settings
from backend.services.pdf_loader import extract_pdf_pages

KNOWLEDGE_BASE = Path(settings.knowledge_base_path)


def _all_files():
    from backend.services.evaluation_service import is_evaluation_artifact
    from backend.services.ingestion_service import is_supported

    if not KNOWLEDGE_BASE.exists():
        return []
    return [
        file
        for file in KNOWLEDGE_BASE.rglob("*")
        if file.is_file() and is_supported(file) and not is_evaluation_artifact(file)
    ]


def get_total_files():
    return len(_all_files())


def _pdf_evidence_documents(file: Path) -> list[Document]:
    """Extract one Document per PDF page with rich evidence metadata."""
    documents = []
    for page_evidence in extract_pdf_pages(file):
        documents.append(
            Document(
                page_content=page_evidence.get("text", ""),
                metadata={
                    "source": str(file),
                    "filename": page_evidence.get("filename"),
                    "path": page_evidence.get("path"),
                    "page": page_evidence.get("page"),
                    "page_index": page_evidence.get("page_index"),
                    "document_title": page_evidence.get("document_title"),
                    "section": page_evidence.get("section"),
                    "bbox": page_evidence.get("bbox"),
                    "page_width": page_evidence.get("page_width"),
                    "page_height": page_evidence.get("page_height"),
                    "image_count": page_evidence.get("image_count", 0),
                },
            )
        )
    return documents


def load_documents():
    """Load every supported file through the central ingestion dispatcher."""
    from backend.services.ingestion_service import load_files

    return load_files(_all_files(), base_dir=KNOWLEDGE_BASE, workspace="enterprise")
