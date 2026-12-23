"""
Agent Service — Agentic RAG orchestrator.

Architecture:
  User Query
      ↓
  Voice / Spelling Correction
      ↓
  Agentic Orchestrator
      ↓
  Dynamic Retrieval Planning
      ↓
  Select Tools (Vector | BM25 | Structured/Join | Entity Grounding | Visual Evidence | Hybrid)
      ↓
  Sequential Multi-Step Retrieval & RRF / Cross-Encoder Reranking
      ↓
  Evidence Sufficiency Check (Determine if further steps are needed)
      ↓
  Entity Grounding & Evidence Validation (Zero hallucination)
      ↓
  LLM Generation
      ↓
  Grounded Final Answer + Citations & Document Preview Metadata

Also handles email intent detection via tool calling (never sends email directly).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from dotenv import load_dotenv

from backend.config import settings
from backend.services import defense_service
from backend.services.chat_service import (
    INCOMPLETE_ANSWER_NOTICE,
    INCOMPLETE_ANSWER_REASON,
    generate_answer,
    generate_workspace_answer,
    record_evidence_missing,
    record_evidence_refusal_answer,
)
from backend.services.evidence_filter import (
    citations_from_details,
    focus_visual_retrieval,
    filter_by_grounding,
    filter_by_relevance,
    filter_details_by_grounding,
    make_detail,
)
from backend.services.evaluation_timing import capture_stage_timings, current_timings, timing_span, timed_stage
from backend.services.evidence_contract import (
    build_contract,
    validate_answer,
    validate_retrieval,
)
from backend.services.hybrid_search import hybrid_search_service
from backend.services.llm_service import (
    LLMError,
    clear_llm_failure,
    clear_llm_provider_used,
    generate_text,
    get_llm_failure,
    get_llm_provider_used,
    parse_json_response,
)
from backend.services.providers.base import (
    output_budget_exhausted,
    record_output_budget_exhausted,
)
from backend.services.planner_service import create_retrieval_plan
from backend.services.query_requirements import analyze_query
from backend.services.query_routing import classify_query
from backend.services.retrieval_models import RetrievalResult, RetrievedChunk, detail_from_chunk
from backend.services.self_rag_service import (
    CONFIDENCE_THRESHOLD,
    INSUFFICIENT_MESSAGE,
    evaluate_context,
)
from backend.services.storage_service import storage
from backend.services.upload_session_service import _session_chunks
from backend.services.employee_directory_service import (
    resolve_recipient,
    search_employee_directory,
)
from backend.services.email_service import (
    EmailServiceError,
    send_conversation_export,
    send_email_with_citations,
    send_html_email,
)
from backend.services.pdf_report_service import (
    derive_report_title,
    generate_pdf_report,
    sanitize_filename,
)

load_dotenv()
logger = logging.getLogger(__name__)

EMAIL_INTENT_PATTERNS = [
    r"\b(send|email|mail)\b.*\b(to|this|answer|report|summary|chat|citations?)\b",
    r"\bemail\s+(this|today'?s?\s+chat|the\s+answer|the\s+report|the\s+summary)\b",
    r"\bsend\s+(this|the)\s+(answer|report|summary)\b",
    r"\bmail\s+(this|the)\s+(report|summary|answer)\b",
]

# Pending in-memory stores for multi-turn confirmation and report requests
_pending_email_reports: dict[str, dict[str, Any]] = {}
_pending_email_drafts: dict[str, dict[str, Any]] = {}


def _extract_json(text: str) -> dict | None:
    return parse_json_response(text)


def _is_email_intent(question: str) -> bool:
    q = (question or "").lower()
    if _extract_email_address(q):
        return True
    return any(re.search(p, q, re.IGNORECASE) for p in EMAIL_INTENT_PATTERNS)


def _extract_email_address(text: str) -> str | None:
    match = re.search(r"[\w.+-]+@[\w.-]+\.\w+", text or "")
    return match.group() if match else None


def _is_confirmation(text: str) -> bool:
    """Check if user text is a positive confirmation to send pending report."""
    t = (text or "").strip().lower()
    t_clean = re.sub(r"[^\w\s]", "", t).strip()
    confirmation_phrases = {
        "yes", "yes send it", "yes send", "send it", "send", "confirm", "proceed",
        "please send", "please send it", "sure", "sure send it", "go ahead", "do it",
        "approved", "ok send", "okay send", "ok send it", "yes please", "send email",
        "send the email", "send report", "send the report", "yes please send",
        "yes send the report", "yes do it", "yes proceed", "yep", "yeah", "ok", "okay",
    }
    if t_clean in confirmation_phrases or t in confirmation_phrases:
        return True
    if re.match(r"^(yes|sure|okay|ok|yep|yeah|confirm|approved|please)\b", t_clean) and any(
        kw in t_clean for kw in ("send", "it", "email", "report", "proceed", "go")
    ):
        return True
    return False


def _is_cancellation(text: str) -> bool:
    """Check if user text is a cancellation of pending send."""
    t = (text or "").strip().lower()
    t_clean = re.sub(r"[^\w\s]", "", t).strip()
    cancellation_phrases = {
        "no", "cancel", "don't send", "dont send", "do not send", "stop", "abort",
        "no don't send", "no dont send", "no cancel", "nevermind", "never mind",
        "cancel send", "don't send it", "dont send it", "do not send it", "no thanks",
    }
    if t_clean in cancellation_phrases or t in cancellation_phrases:
        return True
    if re.match(r"^(no|cancel|stop|abort|don't|dont)\b", t_clean):
        return True
    return False


def extract_report_query(question: str) -> str:
    """Extract the underlying information query or report topic from a user command."""
    q = (question or "").strip()
    # Remove email addresses
    q_no_email = re.sub(r"[\w.+-]+@[\w.-]+\.\w+", "", q)
    # Remove email command phrases
    cleaned = re.sub(
        r"(?i)\b(send\s+(an?\s+)?(email|mail|message|report|answer|summary)\s+(about|on|for|to)?\s*(to)?|send\s+(this\s+|the\s+)?(report\s+|answer\s+|summary\s+|email\s+|mail\s+)?(about|on|for|to)?\s*(to)?|email\s+(this\s+|the\s+)?(report\s+|answer\s+|summary\s+)?(about|on|for|to)?\s*(to)?|mail\s+(this\s+|the\s+)?(report\s+|answer\s+|summary\s+)?(about|on|for|to)?\s*(to)?|send\s+to|email\s+to|mail\s+to)\b",
        "",
        q_no_email,
    )
    cleaned = re.sub(
        r"(?i)\b(send\s+an?\s+email|send\s+email|send\s+this\s+report|send\s+this|send\s+the\s+report|send\s+report|email\s+this|email\s+the\s+report|send\s+it|email\s+it)\b",
        "",
        cleaned,
    )
    cleaned = re.sub(r"(?i)\b(to|on|about|for)\s*$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = cleaned.strip(",.-;: ")
    if cleaned.lower() in ("email", "mail", "report", "summary", "this", "send", "the report", "the summary", "an email", ""):
        return ""
    return cleaned


def _conversation_transcript(conversation_id: str | None) -> list[dict] | None:
    """Load a persisted conversation transcript for email export."""
    if not conversation_id:
        return None
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        return None
    return [
        {"role": message.get("role"), "content": message.get("content", "")}
        for message in storage.get_messages(conversation_id)
        if not message.get("is_error") and message.get("content")
    ]


def _parse_email_intent(
    question: str,
    last_answer: str = "",
    last_citations: list[str] | None = None,
    conversation: list[dict] | None = None,
) -> dict:
    """Parse email intent into structured parameters."""
    direct_email = _extract_email_address(question)
    if direct_email:
        action = "send_report" if ("report" in (question or "").lower()) else ("send_conversation" if any(w in (question or "").lower() for w in ("chat", "conversation", "transcript")) else "send_answer")
        return {
            "action": action,
            "recipient_hint": direct_email,
            "recipient_email": direct_email,
            "include_citations": True,
            "subject_hint": None,
            "body_content": last_answer,
        }

    prompt = f"""Parse this email command into structured parameters.

User command:
{question}

Previous answer (if "send this answer"):
{last_answer or "None"}

Previous citations:
{", ".join(last_citations or []) or "None"}

Respond with ONLY valid JSON:
{{
  "action": "send_answer" | "send_conversation" | "send_report",
  "recipient_hint": "name, department, or email",
  "recipient_email": "email@example.com or null",
  "include_citations": true or false,
  "subject_hint": "optional subject hint or null",
  "body_content": "content to send or null"
}}

Rules:
- Extract email addresses directly if present in the command.
- For "send to Rahul" or "email HR", set recipient_hint accordingly.
- For "send this answer" or "email this summary", action=send_answer.
- For "email today's chat" or "send conversation", action=send_conversation.
- For "send citations" or "include citations", set include_citations=true.
"""

    try:
        response_text = generate_text(prompt)
        parsed = _extract_json(response_text)
        if parsed:
            return parsed
    except LLMError:
        pass

    return {
        "action": "send_answer",
        "recipient_hint": question,
        "recipient_email": _extract_email_address(question),
        "include_citations": "citation" in (question or "").lower(),
        "subject_hint": None,
        "body_content": last_answer,
    }


def _resolve_recipient_email(intent: dict) -> tuple[str | None, str]:
    """Resolve recipient email from intent. Returns (email, display_name)."""
    direct = intent.get("recipient_email") or _extract_email_address(
        intent.get("recipient_hint", "")
    )
    if direct:
        return direct, direct

    hint = intent.get("recipient_hint", "")
    emp = resolve_recipient(hint)
    if emp:
        return emp.get("email"), emp.get("name", hint)

    return None, hint


def _generate_email_subject(action: str, subject_hint: str | None = None) -> str:
    if subject_hint:
        return subject_hint

    subjects = {
        "send_answer": "Knowledge Base Response — Querya Enterprise",
        "send_conversation": "Conversation Transcript — Querya Enterprise",
        "send_report": "Report — Querya Enterprise",
    }
    return subjects.get(action, "Message from Querya Enterprise AI Assistant")


def _generate_professional_email_body(content: str, recipient_name: str = "") -> str:
    greeting = f"Dear {recipient_name}," if recipient_name and "@" not in recipient_name else "Dear Colleague,"
    return f"{greeting}\n\n{content}"


def handle_email_tool_call(
    question: str,
    last_answer: str = "",
    last_citations: list[str] | None = None,
    conversation: list[dict] | None = None,
    conversation_id: str | None = None,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
) -> dict:
    """Detect email intent, generate report and PDF if needed, and send via email_service."""
    transcript = conversation
    if conversation_id and (conversation is None or not conversation):
        transcript = _conversation_transcript(conversation_id)

    intent = _parse_email_intent(question, last_answer, last_citations, transcript)
    recipient_email, recipient_name = _resolve_recipient_email(intent)

    if not recipient_email:
        return {
            "success": False,
            "message": f"Could not resolve recipient for: {intent.get('recipient_hint', question)}. "
                       "Please provide a full email address or a known employee name.",
            "tool": "email_service.send_email",
        }

    action = intent.get("action", "send_report" if ("report" in question.lower() or "report" in intent.get("action", "")) else "send_answer")
    subject = _generate_email_subject(action, intent.get("subject_hint"))

    try:
        if action == "send_conversation" and transcript:
            result = send_conversation_export(
                to=recipient_email,
                subject=subject,
                conversation=transcript,
                cc=cc,
                bcc=bcc,
            )
            return {
                "success": True,
                "message": f"Conversation transcript sent successfully to {recipient_email}.",
                "tool": "email_service.send_html_email",
                "recipient": recipient_email,
                "subject": subject,
                **result,
            }

        content = last_answer or intent.get("body_content", "")
        citations = last_citations or []
        citation_details = []

        # If content is not present, extract query and run RAG search
        if not content:
            report_q = extract_report_query(question)
            if report_q and len(report_q) > 3 and not re.match(r"^(this|the answer|the report|today'?s? chat|summary)$", report_q.lower()):
                retrieval = tool_rag_search(report_q)
                rep = tool_generate_report(report_q, retrieval)
                content = rep["content"]
                citations = rep["citations"]
                citation_details = rep.get("citation_details", [])

        if not content and conversation_id:
            recent_msgs = storage.get_messages(conversation_id)
            prev_assistant = [m for m in recent_msgs if m.get("role") == "assistant" and not m.get("is_error") and m.get("content")]
            if prev_assistant:
                content = prev_assistant[-1]["content"]
                msg_cites = storage.get_message_citations(prev_assistant[-1]["id"])
                citations = [c["document_name"] for c in msg_cites] if msg_cites else []

        if not content:
            return {
                "success": False,
                "message": "What would you like me to include in the report? Please specify the topic or question, and I will generate and prepare the report for you.",
                "tool": "email_service.send_email",
            }

        # Generate PDF report
        title = derive_report_title(question, content)
        pdf_info = tool_generate_pdf_report(
            title=title,
            content=content,
            citations=citations,
            citation_details=citation_details,
        )

        result = tool_email_sender(
            to=recipient_email,
            subject=subject or f"{title} — Querya Enterprise",
            content=content,
            pdf_bytes=pdf_info["pdf_bytes"],
            filename=pdf_info["filename"],
            recipient_name=recipient_name,
            cc=cc,
            bcc=bcc,
        )

        return {
            "success": True,
            "message": f"Report sent successfully to {recipient_email} with the PDF attachment.",
            "tool": "email_service.send_html_email",
            "recipient": recipient_email,
            "subject": subject or f"{title} — Querya Enterprise",
            "attachment": pdf_info["filename"],
            **result,
        }

    except EmailServiceError as e:
        return {
            "success": False,
            "message": str(e),
            "tool": "email_service.send_email",
        }
    except Exception as exc:
        return {
            "success": False,
            "message": f"Email report processing failed: {exc}",
            "tool": "email_service.send_email",
        }


# ── Agentic Report & Email Tools ───────────────────────────────────────────


def tool_rag_search(
    query: str,
    collection_id: str = "enterprise",
    session_id: str | None = None,
    metadata_filter: dict[str, Any] | None = None,
    workspace: str = "enterprise",
) -> RetrievalResult:
    """RAG Search Tool: execute multi-step planned retrieval across knowledge sources."""
    try:
        plan = create_retrieval_plan(query, session_id=session_id)
        plan = {**plan, "query_route": classify_query(query)}
    except Exception:
        plan = {
            "tools": ["hybrid_retrieval"],
            "steps": [{"step": 1, "tool": "hybrid_retrieval", "query": query}],
            "search_queries": [query],
            "reasoning": "Fallback hybrid retrieval.",
        }

    orchestrator = AgentOrchestrator(
        collection_id=f"{settings.upload_namespace_prefix}{session_id}" if session_id and workspace == "upload" else collection_id
    )
    retrieval = orchestrator.execute_plan(
        question=query,
        plan=plan,
        session_id=session_id,
        metadata_filter=metadata_filter,
    )
    return filter_by_relevance(retrieval)


def tool_generate_report(
    query: str,
    retrieval: RetrievalResult,
    workspace: str = "enterprise",
    memory_context: str = "",
    uploaded_files: list[str] | None = None,
) -> dict[str, Any]:
    """Report Generation Tool: generate a clear, structured report from verified RAG evidence."""
    if workspace == "upload" or memory_context or uploaded_files:
        answer = generate_workspace_answer(
            query,
            retrieval.context,
            memory_context=memory_context,
            workspace=workspace,
            uploaded_files=uploaded_files,
        )
    else:
        answer = generate_answer(query, retrieval.context)

    grounded_retrieval = filter_by_grounding(retrieval, answer, query=query)
    title = derive_report_title(query, answer)

    return {
        "title": title,
        "content": answer,
        "citations": grounded_retrieval.citations,
        "citation_details": grounded_retrieval.citation_details,
    }


def tool_generate_pdf_report(
    title: str,
    content: str,
    citations: list[str] | None = None,
    citation_details: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """PDF Generation Tool: compile structured report into a styled PDF attachment."""
    filename = sanitize_filename(title)
    pdf_bytes = generate_pdf_report(
        title=title,
        content=content,
        citations=citations,
        citation_details=citation_details,
    )
    return {
        "filename": filename,
        "pdf_bytes": pdf_bytes,
        "title": title,
        "size_bytes": len(pdf_bytes),
    }


def tool_email_sender(
    to: str,
    subject: str,
    content: str,
    pdf_bytes: bytes | None = None,
    filename: str = "Report.pdf",
    recipient_name: str = "",
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
) -> dict[str, Any]:
    """Email Tool: send report email with attached PDF via SMTP."""
    body = _generate_professional_email_body(content, recipient_name)
    html_body = body.replace("\n", "<br>")

    attachments = []
    if pdf_bytes:
        attachments.append(
            {
                "filename": filename,
                "content": pdf_bytes,
                "content_type": "application/pdf",
            }
        )

    result = send_html_email(
        to=to,
        subject=subject,
        html_body=f"<html><body style='font-family:Arial,sans-serif'>{html_body}</body></html>",
        text_body=body,
        cc=cc,
        bcc=bcc,
        attachments=attachments if attachments else None,
    )
    return result


# ── Agent Retrieval Tools ───────────────────────────────────────────────────


def tool_vector_retrieval(
    query: str,
    collection_id: str = "enterprise",
    metadata_filter: dict[str, Any] | None = None,
    namespace: str | None = None,
    query_embedding: list[float] | None = None,
) -> list[RetrievedChunk]:
    """Dense semantic vector similarity search via Pinecone embeddings."""
    return hybrid_search_service._semantic_search(
        query,
        metadata_filter=metadata_filter,
        namespace=namespace,
        collection_id=collection_id,
        query_embedding=query_embedding,
    )


def tool_bm25_retrieval(
    query: str,
    collection_id: str = "enterprise",
    metadata_filter: dict[str, Any] | None = None,
) -> list[RetrievedChunk]:
    """Lexical keyword retrieval using BM25 token scoring."""
    return hybrid_search_service._keyword_search(
        query,
        collection_id=collection_id,
        metadata_filter=metadata_filter,
    )


def tool_structured_table_retrieval(
    query: str,
    collection_id: str = "enterprise",
    metadata_filter: dict[str, Any] | None = None,
) -> RetrievalResult:
    """Retrieve complete matching structured records (table rows) without Top-K cuts."""
    initial = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
    return hybrid_search_service._complete_structured_retrieval(
        query,
        initial,
        collection_id=collection_id,
        metadata_filter=metadata_filter,
    )


def tool_entity_grounding(
    query: str,
    current_result: RetrievalResult,
    collection_id: str = "enterprise",
) -> RetrievalResult:
    """Ground entity relationships (projects, employees, departments, locations) and format verified blocks."""
    return hybrid_search_service._complete_membership_retrieval(
        query,
        current_result,
        collection_id=collection_id,
    )


def tool_visual_evidence(
    query: str,
    collection_id: str = "enterprise",
) -> list[RetrievedChunk]:
    """Retrieve visual evidence (floor plans, diagrams, charts, OCR) for spatial questions."""
    all_chunks = hybrid_search_service._cache.get_collection(collection_id)
    visual_matches: list[tuple[int, int, RetrievedChunk]] = []
    q_tokens = set(query.lower().split())

    from backend.services.query_routing import (
        detect_requested_visual_types,
        classify_image_visual_types,
        VISUAL_TYPE_CHART,
        VISUAL_TYPE_GRAPH,
        VISUAL_TYPE_DASHBOARD,
        VISUAL_TYPE_REPORT,
        VISUAL_TYPE_ARCHITECTURE,
        VISUAL_TYPE_FLOOR_PLAN,
    )
    requested_vtypes = detect_requested_visual_types(query)
    q_lower = query.lower()

    source_scores: dict[str, int] = {}
    prepared: list[tuple[str, int, int, RetrievedChunk]] = []
    for index, record in enumerate(all_chunks):
        metadata = record.get("metadata") or {}
        source_type = metadata.get("source_type") or metadata.get("content_type")
        text_origin = metadata.get("text_origin")
        is_visual = source_type == "image" or text_origin in (
            "vision",
            "ocr_and_vision",
            "embedded_image_metadata",
            "ocr",
        )
        if not is_visual:
            continue
        text = record.get("text") or ""
        doc_tokens = set(text.lower().split())
        score = len(q_tokens & doc_tokens)
        if requested_vtypes:
            chunk_types = classify_image_visual_types(text, str(record.get("filename") or ""), metadata)
            if requested_vtypes & {VISUAL_TYPE_CHART, VISUAL_TYPE_GRAPH, VISUAL_TYPE_DASHBOARD, VISUAL_TYPE_REPORT}:
                if chunk_types & {VISUAL_TYPE_CHART, VISUAL_TYPE_GRAPH, VISUAL_TYPE_DASHBOARD, VISUAL_TYPE_REPORT}:
                    score = score * 3 + 20
                else:
                    score = 0
            elif requested_vtypes & {VISUAL_TYPE_ARCHITECTURE}:
                if chunk_types & {VISUAL_TYPE_ARCHITECTURE}:
                    boost = 30 if "security" in q_lower and ("security" in text.lower() or "security" in str(record.get("filename") or "").lower()) else 20
                    score = score * 2 + boost
                else:
                    score = max(0, score - 5)
            elif requested_vtypes & {VISUAL_TYPE_FLOOR_PLAN}:
                if chunk_types & {VISUAL_TYPE_FLOOR_PLAN}:
                    score = score * 2 + 20
                else:
                    score = 0
        chunk = RetrievedChunk.from_cache_record(record)
        chunk.keyword_score = float(score)
        chunk.semantic_score = 0.95 if score > 0 else 0.5
        chunk.rerank_score = 5.0 if score > 0 else 0.0
        # A visual document may be indexed as several complementary chunks.
        # Rank the image as a whole, then pass every chunk from the selected
        # image so a generic title chunk cannot hide its metric/detail chunks.
        source = str(metadata.get("relative_path") or chunk.path or chunk.filename).casefold()
        source_scores[source] = max(source_scores.get(source, 0), score)
        prepared.append((source, score, index, chunk))

    selected_sources = {
        source
        for source, _score in sorted(
            ((source, score) for source, score in source_scores.items() if score > 0),
            key=lambda item: (-item[1], item[0])
        )[:3]
    }
    selected_chunks = [
        (score, index, chunk)
        for source, score, index, chunk in prepared
        if source in selected_sources
    ]
    selected_chunks.sort(key=lambda item: (-item[0], item[1]))
    for _score, _index, chunk in selected_chunks:
        chunk.metadata["visual_query_candidate"] = True
    return [chunk for _score, _index, chunk in selected_chunks]


def tool_hybrid_retrieval(
    query: str,
    collection_id: str = "enterprise",
    metadata_filter: dict[str, Any] | None = None,
    requirements: set[str] | None = None,
    semantic_namespace: str | None = None,
    query_embedding: list[float] | None = None,
) -> RetrievalResult:
    """Execute complete unified hybrid retrieval pipeline with RRF and Cross-Encoder."""
    return hybrid_search_service.retrieve(
        query,
        collection_id=collection_id,
        metadata_filter=metadata_filter,
        requirements=requirements,
        semantic_namespace=semantic_namespace,
        query_embedding=query_embedding,
    )


def tool_uploaded_pdfs(
    session_id: str,
    query: str,
) -> RetrievalResult:
    """Retrieve evidence from user-uploaded session documents."""
    if not session_id or session_id not in _session_chunks:
        return RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
    collection_id = f"{settings.upload_namespace_prefix}{session_id}"
    return hybrid_search_service.retrieve(
        query,
        collection_id=collection_id,
        semantic_namespace=collection_id,
    )


# ── Evidence Sufficiency Check ──────────────────────────────────────────────


def check_evidence_sufficiency(
    question: str,
    result: RetrievalResult,
    steps_completed: list[dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate whether the accumulated evidence is sufficient to answer the query.

    Checks:
    - If structured membership was asked, are matching records grounded?
    - If location/floor was asked, is visual/location evidence present?
    - If standard text was asked, is context non-empty with supporting chunks?
    """
    context = result.context or ""
    chunks = result.chunks or []
    citations = result.citations or []

    if not chunks and not context.strip():
        return {
            "sufficient": False,
            "confidence": 0.0,
            "missing_aspects": ["no_evidence_found"],
            "reason": "No evidence was retrieved.",
        }

    q_lower = question.lower()
    missing: list[str] = []

    # Check location evidence if query explicitly asks about location/floor/room
    asks_location = any(kw in q_lower for kw in ("where", "location", "floor", "room", "located"))
    if asks_location:
        has_location_evidence = any(
            "floor" in (c.text or "").lower()
            or "room" in (c.text or "").lower()
            or (c.metadata or {}).get("source_type") == "image"
            or "DEPARTMENT LOCATIONS" in context
            for c in chunks
        )
        if not has_location_evidence and not any(s.get("tool") == "visual_evidence" for s in steps_completed):
            missing.append("visual_location_evidence")

    # Check structured records if query asks for roster/membership
    asks_membership = any(kw in q_lower for kw in ("who works", "team member", "employees on", "list all", "assigned to"))
    if asks_membership:
        has_structured = any(
            (c.metadata or {}).get("requirement") == "structured"
            or (c.metadata or {}).get("doc_type") in ("table_row", "table_join")
            or "AUTHORITATIVE STRUCTURED" in context
            for c in chunks
        )
        if not has_structured and not any(s.get("tool") == "structured_table_retrieval" for s in steps_completed):
            missing.append("structured_table_evidence")

    is_sufficient = len(missing) == 0 and len(chunks) > 0
    confidence = 0.95 if is_sufficient else 0.4

    return {
        "sufficient": is_sufficient,
        "confidence": confidence,
        "missing_aspects": missing,
        "reason": "Evidence satisfies query requirements." if is_sufficient else f"Missing aspects: {', '.join(missing)}",
    }


# ── Agentic Orchestrator ────────────────────────────────────────────────────


def _named_query_entities(question: str) -> set[str]:
    """Return proper-noun style entities a lookup would resolve against records."""
    found = {
        match.casefold()
        for match in re.findall(
            r"\b(?:Project|Vendor|Client|Incident|Employee|Sprint|Team)\s+([A-Za-z][A-Za-z0-9_-]{2,})\b",
            question,
        )
    }
    found.update(m.casefold() for m in re.findall(r"\b(?:EMP|PRJ|INC|CNT|VND|SK)\d+\b", question, re.I))
    return found


def _entity_absent_from_corpus(question: str, collection_id: str) -> bool:
    """True when every entity named by the query exists nowhere in the indexed corpus.

    Only that case makes an empty structured lookup authoritative: a query whose
    entity does exist somewhere still needs document/visual evidence considered
    before the system abstains.
    """
    entities = _named_query_entities(question)
    if not entities:
        return False
    corpus = "\n".join(
        str(record.get("text") or "")
        for record in hybrid_search_service._cache.get_collection(collection_id)
    ).casefold()
    return not any(entity in corpus for entity in entities)


class AgentOrchestrator:
    """Agentic RAG Orchestrator that coordinates planning, multi-step tool calls, and grounded answer generation."""

    def __init__(self, collection_id: str = "enterprise") -> None:
        self.collection_id = collection_id

    def execute_plan(
        self,
        question: str,
        plan: dict[str, Any],
        session_id: str | None = None,
        metadata_filter: dict[str, Any] | None = None,
        query_embedding: list[float] | None = None,
    ) -> RetrievalResult:
        """Execute a planned multi-step retrieval pipeline across selected tools."""
        steps = plan.get("steps") or []
        accumulated_chunks: list[RetrievedChunk] = []
        existing_chunk_ids: set[str] = set()
        completed_steps: list[dict[str, Any]] = []

        current_result = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
        structured_lookup_returned_empty = False

        for step in steps:
            tool_name = step.get("tool")
            step_query = step.get("query") or question
            completed_steps.append(step)
            step_embedding = query_embedding if step_query == question else None

            try:
                if tool_name == "structured_table_retrieval":
                    res = tool_structured_table_retrieval(step_query, self.collection_id, metadata_filter)
                    # A successful exact structured lookup that found no rows is
                    # authoritative. Falling through to hybrid retrieval can
                    # return unrelated semantic matches and needlessly rerank
                    # them before the answer abstains.
                    from backend.services.structured_query_detector import detect_structured_intent

                    structured_intent = detect_structured_intent(question)
                    has_record_evidence = any(
                        (chunk.metadata or {}).get("doc_type") in {"table_row", "table_join"}
                        for chunk in res.chunks
                    )
                    if not has_record_evidence and structured_intent.operation in {"lookup", "list"}:
                        structured_lookup_returned_empty = True
                        # Schema headings alone cannot answer an entity lookup
                        # or membership question. Drop them so they neither
                        # trigger a fallback nor reach answer generation.
                        res = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
                    current_result = self._merge_results(current_result, res)

                elif tool_name == "entity_grounding":
                    res = tool_entity_grounding(step_query, current_result, self.collection_id)
                    current_result = res

                elif tool_name == "visual_evidence":
                    visual_chunks = tool_visual_evidence(step_query, self.collection_id)
                    if visual_chunks:
                        res = hybrid_search_service._build_context(
                            current_result.chunks + visual_chunks,
                            guarantee_visual=True,
                        )
                        current_result = res

                elif tool_name == "vector_retrieval":
                    vec_chunks = tool_vector_retrieval(
                        step_query, self.collection_id, metadata_filter, query_embedding=step_embedding
                    )
                    res = hybrid_search_service._build_context(current_result.chunks + vec_chunks)
                    current_result = res

                elif tool_name == "bm25_retrieval":
                    bm25_chunks = tool_bm25_retrieval(step_query, self.collection_id, metadata_filter)
                    res = hybrid_search_service._build_context(current_result.chunks + bm25_chunks)
                    current_result = res

                elif tool_name == "uploaded_pdfs" and session_id:
                    res = tool_uploaded_pdfs(session_id, step_query)
                    current_result = self._merge_results(current_result, res)

                elif tool_name == "employee_directory":
                    requirements = analyze_query(step_query).requirements
                    res = tool_hybrid_retrieval(
                        step_query,
                        self.collection_id,
                        metadata_filter=metadata_filter,
                        requirements=requirements,
                        query_embedding=step_embedding,
                    )
                    current_result = self._merge_results(current_result, res)

                else:  # Default / hybrid_retrieval
                    requirements = analyze_query(step_query).requirements
                    res = tool_hybrid_retrieval(
                        step_query,
                        self.collection_id,
                        metadata_filter=metadata_filter,
                        requirements=requirements,
                        query_embedding=step_embedding,
                    )
                    current_result = self._merge_results(current_result, res)

            except Exception as step_exc:
                logger.warning(
                    "agent_step_execution_failed",
                    extra={"tool": tool_name, "error": str(step_exc)},
                )

            # Check evidence sufficiency after each step for early exit / follow-up
            sufficiency = check_evidence_sufficiency(question, current_result, completed_steps)
            if sufficiency["sufficient"] and len(completed_steps) >= len(steps):
                break

        # Fallback to hybrid retrieval if no chunks were gathered
        if not current_result.chunks:
            from backend.services.structured_query_planner import is_record_query
            from backend.services.structured_query_detector import detect_structured_intent
            from backend.services.query_routing import classify_query

            pure_visual_query = classify_query(question) == "visual"
            record_query = (
                not pure_visual_query
                and is_record_query(question, self.collection_id)
            )
            structured_intent = detect_structured_intent(question)
            if record_query:
                # The schema owns this question, so the record engine gets the
                # first say: a stated identifier that no row carries is a
                # reportable "no such record", not an empty result that reads as
                # a knowledge base with nothing in it.
                completed = hybrid_search_service._complete_structured_retrieval(
                    question,
                    current_result,
                    collection_id=self.collection_id,
                    metadata_filter=metadata_filter,
                )
                if completed.chunks:
                    return completed
            if (
                not pure_visual_query
                and
                structured_lookup_returned_empty
                and structured_intent.operation in {"lookup", "list"}
                and _entity_absent_from_corpus(question, self.collection_id)
            ):
                return current_result
            requirements = analyze_query(question).requirements
            current_result = tool_hybrid_retrieval(
                question,
                self.collection_id,
                metadata_filter=metadata_filter,
                requirements=requirements,
                query_embedding=query_embedding,
            )

        # Re-apply query-level structured predicates after every planned tool
        # has finished. Tool results can replace or merge context (for example,
        # entity grounding can add a department roster), so the initial hybrid
        # retrieval's filter alone is not a final-answer boundary.
        from backend.services.structured_query_planner import is_record_query
        from backend.services.query_routing import classify_query
        pure_visual_query = classify_query(question) == "visual"
        if not pure_visual_query and is_record_query(question, self.collection_id):
            current_result = hybrid_search_service._complete_structured_retrieval(
                question,
                current_result,
                collection_id=self.collection_id,
                metadata_filter=metadata_filter,
            )

        # A pure visual query may execute several agent tools. Keep its final
        # answer and citations tied to selected image evidence even if a vector
        # or BM25 tool also found semantically similar code or documents.
        if pure_visual_query:
            query_images = hybrid_search_service._visual_candidates_for_query(
                question,
                self.collection_id,
                metadata_filter,
            )
            allowed_sources = {
                str((chunk.metadata or {}).get("relative_path") or chunk.path or chunk.filename).casefold()
                for chunk in query_images
            }
            # Preserve dense/RRF results and agent-discovered chunks, but only
            # when they belong to an image source selected against the user's
            # original question. Subquery-only visual hits cannot leak into the
            # final answer or citation list.
            selected = list(query_images)
            seen_ids = {chunk.id for chunk in selected}
            for chunk in current_result.chunks:
                source_key = str(
                    (chunk.metadata or {}).get("relative_path") or chunk.path or chunk.filename
                ).casefold()
                if (
                    chunk.id not in seen_ids
                    and source_key in allowed_sources
                    and hybrid_search_service._is_visual_chunk(chunk)
                ):
                    selected.append(chunk)
                    seen_ids.add(chunk.id)
            if selected:
                selected = hybrid_search_service._rerank(
                    question,
                    selected,
                    top_k=len(selected),
                    candidate_limit=len(selected),
                    force_cross_encoder=True,
                )
                visual_source_order: dict[str, int] = {}
                for chunk in query_images:
                    source_key = str(
                        (chunk.metadata or {}).get("relative_path") or chunk.path or chunk.filename
                    ).casefold()
                    visual_source_order.setdefault(source_key, len(visual_source_order))
                selected.sort(
                    key=lambda chunk: (
                        visual_source_order.get(
                            str(
                                (chunk.metadata or {}).get("relative_path")
                                or chunk.path
                                or chunk.filename
                            ).casefold(),
                            len(visual_source_order),
                        ),
                        chunk.chunk_index if isinstance(chunk.chunk_index, int) else 0,
                    )
                )
            current_result = hybrid_search_service._build_context(
                selected,
                guarantee_visual=True,
                query=question,
            )

        return current_result

    @staticmethod
    def _merge_results(res1: RetrievalResult, res2: RetrievalResult) -> RetrievalResult:
        """Merge two RetrievalResults while preserving unique chunk IDs and citations."""
        seen_ids = set()
        merged_chunks: list[RetrievedChunk] = []

        for chunk in (res1.chunks or []) + (res2.chunks or []):
            if chunk.id not in seen_ids:
                seen_ids.add(chunk.id)
                merged_chunks.append(chunk)

        # Prioritize visual chunks when visual evidence is present
        merged_chunks.sort(
            key=lambda c: 0 if (
                (getattr(c, "metadata", {}) or {}).get("text_origin") in ("vision", "ocr_and_vision", "ocr", "embedded_image_metadata")
                or (c.filename or "").lower().endswith((".png", ".jpg", ".jpeg"))
            ) else 1
        )

        citations = list(dict.fromkeys((res1.citations or []) + (res2.citations or [])))
        details: list[dict[str, Any]] = []
        seen_details = set()

        for d in (res1.citation_details or []) + (res2.citation_details or []):
            key = (d.get("documentName", "").casefold(), d.get("location"))
            if key not in seen_details:
                seen_details.add(key)
                details.append(d)

        context_parts = []
        if res1.context and res1.context.strip():
            context_parts.append(res1.context)
        if res2.context and res2.context.strip() and res2.context not in res1.context:
            context_parts.append(res2.context)

        return RetrievalResult(
            chunks=merged_chunks,
            context="\n\n".join(context_parts) if context_parts else hybrid_search_service._build_context(merged_chunks).context,
            citations=citations,
            citation_details=details,
            # Exact-file grounding survives a merge: if either side was selected
            # because the question named that file, the combined evidence is
            # still named-file evidence and must not be scored away.
            exact_source_file_evidence=(
                res1.exact_source_file_evidence or res2.exact_source_file_evidence
            ),
        )


@timed_stage("database_persistence_time")
def _persist_agent_event(
    result: dict,
    conversation_id: str | None,
    risk: dict | None = None,
) -> None:
    try:
        storage.record_agent_event(
            {
                "conversation_id": conversation_id,
                "message_id": result.get("message_id"),
                "agent_action": result.get("agent_action"),
                "plan": result.get("plan") or {},
                "confidence": result.get("confidence"),
                "relevance": result.get("relevance"),
                "self_rag_reason": result.get("self_rag_reason"),
                "citations_count": len(result.get("citations") or []),
                "risk_level": (risk or {}).get("level"),
                "risk_reason": (risk or {}).get("reason"),
            }
        )
    except Exception as exc:  # pragma: no cover
        logger.warning("agent_event_persist_failed", extra={"error": str(exc)})


@capture_stage_timings
def run_agentic_rag(
    question: str,
    session_id: str | None = None,
    last_answer: str = "",
    last_citations: list[str] | None = None,
    conversation: list[dict] | None = None,
    conversation_id: str | None = None,
    use_self_rag: bool = True,
    max_retries: int = 2,
    workspace: str = "enterprise",
    memory_context: str = "",
    uploaded_files: list[str] | None = None,
    metadata_filter: dict[str, Any] | None = None,
    use_semantic_cache: bool = True,
) -> dict:
    """
    Main Agentic RAG Entry Point.

    1. Security screening
    2. Email intent detection → email tool
    3. Dynamic retrieval planning
    4. Multi-step tool execution via AgentOrchestrator
    5. Evidence sufficiency check
    6. Grounded answer generation + citations
    7. Automatic fallback to Hybrid RAG on any planning error
    """
    risk = defense_service.assess(question)

    if risk["blocked"]:
        result = {
            "question": question,
            "answer": defense_service.defensive_response(question),
            "citations": [],
            "citation_details": [],
            "agent_action": "blocked",
            "plan": None,
            "risk_level": risk["level"],
            "risk_reason": risk["reason"],
            "workspace": workspace,
        }
        _persist_agent_event(result, conversation_id, risk)
        return result

    conv_key = conversation_id or session_id or "__default__"

    # 1. Check if user is confirming or cancelling a pending email report
    if conv_key in _pending_email_reports:
        if _is_confirmation(question):
            pending = _pending_email_reports.pop(conv_key)
            try:
                tool_email_sender(
                    to=pending["recipient"],
                    subject=pending.get("subject") or f"{pending['title']} — Querya Enterprise",
                    content=pending["report_content"],
                    pdf_bytes=pending.get("pdf_bytes"),
                    filename=pending.get("filename", "Report.pdf"),
                    recipient_name=pending.get("recipient_name", ""),
                )
                msg = f"Report sent successfully to {pending['recipient']} with the PDF attachment."
                result = {
                    "question": question,
                    "answer": msg,
                    "citations": pending.get("citations", []),
                    "citation_details": pending.get("citation_details", []),
                    "agent_action": "email_sent",
                    "plan": None,
                    "risk_level": risk["level"],
                    "risk_reason": risk["reason"],
                    "workspace": workspace,
                }
                _persist_agent_event(result, conversation_id, risk)
                return result
            except Exception as send_err:
                msg = f"Failed to send email to {pending['recipient']}: {send_err}"
                result = {
                    "question": question,
                    "answer": msg,
                    "citations": [],
                    "citation_details": [],
                    "agent_action": "email_failed",
                    "plan": None,
                    "risk_level": risk["level"],
                    "risk_reason": risk["reason"],
                    "workspace": workspace,
                }
                _persist_agent_event(result, conversation_id, risk)
                return result

        elif _is_cancellation(question):
            _pending_email_reports.pop(conv_key)
            msg = "Email sending has been cancelled. The report has not been sent."
            result = {
                "question": question,
                "answer": msg,
                "citations": [],
                "citation_details": [],
                "agent_action": "email_cancelled",
                "plan": None,
                "risk_level": risk["level"],
                "risk_reason": risk["reason"],
                "workspace": workspace,
            }
            _persist_agent_event(result, conversation_id, risk)
            return result

    # 2. Check for email intent or pending email draft
    has_pending_draft = conv_key in _pending_email_drafts
    is_email = _is_email_intent(question) or has_pending_draft

    if is_email:
        # Extract recipient
        recipient_email = _extract_email_address(question)
        recipient_name = recipient_email or ""
        if not recipient_email and has_pending_draft:
            recipient_email = _pending_email_drafts[conv_key].get("recipient")
            recipient_name = _pending_email_drafts[conv_key].get("recipient_name", recipient_email or "")

        if not recipient_email:
            transcript = conversation or (_conversation_transcript(conversation_id) if conversation_id else None)
            intent = _parse_email_intent(question, last_answer, last_citations, transcript)
            recipient_email, recipient_name = _resolve_recipient_email(intent)

        if not recipient_email:
            result = {
                "question": question,
                "answer": f"Could not resolve recipient for: {question}. Please provide a full email address or a known employee name.",
                "citations": [],
                "citation_details": [],
                "agent_action": "email_error",
                "plan": None,
                "risk_level": risk["level"],
                "risk_reason": risk["reason"],
                "workspace": workspace,
            }
            _persist_agent_event(result, conversation_id, risk)
            return result

        # Extract report topic / query
        report_query = extract_report_query(question) if not has_pending_draft else question

        report_content = ""
        report_citations = []
        report_details = []
        report_title = ""

        # Case A: If user provided a topic in prompt or follow-up to draft
        if report_query and len(report_query) > 3 and not re.match(r"^(this|the answer|the report|today'?s? chat|summary)$", report_query.lower()):
            retrieval = tool_rag_search(
                report_query,
                collection_id=f"{settings.upload_namespace_prefix}{session_id}" if session_id and workspace == "upload" else "enterprise",
                session_id=session_id,
                metadata_filter=metadata_filter,
                workspace=workspace,
            )
            report_data = tool_generate_report(
                report_query,
                retrieval,
                workspace=workspace,
                memory_context=memory_context,
                uploaded_files=uploaded_files,
            )
            report_content = report_data["content"]
            report_citations = report_data["citations"]
            report_details = report_data["citation_details"]
            report_title = report_data["title"]

        # Case B: If last_answer is present
        elif last_answer:
            report_content = last_answer
            report_citations = last_citations or []
            report_details = []
            report_title = derive_report_title(question, last_answer)

        # Case C: Check conversation history
        elif conversation_id:
            recent_msgs = storage.get_messages(conversation_id)
            prev_assistant = [m for m in recent_msgs if m.get("role") == "assistant" and not m.get("is_error") and m.get("content")]
            prev_user = [m for m in recent_msgs if m.get("role") == "user" and m.get("content")]
            if prev_assistant:
                report_content = prev_assistant[-1]["content"]
                msg_cites = storage.get_message_citations(prev_assistant[-1]["id"])
                report_citations = [c["document_name"] for c in msg_cites] if msg_cites else []
                prev_q = prev_user[-1]["content"] if prev_user else question
                report_title = derive_report_title(prev_q, report_content)
            elif prev_user:
                prev_q = prev_user[-1]["content"]
                retrieval = tool_rag_search(
                    prev_q,
                    collection_id="enterprise",
                    session_id=session_id,
                    metadata_filter=metadata_filter,
                    workspace=workspace,
                )
                report_data = tool_generate_report(prev_q, retrieval, workspace=workspace)
                report_content = report_data["content"]
                report_citations = report_data["citations"]
                report_details = report_data["citation_details"]
                report_title = report_data["title"]

        # Case D: No content or topic available in prompt, last_answer, or history
        if not report_content:
            _pending_email_drafts[conv_key] = {"recipient": recipient_email, "recipient_name": recipient_name}
            ask_msg = "What would you like me to include in the report? Please specify the topic or question, and I will generate and prepare the report for you."
            result = {
                "question": question,
                "answer": ask_msg,
                "citations": [],
                "citation_details": [],
                "agent_action": "email_topic_needed",
                "plan": None,
                "risk_level": risk["level"],
                "risk_reason": risk["reason"],
                "workspace": workspace,
            }
            _persist_agent_event(result, conversation_id, risk)
            return result

        # 3. PDF Generation Tool
        if not report_title:
            report_title = derive_report_title(report_query or question, report_content)
        pdf_info = tool_generate_pdf_report(
            title=report_title,
            content=report_content,
            citations=report_citations,
            citation_details=report_details,
        )

        # 4. Save to pending confirmation
        _pending_email_reports[conv_key] = {
            "recipient": recipient_email,
            "recipient_name": recipient_name,
            "title": report_title,
            "filename": pdf_info["filename"],
            "pdf_bytes": pdf_info["pdf_bytes"],
            "report_content": report_content,
            "citations": report_citations,
            "citation_details": report_details,
            "subject": f"{report_title} — Querya Enterprise",
        }
        _pending_email_drafts.pop(conv_key, None)

        confirmation_text = (
            f"Recipient: {recipient_email}\n\n"
            f"Attachment: {pdf_info['filename']}\n\n"
            f"Report generated successfully.\n\n"
            f"Do you want me to send it?"
        )

        result = {
            "question": question,
            "answer": confirmation_text,
            "citations": report_citations,
            "citation_details": report_details,
            "agent_action": "email_confirmation_pending",
            "plan": None,
            "pending_report": {
                "recipient": recipient_email,
                "attachment": pdf_info["filename"],
            },
            "risk_level": risk["level"],
            "risk_reason": risk["reason"],
            "workspace": workspace,
        }
        _persist_agent_event(result, conversation_id, risk)
        return result

    # ── Semantic Response Cache Integration ──────────────────────────────────────
    # Check semantic cache BEFORE any retrieval/LLM generation.
    # On HIT: return cached answer immediately (bypasses Pinecone, BM25, reranker, Nemotron).
    # On MISS: proceed with normal RAG pipeline, then cache the answer after generation.
    from backend.config import settings
    from backend.services.semantic_cache import semantic_cache, is_cacheable
    from backend.services.embedding_service import generate_embedding

    # Track cacheability and generate embedding once for both GET and SET operations
    query_is_cacheable = False
    query_embedding = None
    cache_status = "bypassed"

    if use_semantic_cache and settings.semantic_cache_enabled and is_cacheable(
        question=question,
        workspace=workspace,
        session_id=session_id,
        memory_context=memory_context,
        uploaded_files=uploaded_files,
        metadata_filter=metadata_filter,
    ):
        query_is_cacheable = True
        cache_status = "miss"
        query_embedding = generate_embedding(question)

        cached_entry, similarity = semantic_cache.get(
            query=question,
            query_embedding=query_embedding,
            threshold=settings.semantic_cache_threshold,
        )

        if cached_entry is not None:
            # Cache HIT: return immediately without calling Pinecone, BM25, reranker, or Nemotron
            logger.info(
                "semantic_cache_hit_in_pipeline",
                extra={"question": question, "similarity": round(similarity, 4)},
            )
            result = {
                "question": question,
                "answer": cached_entry.answer,
                "citations": cached_entry.citations if hasattr(cached_entry, "citations") else [],
                "citation_details": cached_entry.citation_details if hasattr(cached_entry, "citation_details") else [],
                "retrieved_contexts": getattr(cached_entry, "retrieved_contexts", None) or getattr(cached_entry, "citation_details", []) or [],
                "retrieval_context_text": getattr(cached_entry, "retrieval_context_text", None),
                "agent_action": "semantic_cache_hit",
                "cache_status": "hit",
                "cache_similarity": round(float(similarity), 4),
                "plan": None,
                "confidence": 1.0,
                "relevance": 1.0,
                "risk_level": risk["level"],
                "risk_reason": risk["reason"],
                "workspace": workspace,
                # The contract a stored answer was validated against travels with
                # it, so serving from cache reports the same citation metadata a
                # fresh run of the same question would.
                "evidence_contract": (cached_entry.metadata or {}).get("evidence_contract"),
            }
            _persist_agent_event(result, conversation_id, risk)
            return result

    # Cache MISS (or disabled): continue with normal RAG pipeline below
    # (No action needed here; fall through to dynamic retrieval planning.)
# ── End Semantic Cache Integration ──────────────────────────────────────────

    # Dynamic Retrieval Planning
    with timing_span("planning_time"):
        try:
            plan = create_retrieval_plan(question, session_id=session_id)
            plan = {**plan, "query_route": classify_query(question)}
        except Exception as plan_exc:
            logger.warning("agent_planning_failed_fallback", extra={"error": str(plan_exc)})
            plan = {
                "tools": ["hybrid_retrieval"],
                "steps": [{"step": 1, "tool": "hybrid_retrieval", "query": question}],
                "search_queries": [question],
                "reasoning": "Fallback hybrid retrieval.",
            }

    # Execute Multi-Step Retrieval via Orchestrator
    orchestrator = AgentOrchestrator(
        collection_id=f"{settings.upload_namespace_prefix}{session_id}" if session_id and workspace == "upload" else "enterprise"
    )

    with timing_span("retrieval_time"):
        try:
            retrieval = orchestrator.execute_plan(
                question=question,
                plan=plan,
                session_id=session_id,
                metadata_filter=metadata_filter,
                query_embedding=query_embedding,
            )
            retrieval = filter_by_relevance(retrieval)
            retrieval = focus_visual_retrieval(retrieval, question)
        except Exception as exec_exc:
            logger.warning("agent_execution_failed_fallback", extra={"error": str(exec_exc)})
            requirements = analyze_query(question).requirements
            retrieval = filter_by_relevance(
                hybrid_search_service.retrieve(
                    question,
                    collection_id="enterprise",
                    metadata_filter=metadata_filter,
                    requirements=requirements,
                    query_embedding=query_embedding,
                )
            )
            retrieval = focus_visual_retrieval(retrieval, question)

    # Preserve the exact evidence supplied to generation before final citation
    # grounding narrows the user-facing citation list.
    evaluation_retrieved_contexts = list(retrieval.citation_details or [])
    evaluation_context_text = retrieval.context

    # Generate Grounded Final Answer
    # An enterprise record question is answered from its own records. If the
    # record engine contributed no chunk, the surviving evidence belongs to
    # sources that do not hold those records, so generating would answer the
    # question from them.
    record_evidence_absent = workspace == "enterprise" and record_evidence_missing(question, retrieval)
    if record_evidence_absent:
        logger.warning(
            "record_question_without_record_evidence",
            extra={
                "citations": retrieval.citations,
                "chunk_count": len(retrieval.chunks),
                "context_characters": len(retrieval.context),
            },
        )
    # The evidence contract is read once, before anything is generated, so the
    # checks below compare the answer against the evidence that was assembled for
    # it rather than against a re-derivation of the question.
    contract = build_contract(question, retrieval)
    validate_retrieval(contract, retrieval)
    if contract.problems:
        logger.warning(
            "evidence_contract_retrieval_problems",
            extra={"problems": contract.problems, "citations": retrieval.citations},
        )

    with timing_span("generation_time"):
        # Read after generation, never before: a gated or cached answer runs no
        # generation at all, and a flag left over from an earlier request in this
        # worker thread would brand it incomplete.
        record_output_budget_exhausted(False)
        # Planner/self-RAG stages may have failed and recovered; only the final
        # answer generation decides whether the request itself failed.
        clear_llm_failure()
        clear_llm_provider_used()
        if record_evidence_absent:
            answer = record_evidence_refusal_answer()
        elif workspace == "upload" or memory_context or uploaded_files:
            answer = generate_workspace_answer(
                question,
                retrieval.context,
                memory_context=memory_context,
                workspace=workspace,
                uploaded_files=uploaded_files,
            )
        else:
            answer = generate_answer(question, retrieval.context)

    # A provider that could not produce an answer leaves a canned message. It
    # must not be cached, cited or scored as if the model had answered.
    llm_failure = get_llm_failure()

    # A provider that stopped at its output budget leaves a partial answer. It
    # is kept and reported as incomplete rather than stored as if finished, so
    # neither the cache nor the conversation replays a truncated answer quietly.
    answer_is_incomplete = output_budget_exhausted()

    retrieval = filter_by_grounding(retrieval, answer, query=question)
    validate_answer(contract, answer, citations=retrieval.citations)
    if contract.problems:
        logger.warning(
            "evidence_contract_answer_problems",
            extra={"problems": contract.problems, "citations": retrieval.citations},
        )

    # ── Semantic Cache Storage (CACHE MISS path) ───────────────────────────────────
    # Store the generated answer in cache if the query was cacheable and answer is valid
    if use_semantic_cache and query_is_cacheable and query_embedding and answer and answer.strip():
        if answer_is_incomplete:
            logger.warning("semantic_cache_skipped_for_incomplete_answer", extra={"question": question})
        elif llm_failure:
            logger.warning("semantic_cache_skipped_for_llm_failure", extra={"question": question})
        else:
            semantic_cache.set(
                query=question,
                embedding=query_embedding,
                answer=answer,
                citations=retrieval.citations,
                citation_details=retrieval.citation_details,
                retrieved_contexts=evaluation_retrieved_contexts,
                retrieval_context_text=evaluation_context_text,
                evidence_contract=contract.to_payload(),
            )
            logger.info(
                "semantic_cache_set",
                extra={"question": question, "citations_count": len(retrieval.citations)},
            )
    # ── End Semantic Cache Storage ────────────────────────────────────────────────

    result = {
        "question": question,
        "answer": answer,
        "citations": retrieval.citations,
        "citation_details": retrieval.citation_details,
        "retrieved_contexts": evaluation_retrieved_contexts,
        "retrieval_context_text": evaluation_context_text,
        "agent_action": "agentic_rag",
        "cache_status": cache_status,
        "incomplete": {
            "is_incomplete": answer_is_incomplete,
            "reason": INCOMPLETE_ANSWER_REASON if answer_is_incomplete else None,
            "notice": INCOMPLETE_ANSWER_NOTICE if answer_is_incomplete else "",
        },
        "plan": plan,
        "confidence": 0.95 if retrieval.chunks else 0.0,
        "relevance": 0.95 if retrieval.chunks else 0.0,
        "risk_level": risk["level"],
        "risk_reason": risk["reason"],
        "workspace": workspace,
        "timings": current_timings(),
        "evidence_contract": contract.to_payload(),
        "llm_failure": llm_failure,
        "provider_used": get_llm_provider_used(),
    }

    _persist_agent_event(result, conversation_id, risk)
    return result
