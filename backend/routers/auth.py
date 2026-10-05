"""Authentication and user management API.

Endpoints: login / refresh / logout / me / change-password plus admin-only
user management. Access tokens are short-lived JWTs; refresh tokens are
opaque, stored server-side in ``sessions``, rotated on every refresh, and
revocable on logout. Passwords are stored as scrypt hashes.
"""

from __future__ import annotations

import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from backend.config import settings
from backend.services.security_service import (
    VALID_ROLES,
    client_ip,
    create_access_token,
    create_refresh_token,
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


def _token_pair(user: dict, request: Request, user_agent: str | None = None) -> dict:
    refresh_token = create_refresh_token()
    session = storage.create_session(
        user["id"],
        refresh_token,
        _refresh_expiry(),
        user_agent=user_agent,
    )
    return {
        "access_token": create_access_token(user["id"], user["role"]),
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.access_token_minutes * 60,
        "session_id": session["id"],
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
    refresh_token: str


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
def login(request: LoginRequest, http_request: Request):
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
    return _token_pair(user, http_request, http_request.headers.get("user-agent"))


@router.post("/refresh")
def refresh(request: RefreshRequest, http_request: Request):
    session = storage.get_session_by_refresh(request.refresh_token)
    if not session or session.get("revoked"):
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    expiry = session.get("expires_at", "")
    try:
        expired = datetime.datetime.fromisoformat(expiry) < datetime.datetime.now(
            datetime.timezone.utc
        )
    except ValueError:
        expired = True
    if expired:
        storage.revoke_session(session["id"])
        raise HTTPException(status_code=401, detail="Refresh token expired")
    user = storage.get_user_by_id(session["user_id"])
    if not user or not user.get("is_active"):
        raise HTTPException(status_code=401, detail="User not found or inactive")
    storage.revoke_session(session["id"])
    storage.record_audit(
        "auth.refresh",
        user_id=user["id"],
        resource_type="auth",
        resource_id=user["id"],
        ip=client_ip(http_request),
    )
    return _token_pair(user, http_request, http_request.headers.get("user-agent"))


@router.post("/logout")
def logout(request: Request, user: dict = Depends(get_current_user)):
    token = request.headers.get("authorization", "").replace("Bearer ", "")
    payload = decode_access_token(token)
    session_id = None
    # Best effort: revoke the current user's active sessions.
    storage.revoke_user_sessions(user["id"])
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
