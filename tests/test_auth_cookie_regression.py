"""Regression tests for browser cookie authentication.

The Phase 0 remediation moved session credentials into HttpOnly cookies. These
tests pin the browser contract: login sets all three cookies, ``/auth/me``
authenticates from the access cookie, ``/auth/refresh`` reads the refresh
cookie (with no request body), rotation/revocation still apply, CSRF is still
enforced, and duplicate cookies cannot shadow a valid credential.
"""

from __future__ import annotations

import datetime
import secrets
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.config import settings
from backend.services.security_service import hash_password
from backend.services.storage_service import storage


def _suffix() -> str:
    return uuid.uuid4().hex[:10]


def _make_user(role: str = "employee") -> tuple[dict, str]:
    suffix = _suffix()
    password = f"Phase0-{suffix}-pass"
    user = storage.create_user(
        email=f"cookie-reg-{suffix}@example.com",
        password_hash=hash_password(password),
        name="cookie regression",
        role=role,
    )
    return user, password


def _login(user: dict, password: str, client: TestClient | None = None) -> dict:
    client = client or TestClient(app)
    response = client.post(
        "/auth/login", json={"email": user["email"], "password": password}
    )
    assert response.status_code == 200
    return {
        "response": response,
        "access": response.cookies.get(settings.access_cookie_name),
        "refresh": response.cookies.get(settings.refresh_cookie_name),
        "csrf": response.cookies.get(settings.csrf_cookie_name),
    }


def _refresh_headers(login: dict) -> dict[str, str]:
    return {
        "X-CSRF-Token": login["csrf"],
        "Cookie": (
            f"{settings.refresh_cookie_name}={login['refresh']}; "
            f"{settings.csrf_cookie_name}={login['csrf']}"
        ),
    }


@pytest.fixture
def client():
    return TestClient(app)


def test_login_issues_access_refresh_and_csrf_cookies(client):
    user, password = _make_user()
    response = client.post(
        "/auth/login", json={"email": user["email"], "password": password}
    )
    assert response.status_code == 200
    headers = response.headers.get_list("set-cookie")

    access = next(c for c in headers if c.startswith(settings.access_cookie_name + "="))
    refresh = next(c for c in headers if c.startswith(settings.refresh_cookie_name + "="))
    csrf = next(c for c in headers if c.startswith(settings.csrf_cookie_name + "="))

    assert "HttpOnly" in access
    assert "Path=/" in access
    assert "SameSite=lax" in access
    assert "HttpOnly" in refresh
    assert "Path=/auth" in refresh
    assert "SameSite=lax" in refresh
    assert "HttpOnly" not in csrf
    assert "Path=/" in csrf

    body = response.json()
    assert "refresh_token" not in body
    assert body["csrf_token"] == response.cookies.get(settings.csrf_cookie_name)


def test_me_authenticates_from_access_cookie(client):
    user, password = _make_user()
    login = _login(user, password, client)
    fresh = TestClient(app)

    response = fresh.get(
        "/auth/me",
        headers={"Cookie": f"{settings.access_cookie_name}={login['access']}"},
    )
    assert response.status_code == 200
    assert response.json()["email"] == user["email"]


def test_me_ignores_a_stale_duplicate_access_cookie(client):
    user, password = _make_user()
    login = _login(user, password, client)
    fresh = TestClient(app)
    name = settings.access_cookie_name

    stale_first = fresh.get(
        "/auth/me", headers={"Cookie": f"{name}=not-a-token; {name}={login['access']}"}
    )
    assert stale_first.status_code == 200

    stale_last = fresh.get(
        "/auth/me", headers={"Cookie": f"{name}={login['access']}; {name}=not-a-token"}
    )
    assert stale_last.status_code == 200


def test_refresh_reads_http_only_cookie_without_a_body(client):
    user, password = _make_user()
    login = _login(user, password, client)
    fresh = TestClient(app)

    response = fresh.post("/auth/refresh", headers=_refresh_headers(login))
    assert response.status_code == 200
    body = response.json()
    assert "refresh_token" not in body
    rotated = response.cookies.get(settings.refresh_cookie_name)
    assert rotated and rotated != login["refresh"]


def test_refresh_accepts_empty_json_body_with_cookie(client):
    """The SPA used to send ``{}``; FastAPI rejected it before reading cookies."""
    user, password = _make_user()
    login = _login(user, password, client)
    fresh = TestClient(app)

    response = fresh.post("/auth/refresh", json={}, headers=_refresh_headers(login))
    assert response.status_code == 200
    assert response.json()["access_token"]


def test_refresh_rotation_and_reuse_still_revoke_the_family(client):
    user, password = _make_user()
    login = _login(user, password, client)
    fresh = TestClient(app)
    old_headers = _refresh_headers(login)

    rotated = fresh.post("/auth/refresh", headers=old_headers)
    assert rotated.status_code == 200
    new_refresh = rotated.cookies.get(settings.refresh_cookie_name)
    new_csrf = rotated.cookies.get(settings.csrf_cookie_name)
    assert new_refresh and new_refresh != login["refresh"]

    replay = fresh.post("/auth/refresh", headers=old_headers)
    assert replay.status_code == 401
    assert replay.json()["detail"] == "Refresh token reuse detected"

    # The replay revoked every session for the user, including the new token.
    after_reuse = fresh.post(
        "/auth/refresh",
        headers={
            "X-CSRF-Token": new_csrf,
            "Cookie": (
                f"{settings.refresh_cookie_name}={new_refresh}; "
                f"{settings.csrf_cookie_name}={new_csrf}"
            ),
        },
    )
    assert after_reuse.status_code == 401


def test_logout_revokes_sessions_and_clears_cookies(client):
    user, password = _make_user()
    login = _login(user, password, client)

    logout = client.post("/auth/logout", headers={"X-CSRF-Token": login["csrf"]})
    assert logout.status_code == 200

    fresh = TestClient(app)
    refresh = fresh.post("/auth/refresh", headers=_refresh_headers(login))
    assert refresh.status_code == 401


def test_refresh_without_any_credential_is_rejected_safely(client):
    fresh = TestClient(app)
    response = fresh.post("/auth/refresh")
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid refresh token"


def test_refresh_with_invalid_cookie_is_rejected_safely(client):
    fresh = TestClient(app)
    response = fresh.post(
        "/auth/refresh",
        headers={
            "X-CSRF-Token": "csrf",
            "Cookie": (
                f"{settings.refresh_cookie_name}={secrets.token_urlsafe(48)}; "
                f"{settings.csrf_cookie_name}=csrf"
            ),
        },
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid refresh token"


def test_refresh_with_expired_cookie_is_rejected_and_revoked(client):
    user, _ = _make_user()
    expired = secrets.token_urlsafe(48)
    session = storage.create_session(
        user["id"],
        expired,
        (
            datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=1)
        ).isoformat(),
    )
    fresh = TestClient(app)
    response = fresh.post(
        "/auth/refresh",
        headers={
            "X-CSRF-Token": "csrf",
            "Cookie": (
                f"{settings.refresh_cookie_name}={expired}; "
                f"{settings.csrf_cookie_name}=csrf"
            ),
        },
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Refresh token expired"
    assert storage.get_session(session["id"])["revoked"] == 1


def test_refresh_requires_csrf_for_cookie_clients(client):
    user, password = _make_user()
    login = _login(user, password, client)
    fresh = TestClient(app)

    missing = fresh.post(
        "/auth/refresh",
        headers={
            "Cookie": f"{settings.refresh_cookie_name}={login['refresh']}"
        },
    )
    assert missing.status_code == 403

    mismatched = fresh.post(
        "/auth/refresh",
        headers={
            "X-CSRF-Token": "wrong",
            "Cookie": (
                f"{settings.refresh_cookie_name}={login['refresh']}; "
                f"{settings.csrf_cookie_name}={login['csrf']}"
            ),
        },
    )
    assert mismatched.status_code == 403


def test_unsafe_cookie_requests_still_enforce_csrf(client):
    user, password = _make_user()
    login = _login(user, password, client)

    missing = client.post("/auth/logout")
    assert missing.status_code == 403


def test_duplicate_csrf_cookies_accept_a_matching_header(client):
    user, password = _make_user()
    login = _login(user, password, client)
    fresh = TestClient(app)
    name = settings.csrf_cookie_name
    access = settings.access_cookie_name

    for duplicates in (
        f"{name}=stale; {name}={login['csrf']}",
        f"{name}={login['csrf']}; {name}=stale",
    ):
        response = fresh.post(
            "/auth/logout",
            headers={
                "X-CSRF-Token": login["csrf"],
                "Cookie": f"{access}={login['access']}; {duplicates}",
            },
        )
        assert response.status_code == 200


def test_refresh_prefers_a_live_session_over_a_revoked_duplicate(client):
    user, password = _make_user()
    login = _login(user, password, client)
    revoked_token = secrets.token_urlsafe(48)
    revoked = storage.create_session(
        user["id"],
        revoked_token,
        (
            datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)
        ).isoformat(),
    )
    storage.revoke_session(revoked["id"])

    fresh = TestClient(app)
    name = settings.refresh_cookie_name
    response = fresh.post(
        "/auth/refresh",
        headers={
            "X-CSRF-Token": login["csrf"],
            "Cookie": (
                f"{name}={revoked_token}; {name}={login['refresh']}; "
                f"{settings.csrf_cookie_name}={login['csrf']}"
            ),
        },
    )
    # A stale duplicate must neither block nor falsely flag reuse.
    assert response.status_code == 200
    assert response.json()["user"]["id"] == user["id"]
    assert storage.get_session(revoked["id"])["revoked"] == 1
