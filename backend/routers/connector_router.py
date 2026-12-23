"""Connector management API."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from backend.services import connector_service
from backend.services.security_service import get_current_user, require_rank
from backend.services.storage_service import storage

router = APIRouter(prefix="/connectors", tags=["connectors"])


class CreateConnectorRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    connector_type: str
    config: dict = {}
    workspace: str = "enterprise"


class UpdateConnectorRequest(BaseModel):
    name: str | None = None
    config: dict | None = None
    workspace: str | None = None


class SearchConnectorRequest(BaseModel):
    question: str = Field(min_length=1)


class GoogleDriveImportRequest(BaseModel):
    workspace: str = "enterprise"
    selected_items: list[dict] = Field(min_length=1, max_length=5000)


class GoogleDriveConversationImportRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=120)
    selected_items: list[dict] = Field(min_length=1, max_length=5000)
    background: bool = False


def _require_workspace_access(user: dict, workspace: str) -> None:
    if not storage.get_workspace(workspace):
        raise HTTPException(status_code=404, detail="Workspace not found")
    if user.get("role") != "admin" and not storage.get_workspace_member_role(workspace, user["id"]):
        raise HTTPException(status_code=403, detail="Not a member of this workspace")


def _require_connector_access(user: dict, connector: dict) -> None:
    """Authorization is bound to the connector's workspace, not the global role."""
    _require_workspace_access(user, connector["workspace"])


def _validated_config(connector_type: str, config: dict) -> dict:
    try:
        return connector_service.validate_connector_config(connector_type, config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _require_upload_conversation_access(user: dict, conversation_id: str) -> dict:
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.get("workspace") != "upload":
        raise HTTPException(status_code=400, detail="Google Drive imports are only supported in Upload File conversations.")
    if user.get("role") not in ("admin", "manager") and conversation.get("user_id") != user.get("id"):
        raise HTTPException(status_code=403, detail="No access to this conversation")
    return conversation


def _request_frontend_origin(request: Request) -> str | None:
    """The browser-controlled Origin header, falling back to the Referer origin."""
    origin = (request.headers.get("origin") or "").strip()
    if not origin:
        referer = (request.headers.get("referer") or "").strip()
        if referer:
            from urllib.parse import urlsplit

            parts = urlsplit(referer)
            if parts.scheme and parts.netloc:
                origin = f"{parts.scheme}://{parts.netloc}"
    return origin or None


def _oauth_result_page(result: dict, frontend_origin: str | None, return_path: str | None) -> HTMLResponse:
    """Callback page: notify the validated opener, or fall back to a same-tab redirect.

    The result never contains tokens; only a status message and the one-time
    OAuth state that the opener itself generated.
    """
    from html import escape
    import json

    message = result.get("message", "")
    encoded = json.dumps(result).replace("</", "<\\/")
    safe_message = escape(message)
    script = ""
    if frontend_origin:
        query = urlencode({
            "google_drive": "connected" if result.get("ok") else "error",
            "google_drive_message": message,
        })
        separator = "&" if return_path and "?" in return_path else "?"
        redirect_url = f"{frontend_origin}{return_path or '/'}{separator}{query}"
        script = (
            "<script>(function(){"
            f"var result={encoded};"
            f"var origin={json.dumps(frontend_origin)};"
            f"var redirect={json.dumps(redirect_url)};"
            "function finish(){"
            "if(window.opener){"
            "try{window.opener.postMessage(result,origin);window.opener.focus&&window.opener.focus();}catch(e){}"
            "setTimeout(function(){window.close();},60);"
            "setTimeout(function(){if(!window.closed){window.location.replace(redirect);}},900);"
            "}else{setTimeout(function(){window.location.replace(redirect);},700);}"
            "}"
            "finish();"
            "})();</script>"
        )
    return HTMLResponse(
        "<!doctype html><html><head><meta charset='utf-8'><meta name='referrer' content='no-referrer'>"
        "<title>Google Drive</title></head>"
        f"<body style='font:16px sans-serif;background:#0b1420;color:#d9e8f4;padding:32px'><p>{safe_message}</p>"
        f"<script type='application/json' id='querya-drive-result'>{encoded}</script>"
        f"{script}</body></html>",
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@router.get("/google-drive/oauth/start")
def google_drive_oauth_start(
    request: Request,
    workspace: str = Query(default="enterprise"),
    return_path: str | None = Query(default=None, max_length=512),
    user: dict = Depends(get_current_user),
):
    _require_workspace_access(user, workspace)
    from backend.services.google_drive_service import oauth_start

    try:
        return oauth_start(
            user["id"],
            workspace,
            frontend_origin=_request_frontend_origin(request),
            return_path=return_path,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/google-drive/oauth/callback", response_class=HTMLResponse)
async def google_drive_oauth_callback(
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
):
    """Complete OAuth in the popup and notify the opener without exposing tokens."""
    from backend.services import google_drive_service

    result = {"type": "querya:google-drive-oauth", "ok": False, "state": state}
    origin: str | None = None
    return_path: str | None = None
    if error:
        consumed = google_drive_service.oauth_cancel(state) if state else None
        if consumed:
            origin = consumed.get("frontend_origin")
            return_path = consumed.get("return_path")
        result["message"] = (
            "Google Drive authorization was cancelled."
            if error == "access_denied"
            else f"Google Drive authorization failed: {error}"
        )
    elif code and state:
        try:
            finished = await google_drive_service.oauth_finish(code, state)
            origin = finished.get("frontend_origin")
            return_path = finished.get("return_path")
            result.update({"ok": True, "message": "Google Drive connected. You can close this window."})
        except Exception as exc:
            origin = getattr(exc, "drive_frontend_origin", None)
            return_path = getattr(exc, "drive_return_path", None)
            result["message"] = str(exc)
    else:
        result["message"] = "Google Drive connection failed."
    return _oauth_result_page(result, origin, return_path)


@router.get("/google-drive/connection")
def google_drive_connection(workspace: str = Query(default="enterprise"), user: dict = Depends(get_current_user)):
    _require_workspace_access(user, workspace)
    from backend.services.google_drive_service import get_connection_status

    return {"workspace": workspace, **get_connection_status(user["id"], workspace)}


@router.get("/google-drive/files")
def google_drive_files(
    workspace: str = Query(default="enterprise"),
    parent_id: str = Query(default="root", max_length=256),
    page_token: str | None = Query(default=None, max_length=2048),
    user: dict = Depends(get_current_user),
):
    _require_workspace_access(user, workspace)
    from backend.services.google_drive_service import list_files

    try:
        return list_files(user["id"], workspace, parent_id, page_token)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Google Drive request failed: {exc}") from exc


@router.post("/google-drive/import-to-conversation")
def google_drive_import_to_conversation(
    request: GoogleDriveConversationImportRequest,
    user: dict = Depends(get_current_user),
):
    _require_workspace_access(user, "upload")
    _require_upload_conversation_access(user, request.conversation_id)
    from backend.services.google_drive_service import (
        drive_import_jobs,
        get_connection_status,
        import_selected_into_conversation,
        invalidate_folder_cache,
    )

    status = get_connection_status(user["id"], "upload")
    if not status.get("connected"):
        raise HTTPException(
            status_code=400,
            detail=status.get("message") or "Connect Google Drive in Upload File mode before importing files.",
        )

    selected_items = [
        {"id": str(item.get("id", "")), "name": str(item.get("name", ""))}
        for item in request.selected_items
    ]
    invalidate_folder_cache(user["id"], "upload")

    if request.background:
        job = drive_import_jobs.start(user["id"], request.conversation_id, selected_items)
        return {
            "conversation_id": request.conversation_id,
            "job_id": job.get("job_id"),
            "status": "started",
            "message": "Google Drive import started in the background.",
        }

    with TemporaryDirectory(prefix="querya-drive-import-") as tmpdir:
        return import_selected_into_conversation(
            user["id"],
            request.conversation_id,
            selected_items,
            Path(tmpdir),
        )


@router.get("/google-drive/import-jobs/{job_id}")
def google_drive_import_job(job_id: str, user: dict = Depends(get_current_user)):
    from backend.services.google_drive_service import drive_import_jobs

    job = drive_import_jobs.get(job_id, user["id"])
    if not job:
        raise HTTPException(status_code=404, detail="Google Drive import job not found")
    return job


@router.get("/google-drive/account")
def google_drive_account(workspace: str = Query(default="enterprise"), user: dict = Depends(get_current_user)):
    _require_workspace_access(user, workspace)
    from backend.services.google_drive_service import get_account, get_connection_status

    status = get_connection_status(user["id"], workspace)
    if not status.get("connected"):
        raise HTTPException(status_code=400, detail=status.get("message") or "Google Drive is not connected.")
    try:
        return {"workspace": workspace, **get_account(user["id"], workspace)}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not read the Google account: {exc}") from exc


@router.post("/google-drive/import")
def google_drive_import(request: GoogleDriveImportRequest, manager: dict = Depends(require_rank("manager"))):
    _require_workspace_access(manager, request.workspace)
    from backend.services.google_drive_service import is_connected

    if not is_connected(manager["id"], request.workspace):
        raise HTTPException(status_code=400, detail="Connect Google Drive before importing selected items.")
    selected_items = [{"id": str(item.get("id", "")), "name": str(item.get("name", ""))} for item in request.selected_items]
    if any(not item["id"] or len(item["id"]) > 256 for item in selected_items):
        raise HTTPException(status_code=400, detail="Every selected Drive item must have a valid id.")
    import time

    name = f"Google Drive import {time.strftime('%Y-%m-%d %H:%M:%S')}"
    connector = storage.create_connector(
        name,
        "google_drive",
        {"owner_id": manager["id"], "workspace": request.workspace, "selected_items": selected_items},
        request.workspace,
    )
    job = connector_service.start_connector_job(connector["id"], background=True)
    return {"connector": connector, "job": job, "selected_count": len(selected_items)}


@router.delete("/google-drive/connection")
def google_drive_disconnect(workspace: str = Query(default="enterprise"), user: dict = Depends(get_current_user)):
    _require_workspace_access(user, workspace)
    removed = storage.delete_google_drive_credentials(user["id"], workspace)
    return {"disconnected": removed, "workspace": workspace}


@router.post("")
def create_connector(
    request: CreateConnectorRequest,
    manager: dict = Depends(require_rank("manager")),
):
    if request.connector_type not in ("local_folder", "git", "google_drive"):
        raise HTTPException(status_code=400, detail="connector_type must be 'local_folder', 'git', or 'google_drive'")
    _require_workspace_access(manager, request.workspace)
    config = _validated_config(request.connector_type, request.config)
    if storage.get_connector_by_name(request.name):
        raise HTTPException(status_code=409, detail="A connector with this name already exists")
    connector = storage.create_connector(
        request.name, request.connector_type, config, request.workspace
    )
    return connector


@router.get("")
def list_connectors(user: dict = Depends(get_current_user)):
    if user.get("role") == "admin":
        return storage.list_connectors()
    workspaces = [
        workspace["name"]
        for workspace in storage.list_workspaces()
        if storage.get_workspace_member_role(workspace["name"], user["id"])
    ]
    result = []
    for workspace in workspaces:
        result.extend(storage.list_connectors(workspace))
    return result


@router.get("/{connector_id}")
def get_connector(connector_id: str, user: dict = Depends(get_current_user)):
    connector = storage.get_connector(connector_id)
    if not connector:
        raise HTTPException(status_code=404, detail="Connector not found")
    if user.get("role") != "admin" and not storage.get_workspace_member_role(connector["workspace"], user["id"]):
        raise HTTPException(status_code=403, detail="Not a member of this workspace")
    progress = connector_service.get_connector_progress(connector_id)
    if progress and progress.get("status") == "running":
        connector["status"] = progress.get("status", connector.get("status"))
        connector["processed_chunks"] = progress.get("processed_chunks", connector.get("processed_chunks", 0))
        connector["total_chunks"] = progress.get("total_chunks", connector.get("total_chunks", 0))
        connector["current_step"] = progress.get("current_step", connector.get("current_step", ""))
    return connector


@router.get("/{connector_id}/progress")
def get_connector_progress(connector_id: str, user: dict = Depends(get_current_user)):
    connector = storage.get_connector(connector_id)
    if not connector:
        raise HTTPException(status_code=404, detail="Connector not found")
    if user.get("role") != "admin" and not storage.get_workspace_member_role(connector["workspace"], user["id"]):
        raise HTTPException(status_code=403, detail="Not a member of this workspace")
    return connector_service.get_connector_progress(connector_id)


@router.patch("/{connector_id}")
def update_connector(
    connector_id: str,
    request: UpdateConnectorRequest,
    manager: dict = Depends(require_rank("manager")),
):
    connector = storage.get_connector(connector_id)
    if not connector:
        raise HTTPException(status_code=404, detail="Connector not found")
    _require_connector_access(manager, connector)
    if request.workspace and request.workspace != connector["workspace"]:
        _require_workspace_access(manager, request.workspace)
    config = None
    if request.config is not None:
        config = _validated_config(connector["connector_type"], request.config)
    return storage.update_connector(
        connector_id,
        name=request.name,
        config=config,
        workspace=request.workspace,
    )


@router.delete("/{connector_id}")
def delete_connector(
    connector_id: str,
    manager: dict = Depends(require_rank("manager")),
):
    connector = storage.get_connector(connector_id)
    if not connector:
        raise HTTPException(status_code=404, detail="Connector not found")
    _require_connector_access(manager, connector)
    if not storage.delete_connector(connector_id):
        raise HTTPException(status_code=404, detail="Connector not found")
    return {"message": "Connector deleted"}


@router.post("/{connector_id}/run")
def run_connector(
    connector_id: str,
    background: bool = True,
    manager: dict = Depends(require_rank("manager")),
):
    connector = storage.get_connector(connector_id)
    if not connector:
        raise HTTPException(status_code=404, detail="Connector not found")
    _require_connector_access(manager, connector)
    return connector_service.start_connector_job(connector_id, background=background)


@router.post("/{connector_id}/search")
def search_connector(
    connector_id: str,
    request: SearchConnectorRequest,
    user: dict = Depends(get_current_user),
):
    connector = storage.get_connector(connector_id)
    if not connector:
        raise HTTPException(status_code=404, detail="Connector not found")
    if user.get("role") != "admin" and not storage.get_workspace_member_role(connector["workspace"], user["id"]):
        raise HTTPException(status_code=403, detail="Not a member of this workspace")
    return connector_service.search_connector(connector_id, request.question)
