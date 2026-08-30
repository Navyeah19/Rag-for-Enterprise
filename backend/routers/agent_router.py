from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.services.agent_service import run_agentic_rag
from backend.services.security_service import get_current_user

router = APIRouter(prefix="/agent", tags=["Agentic RAG"])


class AgentChatRequest(BaseModel):
    question: str
    session_id: str | None = None
    conversation_id: str | None = None
    last_answer: str = ""
    last_citations: list[str] = []
    conversation: list[dict] | None = None
    use_self_rag: bool = True


@router.post("/chat")
def agent_chat(request: AgentChatRequest, user: dict = Depends(get_current_user)):
    """
    Agentic RAG endpoint with Self-RAG evaluation.

    Pipeline: Planner → Tool Selection → Retrieve → Self-RAG → Answer

    Also handles email commands (e.g. "Send this answer to navya@example.com"
    or "Email today's conversation to HR") — the persisted transcript is
    loaded automatically from ``conversation_id`` when provided.
    """
    return run_agentic_rag(
        question=request.question,
        session_id=request.session_id,
        conversation_id=request.conversation_id,
        last_answer=request.last_answer,
        last_citations=request.last_citations,
        conversation=request.conversation,
        use_self_rag=request.use_self_rag,
    )
