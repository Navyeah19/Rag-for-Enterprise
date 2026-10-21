"""Regression tests for multilanguage source code ingestion and dual-mode retrieval."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
import pytest

from backend.config import settings
from backend.services import code_loader, kb_service
from backend.services.cache_service import BM25CorpusCache
from backend.services.chunking import chunk_documents
from backend.services.hybrid_search import HybridSearchService
from backend.services.storage_service import ConversationStore


class MockVectors:
    def __init__(self):
        self.stored: dict[str, dict] = {}
        self.upload_calls: list[int] = []
        self.deleted_ids: list[str] = []
        self.deleted_filters: list[dict] = []
        self.fail_upload: bool = False

    def upload_chunks(self, chunks, namespace=None, replace_namespace=False):
        if self.fail_upload:
            raise RuntimeError("Mock Pinecone upload network failure")
        self.upload_calls.append(len(chunks))
        for chunk in chunks:
            vector = chunk.get("embedding") or []
            assert len(vector) == settings.embedding_dimensions, f"Expected {settings.embedding_dimensions} dims, got {len(vector)}"
            self.stored[str(chunk["id"])] = {
                "namespace": namespace,
                "metadata": chunk.get("metadata", {}),
                "filename": chunk.get("filename"),
                "text": chunk.get("text"),
            }
        return len(chunks)

    def delete_by_ids(self, ids, namespace=None):
        self.deleted_ids.extend(ids)
        for vector_id in ids:
            self.stored.pop(vector_id, None)
        return len(ids)

    def delete_by_filter(self, namespace, metadata_filter):
        self.deleted_filters.append({"namespace": namespace, "filter": metadata_filter})
        return 0

    def count_vectors(self, namespace=None):
        return sum(1 for item in self.stored.values() if item["namespace"] == namespace)


def _mock_embeddings(texts):
    return [[0.05 * (i % 10) for _ in range(settings.embedding_dimensions)] for i in range(len(texts))]


@pytest.fixture
def mock_kb_env(tmp_path, monkeypatch):
    kb_root = tmp_path / "knowledge_base"
    kb_root.mkdir()
    store = ConversationStore(str(tmp_path / "registry.db"))
    vectors = MockVectors()
    search = HybridSearchService(corpus_cache=BM25CorpusCache(path=str(tmp_path / "bm25.json")))

    monkeypatch.setattr(kb_service, "KNOWLEDGE_BASE", kb_root)
    monkeypatch.setattr(kb_service, "storage", store)
    monkeypatch.setattr(kb_service, "hybrid_search_service", search)
    monkeypatch.setattr(kb_service, "upload_chunks", vectors.upload_chunks)
    monkeypatch.setattr(kb_service, "delete_by_ids", vectors.delete_by_ids)
    monkeypatch.setattr(kb_service, "delete_by_filter", vectors.delete_by_filter)
    monkeypatch.setattr(kb_service, "count_vectors", vectors.count_vectors)
    monkeypatch.setattr(kb_service, "generate_embeddings", _mock_embeddings)
    monkeypatch.setattr(kb_service, "_scan_filesystem", lambda: sorted(
        f for f in kb_root.rglob("*") if f.is_file() and kb_service.is_supported(f)
    ))

    return SimpleNamespace(kb=kb_root, store=store, vectors=vectors, search=search)


def test_multilanguage_file_formats_support():
    """Verify minimum supported programming language and config formats."""
    expected = [
        ".py", ".pyw",
        ".c", ".h", ".cc", ".cpp", ".hpp", ".cxx", ".hxx",
        ".java", ".kt", ".kts", ".scala",
        ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
        ".cs", ".go", ".rs", ".php", ".rb", ".swift", ".dart", ".lua", ".r",
        ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd",
        ".sql", ".pl", ".pm", ".ex", ".exs", ".erl", ".hrl", ".clj", ".cljs", ".groovy", ".gradle", ".vue", ".svelte",
        ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".xml", ".properties",
    ]
    for ext in expected:
        assert ext in code_loader.LANGUAGE_BY_EXTENSION, f"Extension {ext} missing from LANGUAGE_BY_EXTENSION"
        assert ext in code_loader.CODE_EXTENSIONS, f"Extension {ext} missing from CODE_EXTENSIONS"

    assert "dockerfile" in code_loader.SPECIAL_FILE_NAMES
    assert "makefile" in code_loader.SPECIAL_FILE_NAMES


def test_extensionless_dockerfile_and_makefile(mock_kb_env):
    """Extensionless Dockerfile and Makefile are supported and indexed."""
    df = mock_kb_env.kb / "Dockerfile"
    df.write_text("FROM python:3.11-slim\nWORKDIR /app\nCOPY . .\nCMD [\"python\", \"app.py\"]\n", encoding="utf-8")
    mf = mock_kb_env.kb / "Makefile"
    mf.write_text("build:\n\tpython -m build\ntest:\n\tpytest\n", encoding="utf-8")

    res_df = kb_service._index_document(df)
    assert res_df["status"] == "indexed"
    assert res_df["chunks"] >= 1

    res_mf = kb_service._index_document(mf)
    assert res_mf["status"] == "indexed"
    assert res_mf["chunks"] >= 1


def test_non_empty_source_files_ingestion(mock_kb_env):
    """Test non-empty files across .py, .c, .cpp, .java, .js, .ts, .go, .rs, .sql."""
    snippets = {
        "calc.py": "def calculate_total(prices):\n    return sum(prices)\n",
        "math_utils.c": "#include <stdio.h>\nint compute_sum(int a, int b) {\n    return a + b;\n}\n",
        "geometry.cpp": "#include <iostream>\nclass Circle {\npublic:\n    double get_area(double r) {\n        return 3.14159 * r * r;\n    }\n};\n",
        "PaymentProcessor.java": "public class PaymentProcessor {\n    public boolean processPayment(double amount) {\n        return amount > 0;\n    }\n}\n",
        "server.js": "const express = require('express');\nfunction startServer(port) {\n    return port || 3000;\n}\n",
        "types.ts": "export interface UserPayload {\n    id: string;\n    name: string;\n}\nexport function formatUser(u: UserPayload): string {\n    return u.name;\n}\n",
        "main.go": "package main\nimport \"fmt\"\nfunc RunWorker(id int) {\n    fmt.Println(id)\n}\n",
        "lib.rs": "pub fn parse_input(raw: &str) -> usize {\n    raw.len()\n}\n",
        "schema.sql": "CREATE TABLE app_users (\n    id SERIAL PRIMARY KEY,\n    email VARCHAR(255) NOT NULL\n);\n",
    }
    for filename, content in snippets.items():
        file = mock_kb_env.kb / filename
        file.write_text(content, encoding="utf-8")
        result = kb_service._index_document(file)
        assert result["status"] == "indexed", f"File {filename} failed indexing: {result}"
        assert result["chunks"] >= 1, f"File {filename} produced no chunks"


def test_empty_and_whitespace_only_source_files(mock_kb_env):
    """Empty files (0 bytes) and whitespace-only files are skipped with distinct reasons."""
    zero_file = mock_kb_env.kb / "empty.py"
    zero_file.write_bytes(b"")

    res_zero = kb_service._index_document(zero_file)
    assert res_zero["status"] == "skipped"
    assert "empty" in res_zero["reason"]

    ws_file = mock_kb_env.kb / "whitespace.py"
    ws_file.write_text("   \n\t  \n", encoding="utf-8")

    res_ws = kb_service._index_document(ws_file)
    assert res_ws["status"] == "skipped"
    assert "whitespace" in res_ws["reason"]


def test_utf8_bom_and_unicode_comments(mock_kb_env):
    """UTF-8 with BOM and Unicode identifiers/comments decode cleanly."""
    bom_file = mock_kb_env.kb / "unicode_bom.py"
    bom_content = "\ufeff# -*- coding: utf-8 -*-\n# こんにちは世界 (Hello World)\ndef salut_monde():\n    return 'Bonjour le monde'\n"
    bom_file.write_text(bom_content, encoding="utf-8-sig")

    res = kb_service._index_document(bom_file)
    assert res["status"] == "indexed"
    assert res["chunks"] >= 1

    records = mock_kb_env.search._cache.get_collection(kb_service.ENTERPRISE_COLLECTION)
    found = any("salut_monde" in r.get("text", "") for r in records)
    assert found, "Decoded text did not contain function name"


def test_binary_file_with_supported_extension_fails_gracefully(mock_kb_env):
    """Binary file renamed to .py is detected and marked failed, not skipped as empty."""
    bin_file = mock_kb_env.kb / "fake.py"
    bin_file.write_bytes(b"\x00\x01\x02\x03\x04\xff\xfe\x00\x00")

    res = kb_service._index_document(bin_file)
    assert res["status"] == "failed"
    assert res["failed_stage"] == "load"
    assert "binary" in res["error"].lower()


def test_missing_file_records_failure_not_empty(mock_kb_env):
    """Attempting to index a non-existent file marks failed at load stage."""
    missing = mock_kb_env.kb / "does_not_exist.py"
    res = kb_service._index_document(missing)
    assert res["status"] == "failed"
    assert res["failed_stage"] == "load"


def test_chunk_boundaries_indentation_and_line_metadata(mock_kb_env):
    """Verify chunk metadata: line numbers, function names, and preserved indentation."""
    code_content = (
        "import os\n"
        "import sys\n\n"
        "def service_handler(event):\n"
        "    # Step 1: validate\n"
        "    if not event:\n"
        "        return None\n"
        "    return event.get('status')\n\n"
        "class ConfigManager:\n"
        "    def load_defaults(self):\n"
        "        return {'port': 8080}\n"
    )
    file = mock_kb_env.kb / "service.py"
    file.write_text(code_content, encoding="utf-8")

    res = kb_service._index_document(file)
    assert res["status"] == "indexed"

    records = mock_kb_env.search._cache.get_collection(kb_service.ENTERPRISE_COLLECTION)
    srv_records = [r for r in records if r.get("filename") == "service.py"]
    assert len(srv_records) >= 2

    # Check function chunk
    fn_chunk = next((r for r in srv_records if r.get("metadata", {}).get("function_name") == "service_handler"), None)
    assert fn_chunk is not None
    assert fn_chunk["metadata"]["line_start"] >= 4
    assert fn_chunk["metadata"]["line_end"] >= 8
    assert "    if not event:" in fn_chunk["text"]

    # Check class chunk
    cls_chunk = next((r for r in srv_records if r.get("metadata", {}).get("class_name") == "ConfigManager"), None)
    assert cls_chunk is not None
    assert cls_chunk["metadata"]["line_start"] >= 10


def test_both_retrieval_modes_return_chunks_from_same_source(mock_kb_env):
    """Both semantic and BM25 paths index the same source-code chunks and identifiers."""
    # Add background documents so BM25 inverse document frequency is positive for specific terms
    bg_file = mock_kb_env.kb / "general_docs.txt"
    bg_file.write_text("General overview of the platform architecture and deployment guides.\n", encoding="utf-8")
    kb_service._index_document(bg_file)

    py_file = mock_kb_env.kb / "payment_gateway.py"
    py_file.write_text(
        "class PaymentGateway:\n"
        "    def process_transaction(self, tx_id, amount):\n"
        "        print('Authorizing transaction', tx_id)\n"
        "        return True\n",
        encoding="utf-8",
    )
    res = kb_service._index_document(py_file)
    assert res["status"] == "indexed"

    # 1. BM25 search
    bm25_results = mock_kb_env.search._keyword_search("process_transaction", kb_service.ENTERPRISE_COLLECTION, None)
    assert len(bm25_results) > 0
    assert any("process_transaction" in r.text for r in bm25_results)

    # 2. Vector search (mocked Pinecone records)
    assert len(mock_kb_env.vectors.stored) >= 1
    stored_chunks = [c for c in mock_kb_env.vectors.stored.values() if c["filename"] == "payment_gateway.py"]
    assert len(stored_chunks) >= 1
    assert any("process_transaction" in c["text"] for c in stored_chunks)


def test_replacement_and_deletion_synchronize_both_stores(mock_kb_env):
    """Document replacement and removal cleanly update both vector and BM25 stores."""
    code_v1 = b"def old_function():\n    return 1\n"
    res1 = kb_service.add_document("module_v1.py", code_v1)
    assert res1["status"] == "indexed"
    assert len(mock_kb_env.vectors.stored) == 1
    assert len(mock_kb_env.search._cache.get_collection(kb_service.ENTERPRISE_COLLECTION)) == 1

    # Replace with new content
    new_bytes = b"def new_function():\n    return 2\n"
    res2 = kb_service.replace_document("module_v1.py", new_bytes)
    assert res2["status"] == "indexed"
    assert len(mock_kb_env.vectors.stored) == 1
    records = mock_kb_env.search._cache.get_collection(kb_service.ENTERPRISE_COLLECTION)
    assert len(records) == 1
    assert "new_function" in records[0]["text"]
    assert "old_function" not in records[0]["text"]

    # Remove document
    res3 = kb_service.remove_document("module_v1.py")
    assert res3["status"] == "removed"
    assert len(mock_kb_env.vectors.stored) == 0
    assert len(mock_kb_env.search._cache.get_collection(kb_service.ENTERPRISE_COLLECTION)) == 0


def test_partial_failure_reporting(mock_kb_env):
    """If vector upload fails, document is marked failed and not claimed indexed."""
    file = mock_kb_env.kb / "will_fail.py"
    file.write_text("def should_fail():\n    pass\n", encoding="utf-8")

    mock_kb_env.vectors.fail_upload = True
    res = kb_service._index_document(file)

    assert res["status"] == "failed"
    assert res["failed_stage"] == "vector_write"
    doc_in_db = mock_kb_env.store.get_kb_document("will_fail.py")
    assert doc_in_db["status"] == "failed"
    assert doc_in_db["failed_stage"] == "vector_write"
