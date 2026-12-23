"""JWT Bearer authentication tests.

The platform keeps a hybrid auth model: an ``Authorization: Bearer`` header is
checked first, HttpOnly cookies remain a fallback for browser navigation and
direct file URLs. These tests pin the Bearer contract end to end: login issues
a verifiable token with the configured lifetime, Bearer-only and cookie-only
requests both work, an explicitly supplied invalid Bearer never falls back to
a cookie, and malformed/tampered/expired/algorithm-mismatched tokens are 401.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from backend import config
from backend.app import app
from backend.config import settings
from backend.routers import auth as auth_router
from backend.services import security_service as security
from backend.services.security_service import hash_password
from backend.services.storage_service import storage


def _suffix() -> str:
    return uuid.uuid4().hex[:10]


def _make_user(role: str = "employee") -> tuple[dict, str]:
    suffix = _suffix()
    password = f"Bearer-{suffix}-pass"
    user = storage.create_user(
        email=f"bearer-{suffix}@example.com",
        password_hash=hash_password(password),
        name="bearer test",
        role=role,
    )
    return user, password


def _login(client: TestClient, user: dict, password: str) -> dict:
    response = client.post(
        "/auth/login", json={"email": user["email"], "password": password}
    )
    assert response.status_code == 200
    return response.json()


def _forge(user: dict, *, expires_in: int, algorithm: str | None = None) -> str:
    """Mint a token directly so expiry and algorithm can be varied."""
    algorithm = algorithm or settings.jwt_algorithm
    now = int(time.time())
    header = {"alg": algorithm, "typ": "JWT"}
    payload = {
        "sub": user["id"],
        "role": user.get("role", "employee"),
        "iat": now,
        "exp": now + expires_in,
        "jti": "forged",
    }
    header_b64 = security._b64url_encode(json.dumps(header).encode("utf-8"))
    payload_b64 = security._b64url_encode(json.dumps(payload).encode("utf-8"))
    signature = security._sign(f"{header_b64}.{payload_b64}", algorithm)
    return f"{header_b64}.{payload_b64}.{signature}"


def _other_algorithm() -> str:
    return next(alg for alg in config.HMAC_ALGORITHMS if alg != settings.jwt_algorithm)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def fifteen_minute_tokens(monkeypatch):
    """Pin the lifetime to 15 minutes regardless of the local .env."""
    fifteen = replace(settings, access_token_minutes=15)
    monkeypatch.setattr(security, "settings", fifteen)
    monkeypatch.setattr(auth_router, "settings", fifteen)
    yield fifteen


# ── Configuration ───────────────────────────────────────────────────────────


def test_access_token_minutes_prefers_canonical_name(monkeypatch):
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "15")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_MINUTES", "45")
    assert config._access_token_minutes() == 15


def test_access_token_minutes_honours_legacy_alias(monkeypatch):
    monkeypatch.delenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", raising=False)
    monkeypatch.setenv("JWT_ACCESS_TOKEN_MINUTES", "20")
    assert config._access_token_minutes() == 20


def test_access_token_minutes_defaults_to_fifteen(monkeypatch):
    monkeypatch.delenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", raising=False)
    monkeypatch.delenv("JWT_ACCESS_TOKEN_MINUTES", raising=False)
    assert config._access_token_minutes() == 15


def test_algorithm_is_normalised_and_restricted(monkeypatch):
    monkeypatch.setenv("JWT_ALGORITHM", "hs512")
    assert config._hmac_algorithm() == "HS512"
    for unsupported in ("RS256", "none", "HS1"):
        monkeypatch.setenv("JWT_ALGORITHM", unsupported)
        with pytest.raises(ValueError):
            config._hmac_algorithm()


def test_signing_uses_the_configured_algorithm(monkeypatch):
    monkeypatch.setattr(
        security, "settings", replace(settings, jwt_algorithm="HS384")
    )
    token = security.create_access_token("user-1", "admin")
    header = json.loads(security._b64url_decode(token.split(".")[0]))
    assert header["alg"] == "HS384"
    assert security.decode_access_token(token)["sub"] == "user-1"


def test_unsupported_algorithm_fails_closed(monkeypatch):
    token = security.create_access_token("user-1", "admin")
    monkeypatch.setattr(
        security, "settings", replace(settings, jwt_algorithm="RS256")
    )
    assert security.decode_access_token(token) is None
    with pytest.raises(ValueError):
        security.create_access_token("user-1", "admin")


# ── Login issues a usable Bearer token ──────────────────────────────────────


def test_login_returns_a_verifiable_access_token(client, fifteen_minute_tokens):
    user, password = _make_user()
    body = _login(client, user, password)

    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900
    token = body["access_token"]
    payload = security.decode_access_token(token)
    assert payload["sub"] == user["id"]
    assert payload["role"] == "employee"
    assert payload["exp"] - payload["iat"] == 900
    serialized = json.dumps(body)
    if settings.jwt_secret_key:
        assert settings.jwt_secret_key not in serialized


def test_bearer_only_request_authenticates(client):
    user, password = _make_user()
    token = _login(client, user, password)["access_token"]

    fresh = TestClient(app)
    response = fresh.get(
        "/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    assert response.json()["email"] == user["email"]


def test_cookie_only_request_still_authenticates(client):
    user, password = _make_user()
    _login(client, user, password)
    access = client.cookies.get(settings.access_cookie_name)

    fresh = TestClient(app)
    response = fresh.get(
        "/auth/me", headers={"Cookie": f"{settings.access_cookie_name}={access}"}
    )
    assert response.status_code == 200
    assert response.json()["email"] == user["email"]


# ── Rejected tokens ─────────────────────────────────────────────────────────


def test_malformed_bearer_is_rejected(client):
    fresh = TestClient(app)
    for value in ("", "garbage", "not.a.jwt", "a.b"):
        response = fresh.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {value}"} if value else {},
        )
        assert response.status_code == 401


def test_tampered_signature_is_rejected(client):
    user, password = _make_user()
    token = _login(client, user, password)["access_token"]
    header, payload, signature = token.split(".")
    tampered = f"{header}.{payload}.{signature[:-2]}AA"

    response = client.get(
        "/auth/me", headers={"Authorization": f"Bearer {tampered}"}
    )
    assert response.status_code == 401


def test_expired_bearer_is_rejected(client):
    user, _ = _make_user()
    expired = _forge(user, expires_in=-5)

    response = client.get(
        "/auth/me", headers={"Authorization": f"Bearer {expired}"}
    )
    assert response.status_code == 401


def test_algorithm_mismatched_bearer_is_rejected(client):
    user, _ = _make_user()
    mismatched = _forge(user, expires_in=300, algorithm=_other_algorithm())

    response = client.get(
        "/auth/me", headers={"Authorization": f"Bearer {mismatched}"}
    )
    assert response.status_code == 401


def test_invalid_bearer_does_not_fall_back_to_a_valid_cookie(client):
    user, password = _make_user()
    token = _login(client, user, password)["access_token"]
    access = client.cookies.get(settings.access_cookie_name)

    fresh = TestClient(app)
    response = fresh.get(
        "/auth/me",
        headers={
            "Authorization": "Bearer not-a-real-token",
            "Cookie": f"{settings.access_cookie_name}={access}",
        },
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or expired token"
    assert token


# ── Logout, CSRF, and refresh interaction ───────────────────────────────────


def test_logout_accepts_a_bearer_token_without_csrf(client):
    user, password = _make_user()
    body = _login(client, user, password)
    refresh = client.cookies.get(settings.refresh_cookie_name)

    response = client.post(
        "/auth/logout",
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )
    assert response.status_code == 200

    fresh = TestClient(app)
    replay = fresh.post(
        "/auth/refresh",
        headers={
            "X-CSRF-Token": body["csrf_token"],
            "Cookie": (
                f"{settings.refresh_cookie_name}={refresh}; "
                f"{settings.csrf_cookie_name}={body['csrf_token']}"
            ),
        },
    )
    # The session was revoked, so the captured refresh token is now dead.
    assert replay.status_code == 401


def test_logout_bearer_scheme_is_case_insensitive(client):
    user, password = _make_user()
    token = _login(client, user, password)["access_token"]

    response = client.post(
        "/auth/logout", headers={"Authorization": f"bearer {token}"}
    )
    assert response.status_code == 200


def test_cookie_write_without_csrf_is_still_rejected(client):
    user, password = _make_user()
    _login(client, user, password)

    response = client.post("/auth/logout")
    assert response.status_code == 403


def test_refresh_replaces_the_access_token(client):
    user, password = _make_user()
    body = _login(client, user, password)
    refresh = client.cookies.get(settings.refresh_cookie_name)

    fresh = TestClient(app)
    refreshed = fresh.post(
        "/auth/refresh",
        headers={
            "X-CSRF-Token": body["csrf_token"],
            "Cookie": (
                f"{settings.refresh_cookie_name}={refresh}; "
                f"{settings.csrf_cookie_name}={body['csrf_token']}"
            ),
        },
    )
    assert refreshed.status_code == 200
    new_token = refreshed.json()["access_token"]
    assert new_token != body["access_token"]
    assert security.decode_access_token(new_token)["sub"] == user["id"]
