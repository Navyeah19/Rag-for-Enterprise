"""Shared models for retrieval, ranking, context construction, and citations."""

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

_VISUAL_ORIGINS = ("vision", "ocr_and_vision", "ocr", "embedded_image_metadata")


def _source_basename(filename: str) -> str:
    return re.split(r"[/\\]", filename or "Unknown")[-1]


def _is_visual_metadata(metadata: dict[str, Any]) -> bool:
    source_type = metadata.get("source_type") or metadata.get("content_type")
    if source_type == "image":
        return True
    return metadata.get("text_origin") in _VISUAL_ORIGINS


def evidence_text_for_context(chunk: "RetrievedChunk") -> str:
    """Return the chunk text, labeled distinctly when it is visual evidence."""
    text = getattr(chunk, "text", "") or ""
    if not _is_visual_metadata(dict(getattr(chunk, "metadata", None) or {})):
        return text
    return f"[Visual Evidence from {_source_basename(getattr(chunk, 'filename', 'Unknown'))}]\n{text}"


def citation_page_number(chunk: "RetrievedChunk") -> int | None:
    """1-based human page number for a chunk, if known.

    The extraction pipeline stores the 1-based ``page`` on the chunk; when only
    a 0-based ``metadata["page"]`` survives, it is converted the same way the
    legacy citation builder did.
    """
    if isinstance(getattr(chunk, "page", None), int):
        return chunk.page
    page = (getattr(chunk, "metadata", None) or {}).get("page")
    return page + 1 if isinstance(page, int) else None


def citation_location(chunk: "RetrievedChunk") -> str | None:
    """Human-readable source location for a chunk (page/sheet/row/slide).

    Prefers a page number, then the structured-table sheet+row, then slide, and
    finally a generic visual-evidence label. Always derived from generic
    metadata — no filenames are referenced.
    """
    page = citation_page_number(chunk)
    if page is not None:
        return f"Page {page}"
    metadata = getattr(chunk, "metadata", None) or {}
    sheet = metadata.get("sheet")
    row = metadata.get("row")
    if sheet and row:
        return f"Sheet {sheet}, row {row}"
    if sheet:
        return f"Sheet {sheet}"
    if row:
        return f"Row {row}"
    if metadata.get("slide"):
        return f"Slide {metadata['slide']}"
    source_type = metadata.get("source_type") or metadata.get("content_type")
    if source_type == "image" or metadata.get("text_origin") in _VISUAL_ORIGINS:
        return "Visual Evidence"
    return None


def detail_from_chunk(chunk: "RetrievedChunk") -> dict[str, Any]:
    """Build a citation detail that preserves every piece of source metadata.

    Single point that maps a retrieved chunk to its citation detail so every
    downstream stage (evidence filtering, context construction, citation
    creation) sees the same structured fields: source file, source type, page,
    sheet, row, slide, chunk id, retrieved text, text origin, and the full
    metadata dict.
    """
    metadata = dict(getattr(chunk, "metadata", None) or {})
    filename = getattr(chunk, "filename", "Unknown")
    document_name = re.split(r"[/\\]", filename)[-1]
    source_type = metadata.get("source_type") or metadata.get("content_type")
    text_origin = metadata.get("text_origin")
    is_visual = source_type == "image" or text_origin in _VISUAL_ORIGINS
    return {
        "documentName": document_name,
        "filename": filename,
        "path": getattr(chunk, "path", filename),
        "source_file": filename,
        "source_type": source_type,
        "page": getattr(chunk, "page", None),
        "pageNumber": citation_page_number(chunk),
        "page_index": getattr(chunk, "page_index", None),
        "location": citation_location(chunk),
        "section": getattr(chunk, "section", None),
        "preview": getattr(chunk, "preview", None),
        "bbox": getattr(chunk, "bbox", None),
        "chunk_id": getattr(chunk, "chunk_id", None),
        "chunk_index": getattr(chunk, "chunk_index", None),
        "document_title": getattr(chunk, "document_title", None) or metadata.get("document_title"),
        "sheet_name": metadata.get("sheet"),
        "row_number": metadata.get("row"),
        "slide_number": metadata.get("slide"),
        "chunk_text": getattr(chunk, "text", ""),
        "semantic_score": getattr(chunk, "semantic_score", None),
        "keyword_score": getattr(chunk, "keyword_score", None),
        "rrf_score": getattr(chunk, "rrf_score", None),
        "rerank_score": getattr(chunk, "rerank_score", None),
        "similarity_score": None,
        "sourceType": source_type,
        "textOrigin": text_origin,
        "text_origin": text_origin,
        "evidenceType": "visual" if is_visual else "text",
        "highlight_rows": metadata.get("highlight_rows") or [],
        "highlight_cells": metadata.get("highlight_cells") or [],
        "highlight_spans": metadata.get("highlight_spans") or [],
        "highlight_regions": metadata.get("highlight_regions") or [],
        "evidence_map": metadata.get("evidence_map") or [],
        "metadata": metadata,
    }


def conflict_participant(chunk: "RetrievedChunk") -> dict[str, Any]:
    """One side of a conflict, built from an existing retrieved chunk.

    Reuses ``detail_from_chunk`` so every participant carries the exact same
    source identity, location, and citation metadata as the rest of the
    pipeline. Nothing is merged, preferred, or invented.
    """
    detail = detail_from_chunk(chunk)
    return {
        "source": detail["documentName"],
        "source_file": detail["source_file"],
        "source_type": detail["source_type"],
        "location": detail["location"],
        "page_number": detail["pageNumber"],
        "sheet_name": detail["sheet_name"],
        "row_number": detail["row_number"],
        "slide_number": detail["slide_number"],
        "chunk_id": detail["chunk_id"],
        "evidence": detail["chunk_text"],
        "text_origin": detail["text_origin"],
        "bbox": detail.get("bbox"),
        "metadata": detail["metadata"],
        "citation": detail,
    }


def _evidence_context_block(chunk: "RetrievedChunk", number: int) -> str:
    """Render one evidence item with its location and chunk metadata.

    Only metadata that actually exists on the chunk is emitted — missing
    locations or origins are never fabricated.
    """
    metadata = dict(getattr(chunk, "metadata", None) or {})
    is_visual = _is_visual_metadata(metadata)
    lines = [f"  EVIDENCE {number}"]
    requirement = metadata.get("requirement")
    if requirement:
        lines.append(f"    requirement: {requirement}")
    location = citation_location(chunk)
    if location:
        lines.append(f"    location: {location}")
    page = citation_page_number(chunk)
    if page is not None:
        lines.append(f"    page_number: {page}")
    sheet = metadata.get("sheet")
    if sheet:
        lines.append(f"    sheet_name: {sheet}")
    row = metadata.get("row")
    if row:
        lines.append(f"    row_number: {row}")
    slide = metadata.get("slide")
    if slide:
        lines.append(f"    slide_number: {slide}")
    chunk_id = getattr(chunk, "chunk_id", None)
    if chunk_id is not None:
        lines.append(f"    chunk_id: {chunk_id}")
    text_origin = metadata.get("text_origin")
    if text_origin:
        lines.append(f"    text_origin: {text_origin}")
    bbox = metadata.get("bbox")
    if is_visual and bbox is not None:
        lines.append(f"    bbox: {bbox}")
    text = evidence_text_for_context(chunk)
    lines.append("    evidence:")
    lines.extend(f"      {line}" for line in text.splitlines())
    return "\n".join(lines)


def build_source_aware_context(chunks: list["RetrievedChunk"]) -> str:
    """Render a source-aware generation context.

    Evidence is grouped under its document (``SOURCE``); every evidence item
    keeps its own location, page/sheet/row/slide, chunk id, requirement tag,
    and text-origin. Visual evidence is labeled distinctly so the generator can
    separate OCR-derived text, vision-understanding, and ordinary document
    text. Nothing is invented — fields appear only when the chunk carries them.
    """
    groups: dict[str, list["RetrievedChunk"]] = {}
    order: list[str] = []
    for chunk in chunks:
        source = getattr(chunk, "filename", None) or "Unknown"
        if source not in groups:
            groups[source] = []
            order.append(source)
        groups[source].append(chunk)

    blocks: list[str] = []
    for source in order:
        items = groups[source]
        metadata = dict(items[0].metadata or {})
        source_type = metadata.get("source_type") or metadata.get("content_type")
        header = [f"SOURCE: {_source_basename(source)}"]
        header.append(f"  source_file: {source}")
        if source_type:
            header.append(f"  source_type: {source_type}")
        header.extend(
            _evidence_context_block(chunk, index)
            for index, chunk in enumerate(items, start=1)
        )
        blocks.append("\n".join(header))
    return "\n\n".join(blocks)


@dataclass
class RetrievedChunk:
    id: str
    text: str
    filename: str
    path: str
    metadata: dict[str, Any] = field(default_factory=dict)
    semantic_rank: int | None = None
    semantic_score: float | None = None
    keyword_rank: int | None = None
    keyword_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None
    # ── Evidence metadata (populated by the PyMuPDF extraction pipeline) ──
    page: int | None = None
    page_index: int | None = None
    chunk_id: int | None = None
    chunk_index: int | None = None
    section: str | None = None
    preview: str | None = None
    bbox: list[float] | None = None
    document_title: str | None = None

    @classmethod
    def _evidence_from_chunk(cls, chunk: dict[str, Any]) -> dict[str, Any]:
        """Pull evidence fields from a chunk dict (top-level or nested metadata)."""
        metadata = dict(chunk.get("metadata", {}))
        return {
            "page": chunk.get("page") or metadata.get("page"),
            "page_index": chunk.get("page_index") or metadata.get("page_index"),
            "chunk_id": chunk.get("chunk_id") or metadata.get("chunk_id"),
            "chunk_index": chunk.get("chunk_index") or metadata.get("chunk_index"),
            "section": chunk.get("section") or metadata.get("section"),
            "preview": chunk.get("preview") or metadata.get("preview"),
            "bbox": chunk.get("bbox") or metadata.get("bbox"),
            "document_title": chunk.get("document_title") or metadata.get("document_title"),
        }

    @classmethod
    def from_chunk(cls, chunk: dict[str, Any]) -> "RetrievedChunk":
        evidence = cls._evidence_from_chunk(chunk)
        return cls(
            id=str(chunk["id"]),
            text=chunk["text"],
            filename=chunk.get("filename", "Unknown"),
            path=chunk.get("path", chunk.get("filename", "Unknown")),
            metadata=dict(chunk.get("metadata", {})),
            **evidence,
        )

    def to_cache_record(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "filename": self.filename,
            "path": self.path,
            "metadata": self.metadata,
            "page": self.page,
            "page_index": self.page_index,
            "chunk_id": self.chunk_id,
            "chunk_index": self.chunk_index,
            "section": self.section,
            "preview": self.preview,
            "bbox": self.bbox,
            "document_title": self.document_title,
        }

    @classmethod
    def from_cache_record(cls, record: dict[str, Any]) -> "RetrievedChunk":
        return cls(
            id=str(record["id"]),
            text=record["text"],
            filename=record.get("filename", "Unknown"),
            path=record.get("path", record.get("filename", "Unknown")),
            metadata=dict(record.get("metadata", {})),
            page=record.get("page"),
            page_index=record.get("page_index"),
            chunk_id=record.get("chunk_id"),
            chunk_index=record.get("chunk_index"),
            section=record.get("section"),
            preview=record.get("preview"),
            bbox=record.get("bbox"),
            document_title=record.get("document_title"),
        )


@dataclass
class RetrievalResult:
    chunks: list[RetrievedChunk]
    context: str
    citations: list[str]
    citation_details: list[dict[str, Any]]


# ── Conflict representation (Sprint 6.4) ────────────────────────────────────

CONFLICT_UNRESOLVED = "unresolved"
CONFLICT_RESOLVED = "resolved"


def make_conflict_id(*parts: str) -> str:
    """Deterministic generic identifier for a conflict.

    Derived only from the evidence that participates, so the same pair always
    yields the same id. No filenames, entities, or relationships are hardcoded.
    """
    joined = "\x1f".join(part or "" for part in parts)
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:16]


@dataclass
class EvidenceConflict:
    """Generic representation of conflicting evidence between sources.

    Every participant is an independent ``conflict_participant`` dict carrying
    its own source identity, location, retrieved text, metadata, and citation
    detail, so conflicting evidence is never merged into one synthetic
    statement and each side stays traceable to its own source.
    """

    conflict_id: str
    topic: str
    statements: list[dict[str, Any]]
    resolution_status: str = CONFLICT_UNRESOLVED
    preferred_source: str | None = None
    reason: str | None = None

    @classmethod
    def from_chunks(
        cls,
        topic: str,
        chunks: list["RetrievedChunk"],
        conflict_id: str | None = None,
        resolution_status: str = CONFLICT_UNRESOLVED,
    ) -> "EvidenceConflict":
        statements = [conflict_participant(chunk) for chunk in chunks]
        sources = [statement["source_file"] for statement in statements]
        return cls(
            conflict_id=conflict_id or make_conflict_id(*sources, topic),
            topic=topic,
            statements=statements,
            resolution_status=resolution_status,
        )


# ── Conflict vs missing detection (Sprint 6.4-B2) ───────────────────────────

_CONFLICT_TOPIC_THRESHOLD = 0.15
_CONFLICT_AGREEMENT_THRESHOLD = 0.85

_CONFLICT_STOPWORDS = frozenset(
    {
        "the", "a", "an", "and", "or", "but", "for", "of", "on", "in", "to",
        "with", "is", "are", "was", "were", "be", "been", "being", "it", "its",
        "this", "that", "these", "those", "as", "at", "by", "from", "has",
        "have", "had", "does", "do", "did", "per", "via", "upon",
    }
)

_NEGATIVE_POLARITY = frozenset(
    {
        "not", "no", "never", "cannot", "can't", "doesn't", "isn't", "aren't",
        "won't", "didn't", "wasn't", "doesn", "isn", "aren", "won", "didn",
        "prohibited", "prohibits", "forbidden", "forbids", "bans", "denies",
        "rejects", "disallows", "excluded", "without", "unavailable",
    }
)

_POSITIVE_POLARITY = frozenset(
    {
        "grants", "allows", "permits", "requires", "mandates", "entitled",
        "available", "approved", "ensures", "authorises", "authorizes",
    }
)

_NUMBER_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]+%?)", re.IGNORECASE)


def _content_terms(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {token for token in tokens if token not in _CONFLICT_STOPWORDS and len(token) > 1}


def _polarity(text: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    if any(token in _NEGATIVE_POLARITY for token in tokens):
        return "negative"
    if any(token in _POSITIVE_POLARITY for token in tokens):
        return "positive"
    return "neutral"


def _numeric_values(text: str) -> dict[str, set]:
    values: dict[str, set] = {}
    for value, unit in _NUMBER_UNIT_RE.findall(text or ""):
        unit = (unit.lower().rstrip("%") or "%")
        values.setdefault(unit, set()).add(float(value) if "." in value else int(value))
    return values


def _incompatible(text_a: str, text_b: str, shared: set[str]) -> bool:
    """Cheap, generic incompatibility signals between two statements.

    Only two signals are used so the detector stays deterministic and cheap
    (set operations — not a semantic engine):
      * opposite polarity on the shared topic (one positive, one negative), or
      * disagreement on a numeric value for a shared unit.
    Merely discussing the same topic, differing wording, complementary
    information, metadata, or scores are never signals.
    """
    polarity = {_polarity(text_a), _polarity(text_b)}
    if polarity == {"positive", "negative"}:
        return True
    values_a = _numeric_values(text_a)
    values_b = _numeric_values(text_b)
    for unit in set(values_a) & set(values_b):
        if values_a[unit] != values_b[unit]:
            return True
    return False


def detect_conflicts(chunks: list["RetrievedChunk"]) -> list[EvidenceConflict]:
    """Detect genuine cross-source conflicts in already-retrieved evidence.

    Operates only on the final retrieved chunks (never re-runs retrieval) and
    compares evidence from *different* sources. A conflict requires a shared
    topic *and* an incompatibility signal; near-identical statements are
    treated as agreement. No single source can produce a conflict, and nothing
    is ever preferred here (authority resolution belongs to a later step).
    """
    conflicts: list[EvidenceConflict] = []
    seen_pairs: set[tuple[str, str]] = set()
    for index in range(len(chunks)):
        for other in range(index + 1, len(chunks)):
            a, b = chunks[index], chunks[other]
            filename_a = getattr(a, "filename", None) or ""
            filename_b = getattr(b, "filename", None) or ""
            if not filename_a or filename_a == filename_b:
                continue
            terms_a = _content_terms(getattr(a, "text", "") or "")
            terms_b = _content_terms(getattr(b, "text", "") or "")
            shared = terms_a & terms_b
            if len(shared) < 2:
                continue
            jaccard = len(shared) / (len(terms_a | terms_b) or 1)
            if jaccard < _CONFLICT_TOPIC_THRESHOLD or jaccard >= _CONFLICT_AGREEMENT_THRESHOLD:
                continue
            if not _incompatible(a.text, b.text, shared):
                continue
            pair = tuple(sorted([filename_a, filename_b]))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            topic = " ".join(sorted(shared))[:80]
            conflicts.append(EvidenceConflict.from_chunks(topic, [a, b]))
    return conflicts


def evidence_situation(
    chunks: list["RetrievedChunk"],
    conflicts: list[EvidenceConflict] | None = None,
) -> str:
    """Generic classification of retrieved evidence.

    ``missing`` — no supporting evidence was retrieved.
    ``conflict`` — retrieved sources contain genuinely incompatible evidence.
    ``compatible`` — retrieved evidence exists and is not conflicting.
    """
    if not chunks:
        return "missing"
    detected = detect_conflicts(chunks) if conflicts is None else conflicts
    return "conflict" if detected else "compatible"
