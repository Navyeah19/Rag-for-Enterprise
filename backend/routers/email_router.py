from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr

from backend.services.email_service import (
    EmailServiceError,
    send_email,
    send_html_email,
    send_email_with_citations,
    send_conversation_export,
    generate_email_draft_from_command,
    get_safe_config_status,
    diagnose_smtp_connectivity,
)
from backend.services.agent_service import handle_email_tool_call
from backend.services.security_service import get_current_user, require_rank
from backend.services.storage_service import storage

router = APIRouter(prefix="/email", tags=["Email"])


class DraftEmailRequest(BaseModel):
    command: str
    recipient: str | None = None
    topic: str | None = None
    workspace: str = "enterprise"
    session_id: str | None = None


class SendEmailRequest(BaseModel):
    to: str | list[str]
    subject: str
    body: str
    cc: list[str] | None = None
    bcc: list[str] | None = None
    is_html: bool = False


class SendHtmlEmailRequest(BaseModel):
    to: str | list[str]
    subject: str
    html_body: str
    text_body: str | None = None
    cc: list[str] | None = None
    bcc: list[str] | None = None


class SendWithCitationsRequest(BaseModel):
    to: str | list[str]
    subject: str
    answer: str
    citations: list[str]
    cc: list[str] | None = None
    bcc: list[str] | None = None


class ConversationEntry(BaseModel):
    role: str
    content: str


class SendConversationRequest(BaseModel):
    to: str | list[str]
    subject: str
    conversation: list[ConversationEntry]
    cc: list[str] | None = None
    bcc: list[str] | None = None


class AgentEmailRequest(BaseModel):
    command: str
    last_answer: str = ""
    last_citations: list[str] = []
    conversation: list[ConversationEntry] | None = None
    cc: list[str] | None = None
    bcc: list[str] | None = None


@router.get("/config-status")
def get_config_status(user: dict = Depends(get_current_user)):
    """Return non-sensitive Gmail SMTP configuration status for frontend diagnostics."""
    return get_safe_config_status()


@router.get("/smtp-diagnostic")
def smtp_diagnostic(user: dict = Depends(get_current_user)):
    """Authenticated SMTP connectivity diagnostic: TCP -> EHLO -> STARTTLS -> EHLO.

    Performs no login and sends no email. Helps distinguish a network/TCP failure
    from a STARTTLS failure (e.g. a deployment environment blocking outbound 587)
    without exposing credentials.
    """
    return diagnose_smtp_connectivity()


@router.post("/generate-draft")
def generate_draft(request: DraftEmailRequest, user: dict = Depends(get_current_user)):
    """
    RAG-powered Email Agent Draft Generation.
    
    1. Extracts recipient from command or parameter.
    2. Identifies requested knowledge topic.
    3. Retrieves grounded evidence from Pinecone.
    4. Generates professional subject and body via Nemotron LLM.
    5. Returns draft preview WITHOUT sending.
    """
    try:
        draft = generate_email_draft_from_command(
            command=request.command,
            recipient=request.recipient,
            topic=request.topic,
            workspace=request.workspace,
            session_id=request.session_id,
        )
        return draft
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to generate email draft: {str(e)}")


@router.post("/send")
def send_plain_email(request: SendEmailRequest, user: dict = Depends(require_rank("employee"))):
    """
    Explicitly send an email via Gmail SMTP (port 587 STARTTLS / App Password).
    
    Only triggered when an authorized user explicitly clicks 'Send Email'.
    """
    try:
        if request.is_html:
            result = send_html_email(
                to=request.to,
                subject=request.subject,
                html_body=request.body,
                cc=request.cc,
                bcc=request.bcc,
            )
        else:
            result = send_email(
                to=request.to,
                subject=request.subject,
                body=request.body,
                cc=request.cc,
                bcc=request.bcc,
            )
        return result
    except EmailServiceError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Email delivery failed: {str(e)}")


@router.post("/send-html")
def send_html(request: SendHtmlEmailRequest, user: dict = Depends(require_rank("employee"))):
    try:
        result = send_html_email(
            to=request.to,
            subject=request.subject,
            html_body=request.html_body,
            text_body=request.text_body,
            cc=request.cc,
            bcc=request.bcc,
        )
        return result
    except EmailServiceError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/send-citations")
def send_citations(request: SendWithCitationsRequest, user: dict = Depends(require_rank("employee"))):
    try:
        result = send_email_with_citations(
            to=request.to,
            subject=request.subject,
            answer=request.answer,
            citations=request.citations,
            cc=request.cc,
            bcc=request.bcc,
        )
        return result
    except EmailServiceError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/send-conversation")
def send_conversation(request: SendConversationRequest, user: dict = Depends(require_rank("employee"))):
    try:
        conversation = [entry.model_dump() for entry in request.conversation]
        result = send_conversation_export(
            to=request.to,
            subject=request.subject,
            conversation=conversation,
            cc=request.cc,
            bcc=request.bcc,
        )
        return result
    except EmailServiceError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/agent-send")
def agent_send_email(request: AgentEmailRequest, user: dict = Depends(require_rank("employee"))):
    """
    AI-detected email command -> tool call -> email_service.
    """
    conversation = (
        [entry.model_dump() for entry in request.conversation]
        if request.conversation
        else None
    )
    result = handle_email_tool_call(
        question=request.command,
        last_answer=request.last_answer,
        last_citations=request.last_citations,
        conversation=conversation,
        cc=request.cc,
        bcc=request.bcc,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("message", "Email failed"))
    return result


@router.get("/log")
def list_email_log(
    limit: int = 100,
    user: dict = Depends(require_rank("admin")),
):
    """Retrieve logged email transactions."""
    return {"emails": storage.list_email_log(limit=limit)}
