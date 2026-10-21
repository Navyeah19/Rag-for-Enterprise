"""Bootstrapping: default workspaces and seeded user accounts.

Users are provisioned from configuration, never from hardcoded names in code:

1. ``SEED_USERS_FILE`` — a JSON file (default ``data/seed_users.json``) with a
   list of ``{"email", "password", "name", "role"}`` objects. This file is the
   recommended way to provision multiple roles (admin / manager / employee /
   viewer) on a fresh deployment.
2. Fallback environment variables — ``ADMIN_EMAIL`` / ``ADMIN_PASSWORD`` /
   ``ADMIN_NAME`` (plus optional ``MANAGER_EMAIL``, ``EMPLOYEE_EMAIL``,
   ``VIEWER_EMAIL`` accounts).

Seeding only creates accounts that do not already exist, so passwords can be
rotated later without clobbering user edits. The data-plane workspaces
(``enterprise`` and ``upload``) are always registered.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from backend.config import settings
from backend.services.security_service import hash_password
from backend.services.storage_service import storage

logger = logging.getLogger(__name__)


def ensure_default_workspaces() -> None:
    storage.ensure_workspace("enterprise", "Enterprise", "Company knowledge base and documents")
    storage.ensure_workspace("upload", "Upload Workspace", "Per-conversation uploaded documents")


def _ensure_user(email: str, password: str, name: str, role: str) -> dict | None:
    email = (email or "").strip().lower()
    if not email or not password:
        return None
    existing = storage.get_user_by_email(email)
    if existing:
        return existing
    user = storage.create_user(
        email=email,
        password_hash=hash_password(password),
        name=name or email.split("@")[0],
        role=role,
        is_active=True,
    )
    for workspace in storage.list_workspaces():
        storage.add_workspace_member(workspace["name"], user["id"], "admin" if role == "admin" else role)
    logger.info("user_seeded", extra={"email": email, "role": role})
    return user


def _seed_from_file() -> int:
    path = Path(settings.seed_users_file)
    if not path.exists():
        return 0
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("seed_file_invalid", extra={"error": str(exc)})
        return 0
    users = payload.get("users") if isinstance(payload, dict) else payload
    if not isinstance(users, list):
        return 0
    created = 0
    for entry in users:
        if _ensure_user(
            entry.get("email", ""),
            entry.get("password", ""),
            entry.get("name", ""),
            entry.get("role", "viewer"),
        ):
            created += 1
    return created


def _seed_from_env() -> int:
    created = 0
    env_accounts = [
        ("ADMIN_EMAIL", "ADMIN_PASSWORD", "ADMIN_NAME", "admin"),
        ("MANAGER_EMAIL", "MANAGER_PASSWORD", "MANAGER_NAME", "manager"),
        ("EMPLOYEE_EMAIL", "EMPLOYEE_PASSWORD", "EMPLOYEE_NAME", "employee"),
        ("VIEWER_EMAIL", "VIEWER_PASSWORD", "VIEWER_NAME", "viewer"),
    ]
    for email_key, password_key, name_key, role in env_accounts:
        if _ensure_user(
            os.getenv(email_key, ""),
            os.getenv(password_key, ""),
            os.getenv(name_key, ""),
            role,
        ):
            created += 1
    return created


def seed_default_users() -> int:
    """Create any missing default users. Returns the number of new accounts."""
    ensure_default_workspaces()
    created = _seed_from_file()
    created += _seed_from_env()
    if created:
        logger.info("users_seeded", extra={"users_created": created})
    return created
