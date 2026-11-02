"""CSV document loader providing tabular loading utilities."""

from pathlib import Path
from typing import Any
from langchain_core.documents import Document
from backend.services.structured_loader import load_structured_table


def load_csv(file_path: str | Path) -> list[Document]:
    """Load a CSV file as structured Document objects."""
    path = Path(file_path)
    return load_structured_table(path)
