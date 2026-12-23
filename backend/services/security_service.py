"""Security primitives: password hashing, JWT, refresh tokens, RBAC.

Everything uses the Python standard library (hashlib.scrypt, hmac, secrets)
so the platform has no extra authentication dependency. Roles are ordered by
privilege: viewer < employee < manager < admin. Access is enforced through
FastAPI dependencies declared on each protected endpoint.

The JWT secret comes from configuration (``JWT_SECRET_KEY``). If it is not
set, a process-local random key is generated so development keeps working,
with a warning logged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from typing import Any, Callable
from urllib.parse import unquote

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.config import settings
from backend.services.storage_service import storage

logger = logging.getLogger(__name__)

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1

ROLE_HIERARCHY: dict[str, int] = {
    "viewer": 0,
    "employee": 1,
    "manager": 2,
    "admin": 3,
}
VALID_ROLES = tuple(ROLE_HIERARCHY)

_bearer = HTTPBearer(auto_error=False)

_secret = settings.jwt_secret_key
if not _secret:
    _secret = secrets.token_urlsafe(48)
    logger.warning("jwt_secret_missing", extra={"detail": "JWT_SECRET_KEY not set; using an ephemeral process-local secret."})


def hash_password(password: str) -> str:
    """Hash a password with scrypt and a per-user random salt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P
    )
    return "$".join(
        [
            "scrypt",
            str(_SCRYPT_N),
            str(_SCRYPT_R),
            str(_SCRYPT_P),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        ]
    )


def verify_password(password: str, stored: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash."""
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n),
            r=int(r),
            p=int(p),
        )
        return hmac.compare_digest(digest, expected)
    except (ValueError, TypeError):
        return False


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


# Only symmetric HMAC algorithms are supported; config rejects anything else,
# but signing and verification also fail closed here so the invariant does not
# depend on the caller having validated the setting.
_ALGORITHM_HASHES = {
    "HS256": hashlib.sha256,
    "HS384": hashlib.sha384,
    "HS512": hashlib.sha512,
}


def _sign(payload_b64: str, algorithm: str | None = None) -> str:
    algorithm = (algorithm or settings.jwt_algorithm).upper()
    digestmod = _ALGORITHM_HASHES.get(algorithm)
    if digestmod is None:
        raise ValueError(f"Unsupported JWT algorithm: {algorithm!r}")
    message = payload_b64.encode("ascii")
    digest = hmac.new(_secret.encode("utf-8"), message, digestmod).digest()
    return _b64url_encode(digest)


def create_access_token(user_id: str, role: str) -> str:
    now = int(time.time())
    algorithm = settings.jwt_algorithm
    header = {"alg": algorithm, "typ": "JWT"}
    payload = {
        "sub": user_id,
        "role": role,
        "iat": now,
        "exp": now + settings.access_token_minutes * 60,
        "jti": secrets.token_urlsafe(16),
    }
    header_b64 = _b64url_encode(json.dumps(header).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload).encode("utf-8"))
    signature = _sign(f"{header_b64}.{payload_b64}", algorithm)
    return f"{header_b64}.{payload_b64}.{signature}"


def decode_access_token(token: str) -> dict | None:
    """Return the JWT payload or None if invalid, expired, or mis-signed.

    The header algorithm must match ``settings.jwt_algorithm`` exactly: a token
    minted with any other algorithm is rejected rather than re-signed with the
    configured one, so an algorithm substitution can never validate.
    """
    if not isinstance(token, str) or not token:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    header_b64, payload_b64, signature = parts
    if not header_b64 or not payload_b64 or not signature:
        return None
    try:
        header = json.loads(_b64url_decode(header_b64))
    except (ValueError, TypeError):
        return None
    if not isinstance(header, dict):
        return None
    if str(header.get("alg", "")).upper() != settings.jwt_algorithm:
        return None
    try:
        expected = _sign(f"{header_b64}.{payload_b64}", settings.jwt_algorithm)
    except (ValueError, TypeError):
        return None
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(_b64url_decode(payload_b64))
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    try:
        expires_at = int(payload.get("exp", 0))
    except (TypeError, ValueError):
        return None
    if expires_at < int(time.time()):
        return None
    return payload


def create_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def role_rank(role: str) -> int:
    return ROLE_HIERARCHY.get(role, ROLE_HIERARCHY["viewer"])


def has_role(user: dict, required: str) -> bool:
    return role_rank(user.get("role", "viewer")) >= role_rank(required)


_SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}
CSRF_HEADER = "X-CSRF-Token"


def cookie_values(request: Request | None, name: str) -> list[str]:
    """Return every value sent for a cookie name, including duplicates.

    Browsers can hold same-name cookies under different paths or domains and
    send several in one ``Cookie`` header; ``request.cookies`` collapses them
    into a single value, which may be a stale leftover. Reading the raw header
    lets callers validate all candidates instead of trusting whichever one the
    parser happened to keep.
    """
    if request is None:
        return []
    raw = request.headers.get("cookie") or ""
    values: list[str] = []
    for part in raw.split(";"):
        key, separator, value = part.strip().partition("=")
        if separator and key.strip() == name:
            decoded = unquote(value.strip().strip('"'))
            if decoded:
                values.append(decoded)
    return values


def bearer_token(credentials: Any, request: Request) -> str | None:
    """Extract a Bearer token from parsed credentials or the raw header.

    Shared by authentication dependencies and the logout endpoint so both
    accept the same scheme casing and spacing rules.
    """
    if (
        isinstance(credentials, HTTPAuthorizationCredentials)
        and credentials.scheme.lower() == "bearer"
        and credentials.credentials
    ):
        return credentials.credentials
    auth_hdr = request.headers.get("Authorization") or request.headers.get("authorization")
    if auth_hdr and auth_hdr.lower().startswith("bearer "):
        token = auth_hdr.split(" ", 1)[1].strip()
        return token or None
    return None


def csrf_token_valid(request: Request) -> bool:
    """Double-submit check: the header must match a CSRF cookie value.

    Any cookie value is accepted so that a duplicated cookie cannot shadow the
    one the SPA echoed, while the header is still required to match a value the
    server issued.
    """
    header_value = request.headers.get(CSRF_HEADER)
    if not header_value:
        return False
    return any(
        hmac.compare_digest(header_value, cookie_value)
        for cookie_value in cookie_values(request, settings.csrf_cookie_name)
    )


def _enforce_csrf(request: Request) -> None:
    """Double-submit CSRF check for cookie-authenticated unsafe requests.

    Bearer-authenticated API clients are not vulnerable to browser CSRF and are
    exempt. A cookie-authenticated POST/PUT/PATCH/DELETE must echo the CSRF
    cookie in the ``X-CSRF-Token`` header.
    """
    if request.method.upper() in _SAFE_METHODS:
        return
    if not csrf_token_valid(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF token missing or invalid",
        )


def _resolve_user(token: str) -> dict | None:
    payload = decode_access_token(token)
    if not payload:
        return None
    user = storage.get_user_by_id(payload.get("sub", ""))
    if not user or not user.get("is_active"):
        return None
    return user


def _cookie_session_user(request: Request) -> dict | None:
    """Resolve a cookie-authenticated request, tolerating duplicate cookies."""
    tokens = cookie_values(request, settings.access_cookie_name)
    if not tokens:
        return None
    _enforce_csrf(request)
    for token in tokens:
        user = _resolve_user(token)
        if user:
            return user
    return None


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict:
    """Resolve the authenticated user from a bearer header or HttpOnly cookie."""
    token = bearer_token(credentials, request)
    if token:
        user = _resolve_user(token)
        if user:
            return user
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if cookie_values(request, settings.access_cookie_name):
        user = _cookie_session_user(request)
        if user:
            return user
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_optional_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict | None:
    """FastAPI dependency that resolves the user or returns None."""
    token = bearer_token(credentials, request)
    if token:
        return _resolve_user(token)
    return _cookie_session_user(request)


def conversation_access_allowed(conversation: dict | None, user: dict) -> bool:
    """Authorization for loading a conversation and its transcript.

    Admins may access any conversation. Everyone else must belong to the
    conversation's workspace; owners may access their own conversation, and
    managers may access any conversation inside a workspace they belong to.
    """
    if not conversation or not user:
        return False
    if user.get("role") == "admin":
        return True
    user_id = user.get("id")
    if not user_id:
        return False
    workspace = conversation.get("workspace")
    if workspace and not storage.get_workspace_member_role(workspace, user_id):
        return False
    if conversation.get("user_id") == user_id:
        return True
    return user.get("role") == "manager"


def require_roles(*allowed: str) -> Callable[..., dict]:
    """Dependency factory requiring the user to hold one of the given roles."""

    def _checker(user: dict = Depends(get_current_user)) -> dict:
        if user.get("role") not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role: {', '.join(allowed)}",
            )
        return user

    return _checker


def require_rank(min_role: str) -> Callable[..., dict]:
    """Dependency factory requiring the user's role to be at or above ``min_role``."""

    def _checker(user: dict = Depends(get_current_user)) -> dict:
        if not has_role(user, min_role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires at least role: {min_role}",
            )
        return user

    return _checker


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""
