"""Connector management API."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Depends, HTTPException, Query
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


def _require_workspace_access(user: dict, workspace: str) -> None:
    if not storage.get_workspace(workspace):
        raise HTTPException(status_code=404, detail="Workspace not found")
    if user.get("role") != "admin" and not storage.get_workspace_member_role(workspace, user["id"]):
        raise HTTPException(status_code=403, detail="Not a member of this workspace")


def _require_upload_conversation_access(user: dict, conversation_id: str) -> dict:
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.get("workspace") != "upload":
        raise HTTPException(status_code=400, detail="Google Drive imports are only supported in Upload File conversations.")
    if user.get("role") not in ("admin", "manager") and conversation.get("user_id") != user.get("id"):
        raise HTTPException(status_code=403, detail="No access to this conversation")
    return conversation


@router.get("/google-drive/oauth/start")
def google_drive_oauth_start(
    workspace: str = Query(default="enterprise"),
    user: dict = Depends(get_current_user),
):
    _require_workspace_access(user, workspace)
    from backend.services.google_drive_service import oauth_start

    try:
        return {"authorization_url": oauth_start(user["id"], workspace)}
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/google-drive/oauth/callback", response_class=HTMLResponse)
async def google_drive_oauth_callback(code: str = "", state: str = "", error: str = ""):
    """Complete OAuth in the popup and notify the opener without exposing tokens."""
    from html import escape
    import json

    result = {"type": "querya:google-drive-oauth", "ok": False}
    message = error or "Google Drive connection failed."
    if code and state and not error:
        try:
            from backend.services.google_drive_service import oauth_finish

            result.update({"ok": True, **await oauth_finish(code, state)})
            message = "Google Drive connected. You can close this window."
        except Exception as exc:
            message = str(exc)
    result["message"] = message
    encoded = json.dumps(result).replace("</", "<\\/")
    safe_message = escape(message)
    return HTMLResponse(
        "<!doctype html><html><head><meta charset='utf-8'><title>Google Drive</title></head>"
        f"<body style='font:16px sans-serif;background:#0b1420;color:#d9e8f4;padding:32px'><p>{safe_message}</p>"
        f"<script>if(window.opener){{window.opener.postMessage({encoded}, window.location.origin);window.close();}}</script></body></html>"
    )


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
    from backend.services.google_drive_service import download_selected, get_connection_status
    from backend.services.upload_workspace_service import upload_file

    status = get_connection_status(user["id"], "upload")
    if not status.get("connected"):
        raise HTTPException(
            status_code=400,
            detail=status.get("message") or "Connect Google Drive in Upload File mode before importing files.",
        )

    imported: list[dict] = []
    failed: list[dict] = []
    with TemporaryDirectory(prefix="querya-drive-import-") as tmpdir:
        downloaded, download_failures = download_selected(
            user["id"],
            "upload",
            request.selected_items,
            Path(tmpdir),
        )
        failed.extend(download_failures)
        for file_path in downloaded:
            try:
                result = upload_file(
                    request.conversation_id,
                    file_path.name,
                    file_path.read_bytes(),
                )
                file_info = result.get("file") or {}
                if result.get("status") == "indexed":
                    if file_info.get("id"):
                        storage.merge_file_metadata(
                            file_info["id"],
                            {
                                "source": "google_drive",
                                "workspace": "upload",
                                "google_drive": {
                                    "imported_via": "google_drive",
                                    "original_name": file_path.name,
                                },
                            },
                        )
                    imported.append(
                        {
                            "filename": file_path.name,
                            "size": file_path.stat().st_size,
                            "chunks_indexed": result.get("chunks_indexed", 0),
                            "message": result.get("message", "Imported successfully."),
                        }
                    )
                else:
                    failed.append(
                        {
                            "file_name": file_path.name,
                            "error": result.get("message", "Import failed."),
                        }
                    )
            except Exception as exc:
                failed.append({"file_name": file_path.name, "error": str(exc)})

    return {
        "conversation_id": request.conversation_id,
        "imported_count": len(imported),
        "failed_count": len(failed),
        "imported_files": imported,
        "failed_files": failed,
    }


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
    if not storage.get_workspace(request.workspace):
        raise HTTPException(status_code=404, detail="Workspace not found")
    if storage.get_connector_by_name(request.name):
        raise HTTPException(status_code=409, detail="A connector with this name already exists")
    connector = storage.create_connector(
        request.name, request.connector_type, request.config, request.workspace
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
    if request.workspace and not storage.get_workspace(request.workspace):
        raise HTTPException(status_code=404, detail="Workspace not found")
    return storage.update_connector(
        connector_id,
        name=request.name,
        config=request.config,
        workspace=request.workspace,
    )


@router.delete("/{connector_id}")
def delete_connector(
    connector_id: str,
    manager: dict = Depends(require_rank("manager")),
):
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
