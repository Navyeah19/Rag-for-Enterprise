"""Administrative API: audit trail, agent decision log, email log, and system
statistics. Every endpoint requires the ``admin`` role.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from backend.services.security_service import require_roles
from backend.services.storage_service import storage

router = APIRouter(prefix="/admin", tags=["Admin"])

_admin = require_roles("admin")


@router.get("/stats")
def system_stats(_: dict = Depends(_admin)):
    return {
        "users": len(storage.list_users()),
        "conversations": storage.count_conversations(),
        "messages": sum(len(storage.get_messages(c["id"])) for c in storage.list_conversations(limit=10000)),
        "kb_documents": len(storage.list_kb_documents()),
        "memory_entries": len(storage.list_memory_entries()),
        "email_log_entries": len(storage.list_email_log(limit=10000)),
        "agent_events": len(storage.list_agent_events(limit=10000)),
        "audit_events": len(storage.list_audit_events(limit=10000)),
        "connectors": len(storage.list_connectors()),
        "workspaces": len(storage.list_workspaces()),
    }


@router.get("/audit")
def audit_log(
    user_id: str | None = None,
    action: str | None = None,
    resource_type: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    _: dict = Depends(_admin),
):
    return storage.list_audit_events(
        user_id=user_id, action=action, resource_type=resource_type, limit=limit
    )


@router.get("/agent-events")
def agent_events(
    conversation_id: str | None = None,
    risk_level: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    _: dict = Depends(_admin),
):
    return storage.list_agent_events(
        conversation_id=conversation_id, risk_level=risk_level, limit=limit
    )


@router.get("/email-log")
def email_log(
    user_id: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    _: dict = Depends(_admin),
):
    return storage.list_email_log(user_id=user_id, limit=limit)


@router.delete("/sessions/expired")
def purge_expired_sessions(_: dict = Depends(_admin)):
    return {"deleted": storage.delete_expired_sessions()}
