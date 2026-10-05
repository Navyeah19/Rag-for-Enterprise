"""Extract readable text/tables from knowledge_base for ground-truth verification.

Writes extracts under Evaluation/_kb_extracts/ (evaluation-only, never indexed).
"""
from __future__ import annotations

import csv
from pathlib import Path

KB = Path("knowledge_base")
OUT = Path("Evaluation/_kb_extracts")
OUT.mkdir(parents=True, exist_ok=True)


def dump_xlsx(path: Path) -> str:
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    parts = [f"# FILE: {path.name}"]
    for sheet in wb.worksheets:
        parts.append(f"\n## Sheet: {sheet.title}")
        for row in sheet.iter_rows(values_only=True):
            cells = ["" if c is None else str(c).strip() for c in row]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def dump_csv(path: Path) -> str:
    parts = [f"# FILE: {path.name}"]
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        for row in reader:
            parts.append(" | ".join(row))
    return "\n".join(parts)


def dump_pdf(path: Path) -> str:
    import fitz
    doc = fitz.open(path)
    parts = [f"# FILE: {path.name}", f"pages={doc.page_count}"]
    for i, page in enumerate(doc, start=1):
        parts.append(f"\n## Page {i}")
        parts.append(page.get_text() or "")
    return "\n".join(parts)


def dump_docx(path: Path) -> str:
    import docx
    document = docx.Document(str(path))
    parts = [f"# FILE: {path.name}"]
    for p in document.paragraphs:
        if p.text.strip():
            parts.append(p.text)
    for ti, table in enumerate(document.tables, start=1):
        parts.append(f"\n## Table {ti}")
        for row in table.rows:
            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
            parts.append(" | ".join(cells))
    return "\n".join(parts)


def dump_pptx(path: Path) -> str:
    from pptx import Presentation
    prs = Presentation(str(path))
    parts = [f"# FILE: {path.name}"]
    for i, slide in enumerate(prs.slides, start=1):
        parts.append(f"\n## Slide {i}")
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                parts.append(shape.text)
            if shape.has_table:
                table = shape.table
                for row in table.rows:
                    cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                    parts.append(" | ".join(cells))
    return "\n".join(parts)


def dump_md(path: Path) -> str:
    return f"# FILE: {path.name}\n" + path.read_text(encoding="utf-8")


def main() -> None:
    mapping = {
        ".xlsx": dump_xlsx,
        ".csv": dump_csv,
        ".pdf": dump_pdf,
        ".docx": dump_docx,
        ".pptx": dump_pptx,
        ".md": dump_md,
    }
    for path in sorted(KB.iterdir()):
        if path.name.startswith("~$") or path.suffix.lower() == ".zip":
            continue
        fn = mapping.get(path.suffix.lower())
        if not fn:
            print("skip", path.name)
            continue
        text = fn(path)
        dest = OUT / f"{path.stem}{path.suffix}.txt"
        dest.write_text(text, encoding="utf-8")
        print(path.name, "->", dest.name, "chars", len(text))


if __name__ == "__main__":
    main()
