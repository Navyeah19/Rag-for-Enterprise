import time
import uuid
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.config import settings
from backend.services import connector_service
from backend.services.pinecone_service import upload_chunks
from backend.services.security_service import create_access_token
from backend.services.storage_service import storage

RUN_SUFFIX = uuid.uuid4().hex[:8]


@pytest.fixture(autouse=True)
def allow_tmp_connector_root(tmp_path, monkeypatch):
    patched = replace(settings, connector_allowed_roots=[str(tmp_path)])
    monkeypatch.setattr(connector_service, "settings", patched)


def test_scan_folder_filters_extensions_and_excluded(tmp_path):
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "b.py").write_text("x = 1", encoding="utf-8")
    (tmp_path / "skip.xyz").write_text("nope", encoding="utf-8")

    excluded = tmp_path / "node_modules"
    excluded.mkdir()
    (excluded / "dep.js").write_text("y = 2", encoding="utf-8")

    hidden = tmp_path / ".git"
    hidden.mkdir()
    (hidden / "config").write_text("z = 3", encoding="utf-8")

    names = [file.name for file in connector_service._scan_folder(tmp_path)]
    assert "a.txt" in names
    assert "b.py" in names
    assert "skip.xyz" not in names
    assert "dep.js" not in names
    assert "config" not in names


def test_collect_local_folder(tmp_path):
    (tmp_path / "doc.md").write_text("# doc", encoding="utf-8")
    files, base = connector_service.collect_source_files(
        "c1", "local_folder", {"path": str(tmp_path)}
    )
    assert base == tmp_path.resolve()
    assert any(file.name == "doc.md" for file in files)


def test_collect_local_folder_missing_raises(tmp_path):
    with pytest.raises(ValueError):
        connector_service.collect_source_files(
            "c1", "local_folder", {"path": str(tmp_path / "missing")}
        )


def test_collect_unsupported_type_raises(tmp_path):
    with pytest.raises(ValueError):
        connector_service.collect_source_files("c1", "sftp", {"path": str(tmp_path)})


def test_workspace_collection_naming():
    assert connector_service._workspace_collection("enterprise") == (
        f"{settings.connector_namespace_prefix}enterprise"
    )


def test_connector_synchronous_run_success(tmp_path, monkeypatch):
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "guide.md").write_text("# Engineering Guide\nThis is a test guide.", encoding="utf-8")
    (folder / "notes.txt").write_text("Important engineering notes.", encoding="utf-8")

    monkeypatch.setattr("backend.services.connector_service.upload_chunks", lambda *args, **kwargs: len(args[0]))
    monkeypatch.setattr(
        "backend.services.connector_service.generate_embeddings",
        lambda texts: [[0.1] * 384 for _ in texts],
    )

    connector = storage.create_connector(
        name=f"test-sync-{RUN_SUFFIX}",
        connector_type="local_folder",
        config={"path": str(folder)},
        workspace="enterprise",
    )

    result = connector_service.run_connector(connector["id"], background=False)
    assert result["status"] == "success"
    assert result["files_indexed"] == 2
    assert result["chunks_indexed"] >= 2

    stored = storage.get_connector(connector["id"])
    assert stored["status"] == "success"
    assert stored["file_count"] == 2
    assert stored["chunk_count"] == result["chunks_indexed"]
    assert stored["processed_chunks"] == result["chunks_indexed"]
    assert stored["total_chunks"] == result["chunks_indexed"]
    assert stored["error"] is None
    assert stored["current_step"] == "completed"


def test_connector_background_job_lifecycle(tmp_path, monkeypatch):
    folder = tmp_path / "bg_docs"
    folder.mkdir()
    (folder / "doc1.txt").write_text("Hello from background task doc 1.", encoding="utf-8")
    (folder / "doc2.txt").write_text("Hello from background task doc 2.", encoding="utf-8")

    monkeypatch.setattr("backend.services.connector_service.upload_chunks", lambda *args, **kwargs: len(args[0]))
    monkeypatch.setattr(
        "backend.services.connector_service.generate_embeddings",
        lambda texts: [[0.05] * 384 for _ in texts],
    )

    connector = storage.create_connector(
        name=f"test-bg-{RUN_SUFFIX}",
        connector_type="local_folder",
        config={"path": str(folder)},
        workspace="enterprise",
    )

    start_result = connector_service.start_connector_job(connector["id"], background=True)
    assert start_result["status"] == "started"
    assert start_result["connector_id"] == connector["id"]

    finished = connector_service.job_manager.wait_for_job(connector["id"], timeout=5.0)
    assert finished

    stored = storage.get_connector(connector["id"])
    assert stored["status"] == "success"
    assert stored["file_count"] == 2
    assert stored["chunk_count"] >= 2
    assert stored["error"] is None


def test_duplicate_run_prevents_concurrent_jobs(tmp_path, monkeypatch):
    folder = tmp_path / "slow_docs"
    folder.mkdir()
    (folder / "slow.txt").write_text("Slow text for concurrency test.", encoding="utf-8")

    def slow_embeddings(texts):
        time.sleep(0.3)
        return [[0.2] * 384 for _ in texts]

    monkeypatch.setattr("backend.services.connector_service.upload_chunks", lambda *args, **kwargs: len(args[0]))
    monkeypatch.setattr("backend.services.connector_service.generate_embeddings", slow_embeddings)

    connector = storage.create_connector(
        name=f"test-concurrent-{RUN_SUFFIX}",
        connector_type="local_folder",
        config={"path": str(folder)},
        workspace="enterprise",
    )

    res1 = connector_service.start_connector_job(connector["id"], background=True)
    assert res1["status"] == "started"

    # Immediate second call must detect active execution
    res2 = connector_service.start_connector_job(connector["id"], background=True)
    assert res2["status"] == "already_running"
    assert "already running" in res2["message"]

    connector_service.job_manager.wait_for_job(connector["id"], timeout=5.0)
    stored = storage.get_connector(connector["id"])
    assert stored["status"] == "success"


def test_real_ingestion_exception_marks_failed(tmp_path):
    connector = storage.create_connector(
        name=f"test-fail-{RUN_SUFFIX}",
        connector_type="local_folder",
        config={"path": str(tmp_path / "non_existent_folder")},
        workspace="enterprise",
    )

    result = connector_service.run_connector(connector["id"], background=False)
    assert result["status"] == "error"
    assert "does not exist" in result["message"]

    stored = storage.get_connector(connector["id"])
    assert stored["status"] == "failed"
    assert "does not exist" in stored["error"]
    assert stored["current_step"] == "failed"


def test_startup_resets_stale_running_connectors(tmp_path):
    connector = storage.create_connector(
        name=f"test-stale-{RUN_SUFFIX}",
        connector_type="local_folder",
        config={"path": str(tmp_path)},
        workspace="enterprise",
    )
    # Manually simulate connector left in running state when process was killed
    storage.set_connector_run_result(connector["id"], "running")
    assert storage.get_connector(connector["id"])["status"] == "running"

    reset_count = storage.reset_stale_running_connectors()
    assert reset_count >= 1

    stored = storage.get_connector(connector["id"])
    assert stored["status"] == "failed"
    assert "interrupted by server restart" in stored["error"]


def test_connector_progress_tracking(tmp_path, monkeypatch):
    folder = tmp_path / "progress_docs"
    folder.mkdir()
    (folder / "doc.txt").write_text("Progress tracking test document.", encoding="utf-8")

    monkeypatch.setattr("backend.services.connector_service.upload_chunks", lambda *args, **kwargs: len(args[0]))
    monkeypatch.setattr(
        "backend.services.connector_service.generate_embeddings",
        lambda texts: [[0.3] * 384 for _ in texts],
    )

    connector = storage.create_connector(
        name=f"test-progress-{RUN_SUFFIX}",
        connector_type="local_folder",
        config={"path": str(folder)},
        workspace="enterprise",
    )

    connector_service.run_connector(connector["id"], background=False)
    progress = connector_service.get_connector_progress(connector["id"])
    assert progress["status"] == "success"
    assert progress["total_chunks"] >= 1
    assert progress["processed_chunks"] == progress["total_chunks"]
    assert progress["error"] is None


def test_connector_router_endpoints(tmp_path, monkeypatch):
    folder = tmp_path / "api_docs"
    folder.mkdir()
    (folder / "api.txt").write_text("API test file.", encoding="utf-8")

    monkeypatch.setattr("backend.services.connector_service.upload_chunks", lambda *args, **kwargs: len(args[0]))
    monkeypatch.setattr(
        "backend.services.connector_service.generate_embeddings",
        lambda texts: [[0.4] * 384 for _ in texts],
    )

    user = storage.get_user_by_email("admin@company.com")
    if not user:
        user = storage.create_user("admin@company.com", "hash", name="Admin", role="admin")
    token = create_access_token(user["id"], user["role"])

    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}

    create_res = client.post(
        "/connectors",
        json={
            "name": f"test-api-{RUN_SUFFIX}",
            "connector_type": "local_folder",
            "config": {"path": str(folder)},
            "workspace": "enterprise",
        },
        headers=headers,
    )
    assert create_res.status_code == 200
    conn_id = create_res.json()["id"]

    run_res = client.post(f"/connectors/{conn_id}/run?background=true", headers=headers)
    assert run_res.status_code == 200
    assert run_res.json()["status"] == "started"

    connector_service.job_manager.wait_for_job(conn_id, timeout=5.0)

    progress_res = client.get(f"/connectors/{conn_id}/progress", headers=headers)
    assert progress_res.status_code == 200
    assert progress_res.json()["status"] == "success"

    get_res = client.get(f"/connectors/{conn_id}", headers=headers)
    assert get_res.status_code == 200
    assert get_res.json()["status"] == "success"
    assert get_res.json()["file_count"] == 1

