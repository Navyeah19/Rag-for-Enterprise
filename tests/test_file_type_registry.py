"""Shared file-type registry coverage for Upload File mode.

These tests pin the registry that both the frontend picker and the backend
dispatcher rely on: every documented text, document, data, programming and
archive format must be recognized and parsed, while unsupported binary
formats must be rejected with a clear error instead of being treated as text.
"""

import pytest

from backend.services.ingestion_service import format_summary, is_supported, load_file

TEXT_AND_DOC_EXTENSIONS = [
    ".txt", ".md", ".markdown", ".rst", ".log", ".json", ".jsonl", ".xml",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".rtf",
]

PROGRAMMING_EXTENSIONS = [
    ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".c", ".h", ".cpp", ".hpp",
    ".cs", ".go", ".rs", ".php", ".rb", ".swift", ".kt", ".kts", ".dart",
    ".scala", ".sql", ".sh", ".bash", ".ps1", ".bat", ".cmd", ".html", ".css",
    ".scss", ".vue", ".svelte", ".ipynb",
]

DATA_AND_DOCUMENT_EXTENSIONS = [
    ".csv", ".tsv", ".parquet", ".xlsx", ".pdf", ".docx", ".pptx", ".zip",
]

SPECIAL_FILE_NAMES = [
    "Dockerfile", ".env.example", "Makefile", "CMakeLists.txt",
    "requirements.txt", "pyproject.toml", "package.json", "package-lock.json",
    "Cargo.toml", "go.mod",
]

UNSUPPORTED_BINARY_EXTENSIONS = [".exe", ".dll", ".so", ".doc", ".ppt", ".xls", ".ods", ".bin"]


@pytest.mark.parametrize(
    "extension", TEXT_AND_DOC_EXTENSIONS + PROGRAMMING_EXTENSIONS + DATA_AND_DOCUMENT_EXTENSIONS
)
def test_documented_extension_is_recognized(extension):
    assert is_supported(f"sample{extension}")
    summary = format_summary(extension)
    assert summary["supported"] is True
    assert summary["source_type"] != "unknown"
    assert summary["category"]


@pytest.mark.parametrize("name", SPECIAL_FILE_NAMES)
def test_documented_special_filenames_are_recognized(name):
    assert is_supported(name)


@pytest.mark.parametrize("extension", UNSUPPORTED_BINARY_EXTENSIONS)
def test_unsupported_binary_formats_are_rejected_with_clear_error(tmp_path, extension):
    assert not is_supported(f"payload{extension}")
    path = tmp_path / f"payload{extension}"
    path.write_bytes(b"\x00\x01\x02 binary payload")
    with pytest.raises(ValueError, match="Unsupported file type"):
        load_file(path, workspace="upload")


@pytest.mark.parametrize("extension", [".csv", ".tsv"])
def test_delimited_tables_parse_as_structured_rows(tmp_path, extension):
    path = tmp_path / f"people{extension}"
    separator = "\t" if extension == ".tsv" else ","
    path.write_text(f"name{separator}dept\nAda{separator}Engineering\n", encoding="utf-8")

    documents = load_file(path, workspace="upload")
    assert all(document.metadata["source_type"] == "data" for document in documents)
    assert any(document.metadata.get("doc_type") == "table_schema" for document in documents)
    assert any("Ada" in document.page_content for document in documents)


def test_parquet_table_parses_when_reader_available(tmp_path):
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    path = tmp_path / "metrics.parquet"
    pd.DataFrame({"service": ["api"], "status": ["healthy"]}).to_parquet(path)

    documents = load_file(path, workspace="upload")
    assert documents[0].metadata["source_type"] == "data"
    assert any(document.metadata.get("doc_type") == "table_schema" for document in documents)
    assert any("api" in document.page_content for document in documents)


def test_markdown_and_log_parse_as_text(tmp_path):
    markdown = tmp_path / "notes.markdown"
    markdown.write_text("# Title\nBody line\n", encoding="utf-8")
    log = tmp_path / "service.log"
    log.write_text("2026-01-01 service started\n", encoding="utf-8")

    markdown_documents = load_file(markdown, workspace="upload")
    assert markdown_documents and markdown_documents[0].metadata["source_type"] == "markdown"

    log_documents = load_file(log, workspace="upload")
    assert log_documents and log_documents[0].metadata["source_type"] == "text"
    assert "service started" in log_documents[0].page_content


def test_json_and_programming_files_parse_as_code(tmp_path):
    config = tmp_path / "config.json"
    config.write_text('{"retries": 3}', encoding="utf-8")
    script = tmp_path / "app.py"
    script.write_text("def main():\n    return 1\n", encoding="utf-8")
    notebook = tmp_path / "analysis.ipynb"
    notebook.write_text('{"cells": [], "nbformat": 4}', encoding="utf-8")

    for path in (config, script, notebook):
        documents = load_file(path, workspace="upload")
        assert documents
        assert documents[0].metadata["source_type"] == "code"


def test_rtf_extracts_visible_text_only(tmp_path):
    path = tmp_path / "memo.rtf"
    path.write_bytes(
        rb"{\rtf1\ansi\deff0{\fonttbl{\f0 Arial;}}\f0\fs20 Hello \b world\b0."
        rb"\par Second line\par}"
    )

    documents = load_file(path, workspace="upload")
    text = "\n".join(document.page_content for document in documents)
    assert "Hello" in text
    assert "Second line" in text
    # Style tables must not leak into the extracted text.
    assert "fonttbl" not in text
    assert "Arial" not in text
    assert documents[0].metadata["source_type"] == "document"
