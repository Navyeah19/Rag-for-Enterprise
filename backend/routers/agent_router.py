from fastapi import APIRouter, Depends
from pydantic import BaseModel
import time
import uuid

from backend.services.agent_service import run_agentic_rag
from backend.services.evaluation_service import capture_live_evaluation_artifacts, schedule_live_evaluation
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
    request_id = uuid.uuid4().hex
    started = time.perf_counter()
    result = run_agentic_rag(
        question=request.question,
        session_id=request.session_id,
        conversation_id=request.conversation_id,
        last_answer=request.last_answer,
        last_citations=request.last_citations,
        conversation=request.conversation,
        use_self_rag=request.use_self_rag,
    )
    latency_ms = (time.perf_counter() - started) * 1000.0
    live_artifacts = capture_live_evaluation_artifacts(
        query=request.question,
        response=result,
        response_latency_ms=latency_ms,
        request_id=request_id,
        conversation_id=request.conversation_id,
    )
    live_eval_future = schedule_live_evaluation(artifact=live_artifacts)
    return {
        **result,
        "request_id": request_id,
        "live_evaluation_id": getattr(live_eval_future, "live_evaluation_id", None),
    }
