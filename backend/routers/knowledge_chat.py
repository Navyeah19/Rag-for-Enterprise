from __future__ import annotations
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from pathlib import Path
import json
import logging
import time
import uuid

from backend.services import kb_service
from backend.services.document_loader import load_documents, get_total_files
from backend.services.chunking import chunk_documents
from backend.services.embedding_service import generate_embeddings
from backend.services.pinecone_service import upload_chunks
from backend.services.chat_service import (
    EVIDENCE_GROUNDING_RULES,
    _length_directive,
    generate_answer,
    line_by_line_rules,
    record_evidence_missing,
    record_evidence_refusal_answer,
)
from backend.services.hybrid_search import hybrid_search_service
from backend.services.evidence_filter import filter_by_grounding, filter_by_relevance
from backend.services.query_requirements import analyze_query
from backend.services.security_service import get_current_user, require_rank
from backend.services.spell_correction import correct_query
from backend.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/knowledge",
    tags=["Knowledge Base"]
)


class ChatRequest(BaseModel):
    question: str
    metadata_filter: dict | None = None
    conversation_id: str | None = None
    # When the primary LLM is out of service the frontend shows "Switch to
    # Groq / Gemini" buttons. Clicking one resends the same question with
    # force_provider set so the stream skips the primary and goes straight
    # to the requested provider.
    force_provider: str | None = None


@router.get("/documents")
def documents(user: dict = Depends(get_current_user)):

    docs = load_documents()
    chunks = chunk_documents(docs)

    return {
        "total_documents": get_total_files(),
        "pages_loaded": len(docs),
        "total_chunks": len(chunks),
        "chunks": chunks
    }


@router.post("/index")
def index_documents(user: dict = Depends(require_rank("admin"))):

    docs = load_documents()
    chunks = chunk_documents(docs)

    texts = [chunk["text"] for chunk in chunks]
    embeddings = generate_embeddings(texts)
    for idx, chunk in enumerate(chunks):
        chunk["embedding"] = embeddings[idx]

    total = upload_chunks(chunks)
    hybrid_search_service.index_chunks("enterprise", chunks)

    return {
        "message": "Knowledge Base Indexed Successfully",
        "documents": get_total_files(),
        "pages_loaded": len(docs),
        "chunks_uploaded": total
    }


from backend.services.agent_service import run_agentic_rag
from backend.services.citation_service import get_document_preview_data
from backend.services.evaluation_service import capture_live_evaluation_artifacts, schedule_live_evaluation
from backend.services.evaluation_timing import collect_stage_timings, current_timings, timing_span
from backend.services.query_intent import answer_shape_directive, requests_line_by_line_explanation


@router.post("/chat")
def chat(request: ChatRequest, user: dict = Depends(get_current_user)):
    question = correct_query(request.question)
    request_id = uuid.uuid4().hex
    started = time.perf_counter()
    result = run_agentic_rag(
        question=question,
        metadata_filter=request.metadata_filter,
        workspace="enterprise",
    )
    latency_ms = (time.perf_counter() - started) * 1000.0
    live_artifacts = capture_live_evaluation_artifacts(
        query=question,
        response=result,
        response_latency_ms=latency_ms,
        request_id=request_id,
        conversation_id=request.conversation_id,
    )
    live_eval_future = schedule_live_evaluation(artifact=live_artifacts)
    return {
        "question": question,
        "answer": result["answer"],
        "citations": result["citations"],
        "citation_details": result["citation_details"],
        "plan": result.get("plan"),
        "agent_action": result.get("agent_action"),
        "evidence_contract": result.get("evidence_contract"),
        "request_id": request_id,
        "live_evaluation_id": getattr(live_eval_future, "live_evaluation_id", None),
    }


@router.post("/chat/stream")
def chat_stream(request: ChatRequest, user: dict = Depends(get_current_user)):
    """Stream the final answer progressively to the frontend.

    When ``request.force_provider`` is set (e.g. ``"groq"`` or ``"gemini"``)
    the primary LLM provider is overridden for this single request so the
    frontend "Switch to Groq / Gemini" buttons can bypass a failed primary.
    """
    question = correct_query(request.question)
    request_id = uuid.uuid4().hex

    async def stream_generator():
        try:
            request_started = time.perf_counter()
            from backend.services.semantic_cache import semantic_cache, is_cacheable
            from backend.services.embedding_service import generate_embedding, get_embedding_call_count
            from backend.services.hybrid_search import hybrid_search_service
            from backend.services.evidence_filter import filter_by_grounding, filter_by_relevance
            from backend.services.evidence_contract import (
                build_contract,
                validate_answer,
                validate_retrieval,
            )
            from backend.services.query_requirements import analyze_query
            from backend.services.query_routing import classify_query
            from backend.services.planner_service import create_retrieval_plan
            from backend.services.agent_service import AgentOrchestrator
            from backend.services.chat_service import (
                extract_authoritative_table,
                generate_answer,
                missing_source_answer,
                authoritative_security_scenario_answer,
                authoritative_orion_contingency_answer,
            )
            from backend.services.llm_service import (
                LLMError,
                generate_text_stream,
                get_llm_failure,
                get_llm_provider_used,
                get_llm_retry_count,
                get_llm_retry_time_ms,
            )
            from backend.services.llm_reliability import friendly_llm_message
            from backend.config import settings

            # ── force_provider override ────────────────────────────────────
            # When the frontend requests a specific provider (e.g. "groq" or
            # "gemini"), patch the module-level provider cache for this
            # request so generate_text_stream uses that provider directly.
            _forced_provider_ctx = None
            if request.force_provider:
                from backend.services import llm_service as _llm_svc
                from backend.services.providers.groq import GroqLLMProvider
                from backend.services.providers.gemini import GeminiLLMProvider
                from backend.services.providers.ollama import OllamaLLMProvider

                _fp = request.force_provider.strip().lower()
                _forced: object | None = None
                if _fp == "groq":
                    _forced = GroqLLMProvider(
                        model=settings.groq_model,
                        base_url=settings.groq_base_url,
                        api_key=settings.groq_api_key,
                    )
                elif _fp == "gemini":
                    _forced = GeminiLLMProvider(
                        model=settings.llm_fallback_model or "gemini-3.5-flash-lite",
                        api_key=settings.google_api_key,
                    )
                elif _fp == "ollama":
                    _forced = OllamaLLMProvider(model=settings.generation_model)

                if _forced is not None:
                    import threading
                    _lock = threading.RLock()
                    _orig_provider = _llm_svc._provider
                    _orig_fallbacks = _llm_svc._fallback_providers
                    with _lock:
                        _llm_svc._provider = _forced
                        _llm_svc._fallback_providers = []
                    logger.info(
                        "stream_force_provider",
                        extra={"provider": _fp, "request_id": request_id},
                    )
                    _forced_provider_ctx = (_llm_svc, _orig_provider, _orig_fallbacks, _lock)
            # ──────────────────────────────────────────────────────────────

            # Check semantic cache first
            query_is_cacheable = False
            query_embedding = None

            if settings.semantic_cache_enabled and is_cacheable(
                question=question,
                workspace="enterprise",
                session_id=None,
                memory_context="",
                uploaded_files=None,
                metadata_filter=request.metadata_filter,
            ):
                query_is_cacheable = True
                query_embedding = generate_embedding(question)

                cached_entry, similarity = semantic_cache.get(
                    query=question,
                    query_embedding=query_embedding,
                    threshold=settings.semantic_cache_threshold,
                )

                if cached_entry is not None:
                    cache_latency_ms = (time.perf_counter() - request_started) * 1000.0
                    cache_details = (
                        getattr(cached_entry, "retrieved_contexts", None)
                        or getattr(cached_entry, "citation_details", [])
                        or []
                    )
                    cache_timings = {
                        **current_timings(),
                        "cache_lookup_time": cache_latency_ms,
                        "embedding_call_count": float(get_embedding_call_count()),
                        "llm_retry_count": float(get_llm_retry_count()),
                        "llm_retry_time_ms": round(float(get_llm_retry_time_ms()), 3),
                    }
                    cache_artifacts = capture_live_evaluation_artifacts(
                        query=question,
                        response={
                            "answer": cached_entry.answer,
                            "retrieved_contexts": cache_details,
                            "retrieval_context_text": getattr(cached_entry, "retrieval_context_text", None),
                            "citations": getattr(cached_entry, "citations", []) or [],
                            "timings": cache_timings,
                            "cache_status": "hit",
                            "cache_similarity": round(float(similarity), 4),
                        },
                        response_latency_ms=cache_latency_ms,
                        request_id=request_id,
                        conversation_id=request.conversation_id,
                    )
                    eval_future = schedule_live_evaluation(artifact=cache_artifacts)
                    # Cache HIT: return cached answer as a single chunk
                    yield json.dumps({
                        "type": "cache_hit",
                        "question": question,
                        "answer": cached_entry.answer,
                        "citations": cached_entry.citations if hasattr(cached_entry, "citations") else [],
                        "citation_details": cached_entry.citation_details if hasattr(cached_entry, "citation_details") else [],
                        "evidence_contract": (getattr(cached_entry, "metadata", None) or {}).get(
                            "evidence_contract"
                        ),
                        "agent_action": "semantic_cache_hit",
                        "cache_status": "hit",
                        "cache_similarity": round(float(similarity), 4),
                        "request_id": request_id,
                        "live_evaluation_id": getattr(eval_future, "live_evaluation_id", None),
                        "latency_ms": cache_latency_ms,
                        "done": True,
                    }) + "\n"
                    return

            # Cache MISS: Run retrieval pipeline (non-streamed part)
            with timing_span("planning_time"):
                plan = create_retrieval_plan(question, session_id=None)
                plan = {**plan, "query_route": classify_query(question)}

            orchestrator = AgentOrchestrator(collection_id="enterprise")
            with timing_span("retrieval_time"):
                retrieval = orchestrator.execute_plan(
                    question=question,
                    plan=plan,
                    session_id=None,
                    metadata_filter=request.metadata_filter,
                    query_embedding=query_embedding,
                )
                retrieval = filter_by_relevance(retrieval)
            prompt_retrieval_context = retrieval.context
            prompt_retrieval_details = list(retrieval.citation_details or [])

            # A record question is answered from its own records. When the record
            # engine contributed no chunk, the surviving evidence belongs to
            # sources that do not hold those records, and the model would answer
            # the question from them — so nothing from this retrieval is
            # presented as support.
            record_evidence_absent = record_evidence_missing(question, retrieval)
            if record_evidence_absent:
                logger.warning(
                    "record_question_without_record_evidence",
                    extra={
                        "citations": retrieval.citations,
                        "chunk_count": len(retrieval.chunks),
                        "context_characters": len(retrieval.context),
                    },
                )

            # The same contract the non-streaming path reports is read from this
            # retrieval before generation, so a streamed answer's citation
            # metadata cannot disagree with the one a refresh would produce.
            contract = build_contract(question, retrieval)
            validate_retrieval(contract, retrieval)
            if contract.problems:
                logger.warning(
                    "evidence_contract_retrieval_problems",
                    extra={"problems": contract.problems, "citations": retrieval.citations},
                )

            # Send retrieval metadata before streaming
            yield json.dumps({
                "type": "metadata",
                "question": question,
                "citations": [] if record_evidence_absent else retrieval.citations,
                "citation_details": [] if record_evidence_absent else retrieval.citation_details,
                "evidence_contract": None if record_evidence_absent else contract.to_payload(),
                "agent_action": "agentic_rag",
                "plan": plan,
            }) + "\n"

            # Build prompt for streaming generation. A per-line code walkthrough
            # needs its own rules block: the default rules ask for the smallest
            # answer and forbid walking the evidence, which is exactly what a
            # line-by-line explanation must do.
            if requests_line_by_line_explanation(question):
                rules_section = line_by_line_rules(question)
            else:
                rules_section = f"""Rules:
- Answer the exact question from the supplied enterprise context; include relevant facts rather than replacing them with a generic description.
- Do not invent or infer missing facts. State when the supplied evidence is insufficient.
- Keep citations tied to the evidence used, and do not cite a source absent from the retrieval result.
- {answer_shape_directive(question)}
- {_length_directive(question)}
{EVIDENCE_GROUNDING_RULES}
- First, determine what the user is actually asking for: a count, a list of
  items or responsibilities, one or more specific people or entities, a comparison between two
  things, a concise summary, or an explanation of why or how something works.
  Then give the smallest answer that fully satisfies that request.
- Match the answer to the requested form:
  * a count -> state the number, at most with one short sentence of context;
  * a structured cross-table question / table data / joined records / team roster / allocations -> ALWAYS use the complete structured retrieval result as the single source of truth and render the verified joined records as a markdown table first with a concise heading before it (e.g. `### [Heading]`). The table column names must be derived dynamically from the actual source schemas (e.g. Employee ID, Employee Name, Project Role, Department, Location, etc., preserving each as a separate column). Include exactly one record per row. Use verified matching keys only. Do not calculate, infer, add, remove, or modify structured records. Format only the verified records provided in STRUCTURED_RESULT. If a value is (unknown), preserve (unknown). Use only the supplied evidence;
  * list and responsibility questions (e.g. responsibilities, duties, functions, roles, key capabilities, or categorized lists) -> produce a concise, structured answer:
    1. Start with a clear heading that names the items the user actually asked for; never reuse an example heading or introduce an entity that the evidence does not identify, followed by a blank line;
    2. Present each distinct responsibility, function, or item as a bold category followed by a colon and exactly one concise explanatory sentence (e.g. `**Category Name**: Explanatory sentence.`);
    3. Keep every entry strictly grounded in the retrieved evidence and do not add unsupported or fabricated information;
    4. Apply this format dynamically to any similar list or responsibility questions without hardcoding headings, categories, or content;
  * a simple list / single-source enumeration of items or entities -> answer bullet-wise with one bullet point `- ` per record;
  * a lookup of people or entities -> answer with the names of every matching entity found in the context;
  * a comparison -> contrast the two things directly, stating the key facts about both sides, keeping it brief;
  * a summary -> condense the key points into a short paragraph;
  * an explanation -> explain the reason or process briefly.
- When the user asks for an enumeration or a complete set, include all of the
  matching items present in the context; never under-report. Treat each record
  in the context as a separate item and do not collapse entries that happen to
  share a name or label. Omit only items that are not requested or not present
  in the context.
- Never guess, hallucinate, or invent missing records, names, departments, locations,
  roles, IDs, or relationships. If a field or relationship is not present in the
  evidence, report it as unknown/unavailable.
- Do not add extra items, commentary, or detail the user did not ask for.
  Expand only when the user explicitly requests more detail.
- State the answer directly in your first sentence (or clear heading for list and responsibility questions). No preamble, no
  "I need to answer...", "Looking through the context...", no restating the
  question, and no meta-commentary about which sections you read.
- Never expose reasoning or the retrieval process. Do not use phrases like
  "I found...", "Based on the context...", "Looking through the documents...",
  or "The retrieved information shows...". Do not narrate or walk through the
  evidence, do not output chain-of-thought or reasoning tags. Return only the
  final answer.
- Do not restate large portions of the retrieved text. Use the evidence only
  to determine the answer, then state it in your own words.
- Do not describe the search process or list source documents."""

            prompt = f"""
You are an enterprise AI assistant.

Answer ONLY from the provided context.

If the answer is not present, reply exactly:
"I couldn't find this information in the enterprise knowledge base."

{rules_section}

Context:
{retrieval.context}

Question:
{question}
"""

            # Stream the LLM generation
            with timing_span("generation_time"):
                verified_security_answer = authoritative_security_scenario_answer(
                    question, prompt_retrieval_context
                )
                verified_orion_answer = authoritative_orion_contingency_answer(
                    question, prompt_retrieval_context
                )
                authoritative_table = extract_authoritative_table(prompt_retrieval_context, question)
                if verified_security_answer:
                    full_answer = verified_security_answer
                    yield json.dumps({
                        "type": "chunk",
                        "content": full_answer,
                        "done": False,
                    }) + "\n"
                elif verified_orion_answer:
                    full_answer = verified_orion_answer
                    yield json.dumps({
                        "type": "chunk",
                        "content": full_answer,
                        "done": False,
                    }) + "\n"
                elif authoritative_table:
                    # Structured records have already been resolved and
                    # validated against their source rows. Stream that exact
                    # table so the model cannot restore excluded rows or change
                    # its subject heading.
                    full_answer = authoritative_table
                    yield json.dumps({
                        "type": "chunk",
                        "content": full_answer,
                        "done": False,
                    }) + "\n"
                elif not prompt_retrieval_context.strip():
                    # Nothing was retrieved, so the honest reply is already known
                    # and the model cannot add anything to it. A question that
                    # names a source file gets that file reported by name.
                    full_answer = missing_source_answer(question)
                    yield json.dumps({
                        "type": "chunk",
                        "content": full_answer,
                        "done": False,
                    }) + "\n"
                elif record_evidence_absent:
                    # Unrelated evidence cannot stand in for records, so the
                    # honest reply is already known and the model has nothing to
                    # add to it.
                    full_answer = record_evidence_refusal_answer()
                    yield json.dumps({
                        "type": "chunk",
                        "content": full_answer,
                        "done": False,
                    }) + "\n"
                else:
                    full_answer = ""
                    for chunk in generate_text_stream(prompt):
                        full_answer += chunk
                        yield json.dumps({
                            "type": "chunk",
                            "content": chunk,
                            "done": False,
                        }) + "\n"

            # Apply grounding filter
            retrieval = filter_by_grounding(retrieval, full_answer, query=question)
            validate_answer(contract, full_answer, citations=retrieval.citations)
            if contract.problems:
                logger.warning(
                    "evidence_contract_answer_problems",
                    extra={"problems": contract.problems, "citations": retrieval.citations},
                )

            total_ms = (time.perf_counter() - request_started) * 1000.0
            stream_timings = current_timings()
            retrieval_ms = stream_timings.get("retrieval_time")
            generation_ms = stream_timings.get("generation_time")
            embedding_calls_val = float(get_embedding_call_count())
            llm_retry_count_val = float(get_llm_retry_count())
            llm_retry_time_ms_val = round(float(get_llm_retry_time_ms()), 3)
            stream_timings["total_time"] = total_ms
            stream_timings["embedding_call_count"] = embedding_calls_val
            stream_timings["llm_retry_count"] = llm_retry_count_val
            stream_timings["llm_retry_time_ms"] = llm_retry_time_ms_val
            live_artifacts = capture_live_evaluation_artifacts(
                query=question,
                response={
                    "answer": full_answer,
                    "retrieved_contexts": prompt_retrieval_details,
                    "retrieval_context_text": prompt_retrieval_context,
                    "citations": retrieval.citations or [],
                    "timings": stream_timings,
                    "cache_status": "miss" if query_is_cacheable else "bypassed",
                    "provider_used": get_llm_provider_used(),
                },
                response_latency_ms=total_ms,
                request_id=request_id,
                conversation_id=request.conversation_id,
            )
            eval_future = schedule_live_evaluation(artifact=live_artifacts)

            # Send completion signal with final citations
            yield json.dumps({
                "type": "done",
                "answer": full_answer,
                "citations": retrieval.citations,
                "citation_details": retrieval.citation_details,
                "evidence_contract": contract.to_payload(),
                "request_id": request_id,
                "live_evaluation_id": getattr(eval_future, "live_evaluation_id", None),
                "cache_status": "miss" if query_is_cacheable else "bypassed",
                "latency_ms": total_ms,
                "timings": {
                    "retrieval_time": retrieval_ms,
                    "generation_time": generation_ms,
                    "total_time": total_ms,
                    "embedding_call_count": embedding_calls_val,
                    "llm_retry_count": llm_retry_count_val,
                    "llm_retry_time_ms": llm_retry_time_ms_val,
                },
                "done": True,
            }) + "\n"

            # Store in semantic cache if cacheable
            if query_is_cacheable and query_embedding and full_answer and full_answer.strip():
                semantic_cache.set(
                    query=question,
                    embedding=query_embedding,
                    answer=full_answer,
                    citations=retrieval.citations,
                    citation_details=retrieval.citation_details,
                    retrieved_contexts=prompt_retrieval_details,
                    retrieval_context_text=prompt_retrieval_context,
                    evidence_contract=contract.to_payload(),
                )

        except LLMError as e:
            # No completion event and no evaluation: the provider never produced
            # an answer, so the stream ends with a structured, retryable error.
            failure = get_llm_failure() or {}
            code = getattr(e, "code", None) or failure.get("code") or "LLM_ERROR"
            retryable = bool(failure.get("retryable", getattr(e, "retryable", False)))
            provider_offline = code in ("PROVIDER_UNAVAILABLE", "QUOTA_EXHAUSTED", "ALL_PROVIDERS_FAILED")
            logger.warning(
                "stream_llm_failure",
                extra={
                    "request_id": request_id,
                    "code": code,
                    "retryable": retryable,
                    "fallback_used": bool(failure.get("fallback_used")),
                    "provider_offline": provider_offline,
                },
            )
            yield json.dumps({
                "type": "error",
                "error": failure.get("message") or friendly_llm_message(code),
                "code": code,
                "retryable": retryable,
                "fallback_used": bool(failure.get("fallback_used")),
                "provider_offline": provider_offline,
                "done": True,
            }) + "\n"

        except Exception as e:
            yield json.dumps({
                "type": "error",
                "error": str(e),
                "code": "INTERNAL_ERROR",
                "retryable": False,
                "provider_offline": False,
                "done": True,
            }) + "\n"

        finally:
            # Restore any provider that was force-patched for this request
            if _forced_provider_ctx is not None:
                _svc, _orig_p, _orig_fb, _lk = _forced_provider_ctx
                with _lk:
                    _svc._provider = _orig_p
                    _svc._fallback_providers = _orig_fb

    async def timed_stream():
        with collect_stage_timings():
            async for event in stream_generator():
                yield event

    return StreamingResponse(
        timed_stream(),
        media_type="text/plain",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        }
    )


@router.get("/pdf/{filename}")
def serve_pdf(filename: str, user: dict = Depends(get_current_user)):
    """Serve a knowledge-base PDF for the evidence viewer."""
    candidate, reason = kb_service.resolve_source_file(filename)
    if candidate is None:
        raise HTTPException(status_code=404, detail=kb_service.source_unavailable_message(filename, reason))
    if candidate.suffix.lower() != ".pdf":
        raise HTTPException(status_code=404, detail=f"'{candidate.name}' is not a PDF")
    return FileResponse(candidate, media_type="application/pdf", filename=candidate.name)


@router.get("/file/{filename}")
def serve_file(filename: str, user: dict = Depends(get_current_user)):
    """Serve any knowledge-base file for preview."""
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
        ".csv": "text/csv",
        ".txt": "text/plain",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }.get(ext, "application/octet-stream")
    return FileResponse(candidate, media_type=media_type, filename=candidate.name)


@router.get("/preview/{filename}")
def get_preview(filename: str, user: dict = Depends(get_current_user)):
    """Get structured preview data for a knowledge base document."""
    candidate, reason = kb_service.resolve_source_file(filename)
    if candidate is None:
        raise HTTPException(status_code=404, detail=kb_service.source_unavailable_message(filename, reason))
    return get_document_preview_data(candidate)


class EvidencePdfRequest(BaseModel):
    citations: list[dict[str, Any]] = []
    question: str = ""
    answer_title: str = ""
    workspace: str = "enterprise"
    conversation_id: str | None = None


@router.post("/evidence-pdf")
def create_evidence_pdf(
    request: EvidencePdfRequest,
    user: dict = Depends(get_current_user),
):
    """Generate a combined, scrollable evidence PDF with pale-pink highlights and index."""
    from backend.services.pdf_evidence_service import generate_combined_evidence_pdf

    pdf_bytes, mapping = generate_combined_evidence_pdf(
        citations=request.citations,
        question=request.question,
        answer_title=request.answer_title,
        workspace=request.workspace or "enterprise",
        conversation_id=request.conversation_id,
    )
    headers = {
        "Content-Disposition": 'inline; filename="evidence_combined.pdf"',
        "X-Evidence-Index": json.dumps(mapping),
        "Access-Control-Expose-Headers": "X-Evidence-Index, Content-Disposition",
    }
    return Response(content=pdf_bytes, media_type="application/pdf", headers=headers)


@router.get("/evidence-pdf")
def get_evidence_pdf(
    filename: str | None = None,
    page: int = 1,
    evidence: str = "",
    question: str = "",
    user: dict = Depends(get_current_user),
):
    """Get evidence PDF for a citation or combined sources."""
    from backend.services.pdf_evidence_service import generate_combined_evidence_pdf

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
        workspace="enterprise",
    )
    headers = {
        "Content-Disposition": 'inline; filename="evidence_combined.pdf"',
        "X-Evidence-Index": json.dumps(mapping),
        "Access-Control-Expose-Headers": "X-Evidence-Index, Content-Disposition",
    }
    return Response(content=pdf_bytes, media_type="application/pdf", headers=headers)

