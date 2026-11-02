"""Generic structured-table ingestion for CSV and Excel.

CSVs and Excel sheets are not treated as isolated text rows. Instead each
table is loaded as a coherent structure that preserves:

  - workbook / filename
  - sheet name
  - headers / column names
  - table schema
  - row number
  - the full table

Two kinds of LangChain Documents are produced per sheet:

1. A **schema document** (one per sheet) that describes the table as a whole.
   This acts as a semantic anchor so queries like "list all employees" or
   "employee directory" can retrieve the correct spreadsheet.

2. **Row documents** (one per data row) whose text is contextualised with the
   table context (workbook + sheet + headers), so the embedding understands
   which table a record belongs to.

Everything is derived from the file/sheet itself — there are no hardcoded
rules about which spreadsheet is "special".
"""

from pathlib import Path
import hashlib
from typing import Any

from langchain_core.documents import Document


def _table_title(filename: str, sheet: str | None = None) -> str:
    """Human-friendly table title from the filename stem and optional sheet."""
    stem = Path(filename).stem
    title = stem.replace("_", " ").replace("-", " ").strip() or filename
    if sheet:
        title = f"{title} - {sheet}"
    return title.title()


def _stable_id(*parts: Any) -> str:
    key = "|".join(str(part) for part in parts)
    return "structured:" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _clean_headers(headers) -> list[str]:
    cleaned = []
    for header in headers:
        text = str(header or "").strip()
        cleaned.append(text)
    return cleaned


def _row_document(
    filename: str,
    sheet: str,
    headers: list[str],
    row: tuple,
    row_number: int,
    title: str,
) -> Document:
    """Build a contextualised row document with full table metadata."""
    values = []
    for header, value in zip(headers, row):
        text = str(value).strip() if value is not None else ""
        if header and text:
            values.append((header, text))

    # Rich, contextual row text so the embedding understands the table context.
    lines = [f"This record comes from the {title}."]
    for header, value in values:
        lines.append(f"{header}: {value}")
    lines.append(f"Sheet: {sheet}")
    row_text = "\n".join(lines)

    metadata = {
        "source": str(filename),
        "filename": str(filename),
        "path": str(filename),
        "workbook": Path(filename).stem,
        "sheet": sheet,
        "headers": headers,
        "columns": headers,
        "table_schema": headers,
        "row": row_number,
        "doc_type": "table_row",
        "structured_id": _stable_id(filename, sheet),
        "document_title": title,
    }
    return Document(page_content=row_text, metadata=metadata)


def _schema_document(
    filename: str,
    sheet: str,
    headers: list[str],
    title: str,
) -> Document:
    """Build a schema document describing the whole table."""
    schema_text = (
        f"{title}\n\n"
        "Columns\n"
        + "\n".join(f"• {header}" for header in headers if header)
        + f"\n\nSheet: {sheet}"
    )
    metadata = {
        "source": str(filename),
        "filename": str(filename),
        "path": str(filename),
        "workbook": Path(filename).stem,
        "sheet": sheet,
        "headers": headers,
        "columns": headers,
        "table_schema": headers,
        "row": None,
        "doc_type": "table_schema",
        "structured_id": _stable_id(filename, sheet),
        "document_title": title,
    }
    return Document(page_content=schema_text, metadata=metadata)


def load_delimited(file: Path, delimiter: str = ",") -> list[Document]:
    """Load a delimited text table (CSV/TSV) as row + schema documents."""
    import csv

    documents: list[Document] = []
    filename = file.name
    sheet = file.stem  # A delimited file has a single implicit "sheet"
    title = _table_title(filename, sheet)

    with file.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=delimiter)
        if not reader.fieldnames:
            return documents
        headers = _clean_headers(reader.fieldnames)
        documents.append(_schema_document(filename, sheet, headers, title))
        for row_number, row in enumerate(reader, start=2):
            values = tuple(
                row.get(header, "") for header in reader.fieldnames
            )
            documents.append(
                _row_document(
                    filename, sheet, headers, values, row_number, title
                )
            )
    return documents


def load_csv(file: Path) -> list[Document]:
    """Load a CSV file as row + schema documents."""
    return load_delimited(file, ",")


def load_tsv(file: Path) -> list[Document]:
    """Load a tab-separated file as row + schema documents."""
    return load_delimited(file, "\t")


def load_parquet(file: Path) -> list[Document]:
    """Load a Parquet table as row + schema documents when a reader is available."""
    try:
        import pandas as pd
        frame = pd.read_parquet(file)
    except ImportError as exc:  # pragma: no cover - depends on optional engine
        raise ValueError("Parquet support requires the 'pyarrow' package to be installed.") from exc
    except Exception as exc:
        raise ValueError(f"Parquet file could not be read: {exc}") from exc

    filename = file.name
    sheet = file.stem
    title = _table_title(filename, sheet)
    headers = _clean_headers(list(frame.columns))
    if not any(headers):
        return []
    documents: list[Document] = [_schema_document(filename, sheet, headers, title)]
    for row_number, row in enumerate(frame.itertuples(index=False, name=None), start=2):
        documents.append(_row_document(filename, sheet, headers, tuple(row), row_number, title))
    return documents



def load_xlsx(file: Path) -> list[Document]:
    """Load an Excel workbook as row + schema documents for every sheet."""
    import openpyxl

    documents: list[Document] = []
    filename = file.name
    workbook = openpyxl.load_workbook(file, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            sheet_title = sheet.title
            title = _table_title(filename, sheet_title)
            rows = sheet.iter_rows(values_only=True)
            headers_row = next(rows, None)
            if not headers_row:
                continue
            headers = _clean_headers(headers_row)
            if not any(headers):
                continue
            documents.append(_schema_document(filename, sheet_title, headers, title))
            for row_number, row in enumerate(rows, start=2):
                documents.append(
                    _row_document(
                        filename, sheet_title, headers, row, row_number, title
                    )
                )
    finally:
        workbook.close()
    return documents


def load_structured_table(file: Path) -> list[Document]:
    """Load a CSV or Excel file as structured row + schema documents.

    Raises ValueError for unsupported file types.
    """
    suffix = file.suffix.lower()
    if suffix == ".csv":
        return load_csv(file)
    if suffix == ".tsv":
        return load_tsv(file)
    if suffix == ".xlsx":
        return load_xlsx(file)
    if suffix == ".parquet":
        return load_parquet(file)
    raise ValueError(f"Unsupported structured file type: {suffix}")
