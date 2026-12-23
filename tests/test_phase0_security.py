"""Phase 0 security regression tests.

Covers cross-user conversation access, connector workspace isolation,
path-traversal/symlink and SSRF protections, query-string token rejection,
refresh-token hashing/rotation/reuse, cross-user PDF access, upload validation,
CORS, and seed-credential hygiene.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app, _cors_origins
from backend.config import settings
from backend.routers import agent_router
from backend.services import connector_service, upload_session_service
from backend.services.security_service import create_access_token, hash_password
from backend.services.storage_service import storage


def _suffix() -> str:
    return uuid.uuid4().hex[:10]


def _make_user(role: str = "employee") -> dict:
    suffix = _suffix()
    return storage.create_user(
        email=f"phase0-{suffix}@example.com",
        password_hash=hash_password(f"Phase0-{suffix}-pass"),
        name=f"phase0 {role}",
        role=role,
    )


def _bearer(user: dict) -> dict:
    return {"Authorization": f"Bearer {create_access_token(user['id'], user['role'])}"}


def _ensure_member(workspace: str, user: dict, role: str = "manager") -> None:
    if not storage.get_workspace(workspace):
        storage.ensure_workspace(workspace, workspace.replace("-", " ").title())
    storage.add_workspace_member(workspace, user["id"], role)


@pytest.fixture
def client():
    return TestClient(app)


# ── 2. /agent/chat conversation authorization ───────────────────────────────


def test_agent_chat_rejects_other_users_conversation(client, monkeypatch):
    owner = _make_user("employee")
    intruder = _make_user("employee")
    _ensure_member("enterprise", owner, "employee")
    _ensure_member("enterprise", intruder, "employee")
    conversation = storage.create_conversation("enterprise", "private", owner["id"])

    called = {"count": 0}

    def fake_run(**kwargs):
        called["count"] += 1
        return {"answer": "stub"}

    monkeypatch.setattr(agent_router, "run_agentic_rag", fake_run)
    monkeypatch.setattr(agent_router, "schedule_live_evaluation", lambda **kwargs: None)

    denied = client.post(
        "/agent/chat",
        json={"question": "hello", "conversation_id": conversation["id"]},
        headers=_bearer(intruder),
    )
    assert denied.status_code == 403
    assert called["count"] == 0

    allowed = client.post(
        "/agent/chat",
        json={"question": "hello", "conversation_id": conversation["id"]},
        headers=_bearer(owner),
    )
    assert allowed.status_code == 200
    assert called["count"] == 1


def test_agent_chat_rejects_conversation_in_foreign_workspace(client, monkeypatch):
    owner = _make_user("employee")
    outsider = _make_user("employee")
    workspace = f"conv-private-{_suffix()}"
    _ensure_member("enterprise", outsider, "employee")
    _ensure_member(workspace, owner, "manager")
    conversation = storage.create_conversation(workspace, "private", owner["id"])

    monkeypatch.setattr(agent_router, "run_agentic_rag", lambda **kwargs: {"answer": "stub"})
    monkeypatch.setattr(agent_router, "schedule_live_evaluation", lambda **kwargs: None)

    denied = client.post(
        "/agent/chat",
        json={"question": "hello", "conversation_id": conversation["id"]},
        headers=_bearer(outsider),
    )
    assert denied.status_code == 403


def test_agent_chat_missing_conversation_returns_404(client):
    user = _make_user("employee")
    response = client.post(
        "/agent/chat",
        json={"question": "hello", "conversation_id": "does-not-exist"},
        headers=_bearer(user),
    )
    assert response.status_code == 404


# ── 3. Connector workspace isolation ────────────────────────────────────────


@pytest.fixture
def connector_env(tmp_path, monkeypatch):
    monkeypatch.setattr(
        connector_service, "settings", replace(settings, connector_allowed_roots=[str(tmp_path)])
    )
    root = tmp_path / "root"
    root.mkdir()
    (root / "doc.txt").write_text("connector content", encoding="utf-8")

    owner = _make_user("manager")
    outsider = _make_user("manager")
    ws_a = f"conn-a-{_suffix()}"
    ws_b = f"conn-b-{_suffix()}"
    _ensure_member(ws_a, owner)
    _ensure_member(ws_b, outsider)
    return {"root": root, "owner": owner, "outsider": outsider, "ws_a": ws_a, "ws_b": ws_b}


def _create_connector(client, env, user, workspace):
    return client.post(
        "/connectors",
        json={
            "name": f"phase0-{_suffix()}",
            "connector_type": "local_folder",
            "config": {"path": str(env["root"])},
            "workspace": workspace,
        },
        headers=_bearer(user),
    )


def test_connector_create_requires_membership(client, connector_env):
    env = connector_env
    ok = _create_connector(client, env, env["owner"], env["ws_a"])
    assert ok.status_code == 200

    foreign_workspace = _create_connector(client, env, env["outsider"], env["ws_a"])
    assert foreign_workspace.status_code == 403

    own_workspace_for_outsider = _create_connector(client, env, env["owner"], env["ws_b"])
    assert own_workspace_for_outsider.status_code == 403


def test_connector_read_update_delete_run_require_membership(client, connector_env, monkeypatch):
    env = connector_env
    created = _create_connector(client, env, env["owner"], env["ws_a"])
    assert created.status_code == 200
    connector_id = created.json()["id"]
    outsider_headers = _bearer(env["outsider"])
    owner_headers = _bearer(env["owner"])

    assert client.get(f"/connectors/{connector_id}", headers=outsider_headers).status_code == 403
    assert (
        client.patch(
            f"/connectors/{connector_id}",
            json={"name": f"renamed-{_suffix()}"},
            headers=outsider_headers,
        ).status_code
        == 403
    )
    assert client.delete(f"/connectors/{connector_id}", headers=outsider_headers).status_code == 403
    assert client.post(f"/connectors/{connector_id}/run", headers=outsider_headers).status_code == 403

    # Moving the connector into a workspace the caller cannot access is denied.
    assert (
        client.patch(
            f"/connectors/{connector_id}",
            json={"workspace": env["ws_b"]},
            headers=owner_headers,
        ).status_code
        == 403
    )

    monkeypatch.setattr(connector_service, "upload_chunks", lambda *args, **kwargs: len(args[0]))
    monkeypatch.setattr(
        connector_service, "generate_embeddings", lambda texts: [[0.1] * 384 for _ in texts]
    )
    run = client.post(f"/connectors/{connector_id}/run?background=false", headers=owner_headers)
    assert run.status_code == 200
    assert run.json()["status"] == "success"

    assert client.delete(f"/connectors/{connector_id}", headers=owner_headers).status_code == 200
    assert storage.get_connector(connector_id) is None


# ── 4. local_folder allowlist, traversal and symlinks ──────────────────────


def test_local_folder_rejects_path_outside_allowed_roots(connector_env):
    root = connector_env["root"]
    outside = root.parent.parent
    with pytest.raises(ValueError):
        connector_service.validate_connector_config("local_folder", {"path": str(outside)})
    with pytest.raises(ValueError):
        connector_service.validate_connector_config(
            "local_folder", {"path": str(root / ".." / "..")}
        )


def test_local_folder_disabled_without_configured_roots(monkeypatch, tmp_path):
    monkeypatch.setattr(
        connector_service, "settings", replace(settings, connector_allowed_roots=[])
    )
    with pytest.raises(ValueError):
        connector_service.validate_connector_config("local_folder", {"path": str(tmp_path)})


def test_connector_api_rejects_outside_path(client, connector_env):
    response = client.post(
        "/connectors",
        json={
            "name": f"outside-{_suffix()}",
            "connector_type": "local_folder",
            "config": {"path": str(connector_env["root"].parent.parent)},
            "workspace": connector_env["ws_a"],
        },
        headers=_bearer(connector_env["owner"]),
    )
    assert response.status_code == 400


def test_scan_folder_skips_symlink_escape(connector_env, tmp_path):
    root = connector_env["root"]
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("do not index", encoding="utf-8")
    link = root / "escape.txt"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is not permitted on this platform")
    files = connector_service._scan_folder(root)
    assert link.resolve() not in [file.resolve() for file in files]
    assert all(file.name != "escape.txt" for file in files)


# ── 5. Git SSRF protection ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ssh://git@example.com/repo.git",
        "git://example.com/repo.git",
        "http://127.0.0.1/repo.git",
        "http://localhost/repo.git",
        "http://169.254.169.254/latest/meta-data",
        "http://10.1.2.3/repo.git",
        "http://192.168.1.10/repo.git",
        "http://[::1]/repo.git",
        "http://[fc00::1]/repo.git",
        "http://0.0.0.0/repo.git",
        "http://metadata.google.internal/repo.git",
    ],
)
def test_git_ssrf_rejects_internal_destinations(url):
    with pytest.raises(ValueError):
        connector_service.validate_git_url(url)


def test_git_ssrf_allows_public_https_host():
    assert connector_service.validate_git_url("https://93.184.216.34/repo.git") == (
        "https://93.184.216.34/repo.git"
    )


def test_git_hardening_flags():
    command = connector_service._git_command()
    assert "http.followRedirects=false" in command
    assert "core.symlinks=false" in command
    assert "protocol.allow=never" in command
    env = connector_service._git_env()
    assert env["GIT_ALLOW_PROTOCOL"] == "https:http"
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0"


def test_connector_api_rejects_ssrf_git_url(client, connector_env):
    response = client.post(
        "/connectors",
        json={
            "name": f"ssrf-{_suffix()}",
            "connector_type": "git",
            "config": {"repo": "http://127.0.0.1/internal.git"},
            "workspace": connector_env["ws_a"],
        },
        headers=_bearer(connector_env["owner"]),
    )
    assert response.status_code == 400


def test_git_branch_argument_injection_rejected():
    with pytest.raises(ValueError):
        connector_service.validate_branch("--upload-pack=evil")
    with pytest.raises(ValueError):
        connector_service.validate_branch("main..evil")


# ── 6. Query-string token rejection ────────────────────────────────────────


def test_query_string_access_token_is_rejected(client):
    user = _make_user("employee")
    token = create_access_token(user["id"], user["role"])
    assert client.get(f"/auth/me?token={token}").status_code == 401
    assert client.get(f"/connectors?token={token}").status_code == 401


# ── 7. Refresh token hashing, rotation and reuse ───────────────────────────


def test_refresh_tokens_hashed_rotated_and_reuse_detected(client):
    suffix = _suffix()
    user = storage.create_user(
        email=f"phase0-{suffix}@example.com",
        password_hash=hash_password(f"Phase0-{suffix}-pass"),
        name="refresh user",
        role="employee",
    )
    login = client.post(
        "/auth/login",
        json={"email": user["email"], "password": f"Phase0-{suffix}-pass"},
    )
    assert login.status_code == 200
    body = login.json()
    assert "refresh_token" not in body
    old_refresh = login.cookies.get(settings.refresh_cookie_name)
    csrf = login.cookies.get(settings.csrf_cookie_name)
    assert old_refresh and csrf

    stored = storage.get_session(body["session_id"])
    assert stored["refresh_token"].startswith("sha256:")
    assert stored["refresh_token"] != old_refresh

    fresh = TestClient(app)
    old_cookie_header = (
        f"{settings.refresh_cookie_name}={old_refresh}; {settings.csrf_cookie_name}={csrf}"
    )
    rotated = fresh.post(
        "/auth/refresh",
        headers={"X-CSRF-Token": csrf, "Cookie": old_cookie_header},
    )
    assert rotated.status_code == 200
    new_refresh = rotated.cookies.get(settings.refresh_cookie_name)
    new_csrf = rotated.cookies.get(settings.csrf_cookie_name) or csrf
    assert new_refresh and new_refresh != old_refresh

    # Replaying the rotated-out token revokes the whole session family.
    replay = fresh.post(
        "/auth/refresh",
        headers={"X-CSRF-Token": csrf, "Cookie": old_cookie_header},
    )
    assert replay.status_code == 401

    after_reuse = fresh.post(
        "/auth/refresh",
        headers={
            "X-CSRF-Token": new_csrf,
            "Cookie": f"{settings.refresh_cookie_name}={new_refresh}; {settings.csrf_cookie_name}={new_csrf}",
        },
    )
    assert after_reuse.status_code == 401


def test_refresh_requires_csrf_when_using_cookie(client):
    suffix = _suffix()
    user = storage.create_user(
        email=f"phase0-{suffix}@example.com",
        password_hash=hash_password(f"Phase0-{suffix}-pass"),
        name="csrf user",
        role="employee",
    )
    login = client.post(
        "/auth/login",
        json={"email": user["email"], "password": f"Phase0-{suffix}-pass"},
    )
    refresh_cookie = login.cookies.get(settings.refresh_cookie_name)
    fresh = TestClient(app)
    missing = fresh.post(
        "/auth/refresh",
        headers={"Cookie": f"{settings.refresh_cookie_name}={refresh_cookie}"},
    )
    assert missing.status_code == 403


def test_auth_cookies_are_httponly_and_samesite(client):
    suffix = _suffix()
    user = storage.create_user(
        email=f"phase0-{suffix}@example.com",
        password_hash=hash_password(f"Phase0-{suffix}-pass"),
        name="cookie user",
        role="employee",
    )
    response = client.post(
        "/auth/login",
        json={"email": user["email"], "password": f"Phase0-{suffix}-pass"},
    )
    cookies = response.headers.get_list("set-cookie")
    access_cookie = next(c for c in cookies if c.startswith(settings.access_cookie_name + "="))
    refresh_cookie = next(c for c in cookies if c.startswith(settings.refresh_cookie_name + "="))
    assert "HttpOnly" in access_cookie
    assert "HttpOnly" in refresh_cookie
    assert "SameSite=lax" in access_cookie
    assert "SameSite=lax" in refresh_cookie
    assert "Path=/auth" in refresh_cookie
    assert "Path=/auth" not in access_cookie


# ── 8. Cross-user uploaded PDF access ──────────────────────────────────────


def test_upload_pdf_is_isolated_per_user(client):
    owner = _make_user("employee")
    intruder = _make_user("employee")
    folder = upload_session_service.UPLOAD_FOLDER / owner["id"]
    folder.mkdir(parents=True, exist_ok=True)
    shared = upload_session_service.UPLOAD_FOLDER / "shared-only.pdf"
    user_pdf = folder / "secret.pdf"
    payload = b"%PDF-1.4\nphase0\n%%EOF"
    user_pdf.write_bytes(payload)
    shared.write_bytes(payload)
    try:
        own = client.get("/upload/pdf/secret.pdf", headers=_bearer(owner))
        assert own.status_code == 200
        assert own.headers["content-type"].startswith("application/pdf")

        denied = client.get("/upload/pdf/secret.pdf", headers=_bearer(intruder))
        assert denied.status_code == 404

        # The shared uploads root is no longer a fallback for any user.
        shared_denied = client.get("/upload/pdf/shared-only.pdf", headers=_bearer(owner))
        assert shared_denied.status_code == 404
    finally:
        user_pdf.unlink(missing_ok=True)
        shared.unlink(missing_ok=True)


# ── 11. Upload validation ──────────────────────────────────────────────────


def _upload_conversation(user: dict) -> dict:
    if not storage.get_workspace("upload"):
        storage.ensure_workspace("upload", "Upload Workspace")
    return storage.create_conversation("upload", "uploads", user["id"])


def test_upload_route_rejects_bad_type_content_and_size(client, monkeypatch):
    user = _make_user("employee")
    conversation = _upload_conversation(user)
    url = f"/workspace/conversations/{conversation['id']}/files"
    headers = _bearer(user)

    bad_type = client.post(
        url, files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")}, headers=headers
    )
    assert bad_type.status_code == 400

    renamed = client.post(
        url, files={"file": ("fake.pdf", b"not a pdf", "application/pdf")}, headers=headers
    )
    assert renamed.status_code == 400

    empty = client.post(url, files={"file": ("empty.txt", b"", "text/plain")}, headers=headers)
    assert empty.status_code == 400

    binary_text = client.post(url, files={"file": ("binary.txt", b"abc\x00def", "text/plain")}, headers=headers)
    assert binary_text.status_code == 400

    from backend.services import upload_validation

    monkeypatch.setattr(upload_validation, "settings", replace(settings, upload_max_bytes=4))
    oversized = client.post(url, files={"file": ("big.txt", b"12345", "text/plain")}, headers=headers)
    assert oversized.status_code == 400


def test_upload_validator_accepts_valid_text():
    from backend.services.upload_validation import validate_upload

    name, content = validate_upload("notes.txt", b"hello world")
    assert name == "notes.txt"
    assert content == b"hello world"


def test_kb_upload_route_validates(client):
    manager = _make_user("manager")
    response = client.post(
        "/workspace/kb/documents",
        files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")},
        headers=_bearer(manager),
    )
    assert response.status_code == 400


def test_legacy_upload_endpoint_is_gone(client):
    user = _make_user("employee")
    response = client.post(
        "/upload",
        files={"file": ("notes.txt", b"hello", "text/plain")},
        headers=_bearer(user),
    )
    assert response.status_code == 410


# ── 10. CORS ───────────────────────────────────────────────────────────────


ALLOWED_DEV_ORIGINS = [
    "http://127.0.0.1:5173",
    "http://127.0.0.1:5174",
    "http://127.0.0.1:5175",
    "http://localhost:5173",
    "http://localhost:5174",
    "http://localhost:5175",
]


@pytest.mark.parametrize("origin", ALLOWED_DEV_ORIGINS)
def test_cors_allows_configured_origin_with_credentials(client, origin):
    preflight = client.options(
        "/auth/me",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == origin
    assert preflight.headers.get("access-control-allow-credentials") == "true"

    actual = client.get("/auth/me", headers={"Origin": origin})
    assert actual.headers.get("access-control-allow-origin") == origin
    assert actual.headers.get("access-control-allow-credentials") == "true"


def test_cors_allows_vite_port_5175_preflight_for_login(client):
    origin = "http://127.0.0.1:5175"
    preflight = client.options(
        "/auth/login",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-csrf-token",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == origin
    assert preflight.headers.get("access-control-allow-credentials") == "true"
    allowed_methods = preflight.headers.get("access-control-allow-methods", "")
    assert "POST" in allowed_methods or "*" in allowed_methods
    allowed_headers = preflight.headers.get("access-control-allow-headers", "").lower()
    assert "content-type" in allowed_headers
    assert "x-csrf-token" in allowed_headers


def test_cors_credentialed_login_keeps_allowed_origin(client):
    origin = "http://127.0.0.1:5175"
    response = client.post(
        "/auth/login",
        json={"email": "nobody@example.com", "password": "wrong-password"},
        headers={"Origin": origin},
    )
    # The credentials themselves are rejected, but the browser must still be
    # allowed to read that response.
    assert response.status_code in (400, 401, 429)
    assert response.headers.get("access-control-allow-origin") == origin
    assert response.headers.get("access-control-allow-credentials") == "true"


@pytest.mark.parametrize(
    "origin",
    ["http://evil.example", "http://127.0.0.1:5176", "http://localhost:5176"],
)
def test_cors_rejects_unconfigured_origin(client, origin):
    preflight = client.options(
        "/auth/me",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in preflight.headers
    actual = client.get("/auth/me", headers={"Origin": origin})
    assert "access-control-allow-origin" not in actual.headers


def test_cors_never_uses_wildcard(monkeypatch):
    import backend.app as app_module

    monkeypatch.setattr(
        app_module, "settings", replace(settings, cors_allow_origins=["*", "http://localhost:5173"])
    )
    assert _cors_origins() == ["http://localhost:5173"]


# ── 1. Seed credential hygiene ─────────────────────────────────────────────


def test_seed_files_have_no_committed_plaintext_credentials():
    assert not Path("data/seed_users.json").exists()
    gitignore = Path(".gitignore").read_text(encoding="utf-8")
    assert "data/seed_users.json" in gitignore
    example = Path("data/seed_users.example.json").read_text(encoding="utf-8")
    assert "password_env" in example
    assert '"password"' not in example


def test_plaintext_seed_password_rejected(monkeypatch):
    from backend.services import seed_service

    monkeypatch.setattr(
        seed_service, "settings", replace(settings, allow_plaintext_seed_passwords=False)
    )
    assert not seed_service._entry_password({"password": "plaintext"})

    monkeypatch.setenv("PHASE0_SEED_TEST_PASSWORD", "env-provided")
    assert seed_service._entry_password({"password_env": "PHASE0_SEED_TEST_PASSWORD"}) == "env-provided"
