from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.services.email_service import (
    EmailServiceError,
    send_email,
    send_html_email,
    send_email_with_citations,
    send_conversation_export,
)
from backend.services.agent_service import handle_email_tool_call
from backend.services.security_service import get_current_user, require_rank
from backend.services.storage_service import storage

router = APIRouter(prefix="/email", tags=["Email"])


class SendEmailRequest(BaseModel):
    to: str | list[str]
    subject: str
    body: str
    cc: list[str] | None = None
    bcc: list[str] | None = None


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


@router.post("/send")
def send_plain_email(request: SendEmailRequest, user: dict = Depends(get_current_user)):
    try:
        result = send_email(
            to=request.to,
            subject=request.subject,
            body=request.body,
            cc=request.cc,
            bcc=request.bcc,
        )
        return result
    except EmailServiceError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/send-html")
def send_html(request: SendHtmlEmailRequest, user: dict = Depends(get_current_user)):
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
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/send-citations")
def send_citations(request: SendWithCitationsRequest, user: dict = Depends(get_current_user)):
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
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/send-conversation")
def send_conversation(request: SendConversationRequest, user: dict = Depends(get_current_user)):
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
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/agent-send")
def agent_send_email(request: AgentEmailRequest, user: dict = Depends(get_current_user)):
    """
    AI-detected email command â†’ tool call â†’ email_service.

    The LLM parses the command; this endpoint executes the email tool.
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
    manager: dict = Depends(require_rank("manager")),
):
    return {"emails": storage.list_email_log(limit=limit)}
