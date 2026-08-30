"""Diagnostics endpoint for the stabilization sprint (Phase 16).

Exposes a structured trace of the retrieval + generation stack for a given
question so failures (empty generations, dropped visual evidence, missed
multi-source content) can be inspected without reproducing the whole UI flow.
Manager-only; disabled via ``DIAGNOSTICS_ENABLED=false``.
"""

from fastapi import APIRouter, Depends, HTTPException

from backend.config import settings
from backend.services.evidence_filter import filter_by_relevance
from backend.services.hybrid_search import hybrid_search_service
from backend.services.query_requirements import analyze_query
from backend.services.query_routing import classify_query
from backend.services.security_service import require_rank

router = APIRouter(prefix="/diagnostics", tags=["Diagnostics"])


def _chunk_trace(chunk, include_text: bool) -> dict:
    preview = (chunk.text or "")[: settings.diagnostics_max_preview_chars]
    return {
        "id": chunk.id,
        "filename": chunk.filename,
        "source_type": chunk.metadata.get("source_type") or chunk.metadata.get("content_type"),
        "text_origin": chunk.metadata.get("text_origin"),
        "doc_type": chunk.metadata.get("doc_type"),
        "semantic_rank": chunk.semantic_rank,
        "semantic_score": round(chunk.semantic_score, 4) if chunk.semantic_score is not None else None,
        "keyword_rank": chunk.keyword_rank,
        "keyword_score": round(chunk.keyword_score, 4) if chunk.keyword_score is not None else None,
        "rrf_score": round(chunk.rrf_score, 4) if chunk.rrf_score is not None else None,
        "rerank_score": round(chunk.rerank_score, 4) if chunk.rerank_score is not None else None,
        "text": preview if include_text else None,
    }


@router.get("/trace")
def trace_question(
    q: str,
    include_text: bool = True,
    _: dict = Depends(require_rank("manager")),
):
    """Return the full retrieval + evidence trace for a question."""
    if not settings.diagnostics_enabled:
        raise HTTPException(status_code=404, detail="Diagnostics are disabled")
    if not q.strip():
        raise HTTPException(status_code=400, detail="Question is required")

    query = q.strip()
    requirements = analyze_query(query)
    route = classify_query(query)
    visual_floor = settings.requirement_visual_semantic_floor if route != "text_only" else None

    semantic = hybrid_search_service._semantic_search(query, None, None, "enterprise")
    keyword = hybrid_search_service._keyword_search(query, "enterprise", None)
    fused = hybrid_search_service._rrf(semantic, keyword)
    expanded = hybrid_search_service._expand_table_candidates(fused, "enterprise", None)
    reranked = hybrid_search_service._rerank(query, expanded, visual_floor=visual_floor)
    ranked = hybrid_search_service._table_boost(reranked)
    ranked = hybrid_search_service._order_table_content_first(ranked)
    notes = hybrid_search_service._count_notes_for(ranked, "enterprise")

    retrieval = hybrid_search_service._build_context(
        notes + ranked,
        guarantee_visual=route != "text_only",
    )
    filtered = filter_by_relevance(retrieval)

    return {
        "question": query,
        "route": route,
        "requirements": [
            {"key": req.key, "text": req.text, "visual": req.visual}
            for req in requirements.requirements
        ],
        "settings": {
            "rerank_top_k": settings.rerank_top_k,
            "requirement_retrieval_k": settings.requirement_retrieval_k,
            "context_character_limit": settings.context_character_limit,
            "context_max_chunks": settings.context_max_chunks,
            "requirement_visual_semantic_floor": settings.requirement_visual_semantic_floor,
            "evidence_relevance_floor": settings.evidence_relevance_floor,
            "evidence_semantic_endorse_floor": settings.evidence_semantic_endorse_floor,
            "evidence_semantic_low_floor": settings.evidence_semantic_low_floor,
            "ollama_num_predict": settings.ollama_num_predict,
            "ollama_max_num_predict": settings.ollama_max_num_predict,
            "ollama_think_enabled": settings.ollama_think_enabled,
        },
        "stages": {
            "semantic": [_chunk_trace(c, include_text) for c in semantic],
            "keyword": [_chunk_trace(c, include_text) for c in keyword],
            "rrf": [_chunk_trace(c, include_text) for c in fused],
            "reranked": [_chunk_trace(c, include_text) for c in reranked],
            "ranked": [_chunk_trace(c, include_text) for c in ranked],
            "final_selected": [_chunk_trace(c, include_text) for c in retrieval.chunks],
            "after_evidence_filter": [_chunk_trace(c, include_text) for c in filtered.chunks],
        },
        "context_characters": len(filtered.context),
        "citations": filtered.citations,
    }
