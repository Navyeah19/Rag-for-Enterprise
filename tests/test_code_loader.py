from backend.services import code_loader


def test_load_python_file(tmp_path):
    file = tmp_path / "utils.py"
    file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    doc = code_loader.load_code_file(file, tmp_path)
    assert doc.page_content == "def add(a, b):\n    return a + b\n"
    assert doc.metadata["language"] == "python"
    assert doc.metadata["file_type"] == "code"
    assert doc.metadata["relative_path"] == "utils.py"


def test_load_markdown_file_is_text_type(tmp_path):
    file = tmp_path / "README.md"
    file.write_text("# Title\n\nbody", encoding="utf-8")
    doc = code_loader.load_code_file(file, tmp_path)
    assert doc.metadata["language"] == "markdown"
    assert doc.metadata["file_type"] == "text"


def test_load_code_files_skips_empty_and_binary(tmp_path):
    a = tmp_path / "a.py"
    a.write_text("x = 1\n", encoding="utf-8")
    b = tmp_path / "b.py"
    b.write_text("   \n", encoding="utf-8")
    c = tmp_path / "c.js"
    c.write_bytes(b"\x00\x01\x02")
    docs = code_loader.load_code_files([a, b, c], tmp_path)
    names = [doc.metadata["filename"] for doc in docs]
    assert "a.py" in names
    assert "b.py" not in names
    assert "c.js" not in names


def test_language_table_covers_common_extensions():
    for ext in (
        ".py",
        ".js",
        ".ts",
        ".java",
        ".go",
        ".rs",
        ".cs",
        ".rb",
        ".php",
        ".sql",
        ".json",
        ".yaml",
        ".html",
        ".css",
    ):
        assert ext in code_loader.LANGUAGE_BY_EXTENSION
