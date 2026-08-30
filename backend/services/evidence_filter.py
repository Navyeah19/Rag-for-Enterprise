"""Generic evidence filtering stage for final RAG citations.

Runs after hybrid retrieval + reranking, before the answer is exposed:

* ``filter_by_relevance`` drops chunks the retrieval stack did not endorse. A
  chunk is retained when it clears the rerank confidence floor OR carries a
  strong semantic endorsement, because the cross-encoder is unreliable on dense
  table/section content (it can score a semantically strong chunk very low).
  When the reranker is *uniformly* low across the whole candidate set (it
  endorses nothing), the semantic bar is relaxed so genuinely retrieved
  evidence is still retained.
* ``filter_by_grounding`` keeps only chunks whose text materially overlaps the
  generated answer, so citations only contain evidence that actually
  contributed to the answer.
* ``normalized_similarity`` maps raw cross-encoder logits and vector scores to a
  single 0..1 display confidence instead of exposing the raw score.

The module is filename-agnostic — no document names are referenced — and every
threshold is configurable through the environment (``EVIDENCE_*``).
"""
from typing import Any
import math
import re
from collections import defaultdict

from backend.config import settings
from backend.services.retrieval_models import (
    RetrievalResult,
    build_source_aware_context,
    detail_from_chunk,
    evidence_text_for_context,
)

_WORD_RE = re.compile(r"[a-z0-9]+")

# Exact fallback answers the model is instructed to emit when the context does
# not contain the answer. These never ground a citation.
_NOT_FOUND_PHRASES = (
    "i couldn't find this information in the enterprise knowledge base",
    "i couldn't find enough evidence in the knowledge base",
)

_STOPWORDS = frozenset(
    {
        "a", "about", "above", "after", "again", "against", "all", "am", "an",
        "and", "any", "are", "as", "at", "be", "because", "been", "before",
        "being", "below", "between", "both", "but", "by", "can", "could",
        "did", "do", "does", "doing", "down", "during", "each", "few", "for",
        "from", "further", "had", "has", "have", "having", "he", "her", "here",
        "hers", "herself", "him", "himself", "his", "how", "i", "if", "in",
        "into", "is", "it", "its", "itself", "just", "me", "more", "most",
        "my", "myself", "no", "nor", "not", "now", "of", "off", "on", "once",
        "only", "or", "other", "our", "ours", "ourselves", "out", "over",
        "own", "same", "she", "should", "so", "some", "such", "than", "that",
        "the", "their", "theirs", "them", "themselves", "then", "there",
        "these", "they", "this", "those", "through", "to", "too", "under",
        "until", "up", "very", "was", "we", "were", "what", "when", "where",
        "which", "while", "who", "whom", "why", "will", "with", "would",
        "you", "your", "yours", "yourself", "yourselves", "please", "provide",
        "answer", "question", "context", "based", "also", "one", "two",
        "however", "may", "must", "etc", "eg", "ie", "us", "via", "per",
        "use", "using", "used",
    }
)


def _content_terms(text: str) -> set[str]:
    if not text:
        return set()
    return {
        word
        for word in _WORD_RE.findall(text.lower())
        if len(word) > 1 and word not in _STOPWORDS
    }


def _sigmoid(value: float) -> float:
    try:
        return 1.0 / (1.0 + math.exp(-float(value)))
    except OverflowError:
        return 0.0 if value < 0 else 1.0


def normalized_similarity(
    rerank_score: float | None = None,
    semantic_score: float | None = None,
    keyword_score: float | None = None,
) -> float | None:
    """Map the best available retrieval score to a 0..1 display confidence.

    Raw cross-encoder logits are squashed through a sigmoid; vector
    similarities are clamped to 0..1. The strongest available signal wins so the
    displayed confidence is consistent with the retention decision
    (``filter_by_relevance`` keeps a chunk on its best signal). Keyword scores
    are a weak lexical fallback and are only used when no semantic or rerank
    score exists.
    """
    candidates = []
    if rerank_score is not None:
        candidates.append(_sigmoid(rerank_score))
    if semantic_score is not None:
        candidates.append(max(0.0, min(1.0, float(semantic_score))))
    if candidates:
        return round(max(candidates), 4)
    if keyword_score is not None:
        return round(max(0.0, min(1.0, float(keyword_score))), 4)
    return None


def _rerank_confidence(chunk) -> float:
    score = getattr(chunk, "rerank_score", None)
    return _sigmoid(score) if score is not None else 0.0


def _semantic_score(chunk) -> float | None:
    score = getattr(chunk, "semantic_score", None)
    return max(0.0, min(1.0, float(score))) if score is not None else None


def _retention_confidence(
    chunk,
    semantic_floor: float | None,
    table_low_floor: float | None,
) -> float:
    """Per-chunk 0..1 retention confidence used by the relevance filter.

    Rerank confidence always counts. A chunk whose semantic score clears the
    active semantic floor is also retained (max of both), because the
    cross-encoder can veto dense table/section content that semantic retrieval
    correctly surfaced. Chunks of a corroborated table (see
    ``_corroborated_tables``) are judged on the relaxed low floor: the table is
    relevant as a unit, so its schema, rows, and count note are evidence, not
    just the single best chunk.
    """
    rerank_conf = _rerank_confidence(chunk)
    semantic_conf = _semantic_score(chunk)
    floor = table_low_floor if table_low_floor is not None else semantic_floor
    if floor is not None and semantic_conf is not None and semantic_conf >= floor:
        return max(rerank_conf, semantic_conf)
    return rerank_conf


def _corroborated_tables(pairs: list[tuple]) -> set[str]:
    """Tables the candidate set already endorses as a whole.

    A table is corroborated when its schema chunk is present or when any of its
    retrieved rows already clears the low semantic floor (or the rerank floor).
    This is a purely metadata-driven signal (``doc_type`` + ``structured_id``)
    — no filenames, sheet names, or columns are referenced — and it never adds
    rows that the retrieval stack did not surface.
    """
    low_floor = settings.evidence_semantic_low_floor
    corroborated = {
        chunk.metadata.get("structured_id")
        for chunk, _ in pairs
        if chunk.metadata.get("doc_type") == "table_schema"
        and chunk.metadata.get("structured_id")
    }
    rows: dict[str, list] = defaultdict(list)
    for chunk, _ in pairs:
        if chunk.metadata.get("doc_type") == "table_row" and chunk.metadata.get("structured_id"):
            rows[chunk.metadata.get("structured_id")].append(chunk)
    for structured_id, chunks in rows.items():
        if structured_id in corroborated:
            continue
        for chunk in chunks:
            semantic = _semantic_score(chunk)
            if (semantic is not None and semantic >= low_floor) or (
                _rerank_confidence(chunk) >= settings.evidence_relevance_floor
            ):
                corroborated.add(structured_id)
                break
    return corroborated


def _document_name(filename: str) -> str:
    return re.split(r"[/\\]", filename or "Unknown")[-1]


def _is_visual_evidence(chunk) -> bool:
    """True when a chunk's provenance indicates image/visual understanding.

    Driven purely by generic metadata (``source_type`` / ``content_type`` /
    ``text_origin``) — no filenames are referenced.
    """
    metadata = getattr(chunk, "metadata", None) or {}
    source_type = metadata.get("source_type") or metadata.get("content_type")
    if source_type == "image":
        return True
    origin = metadata.get("text_origin")
    return origin in ("vision", "ocr_and_vision", "ocr", "embedded_image_metadata")


def _evidence_block(chunk) -> str:
    """Label visual evidence distinctly inside the generation context.

    The final answer prompt therefore always sees which parts of the context
    came from visual understanding vs. text extraction.
    """
    return evidence_text_for_context(chunk)


def make_detail(filename: str, text: str) -> dict:
    """Build a minimal citation detail for string-based retrieval tools."""
    return {
        "documentName": filename,
        "filename": filename,
        "path": filename,
        "source_file": filename,
        "source_type": None,
        "page": None,
        "pageNumber": None,
        "page_index": None,
        "location": None,
        "section": None,
        "preview": None,
        "bbox": None,
        "chunk_id": None,
        "chunk_index": None,
        "document_title": None,
        "sheet_name": None,
        "row_number": None,
        "slide_number": None,
        "chunk_text": text,
        "semantic_score": None,
        "keyword_score": None,
        "rrf_score": None,
        "rerank_score": None,
        "similarity_score": None,
        "relevance": None,
        "sourceType": None,
        "textOrigin": None,
        "text_origin": None,
        "evidenceType": None,
        "metadata": {},
    }


def extract_evidence_highlights(chunk, answer: str) -> dict[str, Any]:
    """Extract exact highlights strictly supporting the final answer."""
    if not chunk or not answer:
        return {
            "highlight_rows": [],
            "highlight_cells": [],
            "highlight_spans": [],
            "highlight_regions": [],
            "evidence_map": [],
        }

    metadata = dict(getattr(chunk, "metadata", None) or {})
    source_type = metadata.get("source_type") or getattr(chunk, "source_type", None)
    doc_type = metadata.get("doc_type")
    text = getattr(chunk, "text", "") or ""
    answer_lower = answer.lower()
    answer_terms = _content_terms(answer)

    highlight_rows: list[int] = []
    highlight_cells: list[dict[str, Any]] = []
    highlight_spans: list[dict[str, Any]] = []
    highlight_regions: list[dict[str, Any]] = []
    evidence_map: list[dict[str, Any]] = []

    # 1. Spreadsheets: match relevant rows/cells used in the answer
    if source_type == "spreadsheet" or doc_type in ("table_row", "table_join"):
        row_num = metadata.get("row")
        sheet = metadata.get("sheet") or metadata.get("sheet_name")
        has_cell_match = False

        for line in text.splitlines():
            if ":" in line:
                parts = line.split(":", 1)
                col_name = parts[0].strip()
                cell_val = parts[1].strip()
                if (
                    cell_val
                    and cell_val.lower() not in ("unknown", "(unknown)", "none", "-")
                    and len(cell_val) >= 2
                ):
                    if re.search(r"\b" + re.escape(cell_val.lower()) + r"\b", answer_lower):
                        has_cell_match = True
                        cell_item = {
                            "sheet": sheet,
                            "row": row_num,
                            "column": col_name,
                            "value": cell_val,
                        }
                        highlight_cells.append(cell_item)
                        evidence_map.append({
                            "claim": cell_val,
                            "source": getattr(chunk, "filename", "spreadsheet"),
                            "location": f"Row {row_num}, Column {col_name}" if row_num else col_name,
                            "type": "cell",
                        })

        if has_cell_match and row_num is not None:
            highlight_rows.append(row_num)

    # 2. Visual evidence: floor plans / diagrams
    elif _is_visual_evidence(chunk):
        for line in text.splitlines():
            room_match = re.search(r"room\s*(\d+[a-z]?)", line, re.I)
            floor_match = re.search(r"floor\s*(\d+)", line, re.I)
            dept_match = re.search(r"([a-zA-Z\s]+)\s*(?:department|dept|team|office|lab)", line, re.I)

            room = room_match.group(1) if room_match else None
            floor = floor_match.group(1) if floor_match else None
            dept = dept_match.group(1).strip() if dept_match else None

            is_matched = False
            claim_text = line.strip()
            if room and re.search(rf"\broom\s*{re.escape(room.lower())}\b", answer_lower):
                is_matched = True
                claim_text = f"Room {room}"
            elif dept and dept.lower() in answer_lower:
                is_matched = True
                claim_text = dept

            if is_matched:
                region_item = {
                    "room": room,
                    "floor": floor,
                    "label": line.strip(),
                    "bbox": metadata.get("bbox"),
                }
                highlight_regions.append(region_item)
                evidence_map.append({
                    "claim": claim_text,
                    "source": getattr(chunk, "filename", "image"),
                    "location": f"Floor {floor}, Room {room}" if (floor and room) else (f"Room {room}" if room else f"Floor {floor}"),
                    "type": "region",
                })

    # 3. Text documents: PDF, DOCX, PPT, TXT, Markdown
    else:
        sentences = re.split(r"(?<=[.!?])\s+", text)
        offset = 0
        for sentence in sentences:
            s_clean = sentence.strip()
            if not s_clean:
                offset += len(sentence) + 1
                continue
            s_terms = _content_terms(s_clean)
            if len(s_terms & answer_terms) >= 2 or (len(s_terms & answer_terms) >= 1 and len(s_terms) <= 4):
                start = text.find(s_clean, max(0, offset - 5))
                if start != -1:
                    end = start + len(s_clean)
                    highlight_spans.append({
                        "start": start,
                        "end": end,
                        "text": s_clean,
                    })
                    evidence_map.append({
                        "claim": s_clean[:60] + ("..." if len(s_clean) > 60 else ""),
                        "source": getattr(chunk, "filename", "document"),
                        "location": getattr(chunk, "location", None) or f"Page {getattr(chunk, 'page', 1)}",
                        "type": "span",
                    })
            offset += len(sentence) + 1

    return {
        "highlight_rows": highlight_rows,
        "highlight_cells": highlight_cells,
        "highlight_spans": highlight_spans,
        "highlight_regions": highlight_regions,
        "evidence_map": evidence_map,
    }


def _synthesize_detail(chunk, existing: dict | None, answer: str | None = None) -> dict:
    if existing is not None:
        detail = dict(existing)
    else:
        detail = detail_from_chunk(chunk)
    detail["relevance"] = None
    for key in ("semantic_score", "keyword_score", "rerank_score"):
        value = getattr(chunk, key, None)
        if value is not None:
            detail[key] = value
    if _is_visual_evidence(chunk):
        detail["evidenceType"] = "visual"
        if not detail.get("location"):
            detail["location"] = "Visual Evidence"
    if answer:
        highlights = extract_evidence_highlights(chunk, answer)
        detail.update(highlights)
    return detail


def _rebuild(chunks, details: list[dict]) -> RetrievalResult:
    context = build_source_aware_context(chunks)
    citations: list[str] = []
    normalized: list[dict] = []
    for detail in details:
        name = detail.get("documentName")
        if name and name not in citations:
            citations.append(name)
        item = dict(detail)
        confidence = normalized_similarity(
            rerank_score=item.get("rerank_score"),
            semantic_score=item.get("semantic_score"),
            keyword_score=item.get("keyword_score"),
        )
        if confidence is None:
            # Already-normalized details (from a previous filter pass) carry the
            # confidence in similarity_score/relevance rather than raw scores.
            confidence = item.get("similarity_score") or item.get("relevance")
        item.pop("rerank_score", None)
        item["similarity_score"] = confidence
        item["relevance"] = confidence
        normalized.append(item)
    return RetrievalResult(
        chunks=chunks,
        context=context,
        citations=citations,
        citation_details=normalized,
    )


def _aligned_pairs(result: RetrievalResult) -> list[tuple]:
    if len(result.chunks) == len(result.citation_details):
        return list(zip(result.chunks, result.citation_details))
    return [(chunk, None) for chunk in result.chunks]


def _semantic_floor_for(pairs: list[tuple]) -> float:
    """Pick the active semantic endorsement floor for a candidate set.

    If the reranker endorses nothing in the whole set (its best confidence is
    below the relevance floor), its absolute scores are unreliable and the
    semantic bar is relaxed so semantically retrieved evidence is retained.
    Otherwise the stricter endorsement floor applies.
    """
    best_rerank = max((_rerank_confidence(chunk) for chunk, _ in pairs), default=0.0)
    if best_rerank < settings.evidence_relevance_floor:
        return settings.evidence_semantic_low_floor
    return settings.evidence_semantic_endorse_floor


def _visual_low_floor() -> float:
    """Semantic floor for visual evidence retention.

    Image-understanding text is dense and visual, so the cross-encoder is no
    more reliable on it than on structured tables; retain it on the same
    relaxed semantic floor. The floor is also never higher than the floor used
    by retrieval to protect visual chunks (``REQUIREMENT_VISUAL_SEMANTIC_FLOOR``),
    so a chunk that survived retrieval is not dropped again one stage later.
    """
    return min(
        settings.evidence_semantic_low_floor,
        settings.requirement_visual_semantic_floor,
    )


def filter_by_relevance(result: RetrievalResult) -> RetrievalResult:
    """Drop chunks neither the reranker nor semantic retrieval endorses.

    A chunk is retained when:
      * its rerank-normalized confidence clears ``evidence_relevance_floor``
        (cross-encoder endorsed it), OR
      * its semantic score clears the active semantic endorsement floor
        (semantic retrieval strongly endorsed it; rescues table/section content
        the cross-encoder vetoes), OR
      * nothing else clears a bar and it is the best available chunk
        (relative-cluster fallback).

    Keyword-only BM25 hits (no semantic score, low rerank) are still dropped.
    """
    if not result.chunks:
        return result

    pairs = _aligned_pairs(result)
    semantic_floor = _semantic_floor_for(pairs)
    corroborated = _corroborated_tables(pairs)
    table_low_floors = {
        structured_id: settings.evidence_semantic_low_floor
        for structured_id in corroborated
    }
    visual_floor = _visual_low_floor()
    scored = [
        (
            chunk,
            detail,
            _retention_confidence(
                chunk,
                semantic_floor,
                table_low_floors.get(chunk.metadata.get("structured_id"))
                or (visual_floor if _is_visual_evidence(chunk) else None),
            ),
        )
        for chunk, detail in pairs
    ]
    kept = [
        (chunk, detail)
        for chunk, detail, confidence in scored
        if confidence >= settings.evidence_relevance_floor
    ]
    if not kept:
        # Uniformly low-scoring set: keep the tightest relevant cluster relative
        # to the best chunk, falling back to the single best chunk.
        best = max((confidence for _, _, confidence in scored), default=0.0)
        if best > 0.0:
            cutoff = best * settings.evidence_relevance_relative
            kept = [
                (chunk, detail)
                for chunk, detail, confidence in scored
                if confidence >= cutoff
            ]
        if not kept:
            kept = [
                (chunk, detail)
                for chunk, detail, _ in sorted(
                    scored, key=lambda item: item[2], reverse=True
                )
            ][:1]

    chunks = [chunk for chunk, _ in kept]
    details = [_synthesize_detail(chunk, detail) for chunk, detail in kept]
    return _rebuild(chunks, details)


def _grounding_overlap(answer: str, chunk_text: str) -> float:
    """Fraction of the answer's content terms that appear in the chunk text."""
    answer_terms = _content_terms(answer or "")
    if not answer_terms:
        return 0.0
    chunk_terms = _content_terms(chunk_text or "")
    if not chunk_terms:
        return 0.0
    return len(answer_terms & chunk_terms) / len(answer_terms)


def _is_not_found_answer(answer: str) -> bool:
    normalized = (answer or "").strip().lower()
    return any(normalized.startswith(phrase) for phrase in _NOT_FOUND_PHRASES)


def filter_by_grounding(result: RetrievalResult, answer: str) -> RetrievalResult:
    """Keep only chunks whose text materially overlaps the generated answer.

    If nothing shares a content term with the answer (e.g. the model answered
    "not found"), the evidence list is emptied. Otherwise the best chunk is
    kept as a fallback so a heavily paraphrased answer still cites a source.
    """
    if not result.chunks or _is_not_found_answer(answer):
        return _rebuild([], [])

    answer_terms = _content_terms(answer or "")
    if not answer_terms:
        return _rebuild([], [])

    pairs = _aligned_pairs(result)
    scored = [
        (chunk, detail, _grounding_overlap(answer, getattr(chunk, "text", "")))
        for chunk, detail in pairs
    ]
    kept = [
        (chunk, detail)
        for chunk, detail, score in scored
        if score >= settings.evidence_grounding_threshold
    ]
    if not kept:
        best = max(scored, key=lambda item: item[2], default=None)
        if best is not None and best[2] > 0:
            kept = [(best[0], best[1])]

    chunks = [chunk for chunk, _ in kept]
    details = [_synthesize_detail(chunk, detail) for chunk, detail in kept]
    return _rebuild(chunks, details)


def filter_details_by_grounding(details: list[dict], answer: str) -> list[dict]:
    """Keep only citation details whose chunk text overlaps the answer.

    Used by the agent path where only the flattened evidence list is
    available. Returns an empty list when nothing grounds the answer.
    """
    if not details or _is_not_found_answer(answer):
        return []

    scored = [
        (detail, _grounding_overlap(answer, detail.get("chunk_text", "")))
        for detail in details
    ]
    kept = [
        detail
        for detail, score in scored
        if score >= settings.evidence_grounding_threshold
    ]
    if not kept:
        best = max(scored, key=lambda item: item[1], default=None)
        if best is not None and best[1] > 0:
            kept = [best[0]]
    return kept


def citations_from_details(details: list[dict]) -> list[str]:
    names: list[str] = []
    for detail in details:
        name = detail.get("documentName")
        if name and name not in names:
            names.append(name)
    return names
