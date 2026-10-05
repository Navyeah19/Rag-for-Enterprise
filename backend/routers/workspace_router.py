"""Enterprise AI workspace API.

Single, data-driven API for persistent conversations, workspace isolation,
per-conversation file attachments, long-term memory, and knowledge-base
management. Every conversation lives in exactly one workspace; the enterprise
workspace never searches uploaded documents and the upload workspace never
searches the enterprise index.
"""

from __future__ import annotations

import logging
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import FileResponse
from pydantic import BaseModel
from pathlib import Path
import time
import uuid

from backend.config import settings
from backend.services import defense_service, kb_service
from backend.services.evidence_filter import filter_by_grounding, filter_by_relevance
from backend.services.hybrid_search import hybrid_search_service
from backend.services.chat_service import generate_workspace_answer
from backend.services.memory_service import build_memory_context, record_memory, search_memory
from backend.services.query_requirements import analyze_query
from backend.services.security_service import get_current_user, require_rank
from backend.services.spell_correction import correct_query
from backend.services.storage_service import storage
from backend.services.upload_workspace_service import (
    UPLOADS_ROOT,
    chat_with_conversation_files,
    cleanup_conversation,
    index_conversation_files,
    list_files,
    reindex_file,
    remove_file,
    upload_file,
)

from backend.services.agent_service import run_agentic_rag
from backend.services.citation_service import get_document_preview_data
from backend.services.evaluation_service import capture_live_evaluation_artifacts, schedule_live_evaluation

router = APIRouter(prefix="/workspace", tags=["Workspace"])
logger = logging.getLogger(__name__)


class CreateConversationRequest(BaseModel):
    workspace: str = "enterprise"
    title: str | None = None


class RenameConversationRequest(BaseModel):
    title: str


class ChatMessageRequest(BaseModel):
    question: str
    workspace: str | None = None


class FeedbackRequest(BaseModel):
    feedback: str | None = None


class RestoreConversationRequest(BaseModel):
    payload: dict


def _can_access(conversation: dict, user: dict) -> bool:
    """Admins/managers may access any conversation; others only their own."""
    if user.get("role") in ("admin", "manager"):
        return True
    owner = conversation.get("user_id")
    if not owner:
        return False
    return owner == user.get("id")


# ── Conversations ───────────────────────────────────────────────────────────


@router.post("/conversations")
def create_conversation(request: CreateConversationRequest, user: dict = Depends(get_current_user)):
    conversation = storage.create_conversation(request.workspace, request.title or "New Chat", user_id=user["id"])
    return conversation


@router.get("/conversations")
def get_conversations(workspace: str | None = None, limit: int = 100, user: dict = Depends(get_current_user)):
    return storage.list_conversations(workspace=workspace, limit=limit, user_id=user["id"])


@router.get("/conversations/search")
def search_conversations(q: str, workspace: str | None = None, user: dict = Depends(get_current_user)):
    if not q.strip():
        return []
    return storage.search_conversations(q, workspace=workspace, user_id=user["id"])


@router.get("/conversations/archived")
def get_archived_conversations(workspace: str | None = None, limit: int = 100, user: dict = Depends(get_current_user)):
    return storage.list_archived_conversations(workspace=workspace, limit=limit)


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not _can_access(conversation, user):
        raise HTTPException(status_code=403, detail="No access to this conversation")
    conversation["messages"] = storage.get_messages(conversation_id)
    conversation["files"] = list_files(conversation_id) if conversation["workspace"] == "upload" else []
    return conversation


@router.patch("/conversations/{conversation_id}")
def rename_conversation(conversation_id: str, request: RenameConversationRequest, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not _can_access(conversation, user):
        raise HTTPException(status_code=403, detail="No access to this conversation")
    renamed = storage.rename_conversation(conversation_id, request.title)
    return renamed


@router.post("/conversations/{conversation_id}/archive")
def archive_conversation(conversation_id: str, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not _can_access(conversation, user):
        raise HTTPException(status_code=403, detail="No access to this conversation")
    return storage.archive_conversation(conversation_id)


@router.post("/conversations/{conversation_id}/unarchive")
def unarchive_conversation(conversation_id: str, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not _can_access(conversation, user):
        raise HTTPException(status_code=403, detail="No access to this conversation")
    return storage.unarchive_conversation(conversation_id)


@router.get("/conversations/{conversation_id}/export")
def export_conversation(conversation_id: str, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not _can_access(conversation, user):
        raise HTTPException(status_code=403, detail="No access to this conversation")
    payload = storage.export_conversation(conversation_id)
    return {"format": "querya-conversation-v1", "payload": payload}


@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not _can_access(conversation, user):
        raise HTTPException(status_code=403, detail="No access to this conversation")
    if conversation["workspace"] == "upload":
        cleanup_conversation(conversation_id)
    storage.delete_conversation(conversation_id)
    return {"message": "Conversation deleted", "conversation_id": conversation_id}


@router.post("/conversations/{conversation_id}/messages/{message_id}/feedback")
def set_message_feedback(conversation_id: str, message_id: str, request: FeedbackRequest, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    message = storage.get_message(message_id)
    if not message or message["conversation_id"] != conversation_id:
        raise HTTPException(status_code=404, detail="Message not found")
    storage.update_message_feedback(message_id, request.feedback or "none")
    return {"message": "Feedback saved"}


# ── Chat (persistent, memory-aware, workspace-isolated) ─────────────────────


@router.post("/conversations/{conversation_id}/messages")
def send_message(conversation_id: str, request: ChatMessageRequest, user: dict = Depends(get_current_user)):
    request_id = uuid.uuid4().hex
    request_started = time.perf_counter()
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not _can_access(conversation, user):
        raise HTTPException(status_code=403, detail="No access to this conversation")

    question = request.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question cannot be empty")

    # Fix obvious spelling/typing mistakes up front so the corrected query is
    # exactly what reaches the RAG pipeline and is persisted to history.
    question = correct_query(question)

    risk = defense_service.assess(question)

    workspace = request.workspace or conversation["workspace"]
    previous_messages = storage.get_messages(conversation_id)

    user_message = storage.add_message(conversation_id, "user", question)

    if len([m for m in previous_messages if m.get("role") == "user"]) == 0 and len(question) > 2:
        title = question[:40] + ("…" if len(question) > 40 else "")
        storage.rename_conversation(conversation_id, title)

    memory = build_memory_context(question, conversation_id)

    try:
        if workspace == "upload":
            result = chat_with_conversation_files(
                conversation_id,
                question,
                memory_context=memory["memory_context"],
            )
        else:
            result = run_agentic_rag(
                question=question,
                conversation_id=conversation_id,
                workspace="enterprise",
                memory_context=memory["memory_context"],
            )
    except Exception as exc:
        storage.add_message(
            conversation_id,
            "assistant",
            f"Sorry, something went wrong while answering: {exc}",
            is_error=True,
        )
        raise HTTPException(status_code=500, detail=f"Failed to generate answer: {exc}")

    answer = result["answer"]
    if risk["blocked"]:
        answer = defense_service.defensive_response(question)

    assistant_message = storage.add_message(
        conversation_id,
        "assistant",
        answer,
        metadata={"workspace": result.get("workspace", workspace)},
    )
    storage.add_citations(
        assistant_message["id"],
        result.get("citations", []),
        result.get("citation_details", []),
    )
    storage.record_agent_event(
        {
            "conversation_id": conversation_id,
            "message_id": assistant_message["id"],
            "agent_action": result.get("agent_action") or "workspace_rag",
            "plan": result.get("plan") or {},
            "confidence": result.get("confidence"),
            "relevance": result.get("relevance"),
            "self_rag_reason": result.get("self_rag_reason"),
            "citations_count": len(result.get("citations", [])),
            "risk_level": risk["level"],
            "risk_reason": risk["reason"],
        }
    )
    record_memory(conversation_id)

    response_latency_ms = (time.perf_counter() - request_started) * 1000.0
    logger.info(
        "LIVE_EVAL_CHAT_ROUTE",
        extra={"request_id": request_id, "conversation_id": conversation_id},
    )
    live_artifacts = capture_live_evaluation_artifacts(
        query=question,
        response=result,
        answer=answer,
        citations=result.get("citations") or [],
        response_latency_ms=response_latency_ms,
        request_id=request_id,
        conversation_id=conversation_id,
    )
    live_eval_future = schedule_live_evaluation(artifact=live_artifacts)

    return {
        "request_id": request_id,
        "live_evaluation_id": getattr(live_eval_future, "live_evaluation_id", None),
        "conversation_id": conversation_id,
        "workspace": result.get("workspace", workspace),
        "user_message": user_message,
        "assistant_message": storage.get_message(assistant_message["id"]),
        "answer": answer,
        "citations": result.get("citations", []),
        "citation_details": result.get("citation_details", []),
        "memory_intent": memory["memory_intent"],
        "memory_matches": memory["memory_matches"],
        "conversation": storage.get_conversation(conversation_id),
        "risk": {k: v for k, v in risk.items() if k != "confidence"},
    }


@router.post("/conversations/restore")
def restore_conversation(request: RestoreConversationRequest, user: dict = Depends(get_current_user)):
    conversation = storage.restore_conversation(request.payload, user_id=user["id"])
    return conversation


# ── Upload workspace files ──────────────────────────────────────────────────


@router.get("/conversations/{conversation_id}/files")
def get_conversation_files(conversation_id: str, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"files": list_files(conversation_id), "storage_used": sum(f["size"] for f in list_files(conversation_id))}


@router.post("/conversations/{conversation_id}/files")
async def add_conversation_file(conversation_id: str, file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    content = await file.read()
    result = upload_file(conversation_id, file.filename or "upload", content)
    if result["status"] == "error":
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@router.post("/conversations/{conversation_id}/files/reindex")
def reindex_conversation_files(conversation_id: str, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    result = index_conversation_files(conversation_id)
    return {"message": "Files re-indexed", **result}


@router.delete("/conversations/{conversation_id}/files/{filename}")
def delete_conversation_file(conversation_id: str, filename: str, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not remove_file(conversation_id, filename):
        raise HTTPException(status_code=404, detail="File not found in this conversation")
    return {"message": f"{filename} removed", "conversation_id": conversation_id}


@router.post("/conversations/{conversation_id}/files/{filename}/reindex")
def reindex_one_conversation_file(conversation_id: str, filename: str, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    result = reindex_file(conversation_id, filename)
    if result["status"] == "error":
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@router.delete("/conversations/{conversation_id}/files")
def clear_conversation_files(conversation_id: str, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    files = list_files(conversation_id)
    for record in files:
        remove_file(conversation_id, record["filename"])
    return {"message": "All files cleared", "removed": len(files)}


@router.get("/conversations/{conversation_id}/files/{filename}/pdf")
def serve_conversation_pdf(conversation_id: str, filename: str, user: dict = Depends(get_current_user)):
    """Serve an uploaded PDF from a conversation for the evidence viewer."""
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    safe_name = Path(filename).name
    candidate = UPLOADS_ROOT / conversation_id / safe_name
    if not candidate.exists() or candidate.suffix.lower() != ".pdf":
        raise HTTPException(status_code=404, detail="PDF not found")
    return FileResponse(candidate, media_type="application/pdf", filename=safe_name)


@router.get("/conversations/{conversation_id}/files/{filename}/raw")
def serve_conversation_raw_file(conversation_id: str, filename: str, user: dict = Depends(get_current_user)):
    """Serve an uploaded file of any supported type for preview."""
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    safe_name = Path(filename).name
    candidate = UPLOADS_ROOT / conversation_id / safe_name
    if not candidate.exists():
        raise HTTPException(status_code=404, detail="File not found")
    ext = candidate.suffix.lower()
    media_type = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".pdf": "application/pdf",
        ".csv": "text/csv",
        ".txt": "text/plain",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }.get(ext, "application/octet-stream")
    return FileResponse(candidate, media_type=media_type, filename=safe_name)


@router.get("/conversations/{conversation_id}/files/{filename}/preview")
def get_conversation_file_preview(conversation_id: str, filename: str, user: dict = Depends(get_current_user)):
    """Get structured preview data for an uploaded document."""
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    safe_name = Path(filename).name
    candidate = UPLOADS_ROOT / conversation_id / safe_name
    if not candidate.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return get_document_preview_data(candidate)


# ── Memory ──────────────────────────────────────────────────────────────────


@router.get("/memory/search")
def memory_search(q: str, top_k: int | None = None, user: dict = Depends(get_current_user)):
    if not q.strip():
        return []
    return search_memory(q, top_k=top_k)


@router.get("/memory/recent")
def memory_recent(limit: int = 10, user: dict = Depends(get_current_user)):
    entries = storage.list_memory_entries()
    recent = []
    for entry in sorted(entries, key=lambda e: e["updated_at"], reverse=True)[:limit]:
        conversation = storage.get_conversation(entry["conversation_id"])
        if conversation and not _can_access(conversation, user):
            continue
        recent.append(
            {
                "conversation_id": entry["conversation_id"],
                "conversation_title": (conversation or {}).get("title", "Unknown"),
                "workspace": (conversation or {}).get("workspace", "enterprise"),
                "updated_at": entry["updated_at"],
                "text": entry["text"][:600],
            }
        )
    return recent


@router.get("/conversations/{conversation_id}/memory")
def conversation_memory(conversation_id: str, user: dict = Depends(get_current_user)):
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    entry = storage.get_memory_entry(conversation_id)
    if not entry:
        return {"conversation_id": conversation_id, "memory": None}
    return {"conversation_id": conversation_id, "memory": {k: v for k, v in entry.items() if k != "embedding"}}


# ── Knowledge base management ───────────────────────────────────────────────


@router.get("/kb/documents")
def kb_list_documents(user: dict = Depends(get_current_user)):
    return kb_service.list_documents()


@router.get("/kb/stats")
def kb_stats(user: dict = Depends(get_current_user)):
    return kb_service.get_stats()


@router.get("/kb/health")
def kb_health(user: dict = Depends(get_current_user)):
    return kb_service.get_health()


@router.get("/kb/versions")
def kb_versions(filename: str | None = None, user: dict = Depends(get_current_user)):
    return storage.list_kb_versions(filename=filename)


@router.post("/kb/index")
def kb_index_all(_: dict = Depends(require_rank("manager"))):
    return kb_service.index_all()


@router.post("/kb/documents")
async def kb_add_document(file: UploadFile = File(...), _: dict = Depends(require_rank("manager"))):
    content = await file.read()
    result = kb_service.add_document(file.filename or "upload", content)
    if result["status"] == "error":
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@router.post("/kb/documents/replace")
async def kb_replace_document(file: UploadFile = File(...), _: dict = Depends(require_rank("manager"))):
    content = await file.read()
    result = kb_service.replace_document(file.filename or "upload", content)
    if result["status"] == "error":
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@router.delete("/kb/documents/{filename}")
def kb_remove_document(filename: str, _: dict = Depends(require_rank("manager"))):
    result = kb_service.remove_document(filename)
    if result["status"] == "error":
        raise HTTPException(status_code=404, detail=result["message"])
    return result


@router.post("/kb/documents/{filename}/reindex")
def kb_reindex_document(filename: str, _: dict = Depends(require_rank("manager"))):
    result = kb_service.reindex_document(filename)
    if result["status"] == "error":
        raise HTTPException(status_code=404, detail=result["message"])
    return result


@router.get("/kb/sync-status")
def kb_sync_status(user: dict = Depends(get_current_user)):
    """Lightweight reconciliation report (no re-embedding, no full hashing)."""
    return kb_service.get_sync_status()


@router.get("/kb/file/{filename}")
def kb_file_preview(filename: str, user: dict = Depends(get_current_user)):
    """Serve a knowledge-base file (images for preview, PDFs for the viewer).

    The filename is resolved against the knowledge base directory so arbitrary
    paths cannot be read.
    """
    from backend.services.kb_service import KNOWLEDGE_BASE

    safe_name = Path(filename).name
    candidate = KNOWLEDGE_BASE / safe_name
    if not candidate.exists():
        raise HTTPException(status_code=404, detail="File not found")
    ext = candidate.suffix.lower()
    media_type = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".pdf": "application/pdf",
    }.get(ext, "application/octet-stream")
    return FileResponse(candidate, media_type=media_type, filename=safe_name)


@router.post("/kb/sync")
def kb_sync_now(_: dict = Depends(require_rank("manager"))):
    """Auto-synchronize: ingest new, re-index modified, remove deleted files."""
    result = kb_service.sync_knowledge_base()
    if result.get("status") != "success":
        raise HTTPException(status_code=500, detail=result.get("message", "Synchronization failed"))
    return result


# ── Workspace registry + membership (RBAC) ──────────────────────────────────


class CreateWorkspaceRequest(BaseModel):
    name: str
    display_name: str
    description: str = ""
    is_isolated: bool = True


class UpdateWorkspaceRequest(BaseModel):
    display_name: str | None = None
    description: str | None = None
    is_isolated: bool | None = None


class AddWorkspaceMemberRequest(BaseModel):
    user_id: str
    role: str = "viewer"


@router.get("/workspaces")
def list_workspaces(user: dict = Depends(get_current_user)):
    """Workspaces the current user is a member of (admins see all)."""
    workspaces = []
    for workspace in storage.list_workspaces():
        if user.get("role") == "admin" or storage.get_workspace_member_role(workspace["name"], user["id"]):
            workspaces.append(workspace)
    return workspaces


@router.post("/workspaces")
def create_workspace(
    request: CreateWorkspaceRequest,
    admin: dict = Depends(require_rank("admin")),
):
    name = request.name.strip()
    if not name or any(ch.isspace() for ch in name):
        raise HTTPException(status_code=400, detail="Workspace name must be a non-empty single token")
    existing = storage.get_workspace(name)
    if existing:
        raise HTTPException(status_code=409, detail=f"Workspace {name} already exists")
    workspace = storage.ensure_workspace(name, request.display_name or name, request.description, request.is_isolated)
    for user in storage.list_users():
        storage.add_workspace_member(name, user["id"], "admin" if user["role"] == "admin" else user["role"])
    return workspace


@router.patch("/workspaces/{workspace_name}")
def update_workspace(
    workspace_name: str,
    request: UpdateWorkspaceRequest,
    admin: dict = Depends(require_rank("admin")),
):
    workspace = storage.get_workspace(workspace_name)
    if not workspace:
        raise HTTPException(status_code=404, detail="Workspace not found")
    if workspace_name in ("enterprise", "upload") and request.is_isolated is False:
        raise HTTPException(status_code=400, detail="Data-plane workspaces must stay isolated")
    return storage.update_workspace(
        workspace_name,
        display_name=request.display_name,
        description=request.description,
        is_isolated=request.is_isolated,
    )


@router.delete("/workspaces/{workspace_name}")
def delete_workspace(
    workspace_name: str,
    admin: dict = Depends(require_rank("admin")),
):
    if workspace_name in ("enterprise", "upload"):
        raise HTTPException(status_code=400, detail="Data-plane workspaces cannot be deleted")
    if not storage.get_workspace(workspace_name):
        raise HTTPException(status_code=404, detail="Workspace not found")
    storage.delete_workspace_record(workspace_name)
    return {"message": f"Workspace {workspace_name} deleted"}


@router.get("/workspaces/{workspace_name}/members")
def list_workspace_members(
    workspace_name: str,
    user: dict = Depends(require_rank("manager")),
):
    if not storage.get_workspace(workspace_name):
        raise HTTPException(status_code=404, detail="Workspace not found")
    members = []
    for member in storage.list_workspace_members(workspace_name):
        member_user = storage.get_user_by_id(member["user_id"])
        members.append(
            {
                "user_id": member["user_id"],
                "role": member["role"],
                "email": (member_user or {}).get("email"),
                "name": (member_user or {}).get("name"),
            }
        )
    return members


@router.post("/workspaces/{workspace_name}/members")
def add_workspace_member(
    workspace_name: str,
    request: AddWorkspaceMemberRequest,
    admin: dict = Depends(require_rank("admin")),
):
    if not storage.get_workspace(workspace_name):
        raise HTTPException(status_code=404, detail="Workspace not found")
    if not storage.get_user_by_id(request.user_id):
        raise HTTPException(status_code=404, detail="User not found")
    if request.role not in ("admin", "manager", "employee", "viewer"):
        raise HTTPException(status_code=400, detail="Invalid role")
    storage.add_workspace_member(workspace_name, request.user_id, request.role)
    return {"message": "Member added", "workspace": workspace_name, "user_id": request.user_id, "role": request.role}


@router.delete("/workspaces/{workspace_name}/members/{user_id}")
def remove_workspace_member(
    workspace_name: str,
    user_id: str,
    admin: dict = Depends(require_rank("admin")),
):
    if not storage.remove_workspace_member(workspace_name, user_id):
        raise HTTPException(status_code=404, detail="Membership not found")
    return {"message": "Member removed", "workspace": workspace_name, "user_id": user_id}
