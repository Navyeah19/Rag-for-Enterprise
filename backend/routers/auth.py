"""Authentication and user management API.

Endpoints: login / refresh / logout / me / change-password plus admin-only
user management. Access tokens are short-lived JWTs; refresh tokens are
opaque, stored server-side in ``sessions``, rotated on every refresh, and
revocable on logout. Passwords are stored as scrypt hashes.
"""

from __future__ import annotations

import datetime
import secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from backend.config import settings
from backend.services.security_service import (
    VALID_ROLES,
    bearer_token,
    client_ip,
    cookie_values,
    create_access_token,
    create_refresh_token,
    csrf_token_valid,
    decode_access_token,
    get_current_user,
    hash_password,
    require_roles,
    verify_password,
)
from backend.services.seed_service import seed_default_users
from backend.services.storage_service import storage

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _refresh_expiry() -> str:
    return (
        datetime.datetime.now(datetime.timezone.utc)
        + datetime.timedelta(days=settings.refresh_token_days)
    ).isoformat()


def _cookie_kwargs(path: str, *, http_only: bool) -> dict[str, Any]:
    return {
        "path": path,
        "httponly": http_only,
        "secure": settings.auth_cookie_secure,
        "samesite": settings.auth_cookie_samesite,
        "domain": settings.auth_cookie_domain,
    }


def _set_auth_cookies(
    response: Response,
    *,
    access_token: str,
    refresh_token: str,
    csrf_token: str,
) -> None:
    """Persist credentials in HttpOnly cookies and expose only the CSRF token.

    The refresh cookie is scoped to ``/auth`` so it is never sent to ordinary
    API routes. The CSRF cookie must be readable by JavaScript for the
    double-submit header, so it is deliberately not HttpOnly.
    """
    response.set_cookie(
        settings.access_cookie_name,
        access_token,
        max_age=settings.access_token_minutes * 60,
        **_cookie_kwargs("/", http_only=True),
    )
    response.set_cookie(
        settings.refresh_cookie_name,
        refresh_token,
        max_age=settings.refresh_token_days * 86400,
        **_cookie_kwargs("/auth", http_only=True),
    )
    response.set_cookie(
        settings.csrf_cookie_name,
        csrf_token,
        max_age=settings.refresh_token_days * 86400,
        **_cookie_kwargs("/", http_only=False),
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(
        settings.access_cookie_name,
        path="/",
        domain=settings.auth_cookie_domain,
    )
    response.delete_cookie(
        settings.refresh_cookie_name,
        path="/auth",
        domain=settings.auth_cookie_domain,
    )
    response.delete_cookie(
        settings.csrf_cookie_name,
        path="/",
        domain=settings.auth_cookie_domain,
    )


def _cookie_csrf_valid(request: Request) -> bool:
    # Shares the duplicate-cookie-tolerant double-submit check used by
    # cookie-authenticated API routes.
    return csrf_token_valid(request)


def _session_expired(session: dict) -> bool:
    try:
        expiry = datetime.datetime.fromisoformat(session.get("expires_at", ""))
    except (TypeError, ValueError):
        return True
    return expiry < datetime.datetime.now(datetime.timezone.utc)


def _token_pair(
    user: dict,
    request: Request,
    response: Response,
    user_agent: str | None = None,
) -> dict:
    refresh_token = create_refresh_token()
    session = storage.create_session(
        user["id"],
        refresh_token,
        _refresh_expiry(),
        user_agent=user_agent,
    )
    access_token = create_access_token(user["id"], user["role"])
    csrf_token = secrets.token_urlsafe(32)
    _set_auth_cookies(
        response,
        access_token=access_token,
        refresh_token=refresh_token,
        csrf_token=csrf_token,
    )
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": settings.access_token_minutes * 60,
        "session_id": session["id"],
        "csrf_token": csrf_token,
        "user": _public_user(user),
    }


def _public_user(user: dict) -> dict:
    memberships = storage.get_user_workspace_roles(user["id"])
    if not memberships:
        for workspace in storage.list_workspaces():
            role = storage.get_workspace_member_role(workspace["name"], user["id"])
            if role:
                memberships.append({"workspace": workspace["name"], "role": role})
    return {
        "id": user["id"],
        "email": user["email"],
        "name": user["name"],
        "role": user["role"],
        "workspaces": memberships,
    }


class LoginRequest(BaseModel):
    email: str
    password: str


class RefreshRequest(BaseModel):
    # Optional so browser clients can refresh from the HttpOnly cookie. A body
    # token remains accepted for non-browser clients during migration.
    refresh_token: str | None = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class CreateUserRequest(BaseModel):
    email: str
    password: str
    name: str = ""
    role: str = "employee"


class UpdateUserRequest(BaseModel):
    name: str | None = None
    role: str | None = None
    is_active: bool | None = None


class ResetPasswordRequest(BaseModel):
    new_password: str


@router.post("/login")
def login(request: LoginRequest, http_request: Request, response: Response):
    user = storage.get_user_credentials(request.email)
    if not user or not verify_password(request.password, user["password_hash"]):
        storage.record_audit(
            "auth.login_failed",
            user_id=user["id"] if user else None,
            resource_type="auth",
            detail={"email": request.email.strip().lower()},
            ip=client_ip(http_request),
        )
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not user.get("is_active"):
        raise HTTPException(status_code=403, detail="Account is disabled")
    storage.record_audit(
        "auth.login",
        user_id=user["id"],
        resource_type="auth",
        resource_id=user["id"],
        ip=client_ip(http_request),
    )
    return _token_pair(
        user,
        http_request,
        response,
        http_request.headers.get("user-agent"),
    )


@router.post("/refresh")
def refresh(
    http_request: Request,
    response: Response,
    request: RefreshRequest | None = None,
):
    body_token = request.refresh_token.strip() if request and request.refresh_token else None
    cookie_tokens = cookie_values(http_request, settings.refresh_cookie_name)
    # A cookie-presented refresh must also present the CSRF header. Body tokens
    # are only accepted as a one-time migration path for non-browser clients.
    if cookie_tokens and not body_token and not _cookie_csrf_valid(http_request):
        raise HTTPException(status_code=403, detail="CSRF token missing or invalid")
    presented = [body_token] if body_token else cookie_tokens
    if not presented:
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    sessions = [
        (token, session)
        for token in presented
        if (session := storage.get_session_by_refresh(token))
    ]
    if not sessions:
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    # Duplicate cookies can hold both a rotated-out and the current token; a
    # live session wins so a stale duplicate cannot trigger false reuse or
    # shadow the valid credential.
    live = next(
        (
            session
            for _, session in sessions
            if not session.get("revoked") and not _session_expired(session)
        ),
        None,
    )
    if live is None:
        revoked = next((session for _, session in sessions if session.get("revoked")), None)
        if revoked:
            # A revoked token being presented again means it leaked or was replayed.
            storage.revoke_user_sessions(revoked["user_id"])
            storage.record_audit(
                "auth.refresh_reuse_detected",
                user_id=revoked["user_id"],
                resource_type="auth",
                resource_id=revoked["user_id"],
                ip=client_ip(http_request),
            )
            _clear_auth_cookies(response)
            raise HTTPException(status_code=401, detail="Refresh token reuse detected")
        for _, session in sessions:
            storage.revoke_session(session["id"])
        _clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token expired")
    session = live
    user = storage.get_user_by_id(session["user_id"])
    if not user or not user.get("is_active"):
        _clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="User not found or inactive")
    # Rotate: the presented session is retired before a new pair is issued.
    storage.revoke_session(session["id"])
    storage.record_audit(
        "auth.refresh",
        user_id=user["id"],
        resource_type="auth",
        resource_id=user["id"],
        ip=client_ip(http_request),
    )
    return _token_pair(
        user,
        http_request,
        response,
        http_request.headers.get("user-agent"),
    )


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    user: dict = Depends(get_current_user),
):
    token = bearer_token(None, request)
    payload = decode_access_token(token) if token else None
    if not payload:
        # Cookie fallback: try every duplicate until one decodes, matching the
        # duplicate-tolerant resolution used by the auth dependencies.
        for candidate in cookie_values(request, settings.access_cookie_name):
            payload = decode_access_token(candidate)
            if payload:
                break
    session_id = None
    # Best effort: revoke the current user's active sessions.
    storage.revoke_user_sessions(user["id"])
    _clear_auth_cookies(response)
    if payload:
        session_id = payload.get("jti")
    storage.record_audit(
        "auth.logout",
        user_id=user["id"],
        resource_type="auth",
        resource_id=user["id"],
        ip=client_ip(request),
    )
    return {"message": "Logged out", "session_id": session_id}


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    return _public_user(user)


@router.post("/change-password")
def change_password(
    request: ChangePasswordRequest,
    http_request: Request,
    user: dict = Depends(get_current_user),
):
    credentials = storage.get_user_credentials(user["email"])
    if not credentials or not verify_password(request.current_password, credentials["password_hash"]):
        raise HTTPException(status_code=401, detail="Current password is incorrect")
    if len(request.new_password) < 8:
        raise HTTPException(status_code=400, detail="New password must be at least 8 characters")
    storage.update_user(user["id"], password_hash=hash_password(request.new_password))
    storage.revoke_user_sessions(user["id"])
    storage.record_audit(
        "auth.change_password",
        user_id=user["id"],
        resource_type="auth",
        resource_id=user["id"],
        ip=client_ip(http_request),
    )
    return {"message": "Password changed. Please sign in again."}


# ── Admin: user management ──────────────────────────────────────────────────


@router.get("/users")
def list_users(_: dict = Depends(require_roles("admin"))):
    return storage.list_users()


@router.post("/users")
def create_user(
    request: CreateUserRequest,
    http_request: Request,
    _: dict = Depends(require_roles("admin")),
):
    email = request.email.strip().lower()
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="A valid email is required")
    if request.role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Role must be one of: {', '.join(VALID_ROLES)}")
    if len(request.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    if storage.get_user_by_email(email):
        raise HTTPException(status_code=409, detail="A user with this email already exists")
    user = storage.create_user(
        email=email,
        password_hash=hash_password(request.password),
        name=request.name,
        role=request.role,
    )
    for workspace in storage.list_workspaces():
        storage.add_workspace_member(workspace["name"], user["id"], "admin" if request.role == "admin" else request.role)
    storage.record_audit(
        "user.created",
        user_id=_admin_id(_),
        resource_type="user",
        resource_id=user["id"],
        detail={"email": email, "role": request.role},
        ip=client_ip(http_request),
    )
    return _public_user(user)


@router.patch("/users/{user_id}")
def update_user(
    user_id: str,
    request: UpdateUserRequest,
    http_request: Request,
    admin: dict = Depends(require_roles("admin")),
):
    target = storage.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if request.role is not None and request.role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Role must be one of: {', '.join(VALID_ROLES)}")
    if user_id == admin["id"] and request.is_active is False:
        raise HTTPException(status_code=400, detail="Cannot deactivate your own account")
    updated = storage.update_user(
        user_id,
        name=request.name,
        role=request.role,
        is_active=request.is_active,
    )
    if request.role is not None:
        for workspace in storage.list_workspaces():
            storage.add_workspace_member(workspace["name"], user_id, "admin" if request.role == "admin" else request.role)
    storage.record_audit(
        "user.updated",
        user_id=admin["id"],
        resource_type="user",
        resource_id=user_id,
        detail=request.model_dump(exclude_none=True),
        ip=client_ip(http_request),
    )
    return _public_user(updated)


@router.delete("/users/{user_id}")
def delete_user(
    user_id: str,
    http_request: Request,
    admin: dict = Depends(require_roles("admin")),
):
    target = storage.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")
    storage.delete_user(user_id)
    storage.record_audit(
        "user.deleted",
        user_id=admin["id"],
        resource_type="user",
        resource_id=user_id,
        detail={"email": target["email"]},
        ip=client_ip(http_request),
    )
    return {"message": "User deleted"}


@router.post("/users/{user_id}/reset-password")
def reset_password(
    user_id: str,
    request: ResetPasswordRequest,
    http_request: Request,
    admin: dict = Depends(require_roles("admin")),
):
    target = storage.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if len(request.new_password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    storage.update_user(user_id, password_hash=hash_password(request.new_password))
    storage.revoke_user_sessions(user_id)
    storage.record_audit(
        "user.password_reset",
        user_id=admin["id"],
        resource_type="user",
        resource_id=user_id,
        ip=client_ip(http_request),
    )
    return {"message": "Password reset"}


def _admin_id(admin: dict) -> str:
    return admin.get("id", "")
