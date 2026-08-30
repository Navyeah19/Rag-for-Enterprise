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


def _sign(payload_b64: str) -> str:
    message = payload_b64.encode("ascii")
    digest = hmac.new(_secret.encode("utf-8"), message, hashlib.sha256).digest()
    return _b64url_encode(digest)


def create_access_token(user_id: str, role: str) -> str:
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "role": role,
        "iat": now,
        "exp": now + settings.access_token_minutes * 60,
        "jti": secrets.token_urlsafe(16),
    }
    header_b64 = _b64url_encode(json.dumps(header).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload).encode("utf-8"))
    signature = _sign(f"{header_b64}.{payload_b64}")
    return f"{header_b64}.{payload_b64}.{signature}"


def decode_access_token(token: str) -> dict | None:
    """Return the JWT payload or None if invalid/expired."""
    try:
        header_b64, payload_b64, signature = token.split(".")
    except ValueError:
        return None
    expected = _sign(f"{header_b64}.{payload_b64}")
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(_b64url_decode(payload_b64))
    except (json.JSONDecodeError, TypeError):
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return payload


def create_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def role_rank(role: str) -> int:
    return ROLE_HIERARCHY.get(role, ROLE_HIERARCHY["viewer"])


def has_role(user: dict, required: str) -> bool:
    return role_rank(user.get("role", "viewer")) >= role_rank(required)


def _extract_token(request: Request | None, credentials: Any = None) -> str | None:
    if isinstance(credentials, HTTPAuthorizationCredentials) and credentials.scheme.lower() == "bearer" and credentials.credentials:
        return credentials.credentials
    if request is not None:
        token_param = request.query_params.get("token")
        if token_param:
            return token_param
        auth_hdr = request.headers.get("Authorization") or request.headers.get("authorization")
        if auth_hdr and auth_hdr.lower().startswith("bearer "):
            return auth_hdr.split(" ", 1)[1].strip()
    return None


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict:
    """FastAPI dependency that resolves the authenticated user from bearer header or secure token param."""
    token = _extract_token(request, credentials)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = storage.get_user_by_id(payload.get("sub", ""))
    if not user or not user.get("is_active"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )
    return user


def get_optional_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict | None:
    """FastAPI dependency that resolves the user or returns None."""
    token = _extract_token(request, credentials)
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload:
        return None
    user = storage.get_user_by_id(payload.get("sub", ""))
    if not user or not user.get("is_active"):
        return None
    return user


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
