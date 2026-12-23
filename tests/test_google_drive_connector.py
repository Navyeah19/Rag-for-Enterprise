"""Google Drive connector tests.

The OAuth and Drive HTTP calls are mocked, so the suite never needs real Google
credentials. The tests cover the security contract (least-privilege scope, state
validation, no token leakage), the connection lifecycle, the mandatory
behaviour that imported files land in Upload File mode rather than the
enterprise knowledge base, and how the OAuth configuration is resolved and
reported when it is incomplete.
"""

import hashlib
import os
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient

from backend.app import app
from backend.services import google_drive_service
from backend.services.security_service import create_access_token
from backend.services.storage_service import storage

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"


@pytest.fixture(autouse=True)
def google_drive_env(monkeypatch):
    monkeypatch.setenv("GOOGLE_DRIVE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_DRIVE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("GOOGLE_DRIVE_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    monkeypatch.setenv(
        "GOOGLE_DRIVE_REDIRECT_URI",
        "http://127.0.0.1:8000/connectors/google-drive/oauth/callback",
    )
    # The shared store caches one connection per thread, keyed to whatever
    # database path was configured when it was first opened. Other test modules
    # rebind that cache to their own temporary database, which leaves the store
    # holding a connection for a path that no longer exists. Re-bind it to the
    # store's current path and re-apply the schema before exercising the routes.
    storage._local = threading.local()
    storage._init_db()
    storage.ensure_workspace("enterprise", "Enterprise", "")
    storage.ensure_workspace("upload", "Upload Workspace", "")
    yield


def _user(email, role="admin"):
    user = storage.get_user_by_email(email)
    if not user:
        user = storage.create_user(email, "hash", name=email.split("@")[0], role=role)
    storage.add_workspace_member("upload", user["id"], "admin" if role == "admin" else role)
    return user


def _headers(user):
    return {"Authorization": f"Bearer {create_access_token(user['id'], user['role'])}"}


def _connect(user, workspace="upload"):
    storage.save_google_drive_credentials(
        user["id"],
        workspace,
        google_drive_service._seal_token(
            {"access_token": "test-token", "refresh_token": "test-refresh", "expires_at": time.time() + 3600}
        ),
    )


def _upload_conversation(user, title="Drive import"):
    return storage.create_conversation("upload", title=title, user_id=user["id"])


def test_connection_status_starts_disconnected():
    user = _user("drive-disconnected@company.com")
    storage.delete_google_drive_credentials(user["id"], "upload")
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/connection", params={"workspace": "upload"}, headers=_headers(user)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["connected"] is False
    assert body["status"] == "not_connected"
    assert "access_token" not in response.text
    assert "refresh_token" not in response.text


def test_oauth_start_uses_least_privilege_and_validated_state():
    user = _user("drive-oauth@company.com")
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/oauth/start", params={"workspace": "upload"}, headers=_headers(user)
    )
    assert response.status_code == 200
    url = response.json()["authorization_url"]

    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "drive.readonly" in url
    assert "access_type=offline" in url
    # The user must be able to pick or switch the Google account.
    assert "select_account" in url
    assert "state=" in url
    # Client secrets stay on the backend.
    assert "test-client-secret" not in url
    assert "test-client-id" in url


def test_oauth_callback_rejects_unknown_state():
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/oauth/callback", params={"code": "abc", "state": "forged"}
    )
    assert response.status_code == 200
    assert '"ok": false' in response.text
    assert "test-client-secret" not in response.text


def test_connection_lifecycle_connect_and_disconnect():
    user = _user("drive-lifecycle@company.com")
    client = TestClient(app)
    _connect(user)

    status_response = client.get(
        "/connectors/google-drive/connection", params={"workspace": "upload"}, headers=_headers(user)
    )
    assert status_response.json()["connected"] is True
    assert status_response.json()["status"] == "connected"

    disconnect_response = client.delete(
        "/connectors/google-drive/connection", params={"workspace": "upload"}, headers=_headers(user)
    )
    assert disconnect_response.status_code == 200
    assert disconnect_response.json()["disconnected"] is True

    after = client.get(
        "/connectors/google-drive/connection", params={"workspace": "upload"}, headers=_headers(user)
    )
    assert after.json()["connected"] is False


def test_unreadable_credentials_are_dropped_and_require_reconnect():
    user = _user("drive-stale@company.com")
    storage.save_google_drive_credentials(user["id"], "upload", "not-a-fernet-token")
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/connection", params={"workspace": "upload"}, headers=_headers(user)
    )
    body = response.json()

    assert body["connected"] is False
    assert body["status"] == "expired"
    assert "reconnect" in body["message"].lower()
    assert storage.get_google_drive_credentials(user["id"], "upload") is None


def test_list_files_returns_authorized_account_files(monkeypatch):
    user = _user("drive-list@company.com")
    _connect(user)

    def fake_request_json(user_id, workspace, url, params=None):
        assert user_id == user["id"]
        assert "files" in url
        return {
            "files": [
                {"id": "f1", "name": "src", "mimeType": "application/vnd.google-apps.folder"},
                {"id": "f2", "name": "app.py", "mimeType": "text/x-python", "size": "128"},
            ],
            "nextPageToken": None,
        }

    monkeypatch.setattr(google_drive_service, "_request_json", fake_request_json)
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/files", params={"workspace": "upload"}, headers=_headers(user)
    )
    assert response.status_code == 200
    names = [item["name"] for item in response.json()["files"]]
    assert names == ["src", "app.py"]


def test_list_files_without_connection_is_rejected():
    user = _user("drive-not-connected@company.com")
    storage.delete_google_drive_credentials(user["id"], "upload")
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/files", params={"workspace": "upload"}, headers=_headers(user)
    )
    assert response.status_code == 401


def test_import_enters_upload_file_mode(monkeypatch, tmp_path):
    user = _user("drive-import@company.com")
    _connect(user)
    conversation = _upload_conversation(user)

    def fake_download(user_id, workspace, selected, destination, **kwargs):
        assert workspace == "upload"
        assert [item["id"] for item in selected] == ["f2"]
        destination.mkdir(parents=True, exist_ok=True)
        target = destination / "app.py"
        target.write_text("def main():\n    return 1\n", encoding="utf-8")
        return [target], []

    monkeypatch.setattr(google_drive_service, "download_selected", fake_download)
    monkeypatch.setattr(
        "backend.services.upload_workspace_service.generate_embeddings",
        lambda texts: [[0.1] * 384 for _ in texts],
    )
    monkeypatch.setattr(
        "backend.services.upload_workspace_service.upload_chunks",
        lambda *args, **kwargs: len(args[0]),
    )
    client = TestClient(app)

    response = client.post(
        "/connectors/google-drive/import-to-conversation",
        json={"conversation_id": conversation["id"], "selected_items": [{"id": "f2", "name": "app.py"}]},
        headers=_headers(user),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["imported_count"] == 1
    assert body["failed_count"] == 0

    files = storage.list_conversation_files(conversation["id"])
    assert [record["filename"] for record in files] == ["app.py"]
    record = files[0]
    assert record["metadata"]["workspace"] == "upload"
    assert record["metadata"]["source"] == "google_drive"


def test_import_rejects_enterprise_conversation(monkeypatch):
    user = _user("drive-enterprise@company.com")
    _connect(user)
    conversation = storage.create_conversation("enterprise", title="Enterprise chat", user_id=user["id"])
    client = TestClient(app)

    response = client.post(
        "/connectors/google-drive/import-to-conversation",
        json={"conversation_id": conversation["id"], "selected_items": [{"id": "f2", "name": "app.py"}]},
        headers=_headers(user),
    )
    assert response.status_code == 400
    assert "Upload File" in response.json()["detail"]


def test_import_is_isolated_between_users(monkeypatch):
    owner = _user("drive-owner@company.com")
    intruder = _user("drive-intruder@company.com", role="viewer")
    _connect(intruder)
    conversation = _upload_conversation(owner)
    client = TestClient(app)

    response = client.post(
        "/connectors/google-drive/import-to-conversation",
        json={"conversation_id": conversation["id"], "selected_items": [{"id": "f2", "name": "app.py"}]},
        headers=_headers(intruder),
    )
    assert response.status_code == 403


def test_import_requires_connected_account():
    user = _user("drive-import-disconnected@company.com")
    storage.delete_google_drive_credentials(user["id"], "upload")
    conversation = _upload_conversation(user)
    client = TestClient(app)

    response = client.post(
        "/connectors/google-drive/import-to-conversation",
        json={"conversation_id": conversation["id"], "selected_items": [{"id": "f2", "name": "app.py"}]},
        headers=_headers(user),
    )
    assert response.status_code == 400


def _indexing_monkeypatch(monkeypatch):
    monkeypatch.setattr(
        "backend.services.upload_workspace_service.generate_embeddings",
        lambda texts: [[0.1] * 384 for _ in texts],
    )
    monkeypatch.setattr(
        "backend.services.upload_workspace_service.upload_chunks",
        lambda *args, **kwargs: len(args[0]),
    )


def test_oauth_start_explains_missing_configuration(monkeypatch):
    user = _user("drive-unconfigured@company.com")
    monkeypatch.delenv("GOOGLE_DRIVE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_DRIVE_CLIENT_SECRET", raising=False)
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/oauth/start", params={"workspace": "upload"}, headers=_headers(user)
    )

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert "GOOGLE_DRIVE_CLIENT_ID" in detail
    assert "GOOGLE_DRIVE_CLIENT_SECRET" in detail
    assert "test-token" not in response.text


def test_connection_status_stays_readable_without_oauth_config(monkeypatch):
    user = _user("drive-status-unconfigured@company.com")
    monkeypatch.delenv("GOOGLE_DRIVE_CLIENT_ID", raising=False)
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/connection", params={"workspace": "upload"}, headers=_headers(user)
    )

    assert response.status_code == 200
    assert response.json()["status"] == "not_connected"


def test_import_reports_per_item_failures_and_keeps_successes(monkeypatch):
    user = _user("drive-partial@company.com")
    _connect(user)
    conversation = _upload_conversation(user)

    def fake_download(user_id, workspace, selected, destination, **kwargs):
        destination.mkdir(parents=True, exist_ok=True)
        good = destination / "app.py"
        good.write_text("def handler(event):\n    return event\n", encoding="utf-8")
        bad = destination / "sketch.exb"
        bad.write_bytes(b"not a supported document")
        return [good, bad], [{"file_id": "f3", "file_name": "report.docx", "error": "Drive download failed"}]

    monkeypatch.setattr(google_drive_service, "download_selected", fake_download)
    _indexing_monkeypatch(monkeypatch)
    client = TestClient(app)

    response = client.post(
        "/connectors/google-drive/import-to-conversation",
        json={
            "conversation_id": conversation["id"],
            "selected_items": [
                {"id": "f2", "name": "app.py"},
                {"id": "f9", "name": "sketch.exb"},
                {"id": "f3", "name": "report.docx"},
            ],
        },
        headers=_headers(user),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["imported_count"] == 1
    assert [item["filename"] for item in body["imported_files"]] == ["app.py"]
    failures = {item["file_name"]: item["error"] for item in body["failed_files"]}
    assert set(failures) == {"sketch.exb", "report.docx"}
    assert "Unsupported file type" in failures["sketch.exb"]

    files = storage.list_conversation_files(conversation["id"])
    assert [record["filename"] for record in files] == ["app.py"]


def test_import_of_multiple_files_lands_in_the_selected_conversation(monkeypatch):
    owner = _user("drive-multi@company.com")
    other = _user("drive-multi-other@company.com")
    _connect(owner)
    conversation = _upload_conversation(owner)
    other_conversation = _upload_conversation(other, title="Unrelated chat")
    storage.add_conversation_file(
        conversation_id=other_conversation["id"],
        filename="other.py",
        file_path="other.py",
        size=10,
        content_hash="other-hash",
        metadata={"source": "upload", "workspace": "upload"},
    )

    def fake_download(user_id, workspace, selected, destination, **kwargs):
        destination.mkdir(parents=True, exist_ok=True)
        written = []
        for index, item in enumerate(selected):
            target = destination / item["name"]
            target.write_text(f"VALUE_{index} = {index}\n", encoding="utf-8")
            written.append(target)
        return written, []

    monkeypatch.setattr(google_drive_service, "download_selected", fake_download)
    _indexing_monkeypatch(monkeypatch)
    client = TestClient(app)

    response = client.post(
        "/connectors/google-drive/import-to-conversation",
        json={
            "conversation_id": conversation["id"],
            "selected_items": [{"id": "a", "name": "one.py"}, {"id": "b", "name": "two.py"}],
        },
        headers=_headers(owner),
    )

    assert response.status_code == 200
    assert response.json()["imported_count"] == 2
    names = sorted(record["filename"] for record in storage.list_conversation_files(conversation["id"]))
    assert names == ["one.py", "two.py"]
    assert [r["filename"] for r in storage.list_conversation_files(other_conversation["id"])] == ["other.py"]


def test_import_zip_archive_keeps_relative_paths_from_the_archive(monkeypatch):
    user = _user("drive-zip@company.com")
    _connect(user)
    conversation = _upload_conversation(user)

    def fake_download(user_id, workspace, selected, destination, **kwargs):
        destination.mkdir(parents=True, exist_ok=True)
        archive = destination / "project.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("src/app.py", "from src.util import helper\n\nprint(helper())\n")
            bundle.writestr("src/util/helper.py", "def helper():\n    return 'ok'\n")
            bundle.writestr("docs/README.md", "# Project\n\nRuns on Python.\n")
        return [archive], []

    monkeypatch.setattr(google_drive_service, "download_selected", fake_download)
    _indexing_monkeypatch(monkeypatch)
    client = TestClient(app)

    response = client.post(
        "/connectors/google-drive/import-to-conversation",
        json={"conversation_id": conversation["id"], "selected_items": [{"id": "z", "name": "project.zip"}]},
        headers=_headers(user),
    )

    assert response.status_code == 200
    assert response.json()["imported_count"] == 1
    record = storage.list_conversation_files(conversation["id"])[0]
    report = record["metadata"]["ingestion_report"]
    assert report["indexed"] == 3
    paths = {entry["path"] for entry in report["entries"]}
    assert {"src/app.py", "src/util/helper.py", "docs/README.md"} <= paths


def test_import_zip_with_traversal_member_is_rejected_without_partial_state(monkeypatch):
    user = _user("drive-zip-unsafe@company.com")
    _connect(user)
    conversation = _upload_conversation(user)

    def fake_download(user_id, workspace, selected, destination, **kwargs):
        destination.mkdir(parents=True, exist_ok=True)
        archive = destination / "unsafe.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("src/app.py", "print('ok')\n")
            bundle.writestr("../escaped.py", "print('escaped')\n")
        return [archive], []

    monkeypatch.setattr(google_drive_service, "download_selected", fake_download)
    _indexing_monkeypatch(monkeypatch)
    client = TestClient(app)

    response = client.post(
        "/connectors/google-drive/import-to-conversation",
        json={"conversation_id": conversation["id"], "selected_items": [{"id": "z", "name": "unsafe.zip"}]},
        headers=_headers(user),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["imported_count"] == 0
    assert body["failed_count"] == 1
    assert "traversal" in body["failed_files"][0]["error"].lower()
    assert storage.list_conversation_files(conversation["id"]) == []


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_oauth_start_names_only_the_missing_client_id(monkeypatch):
    user = _user("drive-missing-id@company.com")
    monkeypatch.delenv("GOOGLE_DRIVE_CLIENT_ID", raising=False)
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/oauth/start", params={"workspace": "upload"}, headers=_headers(user)
    )

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert "GOOGLE_DRIVE_CLIENT_ID" in detail
    assert "GOOGLE_DRIVE_CLIENT_SECRET" not in detail


def test_oauth_start_names_only_the_missing_client_secret(monkeypatch):
    user = _user("drive-missing-secret@company.com")
    monkeypatch.delenv("GOOGLE_DRIVE_CLIENT_SECRET", raising=False)
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/oauth/start", params={"workspace": "upload"}, headers=_headers(user)
    )

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert "GOOGLE_DRIVE_CLIENT_SECRET" in detail
    assert "GOOGLE_DRIVE_CLIENT_ID" not in detail


def test_blank_oauth_value_counts_as_missing(monkeypatch):
    user = _user("drive-blank-secret@company.com")
    monkeypatch.setenv("GOOGLE_DRIVE_CLIENT_SECRET", "   ")
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/oauth/start", params={"workspace": "upload"}, headers=_headers(user)
    )

    assert response.status_code == 503
    assert "GOOGLE_DRIVE_CLIENT_SECRET" in response.json()["detail"]


def test_connection_status_reports_oauth_presence(monkeypatch):
    user = _user("drive-oauth-presence@company.com")
    client = TestClient(app)
    url = "/connectors/google-drive/connection"

    configured = client.get(url, params={"workspace": "upload"}, headers=_headers(user)).json()
    assert configured["oauth_configured"] is True

    monkeypatch.delenv("GOOGLE_DRIVE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_DRIVE_CLIENT_SECRET", raising=False)
    unconfigured = client.get(url, params={"workspace": "upload"}, headers=_headers(user)).json()
    assert unconfigured["oauth_configured"] is False
    assert unconfigured["status"] == "not_connected"


def test_oauth_diagnostics_never_echo_credential_values(monkeypatch):
    user = _user("drive-no-leak@company.com")
    monkeypatch.setenv("GOOGLE_DRIVE_CLIENT_ID", "sentinel-client-id")
    monkeypatch.delenv("GOOGLE_DRIVE_CLIENT_SECRET", raising=False)
    client = TestClient(app)

    start = client.get(
        "/connectors/google-drive/oauth/start", params={"workspace": "upload"}, headers=_headers(user)
    )
    status = client.get(
        "/connectors/google-drive/connection", params={"workspace": "upload"}, headers=_headers(user)
    )

    assert start.status_code == 503
    assert "sentinel-client-id" not in start.text
    assert "sentinel-client-id" not in status.text
    assert status.json()["oauth_configured"] is False


def test_root_env_file_loads_regardless_of_working_directory(tmp_path):
    probe = tmp_path / "env_probe.py"
    probe.write_text(
        "import os\n"
        "import sys\n"
        "from backend import config\n"
        "from dotenv import dotenv_values\n"
        "expected = (dotenv_values(config.ENV_FILE).get('JWT_SECRET_KEY') or '').strip()\n"
        "print('ENV_FILE_IS_ROOT', str(config.ENV_FILE) == os.path.join(sys.argv[1], '.env'))\n"
        "print('LOADED', bool(expected) and os.environ.get('JWT_SECRET_KEY', '').strip() == expected)\n",
        encoding="utf-8",
    )
    child_env = {key: value for key, value in os.environ.items() if key != "JWT_SECRET_KEY"}
    child_env["PYTHONPATH"] = str(PROJECT_ROOT)

    result = subprocess.run(
        [sys.executable, str(probe), str(PROJECT_ROOT)],
        cwd=str(tmp_path),
        env=child_env,
        capture_output=True,
        text=True,
        timeout=300,
    )

    assert result.returncode == 0, result.stderr[-500:]
    assert "ENV_FILE_IS_ROOT True" in result.stdout
    assert "LOADED True" in result.stdout
    from_key_file = (dotenv_values(PROJECT_ROOT / ".env").get("JWT_SECRET_KEY") or "").strip()
    assert from_key_file and from_key_file not in result.stdout


def _consume_state(state):
    return storage.consume_google_drive_oauth_state(hashlib.sha256(state.encode()).hexdigest())


def test_oauth_start_binds_state_to_validated_origin_and_return_path():
    user = _user("drive-origin@company.com")
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/oauth/start",
        params={"workspace": "upload", "return_path": "/admin?tab=connectors"},
        headers={**_headers(user), "Origin": "http://127.0.0.1:5173"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["state"]
    consumed = _consume_state(body["state"])
    assert consumed["frontend_origin"] == "http://127.0.0.1:5173"
    assert consumed["return_path"] == "/admin?tab=connectors"


def test_oauth_start_ignores_untrusted_origin_and_protocol_relative_return_path():
    user = _user("drive-untrusted-origin@company.com")
    client = TestClient(app)

    response = client.get(
        "/connectors/google-drive/oauth/start",
        params={"workspace": "upload", "return_path": "//evil.example/steal"},
        headers={**_headers(user), "Origin": "https://evil.example"},
    )

    assert response.status_code == 200
    consumed = _consume_state(response.json()["state"])
    assert consumed["frontend_origin"] is None
    assert consumed["return_path"] is None


def test_oauth_callback_posts_result_to_the_validated_frontend_origin(monkeypatch):
    user = _user("drive-callback-origin@company.com")
    client = TestClient(app)
    started = google_drive_service.oauth_start(
        user["id"], "upload", "http://127.0.0.1:5173", "/admin?tab=connectors"
    )

    async def fake_finish(code, state):
        return {
            "user_id": user["id"],
            "workspace": "upload",
            "frontend_origin": "http://127.0.0.1:5173",
            "return_path": "/admin?tab=connectors",
        }

    monkeypatch.setattr(google_drive_service, "oauth_finish", fake_finish)

    response = client.get(
        "/connectors/google-drive/oauth/callback",
        params={"code": "auth-code", "state": started["state"]},
    )

    assert response.status_code == 200
    assert '"ok": true' in response.text
    assert 'postMessage(result,origin)' in response.text
    assert '"http://127.0.0.1:5173"' in response.text
    assert "google_drive=connected" in response.text
    assert "/admin?tab=connectors&" in response.text
    assert "auth-code" not in response.text
    assert "test-client-secret" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_oauth_callback_reports_cancelled_consent_to_the_opener():
    user = _user("drive-cancelled@company.com")
    client = TestClient(app)
    started = google_drive_service.oauth_start(user["id"], "upload", "http://127.0.0.1:5173", "/admin")

    response = client.get(
        "/connectors/google-drive/oauth/callback",
        params={"state": started["state"], "error": "access_denied"},
    )

    assert response.status_code == 200
    assert '"ok": false' in response.text
    assert "cancelled" in response.text.lower()
    assert "google_drive=error" in response.text
    assert '"http://127.0.0.1:5173"' in response.text


def test_background_import_reports_progress_and_ingests_files(monkeypatch):
    user = _user("drive-background@company.com")
    _connect(user)
    conversation = _upload_conversation(user)

    def fake_download(user_id, workspace, selected, destination, **kwargs):
        destination.mkdir(parents=True, exist_ok=True)
        written = []
        for index, item in enumerate(selected):
            target = destination / item["name"]
            target.write_text(f"VALUE_{index} = {index}\n", encoding="utf-8")
            written.append(target)
        return written, []

    monkeypatch.setattr(google_drive_service, "download_selected", fake_download)
    _indexing_monkeypatch(monkeypatch)
    client = TestClient(app)

    response = client.post(
        "/connectors/google-drive/import-to-conversation",
        json={
            "conversation_id": conversation["id"],
            "selected_items": [{"id": "a", "name": "one.py"}, {"id": "b", "name": "two.py"}],
            "background": True,
        },
        headers=_headers(user),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "started"
    job_id = body["job_id"]

    deadline = time.time() + 20
    job = {}
    while time.time() < deadline:
        job = client.get(
            f"/connectors/google-drive/import-jobs/{job_id}", headers=_headers(user)
        ).json()
        if job["status"] in {"success", "partial", "failed"}:
            break
        time.sleep(0.05)

    assert job["status"] == "success"
    assert job["phase"] == "completed"
    assert job["imported_count"] == 2
    assert sorted(record["filename"] for record in storage.list_conversation_files(conversation["id"])) == [
        "one.py",
        "two.py",
    ]


def test_background_import_jobs_are_private_to_the_requesting_user(monkeypatch):
    owner = _user("drive-job-owner@company.com")
    intruder = _user("drive-job-intruder@company.com", role="viewer")
    _connect(owner)
    conversation = _upload_conversation(owner)

    def fake_download(user_id, workspace, selected, destination, **kwargs):
        destination.mkdir(parents=True, exist_ok=True)
        target = destination / "app.py"
        target.write_text("print('ok')\n", encoding="utf-8")
        return [target], []

    monkeypatch.setattr(google_drive_service, "download_selected", fake_download)
    _indexing_monkeypatch(monkeypatch)
    client = TestClient(app)

    started = client.post(
        "/connectors/google-drive/import-to-conversation",
        json={
            "conversation_id": conversation["id"],
            "selected_items": [{"id": "a", "name": "app.py"}],
            "background": True,
        },
        headers=_headers(owner),
    ).json()

    denied = client.get(
        f"/connectors/google-drive/import-jobs/{started['job_id']}", headers=_headers(intruder)
    )
    assert denied.status_code == 404


def test_import_reports_unchanged_drive_files_as_skipped(monkeypatch):
    user = _user("drive-unchanged@company.com")
    _connect(user)
    conversation = _upload_conversation(user)

    def fake_download(user_id, workspace, selected, destination, **kwargs):
        destination.mkdir(parents=True, exist_ok=True)
        target = destination / "app.py"
        target.write_text("print('duplicate')\n", encoding="utf-8")
        return [target], []

    monkeypatch.setattr(google_drive_service, "download_selected", fake_download)
    _indexing_monkeypatch(monkeypatch)
    client = TestClient(app)
    payload = {
        "conversation_id": conversation["id"],
        "selected_items": [{"id": "a", "name": "app.py"}],
    }

    first = client.post(
        "/connectors/google-drive/import-to-conversation", json=payload, headers=_headers(user)
    ).json()
    second = client.post(
        "/connectors/google-drive/import-to-conversation", json=payload, headers=_headers(user)
    ).json()

    assert first["imported_count"] == 1
    assert second["imported_count"] == 0
    assert second["skipped_count"] == 1
    assert second["failed_count"] == 0
    assert len(storage.list_conversation_files(conversation["id"])) == 1
