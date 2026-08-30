"""Connector management API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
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


@router.post("")
def create_connector(
    request: CreateConnectorRequest,
    manager: dict = Depends(require_rank("manager")),
):
    if request.connector_type not in ("local_folder", "git"):
        raise HTTPException(status_code=400, detail="connector_type must be 'local_folder' or 'git'")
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
