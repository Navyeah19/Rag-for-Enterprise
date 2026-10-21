"""End-to-end coverage for ZIP and source-code ingestion in the upload workspace.

Every test runs against temporary directories, an isolated BM25 corpus, an
in-memory vector store and a temporary conversation database. Nothing here
reads from or writes to the production Pinecone index, BM25 cache file or
application database.
"""

import hashlib
import io
import json
import zipfile
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.config import settings
from backend.routers import workspace_router
from backend.services import upload_workspace_service as uws
from backend.services import zip_loader
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.retrieval_models import RetrievedChunk
from backend.services.security_service import get_current_user
from backend.services.storage_service import ConversationStore
from backend.services.zip_loader import ZipLimits

AUTH_PY = (
    "import secrets\n"
    "\n"
    "class AuthService:\n"
    "    def validate_input(self, raw):\n"
    "        if not raw:\n"
    "            raise ValueError('empty input')\n"
    "        return raw.strip()\n"
    "\n"
    "    def authenticate_user(self, username, password):\n"
    "        return username == 'admin' and secrets.compare_digest(password, 'hunter2')\n"
)
API_PY = (
    "from flask import Flask, request\n"
    "\n"
    "from auth import AuthService\n"
    "\n"
    "app = Flask(__name__)\n"
    "service = AuthService()\n"
    "\n"
    "@app.route('/login', methods=['POST'])\n"
    "def login():\n"
    "    payload = service.validate_input(request.get_json())\n"
    "    return {'ok': service.authenticate_user(payload['user'], payload['password'])}\n"
)
MAIN_PY = (
    "import api\n"
    "\n"
    "def main():\n"
    "    api.app.run(host='0.0.0.0')\n"
    "\n"
    "if __name__ == '__main__':\n"
    "    main()\n"
)
CLIENT_TS = (
    "export interface LoginPayload { user: string; password: string }\n"
    "\n"
    "export function buildLoginPayload(user: string, password: string): LoginPayload {\n"
    "  return { user, password };\n"
    "}\n"
)
README_MD = (
    "# Acme auth service\n"
    "\n"
    "main.py starts the API, api.py exposes the login endpoint and auth.py validates\n"
    "input and authenticates users. Dependencies are Flask and the standard library.\n"
)
REQUIREMENTS_TXT = "flask==3.0.0\npytest==8.0.0\n"

SAMPLE_PROJECT = [
    ("src/auth.py", AUTH_PY),
    ("src/api.py", API_PY),
    ("main.py", MAIN_PY),
    ("frontend/client.ts", CLIENT_TS),
    ("README.md", README_MD),
    ("requirements.txt", REQUIREMENTS_TXT),
    ("node_modules/vendored/index.js", "export const vendored = 1;\n"),
    (".env", "API_KEY=do-not-index-me\n"),
    ("secrets/id_ed25519", "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n"),
    ("dist/bundle.pyc", "\x00\x01 compiled"),
    ("assets/diagram.drawio", "<mxfile/>"),
    ("bin/tool.exe", "MZ executable"),
]


def _archive_bytes(members, *, compression=zipfile.ZIP_DEFLATED, name="acme-project.zip"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        for member_name, content in members:
            archive.writestr(member_name, content)
    return buffer.getvalue()


def _flag_member_encrypted(archive: bytes, member_name: str) -> bytes:
    """Set the encryption flag on one member of a finished archive.

    ``zipfile`` clears the flag it is handed because it never encrypts, so the
    header bits have to be patched into the completed bytes for the loader's
    encrypted-member guard to be exercised.
    """
    name = member_name.encode("utf-8")
    data = bytearray(archive)
    patched = 0
    for signature, flag_offset, name_offset in ((b"PK\x03\x04", 6, 30), (b"PK\x01\x02", 8, 46)):
        cursor = 0
        while True:
            start = data.find(signature, cursor)
            if start < 0:
                break
            if bytes(data[start + name_offset:start + name_offset + len(name)]) == name:
                data[start + flag_offset] |= 0x1
                patched += 1
            cursor = start + len(signature)
    assert patched == 2
    return bytes(data)


class FakeVectorStore:
    """In-memory stand-in for the Pinecone namespace API used by uploads."""

    def __init__(self):
        self.namespaces: dict[str, dict[str, dict]] = {}

    def upload_chunks(self, chunks, namespace=None, replace_namespace=False):
        if replace_namespace and namespace:
            self.namespaces.pop(namespace, None)
        bucket = self.namespaces.setdefault(namespace or "", {})
        for chunk in chunks:
            metadata = dict(chunk.get("metadata") or {})
            # Mirrors pinecone_service.upload_chunks: text and identity fields
            # travel as vector metadata, which retrieval reads back.
            metadata.update({
                "filename": chunk.get("filename", "Unknown"),
                "path": chunk.get("path", chunk.get("filename", "Unknown")),
                "text": chunk.get("text", ""),
                "id": chunk["id"],
            })
            bucket[chunk["id"]] = {
                "id": chunk["id"],
                "values": chunk.get("embedding"),
                "metadata": metadata,
            }
        return len(chunks)

    def delete_by_filter(self, namespace, metadata_filter):
        bucket = self.namespaces.get(namespace or "", {})
        doomed = [
            vector_id
            for vector_id, record in bucket.items()
            if all(record["metadata"].get(key) == value for key, value in (metadata_filter or {}).items())
        ]
        for vector_id in doomed:
            bucket.pop(vector_id, None)
        return len(doomed)

    def records(self, namespace):
        return list(self.namespaces.get(namespace or "", {}).values())


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Isolated upload workspace: temp DB, temp uploads, temp BM25, fake vectors."""
    store = ConversationStore(str(tmp_path / "uploads-test.db"))
    vectors = FakeVectorStore()
    search = HybridSearchService(corpus_cache=BM25CorpusCache(path=str(tmp_path / "bm25-cache.json")))
    uploads_root = tmp_path / "uploads"
    uploads_root.mkdir()
    conversation = store.create_conversation("upload", "Code chat", user_id="test-user")
    collection_id = f"{settings.upload_namespace_prefix}{conversation['id']}"

    monkeypatch.setattr(uws, "storage", store)
    monkeypatch.setattr(uws, "UPLOADS_ROOT", uploads_root)
    monkeypatch.setattr(uws, "hybrid_search_service", search)
    monkeypatch.setattr(uws, "upload_chunks", vectors.upload_chunks)
    monkeypatch.setattr(uws, "delete_by_filter", vectors.delete_by_filter)
    monkeypatch.setattr(
        uws, "generate_embeddings", lambda texts: [[float(index % 7) / 7] * settings.embedding_dimensions for index in range(len(texts))]
    )
    monkeypatch.setattr(workspace_router, "storage", store)
    monkeypatch.setattr(workspace_router, "UPLOADS_ROOT", uploads_root)

    def fake_semantic(query, metadata_filter, namespace, collection, query_embedding=None):
        tokens = {token for token in query.lower().split() if len(token) > 3}
        scored = []
        for record in vectors.records(namespace or collection):
            metadata = dict(record["metadata"])
            text = metadata.get("text", "")
            if not text:
                continue
            chunk = RetrievedChunk(
                id=str(metadata.get("id", record["id"])),
                text=text,
                filename=metadata.get("filename", "Unknown"),
                path=metadata.get("path", metadata.get("filename", "Unknown")),
                metadata={k: v for k, v in metadata.items() if k not in {"id", "text", "filename", "path"}},
            )
            if not search._matches_filters(chunk, metadata_filter):
                continue
            overlap = sum(1 for token in tokens if token in text.lower())
            if overlap <= 0:
                continue
            scored.append((overlap / len(tokens), chunk))
        scored.sort(key=lambda item: (-item[0], item[1].id))
        results = []
        for rank, (score, chunk) in enumerate(scored[: settings.semantic_top_k], start=1):
            chunk.semantic_rank = rank
            chunk.semantic_score = score
            results.append(chunk)
        return results

    monkeypatch.setattr(search, "_semantic_search", fake_semantic)

    client = TestClient(app)
    app.dependency_overrides[get_current_user] = lambda: {"id": "test-user", "role": "admin", "sub": "test-user"}
    try:
        yield SimpleNamespace(
            store=store,
            vectors=vectors,
            search=search,
            uploads_root=uploads_root,
            conversation=conversation,
            conversation_id=conversation["id"],
            collection_id=collection_id,
            client=client,
            tmp_path=tmp_path,
        )
    finally:
        app.dependency_overrides.clear()


def _post_file(env, filename, content):
    body = content.encode("utf-8") if isinstance(content, str) else content
    return env.client.post(
        f"/workspace/conversations/{env.conversation_id}/files",
        files={"file": (filename, io.BytesIO(body), "application/octet-stream")},
    )


def _lexical_paths(env):
    return {
        record["metadata"].get("original_path") or record["path"]
        for record in env.search._cache.get_collection(env.collection_id)
    }


def _lexical_upload_files(env):
    return {
        record["metadata"].get("upload_filename")
        for record in env.search._cache.get_collection(env.collection_id)
    }


def test_zip_upload_endpoint_indexes_members_and_reports_counts(env):
    response = _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "indexed"
    report = body["ingestion_report"]
    assert report["archive_name"] == "acme-project.zip"
    assert report["discovered"] == len(SAMPLE_PROJECT)
    assert report["indexed"] == 6
    assert report["excluded"] == 5
    assert report["failed"] == 0
    assert report["project_name"] == "acme-project"
    assert {"python", "typescript"}.issubset(set(report["languages"]))
    assert "12 archive members: 6 indexed, 1 skipped, 5 excluded, 0 failed" in body["message"]

    # Nothing silently vanished: every member is accounted for exactly once.
    statuses = [entry["status"] for entry in report["entries"]]
    assert len(statuses) == report["discovered"]
    assert sorted(statuses.count(name) for name in set(statuses))
    excluded = {entry["path"] for entry in report["entries"] if entry["status"] == "excluded"}
    assert {"node_modules/vendored/index.js", ".env", "secrets/id_ed25519", "dist/bundle.pyc", "bin/tool.exe"} == excluded
    assert {entry["path"] for entry in report["entries"] if entry["status"] == "skipped"} == {"assets/diagram.drawio"}


def test_zip_chunks_carry_full_upload_identity_in_vector_and_keyword_indexes(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))
    upload = env.store.list_conversation_files(env.conversation_id)[0]
    project_id = hashlib.sha256(b"project|acme-project").hexdigest()[:16]

    records = [
        *[record["metadata"] for record in env.vectors.records(env.collection_id)],
        *[record["metadata"] for record in env.search._cache.get_collection(env.collection_id)],
    ]
    assert records
    for metadata in records:
        assert metadata["conversation_id"] == env.conversation_id
        assert metadata["upload_id"] == upload["id"]
        assert metadata["upload_filename"] == "acme-project.zip"
        assert metadata["archive_name"] == "acme-project.zip"
        assert metadata["project_id"] == project_id
        assert metadata["project_name"] == "acme-project"
    # The container itself is never indexed as a document.
    assert not any(str(metadata.get("filename", "")).endswith(".zip") for metadata in records)


def test_zip_preserves_nested_paths_and_code_line_numbers(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))

    records = env.search._cache.get_collection(env.collection_id)
    by_path = {}
    for record in records:
        by_path.setdefault(record["metadata"].get("original_path"), []).append(record)

    assert {"src/auth.py", "src/api.py", "main.py", "frontend/client.ts", "README.md", "requirements.txt"} <= set(by_path)
    auth = by_path["src/auth.py"][0]
    assert auth["metadata"]["language"] == "python"
    assert auth["metadata"]["source_type"] == "code"
    assert auth["metadata"]["code_file"] is True
    assert isinstance(auth["metadata"]["line_start"], int)
    assert isinstance(auth["metadata"]["line_end"], int)
    assert auth["metadata"]["line_start"] >= 1
    assert auth["metadata"]["start_line"] == auth["metadata"]["line_start"]
    assert auth["metadata"]["end_line"] == auth["metadata"]["line_end"]
    assert auth["metadata"]["chunk_index"] == 0
    assert len(auth["metadata"]["content_hash"]) == 64
    assert auth["metadata"]["relative_path"] == "src/auth.py"
    assert auth["metadata"]["folder_path"] == "src"
    readme = by_path["README.md"][0]
    assert readme["metadata"]["source_type"] == "markdown"
    assert readme["metadata"]["code_file"] is False


def test_stored_vectors_use_the_configured_embedding_dimensions(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))
    records = env.vectors.records(env.collection_id)
    assert records
    for record in records:
        assert len(record["values"]) == settings.embedding_dimensions == 384
        assert record["metadata"]["text"]


def test_secret_binary_and_dependency_files_are_not_retrievable(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))

    paths = _lexical_paths(env)
    metadata_blobs = json.dumps([record["metadata"] for record in env.vectors.records(env.collection_id)])
    for forbidden in ("node_modules/vendored/index.js", ".env", "secrets/id_ed25519", "dist/bundle.pyc", "bin/tool.exe"):
        assert forbidden not in paths
        assert forbidden.split("/")[-1] not in metadata_blobs
    assert "do-not-index-me" not in metadata_blobs
    assert "do-not-index-me" not in json.dumps([record["metadata"].get("text", "") for record in env.search._cache.get_collection(env.collection_id)])


def test_corrupted_archive_is_rejected_and_nothing_is_indexed(env):
    response = _post_file(env, "broken.zip", b"this is definitely not a zip file")

    assert response.status_code == 400
    assert "corrupted" in response.json()["detail"]
    assert env.vectors.records(env.collection_id) == []
    assert env.search._cache.get_collection(env.collection_id) == []
    assert env.store.list_conversation_files(env.conversation_id) == []
    assert not (env.uploads_root / env.conversation_id / "broken.zip").exists()


def test_traversal_archive_is_rejected(env):
    payload = _archive_bytes([("../outside.py", "print('outside')")])
    response = _post_file(env, "unsafe.zip", payload)

    assert response.status_code == 400
    assert "unsafe" in response.json()["detail"]
    assert env.store.list_conversation_files(env.conversation_id) == []


def test_encrypted_archive_is_rejected(env):
    response = _post_file(
        env,
        "encrypted.zip",
        _flag_member_encrypted(_archive_bytes([("src/auth.py", AUTH_PY)]), "src/auth.py"),
    )

    assert response.status_code == 400
    assert "encrypted" in response.json()["detail"]
    assert env.vectors.records(env.collection_id) == []


@pytest.mark.parametrize(
    "limits, member, expected",
    [
        (dict(max_files=3), SAMPLE_PROJECT, "maximum file count"),
        (dict(extracted_bytes=64), SAMPLE_PROJECT, "maximum extracted size"),
        (dict(archive_bytes=32), SAMPLE_PROJECT, "maximum archive size"),
        (dict(max_compression_ratio=1.0), [("repeat.py", "x = '" + "a" * 20000 + "'\n")], "compression ratio"),
        (dict(file_bytes=32), [("small.py", "print(1)\n"), ("big.py", "x = '" + "y" * 5000 + "'\n")], None),
    ],
)
def test_zip_bomb_and_size_limits_are_enforced(env, monkeypatch, limits, member, expected):
    defaults = {
        "archive_bytes": 128 * 1024 * 1024,
        "extracted_bytes": 512 * 1024 * 1024,
        "file_bytes": 32 * 1024 * 1024,
        "max_files": 5000,
        "max_depth": 24,
        "max_compression_ratio": 1000.0,
        "copy_block_bytes": 1024 * 1024,
    }
    defaults.update(limits)
    monkeypatch.setattr(zip_loader, "_limits", lambda: ZipLimits(**defaults))

    response = _post_file(env, "bounded.zip", _archive_bytes(member))

    if expected is None:
        # Oversized members are skipped and reported, the archive still indexes.
        assert response.status_code == 200, response.text
        report = response.json()["ingestion_report"]
        assert report["indexed"] == 1
        assert report["excluded"] == 1
        oversized = next(entry for entry in report["entries"] if entry["status"] == "excluded")
        assert oversized["path"] == "big.py"
        assert "size limit" in oversized["reason"]
        assert "small.py" in _lexical_paths(env)
        assert "big.py" not in _lexical_paths(env)
    else:
        assert response.status_code == 400
        assert expected in response.json()["detail"]
        assert env.vectors.records(env.collection_id) == []
        assert env.store.list_conversation_files(env.conversation_id) == []


def test_report_entries_are_capped_and_flagged(env, monkeypatch):
    defaults = dict(
        archive_bytes=128 * 1024 * 1024, extracted_bytes=512 * 1024 * 1024, file_bytes=32 * 1024 * 1024,
        max_files=5000, max_depth=24, max_compression_ratio=1000.0, copy_block_bytes=1024 * 1024,
    )
    monkeypatch.setattr(zip_loader, "_limits", lambda: ZipLimits(**defaults))
    members = [(f"pkg/module_{index}.py", f"def fn_{index}():\n    return {index}\n") for index in range(205)]
    response = _post_file(env, "many.zip", _archive_bytes(members))

    report = response.json()["ingestion_report"]
    assert report["discovered"] == 205
    assert report["indexed"] == 205
    assert len(report["entries"]) == report["entries_limit"]
    assert report["entries_truncated"] is True


def test_second_upload_does_not_evict_the_first_from_keyword_search(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))
    _post_file(env, "extra.py", "def standalone_helper(value):\n    return value * 2\n")

    uploads = _lexical_upload_files(env)
    assert uploads == {"acme-project.zip", "extra.py"}
    paths = _lexical_paths(env)
    assert "src/auth.py" in paths
    assert "extra.py" in paths
    assert len(env.store.list_conversation_files(env.conversation_id)) == 2


def test_duplicate_content_is_rejected_without_reindexing(env):
    payload = _archive_bytes(SAMPLE_PROJECT)
    _post_file(env, "acme-project.zip", payload)
    chunks_before = len(env.search._cache.get_collection(env.collection_id))

    response = _post_file(env, "acme-project-copy.zip", payload)

    assert response.status_code == 200
    assert response.json()["status"] == "duplicate"
    assert len(env.store.list_conversation_files(env.conversation_id)) == 1
    assert len(env.search._cache.get_collection(env.collection_id)) == chunks_before


def test_reupload_with_changed_content_replaces_only_that_upload(env):
    _post_file(env, "notes.md", "# Release plan\nThe freeze happens on Monday.\n")
    _post_file(env, "helper.py", "def keep_me():\n    return 'still searchable'\n")
    assert "notes.md" in _lexical_paths(env)

    response = _post_file(env, "notes.md", "# Release plan\nThe freeze happens on Thursday instead.\n")

    assert response.status_code == 200
    texts = " ".join(
        record["metadata"].get("text", "") for record in env.search._cache.get_collection(env.collection_id)
    )
    assert "Monday" not in texts
    assert "Thursday" in texts
    assert "still searchable" in texts
    assert "helper.py" in _lexical_paths(env)
    assert len(env.store.list_conversation_files(env.conversation_id)) == 2


def test_deleting_a_file_removes_it_from_vector_and_keyword_indexes(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))
    _post_file(env, "helper.py", "def keep_me():\n    return 'still searchable'\n")

    response = env.client.delete(f"/workspace/conversations/{env.conversation_id}/files/acme-project.zip")

    assert response.status_code == 200
    assert "src/auth.py" not in _lexical_paths(env)
    assert _lexical_upload_files(env) == {"helper.py"}
    assert all(record["metadata"].get("upload_filename") != "acme-project.zip" for record in env.vectors.records(env.collection_id))
    assert "still searchable" in " ".join(r["metadata"].get("text", "") for r in env.search._cache.get_collection(env.collection_id))


def test_same_named_member_in_two_archives_is_not_cross_deleted(env):
    first = _archive_bytes([("src/app.py", "def handle():\n    return 'first project'\n")], name="alpha.zip")
    second = _archive_bytes([("src/app.py", "def handle():\n    return 'second project'\n")], name="beta.zip")
    _post_file(env, "alpha.zip", first)
    _post_file(env, "beta.zip", second)

    env.client.delete(f"/workspace/conversations/{env.conversation_id}/files/alpha.zip")

    texts = " ".join(r["metadata"].get("text", "") for r in env.search._cache.get_collection(env.collection_id))
    assert "second project" in texts
    assert "first project" not in texts
    assert _lexical_upload_files(env) == {"beta.zip"}
    vector_uploads = {r["metadata"]["upload_filename"] for r in env.vectors.records(env.collection_id)}
    assert vector_uploads == {"beta.zip"}


def test_reindex_endpoint_rewrites_only_that_upload(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))
    _post_file(env, "helper.py", "def keep_me():\n    return 'still searchable'\n")

    response = env.client.post(
        f"/workspace/conversations/{env.conversation_id}/files/acme-project.zip/reindex"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "indexed"
    assert body["ingestion_report"]["indexed"] == 6
    assert "still searchable" in " ".join(r["metadata"].get("text", "") for r in env.search._cache.get_collection(env.collection_id))
    assert _lexical_upload_files(env) == {"acme-project.zip", "helper.py"}


def test_cleanup_conversation_removes_vectors_keyword_corpus_and_files(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))
    _post_file(env, "keep.zip", _archive_bytes([("keep.py", "def keep():\n    return 1\n")]))

    uws.cleanup_conversation(env.conversation_id)

    assert env.vectors.records(env.collection_id) == []
    assert env.search._cache.get_collection(env.collection_id) == []
    assert env.store.list_conversation_files(env.conversation_id) == []
    assert not (env.uploads_root / env.conversation_id).exists()


def test_exact_filename_mention_scopes_search_to_that_upload(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))
    _post_file(env, "helper.py", "def standalone_helper():\n    return 2\n")

    assert env.search._upload_scoped_filter("what does auth.py do", env.collection_id) == {"upload_filename": "acme-project.zip"}
    assert env.search._upload_scoped_filter("what does helper.py do", env.collection_id) == {"upload_filename": "helper.py"}
    assert env.search._upload_scoped_filter("what does auth.py and helper.py do", env.collection_id) is None
    assert env.search._upload_scoped_filter("explain the typescript client", env.collection_id) == {"language": "typescript"}
    assert env.search._upload_scoped_filter("describe this project overall", env.collection_id) is None


def test_hybrid_code_retrieval_returns_function_with_path_and_lines(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))

    result = env.search.retrieve("What does validate_input do in auth.py?", collection_id=env.collection_id, semantic_namespace=env.collection_id)

    assert result.chunks
    detail = result.citation_details[0]
    assert detail["filename"] == "auth.py"
    assert detail["location"].startswith("Lines ")
    assert detail["path"]
    assert any("validate_input" in chunk.text for chunk in result.chunks)


def test_architecture_question_spans_multiple_project_files(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))

    result = env.search.retrieve("Describe the overall architecture of this project", collection_id=env.collection_id, semantic_namespace=env.collection_id)

    files = {chunk.metadata.get("original_path") for chunk in result.chunks}
    assert len({f for f in files if f}) >= 2
    assert len(result.citations) >= 2


def test_cross_file_question_reaches_both_definitions(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))

    result = env.search.retrieve("Where is the login endpoint and which file authenticates the user?", collection_id=env.collection_id, semantic_namespace=env.collection_id)

    paths = {chunk.metadata.get("original_path") for chunk in result.chunks}
    assert {"src/api.py", "src/auth.py"} <= {p for p in paths if p}


def test_plain_source_upload_still_indexes_and_is_searchable(env):
    response = _post_file(env, "calculator.py", "def add(left, right):\n    return left + right\n")

    assert response.status_code == 200
    assert response.json()["status"] == "indexed"
    assert response.json()["ingestion_report"] is None
    result = env.search.retrieve("How does add work?", collection_id=env.collection_id, semantic_namespace=env.collection_id)
    assert result.chunks
    assert result.citation_details[0]["filename"] == "calculator.py"


def test_non_code_document_formats_ingest_through_the_same_endpoint(env):
    _post_file(env, "notes.md", "# Quarterly review\nRevenue grew while headcount stayed flat.\n")
    _post_file(env, "roster.csv", "name,role\nAda,engineer\nGrace,admiral\n")
    _post_file(env, "mixed.zip", _archive_bytes([
        ("docs/spec.md", "# Specification\nThe importer rejects malformed rows.\n"),
        ("src/loader.py", "def load_rows(rows):\n    return [row for row in rows if row]\n"),
    ]))

    paths = _lexical_paths(env)
    assert {"notes.md", "roster.csv", "docs/spec.md", "src/loader.py"} <= paths
    metadata = json.dumps([r["metadata"] for r in env.search._cache.get_collection(env.collection_id)])
    assert "rejected malformed rows" in metadata
    assert '"source_type": "code"' in metadata


def test_unsupported_and_secret_uploads_are_refused(env):
    assert _post_file(env, "archive.tar.gz", b"not supported").status_code == 400
    secret = _post_file(env, ".env", "API_KEY=never-index-this\n")
    assert secret.status_code == 400
    assert "Credential" in secret.json()["detail"] or "secret" in secret.json()["detail"].lower()
    assert env.store.list_conversation_files(env.conversation_id) == []


def test_files_listing_exposes_ingestion_report_for_the_ui(env):
    _post_file(env, "acme-project.zip", _archive_bytes(SAMPLE_PROJECT))

    response = env.client.get(f"/workspace/conversations/{env.conversation_id}/files")

    files = response.json()["files"]
    assert len(files) == 1
    assert files[0]["status"] == "indexed"
    report = files[0]["metadata"]["ingestion_report"]
    assert report["indexed"] == 6
    assert report["languages"]
