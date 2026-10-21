import zipfile

import pytest

from backend.services.chunking import chunk_documents
from backend.services.zip_loader import load_zip_archive


def _write_zip(path, members):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in members:
            archive.writestr(name, content)
    return path


def test_nested_zip_extracts_supported_code_and_document_text(tmp_path):
    archive = _write_zip(
        tmp_path / "project.zip",
        [
            ("src/auth.py", "import secrets\n\nclass AuthService:\n    def authenticate_user(self, username):\n        return username == 'admin'\n"),
            ("frontend/client.ts", "export function login(user: string) { return user; }\n"),
            ("README.md", "# Example project\nThis project authenticates users.\n"),
            ("node_modules/ignored.js", "function bad() {}"),
            (".env", "API_KEY=secret-value"),
            ("bin/app.exe", "not source"),
        ],
    )

    documents = load_zip_archive(archive, workspace="workspace-a")
    paths = {doc.metadata["original_path"] for doc in documents}
    assert paths == {"src/auth.py", "frontend/client.ts", "README.md"}
    auth = next(doc for doc in documents if doc.metadata["original_path"] == "src/auth.py")
    assert auth.metadata["workspace_id"] == "workspace-a"
    assert auth.metadata["source_archive"] == "project.zip"
    assert auth.metadata["code_file"] is True
    assert auth.metadata["language"] == "python"
    assert "secret-value" not in "\n".join(doc.page_content for doc in documents)


def test_python_code_chunks_keep_class_function_and_line_metadata(tmp_path):
    source = tmp_path / "auth.py"
    source.write_text(
        "import secrets\n\nclass AuthService:\n    def authenticate_user(self, username):\n        return username == 'admin'\n\n    def create_token(self, username):\n        return secrets.token_hex(4)\n",
        encoding="utf-8",
    )
    from backend.services.ingestion_service import load_file

    chunks = chunk_documents(load_file(source, base_dir=tmp_path, workspace="workspace-a"))
    by_name = {chunk["metadata"].get("function_name"): chunk for chunk in chunks}
    assert {"authenticate_user", "create_token"}.issubset(by_name)
    auth = by_name["authenticate_user"]
    assert auth["metadata"]["class_name"] == "AuthService"
    assert auth["metadata"]["line_start"] == 4
    # A chunk holds the lines it cites and nothing else: the method is its own
    # text, and the module's imports sit in the header chunk that names line 1.
    assert auth["text"] == "def authenticate_user(self, username):\n        return username == 'admin'"
    assert "create_token" not in auth["text"]
    header = next(chunk for chunk in chunks if chunk["metadata"].get("code_section") == "module")
    assert header["metadata"]["line_start"] == 1
    assert "import secrets" in header["text"]


@pytest.mark.parametrize("name", ["../escape.py", "/absolute.py", "C:/outside.py", "src/../../outside.py"])
def test_zip_rejects_unsafe_member_paths(tmp_path, name):
    archive = _write_zip(tmp_path / "unsafe.zip", [(name, "print('unsafe')")])
    with pytest.raises(ValueError, match="unsafe"):
        load_zip_archive(archive)


def test_zip_rejects_symbolic_links(tmp_path):
    archive_path = tmp_path / "symlink.zip"
    info = zipfile.ZipInfo("src/link.py")
    info.create_system = 3
    info.external_attr = (0o120777 << 16)
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(info, "../../outside.py")
    with pytest.raises(ValueError, match="symbolic link"):
        load_zip_archive(archive_path)
