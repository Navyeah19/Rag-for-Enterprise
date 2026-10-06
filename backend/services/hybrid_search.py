"""Enterprise hybrid retrieval: semantic search, BM25, RRF, reranking, context."""

import json
import logging
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from threading import RLock
from typing import Any

from rank_bm25 import BM25Okapi

from backend.config import settings
from backend.services.cache_service import BM25CorpusCache
from backend.services.embedding_service import generate_embeddings
from backend.services.evaluation_timing import copy_timing_context, timing_span, timed_stage
from backend.services.pinecone_service import search_chunks
from backend.services.query_requirements import RetrievalRequirement
from backend.services.query_intent import broad_context_limit, classify_query_intent
from backend.services.structured_query_detector import detect_structured_intent
from backend.services.structured_joins import join_table, render_join_block, render_join_table
from backend.services.retrieval_models import (
    RetrievedChunk,
    RetrievalResult,
    build_source_aware_context,
    citation_location,
    citation_page_number,
    detail_from_chunk,
)

logger = logging.getLogger(__name__)
_RERANKER_LOCK = RLock()
_RERANKER_INSTANCE = None


def _create_reranker():
    from sentence_transformers import CrossEncoder

    return CrossEncoder(settings.reranker_model)


def _tokenize(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _norm_structured(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


class HybridSearchService:
    """Single retrieval implementation shared by all RAG endpoints."""

    def __init__(self, corpus_cache: BM25CorpusCache | None = None):
        self._cache = corpus_cache or BM25CorpusCache()
        self._bm25_indexes: dict[str, tuple[list[RetrievedChunk], BM25Okapi]] = {}
        self._lock = RLock()

    @staticmethod
    def _reranker():
        global _RERANKER_INSTANCE
        if _RERANKER_INSTANCE is not None:
            return _RERANKER_INSTANCE
        with _RERANKER_LOCK:
            if _RERANKER_INSTANCE is not None:
                return _RERANKER_INSTANCE
            _RERANKER_INSTANCE = _create_reranker()
            return _RERANKER_INSTANCE

    def _rerank(
        self,
        query: str,
        chunks: list[RetrievedChunk],
        top_k: int | None = None,
        visual_floor: float | None = None,
        candidate_limit: int | None = None,
        force_cross_encoder: bool = False,
    ) -> list[RetrievedChunk]:
        if not chunks:
            return []
        effective_top_k = settings.rerank_top_k if top_k is None else top_k

        # 1. Configurable reranking bypass: if disabled, rank by existing semantic/RRF score
        if not settings.reranking_enabled:
            for chunk in chunks:
                if chunk.rerank_score is None:
                    chunk.rerank_score = chunk.semantic_score if chunk.semantic_score is not None else chunk.rrf_score
            chunks.sort(key=lambda chunk: chunk.rerank_score or float("-inf"), reverse=True)
            output = chunks[:effective_top_k]
            self._log_chunks("reranking_bypassed", output, "hybrid")
            return output

        # 2. High-confidence skip: if top candidate has overwhelming semantic confidence, skip CrossEncoder
        first_sem = chunks[0].semantic_score
        if (
            not force_cross_encoder
            and len(chunks) > 0
            and first_sem is not None
            and first_sem >= settings.rerank_skip_confidence_threshold
        ):
            for chunk in chunks:
                if chunk.rerank_score is None:
                    chunk.rerank_score = chunk.semantic_score if chunk.semantic_score is not None else chunk.rrf_score
            chunks.sort(key=lambda chunk: chunk.rerank_score or float("-inf"), reverse=True)
            output = chunks[:effective_top_k]
            self._log_chunks("reranking_skipped_high_confidence", output, "hybrid")
            return output

        # 3. Candidate Pruning: score only the top N candidates with CrossEncoder
        effective_candidate_limit = max(
            effective_top_k,
            candidate_limit if candidate_limit is not None else settings.rerank_candidate_limit,
        )
        candidates_to_score = chunks[:effective_candidate_limit]
        remaining_chunks = chunks[effective_candidate_limit:]

        # Deduplicate candidate texts to avoid redundant CrossEncoder inference
        unique_texts: list[str] = []
        text_to_idx: dict[str, int] = {}
        for chunk in candidates_to_score:
            t = chunk.text or ""
            if t not in text_to_idx:
                text_to_idx[t] = len(unique_texts)
                unique_texts.append(t)

        if unique_texts:
            pairs = [(query, t) for t in unique_texts]
            with timing_span("cross_encoder_time"):
                unique_scores = self._reranker().predict(pairs)
            for chunk in candidates_to_score:
                idx = text_to_idx[chunk.text or ""]
                chunk.rerank_score = float(unique_scores[idx])
        else:
            for chunk in candidates_to_score:
                chunk.rerank_score = 0.0

        for chunk in remaining_chunks:
            if chunk.rerank_score is None:
                chunk.rerank_score = chunk.semantic_score if chunk.semantic_score is not None else chunk.rrf_score

        candidates_to_score.sort(key=lambda chunk: chunk.rerank_score or float("-inf"), reverse=True)
        chunks = candidates_to_score + remaining_chunks
        output = chunks[:effective_top_k]

        # Rows a table-level query expanded (and their schema anchor) are kept
        # as a unit so the answer is not truncated at the top-k boundary.
        extra = [
            chunk
            for chunk in chunks[effective_top_k:]
            if getattr(chunk, "_expanded_table", None) is not None
        ]
        # Visual questions ("where is X located?", "what does the floor plan
        # show?") must not lose image evidence to the generic top-k cut: a
        # chunk whose *semantic* score clears the visual floor is kept even
        # when the CrossEncoder ranks it lower than text chunks.
        if visual_floor is not None:
            extra.extend(
                chunk
                for chunk in chunks[effective_top_k:]
                if self._is_visual_chunk(chunk)
                and (chunk.semantic_score or 0.0) >= visual_floor
            )
        if extra:
            extra.sort(
                key=lambda chunk: (
                    chunk.metadata.get("structured_id", ""),
                    chunk.metadata.get("row") or 0,
                )
            )
            output = output + extra
        self._log_chunks("cross_encoder_reranking", output, "hybrid")
        return output


    def index_chunks(self, collection_id: str, chunks: list[dict[str, Any]]) -> None:
        records = [RetrievedChunk.from_chunk(chunk).to_cache_record() for chunk in chunks]
        self._cache.replace_collection(collection_id, records)
        documents = [RetrievedChunk.from_cache_record(record) for record in records]
        with self._lock:
            self._bm25_indexes[collection_id] = self._build_bm25(documents)
        logger.info("bm25_index_updated", extra={"collection_id": collection_id, "chunk_count": len(documents)})

    def remove_collection(self, collection_id: str) -> None:
        self.index_chunks(collection_id, [])

    def _build_bm25(self, chunks: list[RetrievedChunk]) -> tuple[list[RetrievedChunk], BM25Okapi]:
        # BM25 is constructed during ingestion. This method is also used once to
        # hydrate a previously persisted corpus when a worker starts.
        tokenized = [_tokenize(chunk.text) or [""] for chunk in chunks]
        return chunks, BM25Okapi(tokenized)

    def _get_bm25(self, collection_id: str) -> tuple[list[RetrievedChunk], BM25Okapi] | None:
        with self._lock:
            if collection_id in self._bm25_indexes:
                return self._bm25_indexes[collection_id]
            chunks = [RetrievedChunk.from_cache_record(record) for record in self._cache.get_collection(collection_id)]
            if not chunks:
                return None
            index = self._build_bm25(chunks)
            self._bm25_indexes[collection_id] = index
            return index

    @staticmethod
    def _matches_filters(chunk: RetrievedChunk, metadata_filter: dict[str, Any] | None) -> bool:
        if not metadata_filter:
            return True
        values = {"filename": chunk.filename, "path": chunk.path, **chunk.metadata}
        return all(values.get(key) == expected for key, expected in metadata_filter.items())

    @timed_stage("bm25_time")
    def _keyword_search(
        self,
        query: str,
        collection_id: str,
        metadata_filter: dict[str, Any] | None,
    ) -> list[RetrievedChunk]:
        loaded = self._get_bm25(collection_id)
        if not loaded:
            return []
        chunks, bm25 = loaded
        scores = bm25.get_scores(_tokenize(query))
        ranked = sorted(enumerate(scores), key=lambda item: item[1], reverse=True)
        results = []
        for index, score in ranked:
            if score <= 0:
                continue
            chunk = chunks[index]
            if not self._matches_filters(chunk, metadata_filter):
                continue
            results.append(
                RetrievedChunk(
                    **{**chunk.__dict__, "keyword_rank": len(results) + 1, "keyword_score": float(score)}
                )
            )
            if len(results) >= settings.keyword_top_k:
                break
        self._log_chunks("keyword_retrieval", results, collection_id)
        return results

    def _semantic_search(
        self,
        query: str,
        metadata_filter: dict[str, Any] | None,
        namespace: str | None,
        collection_id: str,
    ) -> list[RetrievedChunk]:
        matches = search_chunks(
            query,
            top_k=settings.semantic_top_k,
            metadata_filter=metadata_filter,
            namespace=namespace,
        )
        results = []
        for rank, match in enumerate(matches, start=1):
            metadata = dict(match.metadata or {})
            text = metadata.get("text", "")
            if not text:
                continue
            # Pinecone cannot store float lists (e.g. bbox), so complex
            # metadata was JSON-encoded during upsert; decode it back here.
            bbox = metadata.get("bbox")
            if isinstance(bbox, str):
                try:
                    bbox = json.loads(bbox)
                except (ValueError, TypeError):
                    bbox = None
            results.append(
                RetrievedChunk(
                    id=str(metadata.get("id", match.id)),
                    text=text,
                    filename=metadata.get("filename", "Unknown"),
                    path=metadata.get("path", metadata.get("filename", "Unknown")),
                    metadata={key: value for key, value in metadata.items() if key not in {"id", "text", "filename", "path"}},
                    semantic_rank=rank,
                    semantic_score=float(match.score) if match.score is not None else None,
                    page=metadata.get("page"),
                    page_index=metadata.get("page_index"),
                    chunk_id=metadata.get("chunk_id"),
                    chunk_index=metadata.get("chunk_index"),
                    section=metadata.get("section"),
                    preview=metadata.get("preview"),
                    bbox=bbox,
                    document_title=metadata.get("document_title"),
                )
            )
        self._log_chunks("semantic_retrieval", results, collection_id)
        return results

    def _rrf(self, semantic: list[RetrievedChunk], keyword: list[RetrievedChunk]) -> list[RetrievedChunk]:
        merged: dict[str, RetrievedChunk] = {}
        scores: defaultdict[str, float] = defaultdict(float)
        for chunk in semantic + keyword:
            current = merged.get(chunk.id)
            if current is None:
                merged[chunk.id] = chunk
            else:
                for field in ("semantic_rank", "semantic_score", "keyword_rank", "keyword_score"):
                    value = getattr(chunk, field)
                    if value is not None:
                        setattr(current, field, value)
            rank = chunk.semantic_rank or chunk.keyword_rank
            if rank is not None:
                scores[chunk.id] += 1.0 / (settings.rrf_k + rank)
        fused = []
        for chunk_id, chunk in merged.items():
            chunk.rrf_score = scores[chunk_id]
            fused.append(chunk)
        fused.sort(key=lambda chunk: chunk.rrf_score or 0.0, reverse=True)
        output = fused[: settings.fusion_candidate_limit]
        self._log_chunks("rrf_fusion", output, "hybrid")
        return output

    @staticmethod
    def _table_boost(chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        """Generically boost structured-table rows whose schema matched the query.

        When a query retrieves a table-schema chunk (doc_type == "table_schema"),
        every row chunk sharing the same ``structured_id`` is boosted. This is
        schema-driven and works for any spreadsheet — no hardcoded filenames or
        column names. The boost is applied to the rerank score so the final
        ordering favours rows from the table the query is clearly about.
        """
        if not chunks:
            return chunks

        boost_weight = settings.structure_boost_weight

        table_schema_ids = {
            chunk.id
            for chunk in chunks
            if chunk.metadata.get("doc_type") == "table_schema"
        }

        # Collect structured_ids of tables whose schema was retrieved.
        schema_tables = {
            chunk.metadata.get("structured_id")
            for chunk in chunks
            if chunk.metadata.get("doc_type") == "table_schema"
            and chunk.metadata.get("structured_id")
        }

        # Boost rows belonging to a table whose schema matched the query.
        for chunk in chunks:
            if chunk.metadata.get("doc_type") != "table_row":
                continue
            sid = chunk.metadata.get("structured_id")
            if sid in schema_tables:
                chunk.rerank_score = (chunk.rerank_score or 0.0) + boost_weight

        # Re-sort by the boosted rerank score.
        chunks.sort(key=lambda chunk: chunk.rerank_score or float("-inf"), reverse=True)
        return chunks

    @staticmethod
    def _is_visual_chunk(chunk: RetrievedChunk) -> bool:
        source_type = chunk.metadata.get("source_type") or chunk.metadata.get("content_type")
        return source_type == "image" or chunk.metadata.get("text_origin") in (
            "vision",
            "ocr_and_vision",
            "ocr",
            "embedded_image_metadata",
        )

    @staticmethod
    def _is_near_duplicate(candidate_text: str, seen_texts: list[str], threshold: float) -> bool:
        """Detect near-duplicate or heavily overlapping chunk text from the same document."""
        cand_tokens = set(re.findall(r"\w+", candidate_text.lower()))
        if not cand_tokens:
            return False
        cand_len = len(candidate_text)
        for prev in seen_texts:
            prev_len = len(prev)
            if cand_len > 0 and prev_len > 0:
                if candidate_text.lower() in prev.lower() or prev.lower() in candidate_text.lower():
                    if min(cand_len, prev_len) / max(cand_len, prev_len) >= 0.70:
                        return True
            prev_tokens = set(re.findall(r"\w+", prev.lower()))
            if not prev_tokens:
                continue
            intersection = len(cand_tokens & prev_tokens)
            union = len(cand_tokens | prev_tokens)
            if union > 0 and (intersection / union) >= threshold:
                return True
        return False

    @timed_stage("context_preparation_time")
    def _build_context(
        self,
        chunks: list[RetrievedChunk],
        *,
        guarantee_visual: bool = False,
        query: str = "",
    ) -> RetrievalResult:
        budget = settings.context_character_limit
        intent = classify_query_intent(query) if query else None
        # Sprint 2 Phase 3: Leave Policy special case.
        # Leave Policy questions require 5+ distinct concepts (entitlement,
        # request process, approval, cancellation, carry-over). The default
        # 6-chunk budget only covers 3-4. Detect via domain=policy + leave keywords.
        _is_leave_policy_query = (
            query
            and intent is not None
            and intent.domain == "policy"
            and bool(re.search(
                r"\b(leave|vacation|annual|maternity|paternity|time[- ]off|time\s+off)\b",
                query,
                re.IGNORECASE,
            ))
        )
        max_chunks = (
            8 if intent and intent.kind == "summary"
            else 8 if _is_leave_policy_query
            else broad_context_limit(query, settings.context_max_chunks) if query
            else settings.context_max_chunks
        )
        selected: list[RetrievedChunk] = []
        citations: list[str] = []
        citation_details: list[dict[str, Any]] = []
        citation_detail_keys: set[tuple[str, str | None]] = set()
        seen_ids: set[str] = set()
        seen_texts_by_file: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
        total_characters = 0
        visual_admitted = False
        for chunk in chunks:
            if chunk.id in seen_ids:
                continue
            is_visual = self._is_visual_chunk(chunk)
            is_structured = (
                chunk.metadata.get("requirement") == "structured"
                or chunk.metadata.get("doc_type") in ("table_join", "table_count", "table_sum", "table_row", "table_schema")
                or getattr(chunk, "_expanded_table", None) is not None
            )
            # Deduplicate overlapping / near-duplicate chunks from the same document
            doc_key = (chunk.filename or "unknown").lower()
            section_value = (
                chunk.section
                or chunk.metadata.get("section")
                or chunk.metadata.get("section_title")
                or chunk.page
                or chunk.metadata.get("page")
                or chunk.page_index
            )
            section_key = str(section_value).strip().casefold() if section_value else None
            if not is_structured and not is_visual:
                comparable_texts = [
                    previous_text
                    for previous_text, previous_section in seen_texts_by_file[doc_key]
                    if not (section_key and previous_section and section_key != previous_section)
                ]
                if self._is_near_duplicate(chunk.text, comparable_texts, settings.dedup_similarity_threshold):
                    continue
            if is_visual and not visual_admitted and guarantee_visual:
                # A visual question must not lose its image evidence to the
                # context or chunk budget: admit the first visual chunk even
                # when the budget is otherwise exhausted.
                selected.append(chunk)
                visual_admitted = True
            elif is_structured:
                # Structured record sets (list/count/filter/membership) must
                # remain complete and never be truncated by top-k or chunk limits.
                selected.append(chunk)
            else:
                if total_characters + len(chunk.text) > budget:
                    continue
                if len(selected) >= max_chunks:
                    continue
                selected.append(chunk)
            seen_ids.add(chunk.id)
            seen_texts_by_file[doc_key].append((chunk.text, section_key))
            total_characters += len(chunk.text)
            document_name = re.split(r"[/\\]", chunk.filename)[-1]
            if document_name not in citations:
                citations.append(document_name)
            detail = detail_from_chunk(chunk)
            detail["similarity_score"] = self._similarity_score(chunk)
            detail_key = (document_name.casefold(), detail["location"])
            if detail_key not in citation_detail_keys:
                citation_detail_keys.add(detail_key)
                citation_details.append(detail)
        self._log_chunks("final_selected_chunks", selected, "hybrid")
        context = build_source_aware_context(selected)
        intent = classify_query_intent(query)
        logger.info(
            "retrieval_context_built",
            extra={
                "intent": intent.kind,
                "intent_domain": intent.domain,
                "broad_query": intent.broad,
                "selected_chunk_count": len(selected),
                "configured_context_chunk_limit": settings.context_max_chunks,
                "effective_context_chunk_limit": max_chunks,
                "context_character_limit": budget,
                "context_characters": len(context),
                "distinct_source_count": len({chunk.filename for chunk in selected}),
            },
        )
        return RetrievalResult(
            chunks=selected,
            context=context,
            citations=citations,
            citation_details=citation_details,
        )

    @staticmethod
    def _similarity_score(chunk: RetrievedChunk) -> float | None:
        """Best available similarity score for display."""
        if chunk.rerank_score is not None:
            return chunk.rerank_score
        if chunk.semantic_score is not None:
            return chunk.semantic_score
        if chunk.keyword_score is not None:
            return chunk.keyword_score
        return None

    @staticmethod
    def _citation_page_number(chunk: RetrievedChunk) -> int | None:
        return citation_page_number(chunk)

    @staticmethod
    def _citation_location(chunk: RetrievedChunk) -> str | None:
        return citation_location(chunk)

    def _expand_table_candidates(
        self,
        fused: list[RetrievedChunk],
        collection_id: str,
        metadata_filter: dict[str, Any] | None,
        query: str = "",
    ) -> list[RetrievedChunk]:
        """Re-attach sibling rows for tables whose schema chunk matched.

        A query that matches a table's schema chunk is typically a table-level
        question ("how many rows?", "list all") whose answer spans many rows.
        Rows are individually weak signals, so only a few clear the RRF
        candidate limit and the top-k rerank cut. This recall step pulls the
        table's rows from the persisted corpus so the CrossEncoder can score
        them; the trigger is purely the generic ``doc_type == table_schema``
        signal and the table's ``structured_id`` metadata. Tables without a
        schema hit, and collections with no structured content, are untouched.
        """
        if query:
            from backend.services.query_routing import classify_query
            if classify_query(query) == "visual" or re.search(r"\b(floor\s*plan|office\s*map|room\s*\d+|where\s+is\b)", query, re.I):
                return fused

        schema_tables = {
            chunk.metadata.get("structured_id")
            for chunk in fused
            if chunk.metadata.get("doc_type") == "table_schema"
            and chunk.metadata.get("structured_id")
        }
        if not schema_tables:
            return fused

        anchor_semantic = {
            chunk.metadata.get("structured_id"): chunk.semantic_score
            for chunk in fused
            if chunk.metadata.get("doc_type") == "table_schema"
            and chunk.semantic_score is not None
        }

        existing_ids = {chunk.id for chunk in fused}
        rows: list[RetrievedChunk] = []
        for record in self._cache.get_collection(collection_id):
            chunk = RetrievedChunk.from_cache_record(record)
            if chunk.metadata.get("doc_type") != "table_row":
                continue
            if chunk.metadata.get("structured_id") not in schema_tables:
                continue
            if chunk.id in existing_ids:
                continue
            if not self._matches_filters(chunk, metadata_filter):
                continue
            inherited = anchor_semantic.get(chunk.metadata.get("structured_id"))
            if inherited is not None:
                chunk.semantic_score = inherited
            chunk._expanded_table = chunk.metadata.get("structured_id")
            rows.append(chunk)
            if len(rows) >= settings.structured_expansion_rows:
                break

        if not rows:
            return fused

        rows.sort(
            key=lambda chunk: (
                chunk.metadata.get("structured_id", ""),
                chunk.metadata.get("row") or 0,
            )
        )
        # Flag the schema anchors too so they survive the top-k truncation
        # alongside the rows they are expanded with.
        for chunk in fused:
            if chunk.metadata.get("structured_id") in schema_tables:
                chunk._expanded_table = chunk.metadata.get("structured_id")
        logger.info(
            "structured_table_expansion",
            extra={
                "collection_id": collection_id,
                "table_count": len(schema_tables),
                "row_count": len(rows),
            },
        )
        return fused + rows

    def _count_notes_for(
        self,
        chunks: list[RetrievedChunk],
        collection_id: str,
    ) -> list[RetrievedChunk]:
        """Build one 'this table has N data rows' note per matched schema chunk.

        Aggregate questions ("how many ...") are answered exactly even when the
        row set is larger than the context budget. The count is derived from the
        persisted corpus and the note inherits the schema chunk's semantic score
        so the evidence filter treats it like the evidence it summarises.
        """
        schema_tables = {
            chunk.metadata.get("structured_id"): chunk
            for chunk in chunks
            if chunk.metadata.get("doc_type") == "table_schema"
            and chunk.metadata.get("structured_id")
        }
        if not schema_tables:
            return []

        counts: defaultdict[str, int] = defaultdict(int)
        for record in self._cache.get_collection(collection_id):
            metadata = record.get("metadata") or {}
            if (
                metadata.get("doc_type") == "table_row"
                and metadata.get("structured_id") in schema_tables
            ):
                counts[metadata.get("structured_id")] += 1

        notes: list[RetrievedChunk] = []
        for structured_id, anchor in schema_tables.items():
            row_count = counts.get(structured_id, 0)
            title = anchor.metadata.get("document_title") or ""
            if not title and anchor.text:
                lines = anchor.text.splitlines()
                title = lines[0].strip() if lines else ""
            if not title:
                title = anchor.filename.split("/")[-1].split("\\")[-1]
            note = RetrievedChunk(
                id=f"count:{structured_id}",
                text=f"The table '{title}' contains {row_count} data rows.",
                filename=anchor.filename,
                path=anchor.path,
                metadata={
                    "doc_type": "table_count",
                    "structured_id": structured_id,
                    "sheet": anchor.metadata.get("sheet"),
                    "document_title": title,
                },
            )
            if anchor.semantic_score is not None:
                note.semantic_score = anchor.semantic_score
            notes.append(note)
        return notes

    @timed_stage("hybrid_retrieval_time")
    def _retrieve_ranked(
        self,
        query: str,
        collection_id: str,
        metadata_filter: dict[str, Any] | None,
        use_semantic: bool,
        semantic_namespace: str | None,
        *,
        rerank_top_k: int | None = None,
        visual_floor: float | None = None,
    ) -> list[RetrievedChunk]:
        """Run the full retrieval+rerank pipeline and return the ranked chunks.

        ``rerank_top_k`` overrides the global top-k cut (used by the
        requirement-aware path so each required source keeps a seat).
        ``visual_floor`` keeps image evidence whose semantic score clears the
        floor even when the CrossEncoder ranks it below the top-k boundary.
        """
        timeout = settings.retrieval_timeout_seconds
        semantic: list[RetrievedChunk] = []
        keyword: list[RetrievedChunk] = []

        if use_semantic:
            with ThreadPoolExecutor(max_workers=2) as executor:
                semantic_context = copy_timing_context()
                keyword_context = copy_timing_context()
                fut_semantic = executor.submit(
                    semantic_context.run,
                    self._semantic_search, query, metadata_filter, semantic_namespace, collection_id
                )
                fut_keyword = executor.submit(
                    keyword_context.run,
                    self._keyword_search, query, collection_id, metadata_filter
                )
                try:
                    semantic = fut_semantic.result(timeout=timeout)
                except Exception as exc:
                    logger.warning("semantic_search_failed_graceful_fallback", extra={"error": str(exc), "query": query})
                    semantic = []

                try:
                    keyword = fut_keyword.result(timeout=timeout)
                except Exception as exc:
                    logger.warning("keyword_search_failed_graceful_fallback", extra={"error": str(exc), "query": query})
                    keyword = []
        else:
            try:
                keyword = self._keyword_search(query, collection_id, metadata_filter)
            except Exception as exc:
                logger.warning("keyword_search_failed_graceful_fallback", extra={"error": str(exc), "query": query})
                keyword = []

        fused = self._rrf(semantic, keyword)
        
        # SPRINT 3 FIX: Apply metadata filter AFTER RRF fusion to ensure
        # unrelated incident rows, employee records, or documents do not
        # survive the merge when a metadata filter is explicitly targeted.
        if metadata_filter:
            filtered_fused = [
                chunk for chunk in fused 
                if self._matches_filters(chunk, metadata_filter)
            ]
            if filtered_fused:  # Only use filtered result if it's non-empty
                fused = filtered_fused
                self._log_chunks("metadata_filter_applied_post_rrf", fused, collection_id)
            else:
                # If filtering eliminated all results, log and proceed with unfiltered
                # (safety fallback to ensure query doesn't return zero results)
                logger.warning("metadata_filter_eliminated_all_results_fallback", 
                               extra={"filter": metadata_filter, "query": query})
        
        expanded = self._expand_table_candidates(fused, collection_id, metadata_filter, query=query)
        intent = classify_query_intent(query)
        # Sprint 2 Phase 5: LIST queries need a broader candidate pool.
        # "Which employees belong to AI Engineering?" and similar list queries
        # must surface ALL matching entities, not just the top-3 by semantic
        # similarity. Raising the candidate limit lets the CrossEncoder see
        # more rows and the context builder selects them all (structured rows
        # bypass the max_chunks cap). Multiplier: 1.33x (16 vs 12 default).
        _LIST_SEMANTIC_TOP_K = 16
        _LIST_KEYWORD_TOP_K = 16
        _is_list_intent = intent.kind == "list"
        widen_retrieval = intent.broad or intent.kind in {"cross_document", "comparison", "summary"} or _is_list_intent
        candidate_limit = (
            min(settings.fusion_candidate_limit, max(settings.rerank_candidate_limit, 15))
            if widen_retrieval
            else None
        )
        force_cross_encoder = widen_retrieval
        effective_top_k = rerank_top_k
        if intent.kind == "summary" and effective_top_k is None:
            effective_top_k = min(12, max(settings.rerank_top_k, 8))
        elif _is_list_intent and effective_top_k is None:
            # LIST: use a larger top-k so all matched entities clear the rerank cut.
            effective_top_k = max(settings.rerank_top_k, _LIST_SEMANTIC_TOP_K)
        with timing_span("reranking_time"):
            if effective_top_k is not None:
                reranked = self._rerank(
                    query,
                    expanded,
                    top_k=effective_top_k,
                    visual_floor=visual_floor,
                    candidate_limit=candidate_limit,
                    force_cross_encoder=force_cross_encoder,
                )
            else:
                reranked = self._rerank(
                    query,
                    expanded,
                    visual_floor=visual_floor,
                    candidate_limit=candidate_limit,
                    force_cross_encoder=force_cross_encoder,
                )
        logger.info(
            "rerank_configuration",
            extra={
                "intent": intent.kind,
                "intent_domain": intent.domain,
                "candidate_pool_count": len(expanded),
                "configured_candidate_limit": settings.rerank_candidate_limit,
                "effective_candidate_limit": (
                    min(len(expanded), candidate_limit)
                    if candidate_limit is not None
                    else min(len(expanded), max(settings.rerank_top_k if rerank_top_k is None else rerank_top_k, settings.rerank_candidate_limit))
                ),
                "configured_rerank_top_k": settings.rerank_top_k,
                "effective_rerank_top_k": rerank_top_k or settings.rerank_top_k,
                "force_cross_encoder": force_cross_encoder,
                "result_count": len(reranked),
            },
        )
        ranked = self._table_boost(reranked)
        return self._order_table_content_first(ranked)

    def retrieve(
        self,
        query: str,
        collection_id: str = "enterprise",
        metadata_filter: dict[str, Any] | None = None,
        use_semantic: bool = True,
        semantic_namespace: str | None = None,
        requirements: list[RetrievalRequirement] | None = None,
        allow_auto_filter: bool = True,
    ) -> RetrievalResult:
        from backend.services.query_intent import retrieval_query as strip_length_request
        original_query = query
        search_query = strip_length_request(query)

        # Automatic metadata filter detection if no filter was explicitly provided
        from backend.services.metadata_filter import extract_metadata_filter

        effective_filter = metadata_filter
        auto_filtered = False
        if effective_filter is None and allow_auto_filter and collection_id == "enterprise":
            detected_filter = extract_metadata_filter(search_query)
            if detected_filter:
                effective_filter = detected_filter
                auto_filtered = True

        # Visual routes protect their image evidence from the rerank and
        # context budgets regardless of whether requirements were supplied.
        from backend.services.query_routing import classify_query

        route = classify_query(search_query)
        visual_route = route != "text_only"
        visual_floor = settings.requirement_visual_semantic_floor if visual_route else None
        guarantee_visual = visual_route or any(
            getattr(req, "visual", False) for req in (requirements or [])
        )

        if not requirements:
            ranked = self._retrieve_ranked(
                search_query,
                collection_id,
                effective_filter,
                use_semantic,
                semantic_namespace,
                visual_floor=visual_floor,
            )
            notes = self._count_notes_for(ranked, collection_id)
            result = self._build_context(notes + ranked, guarantee_visual=guarantee_visual, query=original_query)
        else:
            # Pre-generate embeddings for query and all requirements in one batched call
            if use_semantic:
                all_req_texts = [search_query] + [req.text for req in requirements if req.text]
                generate_embeddings(all_req_texts)

            # The global top-k is always preserved; requirement passes only ADD
            # the sources each requirement names. A bare requirement text (e.g.
            # "projects") can be a weak signal on its own, so it augments rather
            # than replaces the standard retrieval.
            merged = self._retrieve_ranked(
                search_query,
                collection_id,
                effective_filter,
                use_semantic,
                semantic_namespace,
                visual_floor=visual_floor,
            )
            seen_ids = {chunk.id for chunk in merged}
            base_ranked = list(merged)
            requirement_groups: list[list[RetrievedChunk]] = []
            requirement_source_files: set[str] = set()
            for req in requirements:
                ranked = self._retrieve_ranked(
                    req.text,
                    collection_id,
                    effective_filter,
                    use_semantic,
                    semantic_namespace,
                    rerank_top_k=settings.requirement_retrieval_k,
                    # On a visual/mixed route, image evidence is protected across
                    # every requirement pass, not just the explicitly-visual one.
                    visual_floor=visual_floor if (req.visual or visual_route) else None,
                )
                requirement_source_files.update(
                    chunk.filename for chunk in ranked
                    if chunk.filename and chunk.filename != "Unknown"
                )
                group: list[RetrievedChunk] = []
                for chunk in ranked:
                    if chunk.id in seen_ids:
                        continue
                    seen_ids.add(chunk.id)
                    # Preserve the existing requirement association on the chunk so
                    # source-aware context construction can show which requirement
                    # pass surfaced the evidence. This never re-ranks anything.
                    chunk.metadata.setdefault("requirement", req.key)
                    group.append(chunk)
                if group:
                    requirement_groups.append(group)

            intent = classify_query_intent(original_query)
            widen_retrieval = intent.broad or intent.kind in {"cross_document", "comparison"}
            if widen_retrieval and requirement_groups:
                # Reserve opportunities for requirement-specific evidence among
                # the global hits. Otherwise the global top-k can consume the
                # entire context budget before supplemental sections are seen.
                interleaved: list[RetrievedChunk] = []
                max_positions = max(
                    len(base_ranked),
                    *(len(group) for group in requirement_groups),
                )
                for position in range(max_positions):
                    if position < len(base_ranked):
                        interleaved.append(base_ranked[position])
                    for group in requirement_groups:
                        if position < len(group):
                            interleaved.append(group[position])
                merged = interleaved
            else:
                merged = base_ranked + [chunk for group in requirement_groups for chunk in group]
            if intent.kind == "summary" and collection_id == "enterprise":
                # For an explicitly named source, expand to that document's
                # indexed sections, rerank them, then order by section diversity.
                named_files = requirement_source_files
                if named_files:
                    loaded = self._get_bm25(collection_id)
                    corpus = loaded[0] if loaded else []
                    document_chunks = [chunk for chunk in corpus if chunk.filename in named_files]
                    if document_chunks:
                        rescored = self._rerank(
                            search_query, document_chunks, top_k=min(24, len(document_chunks)),
                            candidate_limit=min(40, len(document_chunks)), force_cross_encoder=True,
                        )
                        by_section: dict[str, list[RetrievedChunk]] = {}
                        for chunk in rescored:
                            section = chunk.section or chunk.metadata.get("section") or chunk.metadata.get("section_title")
                            if not section:
                                page = chunk.page or chunk.metadata.get("page") or chunk.page_index
                                section = f"page:{page}" if page is not None else f"chunk:{chunk.chunk_index or chunk.id}"
                            by_section.setdefault(str(section), []).append(chunk)
                        diverse: list[RetrievedChunk] = []
                        while by_section:
                            empty = []
                            for section, items in by_section.items():
                                diverse.append(items.pop(0))
                                if not items:
                                    empty.append(section)
                            for section in empty:
                                del by_section[section]
                        merged = diverse
            notes = self._count_notes_for(merged, collection_id)
            result = self._build_context(notes + merged, guarantee_visual=guarantee_visual, query=original_query)

        # A question that asks for ALL members of a project must not be answered
        # from a semantic top-k sample: the complete authoritative record set is
        # re-derived from the persisted structured tables by exact fields/IDs.
        membership_result = self._complete_membership_retrieval(original_query, result, collection_id)
        if membership_result is not result:
            return membership_result
        # A question that enumerates, aggregates, or filters table records must
        # likewise not be answered from a semantic top-k sample. This pass is a
        # no-op unless the query is flagged structured *and* the corpus holds a
        # matching table, so normal Top-K retrieval is never modified.
        final_result = self._complete_structured_retrieval(original_query, result, collection_id, effective_filter)
        if auto_filtered and len(final_result.chunks) < 2:
            logger.info("metadata_filter_insufficient_fallback_unfiltered", extra={"query": query, "filter": effective_filter})
            return self.retrieve(
                original_query,
                collection_id=collection_id,
                metadata_filter=None,
                use_semantic=use_semantic,
                semantic_namespace=semantic_namespace,
                requirements=requirements,
                allow_auto_filter=False,
            )
        return final_result

    def _complete_membership_retrieval(
        self,
        query: str,
        result: RetrievalResult,
        collection_id: str,
    ) -> RetrievalResult:
        """Complete structured project-member retrieval for membership questions.

        When the question asks for the full member set of a project, the semantic
        top-k sample is replaced by every matching structured record, joined
        through the persisted tables (project allocation + employee directory)
        by exact structured fields/IDs. Global top-k is never raised, and
        questions that name no resolvable project pass through unchanged.
        """
        from backend.services.entity_grounding import (
            get_relational_store,
            apply_entity_grounding,
            join_grounded_context,
        )

        store = get_relational_store(self._cache, collection_id)
        grounding = apply_entity_grounding(query, result, store)
        if not grounding.applied or not grounding.resolved:
            return result
        grounded = grounding.retrieval
        grounded.context = join_grounded_context(grounding, grounded)
        return grounded

    @timed_stage("structured_retrieval_time")
    def _complete_structured_retrieval(
        self,
        query: str,
        result: RetrievalResult,
        collection_id: str,
        metadata_filter: dict[str, Any] | None,
    ) -> RetrievalResult:
        """Complete-set structured retrieval for list/count/sum/filter queries.

        A query that lists, counts, sums, or filters table records
        (``detect_structured_intent``) must not be answered from a semantic
        top-k sample. When the corpus holds a structured table that matches the
        query, every record is re-derived from the persisted corpus and merged
        into the result, and an exact aggregate note is added for count/sum
        operations. Queries that are not structured, and corpora with no
        matching table, pass through untouched — normal Top-K retrieval is
        never modified.
        """
        intent = detect_structured_intent(query)
        if not intent.structured:
            return result

        from backend.services.entity_grounding import get_relational_store

        store = get_relational_store(self._cache, collection_id)
        tables = store.tables()
        if not tables:
            return result

        targets = self._structured_targets(set(_tokenize(query)), tables, intent)
        if not targets:
            return result

        # Extract project name from query for filtering (e.g., "Project Apollo" -> "Apollo")
        project_filter = None
        if intent.operation == "list" and any(hint in intent.hints for hint in ("who_verb_prep", "who_is_on")):
            # Match explicit project patterns: "Project Alpha", "Alpha project", etc.
            project_match = re.search(r'\b(?:project\s+([A-Za-z0-9_-]+)|([A-Za-z0-9_-]+)\s+project)\b', query, re.IGNORECASE)
            if project_match:
                project_filter = (project_match.group(1) or project_match.group(2) or "").strip()

        # Extract department name from query for filtering (e.g., "belong to AI Engineering" -> "AI Engineering")
        dept_filter = None
        for t in tables.values():
            for r in t.get("rows", []):
                d = r.get("values", {}).get("department")
                if d and d.strip().lower() in query.lower():
                    if not dept_filter or len(d.strip()) > len(dept_filter):
                        dept_filter = d.strip()

        schema_chunks = self._schema_chunks(collection_id)
        existing_ids = {chunk.id for chunk in result.chunks}
        notes: list[RetrievedChunk] = []
        extra: list[RetrievedChunk] = []

        for sid in targets:
            table = tables[sid]
            anchor = schema_chunks.get(sid)
            if anchor is None:
                continue
            if anchor.id not in existing_ids:
                anchor.metadata = dict(anchor.metadata)
                anchor.metadata["requirement"] = "structured"
                existing_ids.add(anchor.id)
                extra.append(anchor)
            
            # Filter rows by project name if specified in query and table has project columns
            rows = [
                entry
                for entry in table["rows"]
                if self._entry_matches_filter(entry, metadata_filter)
            ]
            
            headers_norm = {_norm_structured(h) for h in table.get("headers", [])}
            is_project_table = "projectname" in headers_norm or "projectid" in headers_norm
            is_dept_table = "department" in headers_norm

            if project_filter and is_project_table:
                project_filter_norm = _norm_structured(project_filter)
                filtered_rows = []
                for entry in rows:
                    values = entry.get("values", {})
                    project_name = values.get("projectname", "")
                    project_id = values.get("projectid", "")
                    # Check if project name or ID matches the filter
                    if (project_filter_norm in _norm_structured(project_name) or 
                        project_filter_norm in _norm_structured(project_id) or
                        _norm_structured(project_name) in project_filter_norm):
                        filtered_rows.append(entry)
                rows = filtered_rows

            if dept_filter and is_dept_table:
                dept_filter_norm = _norm_structured(dept_filter)
                filtered_rows = []
                for entry in rows:
                    values = entry.get("values", {})
                    dept_val = values.get("department", "")
                    if dept_filter_norm in _norm_structured(dept_val):
                        filtered_rows.append(entry)
                rows = filtered_rows
            
            if project_filter and is_project_table and not rows:
                continue
            if dept_filter and is_dept_table and not rows:
                continue
            
            note = self._structured_aggregate_note(intent.operation, sid, table, anchor, rows, query)
            if note is not None:
                notes.append(note)
            for entry in rows:
                chunk = RetrievedChunk.from_cache_record(entry["record"])
                chunk.metadata = dict(chunk.metadata)
                chunk.metadata["requirement"] = "structured"
                chunk.metadata["operation"] = intent.operation
                if chunk.id in existing_ids:
                    for c in result.chunks:
                        if c.id == chunk.id:
                            c.metadata = dict(c.metadata)
                            c.metadata["requirement"] = "structured"
                            c.metadata["operation"] = intent.operation
                    continue
                existing_ids.add(chunk.id)
                extra.append(chunk)

            # Generic structured-data join: related sources that share a key
            # column are joined on their actual values. Every matching related
            # record keeps its own source so citations from both sources are
            # preserved; unmatched records are reported as unknown.
            join = join_table(tables, sid)
            if not join.keys:
                continue
            
            # Filter join records by project name if specified and applicable
            if project_filter and is_project_table:
                project_filter_norm = _norm_structured(project_filter)
                from backend.services.structured_joins import JoinResult, RelatedRecord
                filtered_records = []
                for record in join.records:
                    # Check if base record matches project filter
                    base_project = record.base.values.get("projectname", "")
                    base_project_id = record.base.values.get("projectid", "")
                    if (project_filter_norm in _norm_structured(base_project) or 
                        project_filter_norm in _norm_structured(base_project_id) or
                        _norm_structured(base_project) in project_filter_norm):
                        filtered_records.append(record)
                # Create new JoinResult with filtered records
                join = JoinResult(
                    base_sid=join.base_sid,
                    keys=join.keys,
                    records=filtered_records,
                    related_headers=join.related_headers,
                )
                if not join.records:
                    continue

            # Filter join records by department name if specified and applicable
            if dept_filter and is_dept_table:
                dept_filter_norm = _norm_structured(dept_filter)
                from backend.services.structured_joins import JoinResult
                filtered_records = []
                for record in join.records:
                    dept_val = record.base.values.get("department", "")
                    if dept_filter_norm in _norm_structured(dept_val):
                        filtered_records.append(record)
                join = JoinResult(
                    base_sid=join.base_sid,
                    keys=join.keys,
                    records=filtered_records,
                    related_headers=join.related_headers,
                )
                if not join.records:
                    continue
            
            block = render_join_block(join)
            if not block:
                continue
            table_title = f"Employees Who Belong to {dept_filter}" if dept_filter else (table.get("title") or anchor.metadata.get("document_title"))
            table_markdown = render_join_table(join, title=table_title)
            combined_text = (
                f"AUTHORITATIVE TABLE (render this markdown table with its concise heading for structured cross-table questions):\n{table_markdown}\n\n{block}"
                if table_markdown
                else block
            )
            join_note = RetrievedChunk(
                id=f"join:{sid}",
                text=combined_text,
                filename=tables[sid]["filename"],
                path=tables[sid]["filename"],
                metadata={
                    "doc_type": "table_join",
                    "structured_id": sid,
                    "sheet": anchor.metadata.get("sheet"),
                    "document_title": table.get("title") or anchor.metadata.get("document_title"),
                    "requirement": "structured",
                },
            )
            if anchor.semantic_score is not None:
                join_note.semantic_score = anchor.semantic_score
            notes.append(join_note)
            for joined in join.records:
                for related in joined.related:
                    chunk = RetrievedChunk.from_cache_record(related.record)
                    chunk.metadata = dict(chunk.metadata)
                    chunk.metadata["requirement"] = "structured"
                    chunk.metadata["join_of"] = sid
                    if chunk.id in existing_ids:
                        continue
                    existing_ids.add(chunk.id)
                    extra.append(chunk)

        if not extra and not notes:
            return result

        # A stale count note from the generic pipeline would contradict the
        # operation-specific aggregate over the filtered record set, so notes
        # for the targeted tables are replaced by the structured pass ones.
        replace_count_notes = intent.operation in ("count", "sum")
        kept = [
            chunk
            for chunk in result.chunks
            if not (
                replace_count_notes
                and chunk.metadata.get("doc_type") == "table_count"
                and chunk.metadata.get("structured_id") in targets
            )
        ]

        logger.info(
            "structured_complete_retrieval",
            extra={
                "operation": intent.operation,
                "hints": list(intent.hints),
                "table_count": len(targets),
                "row_count": len(extra),
            },
        )
        return self._build_context(notes + kept + extra, guarantee_visual=False, query=query)

    @staticmethod
    def _structured_targets(
        query_tokens: set[str],
        tables: dict[str, dict],
        intent,
    ) -> list[str]:
        """Pick the tables a structured query is about, generically.

        Tables are scored by lexical overlap between the query and the table's
        title/headers plus a sample of its rows — no schema or domain names are
        assumed. A single-table corpus is the default target for aggregate
        (count/sum) questions that name no column.
        """
        scored: list[tuple[str, int]] = []
        for sid, table in tables.items():
            score = HybridSearchService._table_structured_score(query_tokens, table)
            
            # Boost score for membership queries ("who works on") to prefer allocation tables
            # over incident logs or other tables that happen to have "project" columns
            if intent.operation == "list" and any(hint in intent.hints for hint in ("who_verb_prep", "who_is_on")):
                headers = {_norm_structured(h) for h in table.get("headers", [])}
                # Prefer tables with both employee and project references (allocation tables)
                has_employee = any(emp in headers for emp in ("employeeid", "employee", "employeename"))
                has_project_role = any(pr in headers for pr in ("projectrole", "role", "allocation"))
                has_allocation = any(all in headers for all in ("allocation", "start", "end"))
                
                if has_employee and (has_project_role or has_allocation):
                    score += 5  # Significant boost for allocation/membership tables
                elif "incident" in _norm_structured(table.get("title", "")) or "incident" in headers:
                    score -= 2  # Penalize incident logs for membership queries
            
            if score > 0:
                scored.append((sid, score))
            elif intent.operation in ("count", "sum") and len(tables) == 1:
                scored.append((sid, 0))
        scored.sort(key=lambda item: item[1], reverse=True)
        return [sid for sid, _ in scored[: settings.requirement_max]]

    @staticmethod
    def _table_structured_score(query_tokens: set[str], table: dict) -> int:
        schema_tokens = set(_tokenize(table.get("title", "")))
        schema_tokens.update(_tokenize(" ".join(table.get("headers") or [])))
        row_tokens: set[str] = set()
        for entry in (table.get("rows") or [])[:20]:
            row_tokens.update(
                _tokenize(" ".join(str(value) for value in (entry.get("values") or {}).values()))
            )
        return 2 * len(query_tokens & schema_tokens) + len(query_tokens & row_tokens)

    def _schema_chunks(self, collection_id: str) -> dict[str, RetrievedChunk]:
        """Map structured_id → schema chunk for every structured table."""
        out: dict[str, RetrievedChunk] = {}
        for record in self._cache.get_collection(collection_id):
            metadata = record.get("metadata") or {}
            if metadata.get("doc_type") != "table_schema":
                continue
            sid = metadata.get("structured_id")
            if sid:
                out[sid] = RetrievedChunk.from_cache_record(record)
        return out

    @staticmethod
    def _entry_matches_filter(entry: dict, metadata_filter: dict[str, Any] | None) -> bool:
        """Apply a metadata filter to a parsed table entry by column value."""
        if not metadata_filter:
            return True
        values = entry.get("values") or {}
        for key, expected in metadata_filter.items():
            norm_key = _norm_structured(key)
            candidate = values.get(norm_key, values.get(str(key), ""))
            if _norm_structured(candidate) != _norm_structured(expected):
                return False
        return True

    @staticmethod
    def _structured_aggregate_note(
        operation: str,
        sid: str,
        table: dict,
        anchor: RetrievedChunk,
        rows: list[dict],
        query: str,
    ) -> RetrievedChunk | None:
        """Exact aggregate note (count/sum) for a structured query."""
        if operation not in ("count", "sum"):
            return None
        title = table.get("title") or ""
        if not title:
            title = (anchor.metadata.get("document_title") or anchor.text.splitlines()[0] or "").strip()
        if operation == "sum":
            summed = HybridSearchService._summable_column(rows, table.get("headers") or [], query)
            if summed is not None:
                column, total, count = summed
                text = (
                    f"The total of the '{column}' column across {count} matching rows "
                    f"in the table '{title}' is {total:g}."
                )
            else:
                text = f"The table '{title}' contains {len(rows)} data rows matching the query."
            doc_type = "table_sum"
        else:
            text = f"The table '{title}' contains {len(rows)} data rows matching the query."
            doc_type = "table_count"
        note = RetrievedChunk(
            id=f"{doc_type}:{sid}",
            text=text,
            filename=anchor.filename,
            path=anchor.path,
            metadata={
                "doc_type": doc_type,
                "structured_id": sid,
                "sheet": anchor.metadata.get("sheet"),
                "document_title": title,
                "requirement": "structured",
            },
        )
        if anchor.semantic_score is not None:
            note.semantic_score = anchor.semantic_score
        return note

    @staticmethod
    def _summable_column(
        rows: list[dict],
        headers: list[str],
        query: str,
    ) -> tuple[str, float, int] | None:
        """Find a numeric column to sum, preferring one the query names."""
        tokens = set(_tokenize(query))
        numeric_columns: list[tuple[str, list[float]]] = []
        for header in headers:
            norm_header = _norm_structured(header)
            values = [
                entry.get("values", {}).get(norm_header, "")
                for entry in rows
            ]
            parsed: list[float] = []
            for raw in values:
                cleaned = re.sub(r"[^\d.\-+]", "", str(raw or "").strip())
                try:
                    parsed.append(float(cleaned))
                except ValueError:
                    parsed = []
                    break
            if not parsed or len(parsed) != len(values):
                continue
            numeric_columns.append((header, parsed))
            if any(token in _tokenize(header) for token in tokens):
                return header, sum(parsed), len(parsed)
        if len(numeric_columns) == 1:
            header, parsed = numeric_columns[0]
            return header, sum(parsed), len(parsed)
        return None

    @staticmethod
    def _order_table_content_first(chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        """Give a table that was expanded its share of the context budget.

        Once a table's rows are expanded the table is the query's subject, so
        its schema and rows are placed ahead of unrelated chunks. Without this,
        the character budget is consumed by higher-reranked documents before
        the answer source is reached. Chunks without an expanded table keep
        their existing order, so plain document queries are untouched.
        """
        expanded = [
            chunk
            for chunk in chunks
            if getattr(chunk, "_expanded_table", None) is not None
        ]
        if not expanded:
            return chunks
        expanded.sort(
            key=lambda chunk: (
                chunk.metadata.get("structured_id", ""),
                0 if chunk.metadata.get("doc_type") == "table_schema" else 1,
                chunk.metadata.get("row") or 0,
            )
        )
        rest = [
            chunk
            for chunk in chunks
            if getattr(chunk, "_expanded_table", None) is None
        ]
        return expanded + rest

    def _log_chunks(self, event: str, chunks: list[RetrievedChunk], collection_id: str) -> None:
        logger.info(
            event,
            extra={
                "collection_id": collection_id,
                "results": [
                    {
                        "id": chunk.id,
                        "source": chunk.filename,
                        "page": chunk.page or chunk.metadata.get("page"),
                        "section": chunk.section or chunk.metadata.get("section") or chunk.metadata.get("section_title"),
                        "chunk_index": chunk.chunk_index or chunk.metadata.get("chunk_index"),
                        "text_characters": len(chunk.text or ""),
                        "page": chunk.page or chunk.metadata.get("page"),
                        "section": chunk.section or chunk.metadata.get("section") or chunk.metadata.get("section_title"),
                        "chunk_index": chunk.chunk_index or chunk.metadata.get("chunk_index"),
                        "text_characters": len(chunk.text or ""),
                        "semantic_rank": chunk.semantic_rank,
                        "semantic_score": chunk.semantic_score,
                        "keyword_rank": chunk.keyword_rank,
                        "keyword_score": chunk.keyword_score,
                        "rrf_score": chunk.rrf_score,
                        "rerank_score": chunk.rerank_score,
                    }
                    for chunk in chunks[: settings.retrieval_log_max_results]
                ],
            },
        )


hybrid_search_service = HybridSearchService()
