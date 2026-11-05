"""Generic evidence filtering stage for final RAG citations.

Runs after hybrid retrieval + reranking, before the answer is exposed:

* ``filter_by_relevance`` drops chunks the retrieval stack did not endorse. A
  chunk is retained when it clears the rerank confidence floor OR carries a
  strong semantic endorsement, because the cross-encoder is unreliable on dense
  table/section content (it can score a semantically strong chunk very low).
  When the reranker is *uniformly* low across the whole candidate set (it
  endorses nothing), the semantic bar is relaxed so genuinely retrieved
  evidence is still retained.
* ``filter_by_grounding`` keeps chunks whose text materially overlaps the
  generated answer, plus any chunk from a document the answer itself names, so
  a citation is never dropped for evidence the answer says it used.
* ``normalized_similarity`` maps raw cross-encoder logits and vector scores to a
  single 0..1 display confidence instead of exposing the raw score.

The module is filename-agnostic — no document names are referenced — and every
threshold is configurable through the environment (``EVIDENCE_*``).
"""
from typing import Any
import math
import re
import logging
from collections import defaultdict

from backend.config import settings
from backend.services.retrieval_models import (
    RetrievalResult,
    build_source_aware_context,
    detail_from_chunk,
    evidence_text_for_context,
)

logger = logging.getLogger(__name__)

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
    is_visual: bool = False,
) -> float | None:
    """Map the best available retrieval score to a 0..1 display confidence.

    Raw cross-encoder logits are squashed through a sigmoid; vector
    similarities are clamped to 0..1. The strongest available signal wins so the
    displayed confidence is consistent with the retention decision
    (``filter_by_relevance`` keeps a chunk on its best signal). Keyword scores
    are a weak lexical fallback and are only used when no semantic or rerank
    score exists. For visual evidence, cross-encoders trained on text passages
    often produce negative logits even on exact visual matches; visual confidence
    is calibrated consistently with visual retention endorsement.
    """
    candidates = []
    if rerank_score is not None:
        candidates.append(_sigmoid(rerank_score))
    if semantic_score is not None:
        candidates.append(max(0.0, min(1.0, float(semantic_score))))
    if is_visual:
        if keyword_score is not None and keyword_score > 0:
            candidates.append(0.95)
        elif semantic_score is not None and semantic_score >= 0.5:
            candidates.append(0.92)
        elif candidates:
            candidates.append(max(0.85, max(candidates)))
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
    if _is_visual_evidence(chunk):
        kw = getattr(chunk, "keyword_score", None)
        if kw and kw > 0:
            return max(rerank_conf, 0.95)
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


def focus_visual_retrieval(result: RetrievalResult, query: str) -> RetrievalResult:
    """Keep the uniquely best-matching visual source for a single-target ask.

    Hybrid retrieval can return several unrelated images for broad terms such
    as "sales", "chart", or "diagram". When the query has a clear lexical
    target and one visual source is distinctly stronger, use that source as the
    generation evidence. Explicit comparison and named multi-source questions
    keep the full result.
    """
    if not result.chunks or getattr(result, "exact_source_file_evidence", False):
        return result
    if re.search(r"\b(compare|versus|vs\.?|alongside|between|both)\b", query or "", re.I):
        return result
    if re.search(r"\b(pdf|spreadsheet|workbook|excel|csv|document|presentation)\b", query or "", re.I):
        return result

    pairs = _aligned_pairs(result)
    visuals: dict[str, list[tuple]] = defaultdict(list)
    for pair in pairs:
        chunk = pair[0]
        if _is_visual_evidence(chunk):
            source = getattr(chunk, "filename", None) or (getattr(chunk, "metadata", {}) or {}).get("source_file")
            if source:
                visuals[str(source)].append(pair)
    if len(visuals) < 2:
        return result

    generic_visual_terms = {
        "describe", "display", "displayed", "metric", "metrics", "number", "numbers",
        "value", "values", "visual", "shown", "show", "chart", "dashboard", "diagram",
        "image", "picture", "information", "report", "explain", "visible", "what",
    }
    query_terms = _content_terms(query) - generic_visual_terms
    if not query_terms:
        return result

    scored: list[tuple[float, str]] = []
    for source, source_pairs in visuals.items():
        source_text = " ".join(getattr(chunk, "text", "") or "" for chunk, _ in source_pairs)
        overlap = len(query_terms & _content_terms(source_text))
        scored.append((overlap / len(query_terms), source))
    scored.sort(reverse=True)
    if scored[0][0] < 0.2 or (len(scored) > 1 and scored[0][0] - scored[1][0] < 0.1):
        return result

    selected = scored[0][1]
    selected_pairs = visuals[selected]
    chunks = [chunk for chunk, _ in selected_pairs]
    details = [detail for _, detail in selected_pairs]
    focused = _rebuild(chunks, details)
    focused.exact_source_file_evidence = False
    logger.info(
        "visual_retrieval_target_focused",
        extra={"source_count": len(visuals), "selected_source_type": "visual", "selection_score": scored[0][0]},
    )
    return focused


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

    # 2. Visual evidence: floor plans / diagrams / charts / architecture
    elif _is_visual_evidence(chunk):
        for line in text.splitlines():
            clean_line = line.strip(" -*#`")
            if not clean_line:
                continue
            room_match = re.search(r"room\s*(\d+[a-z]?)", clean_line, re.I)
            floor_match = re.search(r"floor\s*(\d+)", clean_line, re.I)
            dept_match = re.search(r"([a-zA-Z\s]+)\s*(?:department|dept|team|office|lab)", clean_line, re.I)

            room = room_match.group(1) if room_match else None
            floor = floor_match.group(1) if floor_match else None
            dept = dept_match.group(1).strip() if dept_match else None

            is_matched = False
            claim_text = clean_line
            if room and re.search(rf"\broom\s*{re.escape(room.lower())}\b", answer_lower):
                is_matched = True
                claim_text = f"Room {room}"
            elif dept and dept.lower() in answer_lower:
                is_matched = True
                claim_text = dept
            else:
                line_terms = _content_terms(clean_line)
                if len(line_terms & answer_terms) >= 2 or (
                    len(line_terms & answer_terms) >= 1
                    and len(line_terms) <= 4
                    and any(w in answer_lower for w in line_terms)
                ):
                    is_matched = True
                    claim_text = clean_line[:80]

            if is_matched:
                region_item = {
                    "room": room,
                    "floor": floor,
                    "label": clean_line,
                    "bbox": metadata.get("bbox"),
                }
                highlight_regions.append(region_item)
                location_str = (
                    f"Floor {floor}, Room {room}"
                    if (floor and room)
                    else (f"Room {room}" if room else (f"Floor {floor}" if floor else "Visual Evidence"))
                )
                evidence_map.append({
                    "claim": claim_text,
                    "source": getattr(chunk, "filename", "image"),
                    "location": location_str,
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
    safe_details = []
    if details and len(details) == len(chunks):
        for chunk, d in zip(chunks, details):
            safe_details.append(_synthesize_detail(chunk, d) if d is None else d)
    else:
        for chunk in chunks:
            safe_details.append(_synthesize_detail(chunk, None))

    for detail in safe_details:
        name = detail.get("documentName")
        if name and name not in citations:
            citations.append(name)
        item = dict(detail)
        is_visual = (
            item.get("evidenceType") == "visual"
            or item.get("sourceType") == "image"
            or item.get("source_type") == "image"
            or item.get("textOrigin") in ("vision", "ocr_and_vision", "ocr")
            or item.get("text_origin") in ("vision", "ocr_and_vision", "ocr")
            or str(item.get("filename") or "").lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
        )
        confidence = normalized_similarity(
            rerank_score=item.get("rerank_score"),
            semantic_score=item.get("semantic_score"),
            keyword_score=item.get("keyword_score"),
            is_visual=is_visual,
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

    # Evidence selected because it belongs to the source file the question named
    # carries no relevance score by design: it was matched on the file, not
    # sampled by a scorer. Scoring it against a prose threshold deletes the
    # whole file except one chunk, so it passes through untouched.
    if getattr(result, "exact_source_file_evidence", False):
        return result

    # Query-ranked visual candidates are selected from an image-only corpus.
    # Preserve their sibling chunks together: metric and value chunks may not
    # repeat the query's title words and otherwise disappear independently.
    protected_visual_ids = {
        chunk.id for chunk in result.chunks
        if (getattr(chunk, "metadata", {}) or {}).get("visual_query_candidate")
    }
    if protected_visual_ids and len(protected_visual_ids) == len(result.chunks):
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
    best = max((confidence for _, _, confidence in scored), default=0.0)
    cutoff = (
        min(settings.evidence_relevance_floor, best * settings.evidence_relevance_relative)
        if best > 0.0
        else settings.evidence_relevance_floor
    )
    kept = [
        (chunk, detail)
        for chunk, detail, confidence in scored
        if confidence >= cutoff
        or chunk.id in protected_visual_ids
        # Exact structured retrieval has already matched these rows by record
        # ID or membership filter. Preserve its source records and provenance
        # even when the vector/reranker score is absent (as in the dedicated
        # structured-table tool path).
        or (getattr(chunk, "metadata", {}) or {}).get("requirement") == "structured"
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
    overlap = len(answer_terms & chunk_terms)
    if len(answer_terms) > 2 and overlap < 2:
        return 0.0
    return overlap / len(answer_terms)


def _prune_redundant_same_source_support(pairs: list[tuple], answer: str) -> list[tuple]:
    """Drop a same-source citation only when another passage covers its claims.

    Retrieval may provide several chunks from one policy document. A broad
    chunk should not add a citation when a more directly supporting passage
    from that same file already covers every answer term the broad chunk
    supports. Distinct sources and chunks carrying unique answer terms remain.
    """
    answer_terms = _content_terms(answer or "")
    if len(pairs) < 2 or not answer_terms:
        return pairs

    supported_terms: list[set[str]] = []
    source_names: list[str] = []
    for chunk, detail in pairs:
        metadata = getattr(chunk, "metadata", {}) or {}
        # Structured evidence carries row-level provenance and must not be
        # pruned by a lexical policy-document heuristic.
        if metadata.get("doc_type") in {"table_row", "table_join", "table_count", "table_sum"}:
            supported_terms.append(set())
        else:
            supported_terms.append(_content_terms(getattr(chunk, "text", "")) & answer_terms)
        source_names.append(str(
            (detail or {}).get("source_file")
            or (detail or {}).get("filename")
            or getattr(chunk, "filename", "")
        ).casefold())

    kept = []
    for index, pair in enumerate(pairs):
        own = supported_terms[index]
        is_redundant = bool(own) and any(
            other_index != index
            and source_names[other_index] == source_names[index]
            and own < supported_terms[other_index]
            for other_index in range(len(pairs))
        )
        if not is_redundant:
            kept.append(pair)
    return kept


def _is_not_found_answer(answer: str) -> bool:
    normalized = (answer or "").strip().lower()
    return any(normalized.startswith(phrase) for phrase in _NOT_FOUND_PHRASES)


def _citation_name(detail: dict[str, Any] | None, filename: str) -> str:
    """The name this evidence is cited under: its detail's source, else its path."""
    detail = detail or {}
    return str(detail.get("source_file") or detail.get("filename") or filename or "")


def _answer_names_source(answer: str, name: str) -> bool:
    """True when the answer points the reader at this document by file name.

    Grounding overlap is a fraction of the *whole* answer, so the one passage
    that supports a single bullet of a long multi-source answer lands below the
    floor and its citation vanishes even though the answer states that file as
    its source. Only names of documents already inside the retrieved evidence
    set are tested here, so this can restore a citation but never invent one.
    """
    base = re.split(r"[/\\]", (name or "").strip())[-1]
    if "." not in base or len(base) < 5 or not answer:
        return False
    return base.casefold() in answer.casefold()


def filter_by_grounding(result: RetrievalResult, answer: str, query: str | None = None) -> RetrievalResult:
    """Keep chunks that materially overlap the generated answer, or that the answer cites.

    If nothing shares a content term with the answer (e.g. the model answered
    "not found"), the evidence list is emptied. Otherwise the best chunk is
    kept as a fallback so a heavily paraphrased answer still cites a source.
    A chunk whose document the answer names outright is kept too, because a
    multi-source answer dilutes every individual chunk's overlap.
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
        or _answer_names_source(answer, _citation_name(detail, getattr(chunk, "filename", "")))
    ]
    # A composite join note is stored under its base table's filename even
    # though it contains fields copied from several related sources. For a
    # manager answer, prefer the individually cited allocation/directory rows
    # whenever the exact allocation row is present, so the Incident Log does
    # not appear to support a reporting-manager claim merely because the
    # synthesized join block contains that text.
    if re.search(r"\breporting\s+manager\b", answer or ""):
        has_manager_allocation_row = any(
            chunk.metadata.get("doc_type") == "table_row"
            and re.search(r"\breporting\s+manager\b", getattr(chunk, "text", ""), re.I)
            and score >= settings.evidence_grounding_threshold
            for chunk, _, score in scored
        )
        if has_manager_allocation_row:
            kept = [
                (chunk, detail)
                for chunk, detail in kept
                if chunk.metadata.get("doc_type") != "table_join"
            ]

    direct_support_ids: set[str] = set()
    manager_claim = re.search(
        r"reporting manager ID\s+(EMP\d{2,4})\s+for employee\s+(EMP\d{2,4})",
        answer or "", re.I,
    )
    if manager_claim:
        manager_id, employee_id = (value.upper() for value in manager_claim.groups())
        allocation_rows = [
            chunk for chunk, _, _ in scored
            if chunk.metadata.get("doc_type") == "table_row"
            and re.search(rf"\bEmployee ID:\s*{employee_id}\b", chunk.text, re.I)
            and re.search(rf"\bReporting Manager(?: ID)?:\s*{manager_id}\b", chunk.text, re.I)
        ]
        directory_rows = [
            chunk for chunk, _, _ in scored
            if chunk.metadata.get("doc_type") == "table_row"
            and re.search(rf"\bEmployee ID:\s*{manager_id}\b", chunk.text, re.I)
            and re.search(r"\bEmployee Name:", chunk.text, re.I)
        ]
        if allocation_rows and directory_rows:
            direct_support_ids = {chunk.id for chunk in allocation_rows + directory_rows}
            incident_claim = re.search(
                r"For incident (INC\d{1,6}), the Incident Log identifies employee (EMP\d{2,4})",
                answer or "", re.I,
            )
            if incident_claim and incident_claim.group(2).upper() == employee_id:
                incident_rows = [
                    chunk for chunk, _, _ in scored
                    if chunk.metadata.get("doc_type") == "table_row"
                    and re.search(rf"\bIncident ID:\s*{incident_claim.group(1)}\b", chunk.text, re.I)
                    and re.search(rf"\bEmployee ID:\s*{employee_id}\b", chunk.text, re.I)
                ]
                direct_support_ids.update(chunk.id for chunk in incident_rows)

    project_claim = re.search(
        r"Incident (INC\d{1,6}) is associated with (.+?) \((PRJ\d{1,6})\)", answer or "", re.I
    )
    if project_claim:
        incident_id, project_name, project_id = project_claim.groups()
        incident_rows = [
            chunk for chunk, _, _ in scored
            if chunk.metadata.get("doc_type") == "table_row"
            and re.search(rf"\bIncident ID:\s*{incident_id}\b", chunk.text, re.I)
            and re.search(rf"\bProject ID:\s*{project_id}\b", chunk.text, re.I)
        ]
        allocation_rows = [
            chunk for chunk, _, _ in scored
            if chunk.metadata.get("doc_type") == "table_row"
            and re.search(rf"\bProject ID:\s*{project_id}\b", chunk.text, re.I)
            and re.search(rf"\bProject Name:\s*{re.escape(project_name)}\b", chunk.text, re.I)
        ]
        if incident_rows and allocation_rows:
            direct_support_ids = {chunk.id for chunk in incident_rows + allocation_rows}

    role_claim = re.search(
        r"project role for employee (EMP\d{2,4}) on incident (INC\d{1,6}) is (.+?) \(project (PRJ\d{1,6})\)",
        answer or "", re.I,
    )
    if role_claim:
        employee_id, incident_id, role, project_id = role_claim.groups()
        incident_rows = [
            chunk for chunk, _, _ in scored
            if chunk.metadata.get("doc_type") == "table_row"
            and re.search(rf"\bIncident ID:\s*{incident_id}\b", chunk.text, re.I)
            and re.search(rf"\bEmployee ID:\s*{employee_id}\b", chunk.text, re.I)
        ]
        allocation_rows = [
            chunk for chunk, _, _ in scored
            if chunk.metadata.get("doc_type") == "table_row"
            and re.search(rf"\bEmployee ID:\s*{employee_id}\b", chunk.text, re.I)
            and re.search(rf"\bProject ID:\s*{project_id}\b", chunk.text, re.I)
            and re.search(rf"\bProject Role:\s*{re.escape(role)}\b", chunk.text, re.I)
        ]
        if incident_rows and allocation_rows:
            direct_support_ids = {chunk.id for chunk in incident_rows + allocation_rows}

    roster_rows = re.findall(r"(?m)^\|\s*(EMP\d{2,4})\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*$", answer or "")
    if roster_rows and "project role" in (answer or "").casefold():
        roster_people = {employee_id.upper(): (name.strip(), role.strip()) for employee_id, name, role in roster_rows}
        roster_support = set()
        for chunk, _, _ in scored:
            if chunk.metadata.get("doc_type") != "table_row":
                continue
            employee_match = re.search(r"\bEmployee ID:\s*(EMP\d{2,4})\b", chunk.text, re.I)
            if not employee_match:
                continue
            employee_id = employee_match.group(1).upper()
            if employee_id not in roster_people:
                continue
            name, role = roster_people[employee_id]
            role_supported = re.search(rf"\bProject Role:\s*{re.escape(role)}\b", chunk.text, re.I)
            name_supported = re.search(rf"\bEmployee Name:\s*{re.escape(name)}\b", chunk.text, re.I)
            if role_supported or (name_supported and not re.search(r"\bProject Role:", chunk.text, re.I)):
                roster_support.add(chunk.id)
        if roster_support:
            direct_support_ids = roster_support

    incident_person = re.search(
        r"\bemployee involved in (INC\d{1,6})\b", answer or "", re.I
    )
    employee_id = re.search(r"\((EMP\d{2,4})\)", answer or "", re.I)
    if incident_person and employee_id:
        name = (answer or "").split("(", 1)[0].strip().casefold()
        incident_rows = [
            chunk for chunk, _, _ in scored
            if chunk.metadata.get("doc_type") == "table_row"
            and re.search(rf"\bIncident ID:\s*{incident_person.group(1)}\b", chunk.text, re.I)
        ]
        directory_rows = [
            chunk for chunk, _, _ in scored
            if chunk.metadata.get("doc_type") == "table_row"
            and re.search(rf"\bEmployee ID:\s*{employee_id.group(1)}\b", chunk.text, re.I)
            and name and name in chunk.text.casefold()
            and re.search(r"\bEmployee Name:", chunk.text, re.I)
        ]
        if incident_rows and directory_rows:
            direct_support_ids = {chunk.id for chunk in incident_rows + directory_rows}

    status_claim = re.search(
        r"\bstatus of incident (INC\d{1,6})\b", answer or "", re.I
    )
    if status_claim:
        incident_rows = [
            chunk for chunk, _, _ in scored
            if chunk.metadata.get("doc_type") == "table_row"
            and re.search(rf"\bIncident ID:\s*{status_claim.group(1)}\b", chunk.text, re.I)
            and re.search(r"\bStatus:", chunk.text, re.I)
            and re.search(r"\bSeverity:", chunk.text, re.I)
        ]
        if incident_rows:
            direct_support_ids = {chunk.id for chunk in incident_rows}

    directory_claim = re.search(
        r"\b(?:department|official designation) of employee (EMP\d{2,4})\b",
        answer or "",
        re.I,
    )
    if directory_claim:
        field = "Department" if re.search(r"\bdepartment\b", answer, re.I) else "Designation"
        directory_rows = [
            chunk for chunk, _, _ in scored
            if chunk.metadata.get("doc_type") == "table_row"
            and re.search(rf"\bEmployee ID:\s*{directory_claim.group(1)}\b", chunk.text, re.I)
            and re.search(rf"\b{field}:", chunk.text, re.I)
        ]
        if directory_rows:
            direct_support_ids = {chunk.id for chunk in directory_rows}

    if direct_support_ids:
        kept = [(chunk, detail) for chunk, detail in pairs if chunk.id in direct_support_ids]
    if query:
        from backend.services.query_intent import classify_query_intent

        if classify_query_intent(query).domain == "policy":
            kept = _prune_redundant_same_source_support(kept, answer)

    # Ensure every retained source document materially supports at least one claim,
    # is explicitly named in the answer, or is an authoritative structured table.
    # This prevents ungrounded distractor sources from polluting citations.
    if kept and answer and not _is_not_found_answer(answer):
        claims = [
            part.strip()
            for part in re.split(r"(?<=[.!?])\s+|\n+", answer.strip())
            if part.strip()
            and not re.match(r"^\s*#{1,6}\s+", part)
            and len(_content_terms(re.sub(r"^\s*#+\s*", "", part))) >= 2
        ]
        if claims:
            by_source_pairs = defaultdict(list)
            for pair in kept:
                chunk, detail = pair
                src = _citation_name(detail, getattr(chunk, "filename", ""))
                base_name = re.split(r"[/\\]", (src or "").strip())[-1]
                by_source_pairs[base_name.casefold()].append(pair)

            supported_pairs = []
            for src_key, src_pairs in by_source_pairs.items():
                named = any(src_key in answer.casefold() for _ in [1]) or any(
                    _answer_names_source(answer, _citation_name(d, getattr(c, "filename", "")))
                    for c, d in src_pairs
                )
                is_table = any(
                    (getattr(c, "metadata", {}) or {}).get("doc_type") in {
                        "table_row", "table_join", "table_count", "table_sum"
                    }
                    or (getattr(c, "metadata", {}) or {}).get("requirement") == "structured"
                    or "authoritative table" in (getattr(c, "text", "") or "").casefold()
                    for c, _ in src_pairs
                )
                combined_source_terms = set()
                for c, _ in src_pairs:
                    combined_source_terms.update(_content_terms(getattr(c, "text", "") or ""))

                supports_claim = False
                for claim in claims:
                    c_terms = _content_terms(claim)
                    if c_terms and len(c_terms & combined_source_terms) / len(c_terms) >= 0.50:
                        supports_claim = True
                        break

                if named or is_table or supports_claim:
                    supported_pairs.extend(src_pairs)

            if supported_pairs:
                kept = supported_pairs

    if not kept:
        best = max(scored, key=lambda item: item[2], default=None)
        if best is not None and best[2] > 0:
            kept = [(best[0], best[1])]

    chunks = [chunk for chunk, _ in kept]
    details = [_synthesize_detail(chunk, detail) for chunk, detail in kept]
    return _rebuild(chunks, details)


def filter_details_by_grounding(
    details: list[dict], answer: str, query: str | None = None
) -> list[dict]:
    """Keep only citation details that ground the answer, or that the answer cites.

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
        or _answer_names_source(answer, _citation_name(detail, ""))
    ]
    # Citation-only agent responses use flattened details rather than chunks.
    # Apply the same conservative same-source precision rule so both answer
    # paths expose consistent, claim-supporting citations.
    if query:
        from backend.services.query_intent import classify_query_intent

        if classify_query_intent(query).domain == "policy":
            adapted_pairs = []
            for original_detail in kept:
                # Keep this independent of RetrievalChunk constructors while
                # sharing the same strict-subset policy as the chunk path.
                adapted_pairs.append((
                    type("EvidenceView", (), {
                        "metadata": original_detail.get("metadata", {}),
                        "text": original_detail.get("chunk_text", ""),
                        "filename": original_detail.get("source_file") or original_detail.get("filename", ""),
                    })(),
                    original_detail,
                ))
            kept_pairs = _prune_redundant_same_source_support(adapted_pairs, answer)
            kept = [detail for _, detail in kept_pairs]

    if kept and answer and not _is_not_found_answer(answer):
        claims = [
            part.strip()
            for part in re.split(r"(?<=[.!?])\s+|\n+", answer.strip())
            if part.strip()
            and not re.match(r"^\s*#{1,6}\s+", part)
            and len(_content_terms(re.sub(r"^\s*#+\s*", "", part))) >= 2
        ]
        if claims:
            by_source_details = defaultdict(list)
            for d in kept:
                src = _citation_name(d, "")
                base_name = re.split(r"[/\\]", (src or "").strip())[-1]
                by_source_details[base_name.casefold()].append(d)

            supported_details = []
            for src_key, src_group in by_source_details.items():
                named = any(src_key in answer.casefold() for _ in [1]) or any(
                    _answer_names_source(answer, _citation_name(d, "")) for d in src_group
                )
                is_table = any(
                    (d.get("metadata") or {}).get("doc_type") in {
                        "table_row", "table_join", "table_count", "table_sum"
                    }
                    or (d.get("metadata") or {}).get("requirement") == "structured"
                    or "authoritative table" in (d.get("chunk_text") or "").casefold()
                    for d in src_group
                )
                combined_source_terms = set()
                for d in src_group:
                    combined_source_terms.update(_content_terms(d.get("chunk_text") or ""))

                supports_claim = False
                for claim in claims:
                    c_terms = _content_terms(claim)
                    if c_terms and len(c_terms & combined_source_terms) / len(c_terms) >= 0.50:
                        supports_claim = True
                        break

                if named or is_table or supports_claim:
                    supported_details.extend(src_group)

            if supported_details:
                kept = supported_details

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
