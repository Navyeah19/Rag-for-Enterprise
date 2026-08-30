"""Audit logging: structured event records plus a request-level middleware.

Sensitive actions (login, KB mutations, connectors, user management, email
sends) are recorded explicitly at the call site. The middleware adds a
best-effort request trail for every non-GET request so admins can trace who
did what and when.
"""

from __future__ import annotations

import logging
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from backend.services.security_service import decode_access_token
from backend.services.storage_service import storage

logger = logging.getLogger(__name__)

_SKIP_PATHS = {"/auth/login", "/auth/refresh", "/health"}


def record(
    action: str,
    resource_type: str | None = None,
    resource_id: str | None = None,
    detail: dict[str, Any] | None = None,
    user_id: str | None = None,
    ip: str | None = None,
) -> None:
    try:
        storage.record_audit(
            action=action,
            user_id=user_id,
            resource_type=resource_type,
            resource_id=resource_id,
            detail=detail,
            ip=ip,
        )
    except Exception as exc:  # pragma: no cover - audit must never crash the request
        logger.error("audit_write_failed", extra={"action": action, "error": str(exc)})


def _user_id_from_request(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return None
    payload = decode_access_token(auth[7:].strip())
    return payload.get("sub") if payload else None


class AuditMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        path = request.url.path
        method = request.method.upper()
        if method == "GET" or path in _SKIP_PATHS:
            return response
        record(
            action=f"http.{method.lower()}",
            resource_type="api",
            resource_id=path,
            detail={"status": response.status_code},
            user_id=_user_id_from_request(request),
            ip=request.client.host if request.client else None,
        )
        return response
