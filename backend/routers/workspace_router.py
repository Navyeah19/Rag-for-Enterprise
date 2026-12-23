"""Enterprise AI workspace API.

Single, data-driven API for persistent conversations, workspace isolation,
per-conversation file attachments, long-term memory, and knowledge-base
management. Every conversation lives in exactly one workspace; the enterprise
workspace never searches uploaded documents and the upload workspace never
searches the enterprise index.
"""

from __future__ import annotations
from typing import Any

import logging
import re
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, UploadFile, File
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool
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
from backend.services.storage_service import derive_conversation_title, storage
from backend.services.upload_validation import UploadValidationError, read_validated_upload
from backend.services.upload_workspace_service import (
    UPLOADS_ROOT,
    chat_with_conversation_files,
    cleanup_conversation,
    index_conversation_files,
    list_files,
    prepare_upload_file,
    process_prepared_upload_batch,
    process_prepared_upload,
    reindex_file,
    remove_file,
)

from backend.services.agent_service import run_agentic_rag
from backend.services.citation_service import get_document_preview_data
from backend.services.image_intent import classify_image_intent, involves_image_work
from backend.services.image_workflow import run_image_intent
from backend.services.evaluation_service import capture_live_evaluation_artifacts, schedule_live_evaluation

router = APIRouter(prefix="/workspace", tags=["Workspace"])
logger = logging.getLogger(__name__)

_EMPLOYEE_ID_RE = re.compile(r"\bEMP\d{2,4}\b", re.I)
_INCIDENT_ID_RE = re.compile(r"\bINC\d{1,6}\b", re.I)


def _resolve_employee_reference(question: str, previous_messages: list[dict]) -> tuple[bool, str | None]:
    """Resolve person references only when the immediately preceding exchange is unambiguous."""
    q = question or ""
    employee_ref = re.search(r"\bthat employee\b", q, re.I)
    their_manager_ref = re.search(r"\btheir manager\b", q, re.I)
    manager_ref = re.search(r"\bthat manager\b", q, re.I)
    if not (employee_ref or their_manager_ref or manager_ref):
        return False, None
    if len(previous_messages) < 2:
        return True, None
    prior_user, prior_assistant = previous_messages[-2:]
    if prior_user.get("role") != "user" or prior_assistant.get("role") != "assistant":
        return True, None
    prior_question = prior_user.get("content", "")
    prior_answer = prior_assistant.get("content", "")
    incident_ids = {value.upper() for value in _INCIDENT_ID_RE.findall(prior_question)}
    employee_ids_in_question = {value.upper() for value in _EMPLOYEE_ID_RE.findall(prior_question)}
    employee_ids_in_answer = {value.upper() for value in _EMPLOYEE_ID_RE.findall(prior_answer)}

    if manager_ref:
        # A manager antecedent must come from an immediately preceding manager
        # lookup and its explicit manager-ID evidence, not from any other ID in
        # the answer (which may also mention the employee being managed).
        if not re.search(r"\b(?:reporting\s+)?manager\b", prior_question, re.I):
            return True, None
        manager_ids = {
            value.upper()
            for value in re.findall(r"\breporting\s+manager\s+ID\s+(EMP\d{2,4})\b", prior_answer, re.I)
        }
        if len(manager_ids) != 1:
            return True, None
        manager_id = next(iter(manager_ids))
        if re.search(r"\bdepartment\b", q, re.I):
            return True, f"What is the department of employee {manager_id}?"
        if re.search(r"\bdesignation\b", q, re.I):
            return True, f"What is the official designation of employee {manager_id}?"
        return True, f"What is the role of employee {manager_id}?"

    if their_manager_ref:
        if len(employee_ids_in_question) == 1:
            employee_id = next(iter(employee_ids_in_question))
            if employee_id not in employee_ids_in_answer:
                return True, None
        elif len(incident_ids) == 1:
            incident_id = next(iter(incident_ids))
            answered_incidents = {value.upper() for value in _INCIDENT_ID_RE.findall(prior_answer)}
            if answered_incidents != {incident_id} or len(employee_ids_in_answer) != 1:
                return True, None
            employee_id = next(iter(employee_ids_in_answer))
        else:
            return True, None
        return True, f"Who is the reporting manager of employee {employee_id}?"

    if len(employee_ids_in_question) == 1:
        employee_id = next(iter(employee_ids_in_question))
        if employee_id not in employee_ids_in_answer:
            return True, None
    elif len(incident_ids) == 1:
        incident_id = next(iter(incident_ids))
        answered_incidents = {value.upper() for value in _INCIDENT_ID_RE.findall(prior_answer)}
        if answered_incidents != {incident_id} or len(employee_ids_in_answer) != 1:
            return True, None
        employee_id = next(iter(employee_ids_in_answer))
    else:
        return True, None
    rewritten = re.sub(r"\bthat\s+employee\b", f"employee {employee_id}", q, flags=re.I)
    return True, rewritten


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
    return storage.list_archived_conversations(workspace=workspace, limit=limit, user_id=user["id"])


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
def send_message(
    conversation_id: str,
    request: ChatMessageRequest,
    background_tasks: BackgroundTasks = None,
    user: dict = Depends(get_current_user),
):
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
    image_intent = classify_image_intent(question)

    workspace = request.workspace or conversation["workspace"]
    previous_messages = storage.get_messages(conversation_id)
    is_employee_followup, resolved_question = _resolve_employee_reference(question, previous_messages)

    user_message = storage.add_message(conversation_id, "user", question)

    if len([m for m in previous_messages if m.get("role") == "user"]) == 0 and len(question) > 2:
        storage.apply_auto_title(conversation_id, derive_conversation_title(question))

    memory = build_memory_context(question, conversation_id, user_id=user["id"], workspace=workspace)

    if is_employee_followup and resolved_question is None:
        result = {
            "answer": "I couldn't safely identify which employee you mean. Please provide the employee ID or repeat the incident ID.",
            "citations": [],
            "citation_details": [],
            "workspace": workspace,
            "agent_action": "clarification_needed",
            "plan": None,
        }
    else:
        try:
            routed_question = resolved_question or question
            if workspace == "upload":
                result = chat_with_conversation_files(
                    conversation_id,
                    routed_question,
                    memory_context=memory["memory_context"],
                )
            else:
                result = run_agentic_rag(
                    question=routed_question,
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
    llm_failure = None
    if risk["blocked"]:
        answer = defense_service.defensive_response(question)
    else:
        # After a blocked request the answer is replaced, so a provider failure
        # from the discarded generation no longer describes the response.
        llm_failure = result.get("llm_failure")
    # A blocked request replaces the answer entirely, so it is never incomplete.
    incomplete = None if risk["blocked"] else result.get("incomplete")

    if llm_failure:
        # The provider never produced an answer. Persist the failure as an error
        # message, not as a successful assistant turn, and do not attach
        # citations or score it.
        storage.add_message(
            conversation_id,
            "assistant",
            llm_failure.get("message") or answer,
            is_error=True,
            metadata={
                "workspace": result.get("workspace", workspace),
                "llm_failure": llm_failure,
                "incomplete": None,
            },
        )
        storage.record_agent_event(
            {
                "conversation_id": conversation_id,
                "agent_action": "llm_failure",
                "plan": {},
                "citations_count": 0,
                "risk_level": risk["level"],
                "risk_reason": risk["reason"],
            }
        )
        logger.warning(
            "live_chat_llm_failure",
            extra={
                "request_id": request_id,
                "code": llm_failure.get("code"),
                "retryable": llm_failure.get("retryable"),
                "fallback_used": llm_failure.get("fallback_used"),
            },
        )
        raise HTTPException(
            status_code=503,
            detail=llm_failure.get("message") or answer,
            headers={"Retry-After": "30"} if llm_failure.get("retryable") else None,
        )

    images: list[dict] = []
    if not risk["blocked"] and involves_image_work(image_intent):
        try:
            visual = run_image_intent(
                question,
                intent=image_intent,
                citation_details=result.get("citation_details") or [],
                user_id=user["id"],
                workspace=workspace,
                conversation_id=conversation_id,
            )
            images = visual.get("images") or []
            if visual.get("note"):
                answer = f"{answer}\n\n{visual['note']}".strip()
        except Exception as exc:
            # A failed image action is reported, never silently replaced by text.
            logger.error("image_workflow_failed", extra={"error": str(exc)[:300]})
            answer = f"{answer}\n\nThe image part of this request failed: {exc}".strip()

    assistant_message = storage.add_message(
        conversation_id,
        "assistant",
        answer,
        metadata={
            "workspace": result.get("workspace", workspace),
            "evidence_contract": result.get("evidence_contract"),
            "image_intent": image_intent,
            "images": images,
            "incomplete": incomplete,
        },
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
    if background_tasks is not None:
        background_tasks.add_task(record_memory, conversation_id)
    else:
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
        "incomplete": incomplete,
        "image_intent": image_intent,
        "images": images,
        "evidence_contract": result.get("evidence_contract"),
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
async def add_conversation_file(
    conversation_id: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
):
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    try:
        safe_name, content = await read_validated_upload(file)
    except UploadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Persist bytes and return as soon as possible; parsing, embeddings and
    # vector writes finish in the background so the upload panel doesn't wait
    # at the end of the transfer bar while a large file is indexed.
    result = await run_in_threadpool(prepare_upload_file, conversation_id, safe_name, content)
    if result["status"] == "error":
        raise HTTPException(status_code=400, detail=result["message"])
    if result["status"] == "processing":
        background_tasks.add_task(process_prepared_upload, conversation_id, result["file"]["id"])
        result["status"] = "queued"
    return result


@router.post("/conversations/{conversation_id}/files/batch")
async def add_conversation_files(
    conversation_id: str,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    user: dict = Depends(get_current_user),
):
    """Accept up to 25 attachments and index them together in the background."""
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not files:
        raise HTTPException(status_code=400, detail="Choose at least one file to upload.")
    if len(files) > 25:
        raise HTTPException(status_code=400, detail="Choose up to 25 files at a time.")

    results: list[dict] = []
    queued_ids: list[str] = []
    for upload in files:
        try:
            safe_name, content = await read_validated_upload(upload)
            result = await run_in_threadpool(prepare_upload_file, conversation_id, safe_name, content)
        except UploadValidationError as exc:
            results.append({"filename": upload.filename or "Unknown file", "status": "error", "message": str(exc)})
            continue

        result["filename"] = safe_name
        if result.get("status") == "processing":
            queued_ids.append(result["file"]["id"])
            result["status"] = "queued"
        results.append(result)

    if queued_ids:
        background_tasks.add_task(process_prepared_upload_batch, conversation_id, queued_ids)
    return {"status": "queued" if queued_ids else "completed", "results": results}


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


@router.get("/conversations/{conversation_id}/files/{filename}/chunks")
def get_conversation_file_chunks(
    conversation_id: str,
    filename: str,
    limit: int = 100,
    user: dict = Depends(get_current_user),
):
    """List indexed chunks belonging to one uploaded file in this conversation."""
    conversation = storage.get_conversation(conversation_id)
    if not conversation or not _can_access(conversation, user):
        raise HTTPException(status_code=404, detail="Conversation not found")
    from backend.services.upload_workspace_service import get_file_chunks

    return get_file_chunks(conversation_id, filename, limit=limit)


# ── Memory ──────────────────────────────────────────────────────────────────


@router.get("/memory/search")
def memory_search(q: str, top_k: int | None = None, user: dict = Depends(get_current_user)):
    if not q.strip():
        return []
    return search_memory(q, top_k=top_k, user_id=user["id"])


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


@router.get("/kb/documents/{filename}/chunks")
def kb_document_chunks(filename: str, limit: int = 100, user: dict = Depends(get_current_user)):
    return kb_service.get_document_chunks(filename, limit=limit)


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


@router.post("/kb/index/jobs")
def kb_start_index_job(_: dict = Depends(require_rank("manager"))):
    """Start the full-corpus indexing job in the background and return at once.

    A request while a job is already running is refused rather than started, so a
    double click cannot launch two concurrent rebuilds.
    """
    return kb_service.start_index_job()


@router.get("/kb/index/job")
def kb_index_job_status(user: dict = Depends(get_current_user)):
    """Real progress and per-document failure detail for the indexing job."""
    return kb_service.get_index_job()


@router.post("/kb/documents")
async def kb_add_document(file: UploadFile = File(...), _: dict = Depends(require_rank("manager"))):
    try:
        safe_name, content = await read_validated_upload(file)
    except UploadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result = kb_service.add_document(safe_name, content)
    if result["status"] == "error":
        raise HTTPException(status_code=400, detail=result["message"])
    if result["status"] == "failed":
        raise HTTPException(status_code=500, detail=result["message"])
    return result


@router.post("/kb/documents/replace")
async def kb_replace_document(file: UploadFile = File(...), _: dict = Depends(require_rank("manager"))):
    try:
        safe_name, content = await read_validated_upload(file)
    except UploadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result = kb_service.replace_document(safe_name, content)
    if result["status"] == "error":
        raise HTTPException(status_code=400, detail=result["message"])
    if result["status"] == "failed":
        raise HTTPException(status_code=500, detail=result["message"])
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
    if result["status"] == "failed":
        raise HTTPException(status_code=500, detail=result["message"])
    return result


@router.get("/kb/sync-status")
def kb_sync_status(user: dict = Depends(get_current_user)):
    """Lightweight reconciliation report (no re-embedding, no full hashing)."""
    return kb_service.get_sync_status()


@router.get("/kb/file/{filename}")
def kb_file_preview(filename: str, user: dict = Depends(get_current_user)):
    """Serve a knowledge-base file (images for preview, PDFs for the viewer).

    The name is resolved through the document registry, so a document indexed in a
    subdirectory is found, and every candidate has to resolve inside the knowledge
    base, so arbitrary paths cannot be read.
    """
    candidate, reason = kb_service.resolve_source_file(filename)
    if candidate is None:
        raise HTTPException(status_code=404, detail=kb_service.source_unavailable_message(filename, reason))
    ext = candidate.suffix.lower()
    media_type = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".pdf": "application/pdf",
    }.get(ext, "application/octet-stream")
    return FileResponse(candidate, media_type=media_type, filename=candidate.name)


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


class WorkspaceEvidencePdfRequest(BaseModel):
    citations: list[dict[str, Any]] = []
    question: str = ""
    answer_title: str = ""
    workspace: str = "upload"
    conversation_id: str | None = None


@router.post("/evidence-pdf")
def create_workspace_evidence_pdf(
    request: WorkspaceEvidencePdfRequest,
    user: dict = Depends(get_current_user),
):
    """Generate a combined, scrollable evidence PDF with pale-pink highlights and index for workspace."""
    import json
    from backend.services.pdf_evidence_service import generate_combined_evidence_pdf

    if request.conversation_id:
        conversation = storage.get_conversation(request.conversation_id)
        if not conversation or not _can_access(conversation, user):
            raise HTTPException(status_code=404, detail="Conversation not found")

    pdf_bytes, mapping = generate_combined_evidence_pdf(
        citations=request.citations,
        question=request.question,
        answer_title=request.answer_title,
        workspace=request.workspace or "upload",
        conversation_id=request.conversation_id,
    )
    headers = {
        "Content-Disposition": 'inline; filename="evidence_combined.pdf"',
        "X-Evidence-Index": json.dumps(mapping),
        "Access-Control-Expose-Headers": "X-Evidence-Index, Content-Disposition",
    }
    return Response(content=pdf_bytes, media_type="application/pdf", headers=headers)


@router.get("/evidence-pdf")
def get_workspace_evidence_pdf(
    filename: str | None = None,
    page: int = 1,
    evidence: str = "",
    question: str = "",
    conversation_id: str | None = None,
    user: dict = Depends(get_current_user),
):
    """Get evidence PDF for a citation or combined sources in workspace."""
    import json
    from backend.services.pdf_evidence_service import generate_combined_evidence_pdf

    if conversation_id:
        conversation = storage.get_conversation(conversation_id)
        if not conversation or not _can_access(conversation, user):
            raise HTTPException(status_code=404, detail="Conversation not found")

    citations = []
    if filename:
        citations.append({
            "documentName": filename,
            "pageNumber": page,
            "evidence": evidence,
        })
    pdf_bytes, mapping = generate_combined_evidence_pdf(
        citations=citations,
        question=question,
        workspace="upload" if conversation_id else "enterprise",
        conversation_id=conversation_id,
    )
    headers = {
        "Content-Disposition": 'inline; filename="evidence_combined.pdf"',
        "X-Evidence-Index": json.dumps(mapping),
        "Access-Control-Expose-Headers": "X-Evidence-Index, Content-Disposition",
    }
    return Response(content=pdf_bytes, media_type="application/pdf", headers=headers)
