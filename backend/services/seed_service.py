"""Bootstrapping: default workspaces and seeded user accounts.

Users are provisioned from secrets supplied by the deployment environment,
never from credentials committed to the repository:

1. ``SEED_USERS_JSON`` — a JSON payload (or ``SEED_USERS_FILE``, a path to a
   JSON file that must stay outside version control). Each entry may reference
   a password environment variable via ``password_env``.
2. Environment variables — ``ADMIN_EMAIL`` / ``ADMIN_PASSWORD`` / ``ADMIN_NAME``
   plus optional manager, employee and viewer accounts.

Plaintext ``password`` keys in a seed file are rejected unless
``ALLOW_PLAINTEXT_SEED_PASSWORDS=true`` is explicitly set for a one-off local
bootstrap. Automatic seeding is disabled by default (``AUTO_SEED_USERS``),
because shipping demo accounts with known passwords is unsafe.

Existing accounts are never modified unless ``ROTATE_SEED_PASSWORDS=true`` (or
an individual entry sets ``"rotate": true``), which replaces the password hash
and revokes all sessions for that account.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from backend.config import settings
from backend.services.security_service import hash_password
from backend.services.storage_service import storage

logger = logging.getLogger(__name__)


def ensure_default_workspaces() -> None:
    storage.ensure_workspace("enterprise", "Enterprise", "Company knowledge base and documents")
    storage.ensure_workspace("upload", "Upload Workspace", "Per-conversation uploaded documents")


def _ensure_user(
    email: str,
    password: str,
    name: str,
    role: str,
    *,
    rotate: bool = False,
) -> bool:
    """Create a missing account, or rotate an existing one when requested."""
    email = (email or "").strip().lower()
    if not email or not password:
        return False
    existing = storage.get_user_by_email(email)
    if existing:
        if rotate:
            storage.update_user(existing["id"], password_hash=hash_password(password))
            storage.revoke_user_sessions(existing["id"])
            logger.info("user_password_rotated", extra={"email": email})
            return True
        return False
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
    return True


def _entry_password(entry: dict) -> str:
    """Resolve an entry's password from its environment reference.

    A plaintext ``password`` key is only honoured when the operator explicitly
    enables it; otherwise it is ignored so a committed seed file cannot
    silently provision known credentials.
    """
    env_name = str(entry.get("password_env") or "").strip()
    if env_name:
        return os.getenv(env_name, "")
    password = str(entry.get("password") or "")
    if password and not settings.allow_plaintext_seed_passwords:
        logger.warning(
            "seed_plaintext_password_rejected",
            extra={"email": str(entry.get("email") or "").strip().lower()},
        )
        return ""
    return password


def _seed_payload(payload: Any) -> int:
    users = payload.get("users") if isinstance(payload, dict) else payload
    if not isinstance(users, list):
        return 0
    changed = 0
    for entry in users:
        if not isinstance(entry, dict):
            continue
        rotate = bool(entry.get("rotate")) or settings.rotate_seed_passwords
        if _ensure_user(
            str(entry.get("email") or ""),
            _entry_password(entry),
            str(entry.get("name") or ""),
            str(entry.get("role") or "viewer"),
            rotate=rotate,
        ):
            changed += 1
    return changed


def _seed_from_file() -> int:
    if settings.seed_users_json:
        try:
            return _seed_payload(json.loads(settings.seed_users_json))
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning("seed_json_invalid", extra={"error": str(exc)})
            return 0
    path = Path(settings.seed_users_file)
    if not path.exists():
        return 0
    try:
        return _seed_payload(json.loads(path.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("seed_file_invalid", extra={"error": str(exc)})
        return 0


def _seed_from_env() -> int:
    changed = 0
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
            rotate=settings.rotate_seed_passwords,
        ):
            changed += 1
    return changed


def seed_default_users() -> int:
    """Create missing users or rotate passwords. Returns accounts changed."""
    ensure_default_workspaces()
    changed = _seed_from_file()
    changed += _seed_from_env()
    if changed:
        logger.info("users_seeded", extra={"users_changed": changed})
    return changed
