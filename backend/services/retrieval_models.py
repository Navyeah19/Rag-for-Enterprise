"""Shared models for retrieval, ranking, context construction, and citations."""

import hashlib
import re
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

_VISUAL_ORIGINS = ("vision", "ocr_and_vision", "ocr", "embedded_image_metadata")

# Upper bound on the row numbers a citation label spells out. A roster that
# spans more records still cites every row internally; the label shortens.
_MAX_CITED_ROWS = 12

# Markers that make a rendered record set authoritative for the answer. Both
# begin with the same token so extraction stays a single pattern, and the
# wording tells the generator how much of the table to reproduce: a record-set
# question is answered by the table itself, a single-record lookup is answered
# by the fields it asked for.
CROSS_TABLE_RECORD_SET_MARKER = (
    "AUTHORITATIVE TABLE (render this markdown table with its concise heading "
    "for structured cross-table questions)"
)
SINGLE_RECORD_JOIN_MARKER = (
    "AUTHORITATIVE TABLE (joined evidence for one record: answer the asked field "
    "directly and take each value from the labelled lines below, naming the source "
    "that states it; do not reproduce every joined column)"
)

# The record engine labels the record set it built from every matching row with
# one of these markers, so a result carrying one was produced by that engine
# rather than assembled from ranked documents.
AUTHORITATIVE_TABLE_MARKERS = (CROSS_TABLE_RECORD_SET_MARKER, SINGLE_RECORD_JOIN_MARKER)

# Doc types the record engine writes for the tables it parses, the rows it
# selects, the aggregates it derives, and the empty result it reports when a
# predicate matched no record — as opposed to documents that reached the result
# through lexical or semantic similarity.
RECORD_ENGINE_DOC_TYPES = frozenset(
    {
        "table_row",
        "table_join",
        "table_count",
        "table_sum",
        "table_schema",
        "table_filter_no_match",
    }
)

# Metadata key the record engine writes the predicates it actually executed to.
# Each entry records the column, the operator and value the question stated, the
# table it ran against, and the row numbers that survived it, so a later stage
# can check the answer against the execution instead of re-deriving the filter.
APPLIED_PREDICATES_KEY = "applied_predicates"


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
    """Human-readable source location for a chunk (page/sheet/row/slide/lines).

    Prefers a page number, then structured-table sheet/row, slide, explicit
    source-code line range, and finally a generic visual-evidence label. Always
    derived from metadata — no filenames or line numbers are invented.
    """
    page = citation_page_number(chunk)
    if page is not None:
        return f"Page {page}"
    metadata = getattr(chunk, "metadata", None) or {}
    sheet = metadata.get("sheet")
    row = metadata.get("row")
    rows = metadata.get("row_numbers") or []
    if sheet and row:
        return f"Sheet {sheet}, row {row}"
    if sheet and len(rows) == 1:
        return f"Sheet {sheet}, row {rows[0]}"
    if sheet and rows:
        shown = ", ".join(str(value) for value in rows[:_MAX_CITED_ROWS])
        if len(rows) > _MAX_CITED_ROWS:
            shown += f", … ({len(rows)} rows)"
        return f"Sheet {sheet}, rows {shown}"
    if sheet:
        return f"Sheet {sheet}"
    if row:
        return f"Row {row}"
    if len(rows) == 1:
        return f"Row {rows[0]}"
    if rows:
        return "Rows " + ", ".join(str(value) for value in rows[:_MAX_CITED_ROWS])
    if metadata.get("slide"):
        return f"Slide {metadata['slide']}"
    line_start = metadata.get("line_start")
    line_end = metadata.get("line_end")
    if isinstance(line_start, int) and isinstance(line_end, int):
        return f"Lines {line_start}-{line_end}"
    if isinstance(line_start, int):
        return f"Line {line_start}"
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
        "row_numbers": metadata.get("row_numbers") or [],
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
        "applied_predicates": list(metadata.get(APPLIED_PREDICATES_KEY) or []),
        "highlight_rows": metadata.get("highlight_rows") or [],
        "highlight_cells": metadata.get("highlight_cells") or [],
        "highlight_spans": metadata.get("highlight_spans") or [],
        "highlight_regions": metadata.get("highlight_regions") or [],
        "evidence_map": metadata.get("evidence_map") or [],
        "metadata": metadata,
    }


def is_record_engine_chunk(chunk: "RetrievedChunk") -> bool:
    """Whether this chunk was produced by the record engine rather than retrieved."""
    metadata = getattr(chunk, "metadata", None) or {}
    return (
        metadata.get("requirement") == "structured"
        or metadata.get("doc_type") in RECORD_ENGINE_DOC_TYPES
    )


def authoritative_table_note(chunk: "RetrievedChunk") -> bool:
    """Whether this chunk carries the record engine's own authoritative table.

    The engine writes the marker wherever it renders the set it built — as a join
    note of its own, or inside a roster grounded from the tables — so the label is
    read from the text, which is what makes the result the engine's product rather
    than a ranking of documents.
    """
    text = getattr(chunk, "text", "") or ""
    return any(marker in text for marker in AUTHORITATIVE_TABLE_MARKERS)


def applied_predicates(chunks: list["RetrievedChunk"]) -> list[dict[str, Any]]:
    """Every predicate the record engine reported executing over ``chunks``.

    Entries are merged on the column, operator, value and table they name, with
    their row sets unioned, because one predicate executed over a joined result
    is recorded once per rendering of it. Nothing is inferred here: a chunk that
    recorded no predicate contributes nothing, so an absent predicate stays
    visible as absent rather than being guessed from the question's wording.
    """
    merged: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    order: list[tuple[str, str, str, str]] = []
    for chunk in chunks:
        for entry in (getattr(chunk, "metadata", None) or {}).get(APPLIED_PREDICATES_KEY) or []:
            if not isinstance(entry, dict):
                continue
            key = (
                str(entry.get("column", "")),
                str(entry.get("operator", "=")),
                str(entry.get("value", "")),
                str(entry.get("structured_id", "")),
            )
            if key not in merged:
                merged[key] = {
                    "column": key[0],
                    "operator": key[1],
                    "value": key[2],
                    "structured_id": key[3],
                    "source": _source_basename(entry.get("source", "") or chunk.filename),
                    "row_numbers": [],
                }
                order.append(key)
            rows = merged[key]["row_numbers"]
            for row in entry.get("row_numbers") or []:
                if isinstance(row, int) and row not in rows:
                    rows.append(row)
            if not merged[key]["source"]:
                merged[key]["source"] = _source_basename(chunk.filename)
    for entry in merged.values():
        entry["row_numbers"] = sorted(set(entry["row_numbers"]))
    return [merged[key] for key in order]


def record_row_numbers(chunks: list["RetrievedChunk"]) -> list[int]:
    """Row numbers the record engine's own evidence points at, in one set.

    Only structured evidence is read, so rows a similarity-ranked prose chunk
    happened to mention cannot enlarge the set the answer is held to.
    """
    rows: set[int] = set()
    for chunk in chunks:
        if not (is_record_engine_chunk(chunk) or authoritative_table_note(chunk)):
            continue
        metadata = getattr(chunk, "metadata", None) or {}
        for value in ([metadata.get("row")] if isinstance(metadata.get("row"), int) else []):
            rows.add(value)
        for value in metadata.get("row_numbers") or []:
            if isinstance(value, int):
                rows.add(value)
    return sorted(rows)


def record_rows_by_source(chunks: list["RetrievedChunk"]) -> dict[str, list[int]]:
    """Row numbers the record engine kept, grouped by the source holding them.

    Row 22 of a directory and row 26 of an allocation sheet are different
    records that happen to share a number, so the union of both is not a row set
    any filter produced. A lookup that verifies a related record alongside its
    subject therefore has one row to render and two numbers in the union; the
    per-source grouping is what a displayed table can be compared against.
    """
    by_source: dict[str, list[int]] = {}
    for chunk in chunks:
        if not (is_record_engine_chunk(chunk) or authoritative_table_note(chunk)):
            continue
        metadata = getattr(chunk, "metadata", None) or {}
        source = _source_basename(chunk.filename or "") or str(metadata.get("structured_id") or "")
        rows = by_source.setdefault(source, [])
        candidates = ([metadata.get("row")] if isinstance(metadata.get("row"), int) else []) + [
            value for value in (metadata.get("row_numbers") or []) if isinstance(value, int)
        ]
        for value in candidates:
            if value not in rows:
                rows.append(value)
    return {source: sorted(rows) for source, rows in by_source.items()}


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
    # Evidence selected because it belongs to the source file the question named,
    # rather than because a scorer ranked it. Score floors cannot judge it: the
    # selection is already exact, and flooring it would delete the file the user
    # asked about. Set only by the named-source-file retrieval path.
    exact_source_file_evidence: bool = False


# ── Conflict representation (Sprint 6.4) ────────────────────────────────────

CONFLICT_UNRESOLVED = "unresolved"
CONFLICT_RESOLVED = "resolved"

# How two statements relate, independent of whether a document authority can
# later prefer one source. Only ``genuine`` contradictions are reported as
# conflicts; the other classes describe evidence that should not be counted.
CONFLICT_CLASS_COMPATIBLE = "compatible"
CONFLICT_CLASS_COMPLEMENTARY = "complementary"
CONFLICT_CLASS_GENUINE = "genuine"
CONFLICT_CLASS_UNRESOLVED = "unresolved"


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
    # "cross_source" compares different documents; "same_document" compares
    # separate sections of one document. The concept/attribute pair and the
    # per-section values let the report show exactly what disagrees.
    conflict_kind: str = "cross_source"
    concept: str | None = None
    attribute: str | None = None
    conflicting_values: list[dict[str, Any]] = field(default_factory=list)
    # "genuine" conflicts are contradictions; compatible, complementary and
    # unresolved relationships are recorded but never counted as conflicts.
    conflict_class: str = CONFLICT_CLASS_GENUINE
    disagreement_terms: list[str] = field(default_factory=list)

    @classmethod
    def from_chunks(
        cls,
        topic: str,
        chunks: list["RetrievedChunk"],
        conflict_id: str | None = None,
        resolution_status: str = CONFLICT_UNRESOLVED,
        conflict_kind: str = "cross_source",
        concept: str | None = None,
        attribute: str | None = None,
        conflicting_values: list[dict[str, Any]] | None = None,
        conflict_class: str = CONFLICT_CLASS_GENUINE,
        disagreement_terms: list[str] | None = None,
    ) -> "EvidenceConflict":
        statements = [conflict_participant(chunk) for chunk in chunks]
        sources = [statement["source_file"] for statement in statements]
        return cls(
            conflict_id=conflict_id or make_conflict_id(*sources, topic),
            topic=topic,
            statements=statements,
            resolution_status=resolution_status,
            conflict_kind=conflict_kind,
            concept=concept,
            attribute=attribute,
            conflicting_values=list(conflicting_values or []),
            conflict_class=conflict_class,
            disagreement_terms=list(disagreement_terms or []),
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

_NUMBER_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[- ]?\s*([a-z]+%?)", re.IGNORECASE)

# A number only carries evidentiary meaning when it is attached to a
# measurable unit. "Version 2.1 Effective Date" also looks like
# number-plus-word, and comparing those tokens across document headers
# produced conflicts that were never about policy content.
_MEASUREMENT_UNITS = frozenset(
    {
        "second", "seconds", "minute", "minutes", "hour", "hours",
        "day", "days", "week", "weeks", "month", "months",
        "year", "years", "percent", "percentage",
        "usd", "inr", "eur", "gbp", "dollar", "dollars",
        "rupee", "rupees", "euro", "euros",
    }
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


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
        unit = unit.lower().rstrip("%")
        if unit not in _MEASUREMENT_UNITS:
            continue
        values.setdefault(unit, set()).add(float(value) if "." in value else int(value))
    return values


def _sentences(text: str) -> list[str]:
    return [sentence.strip() for sentence in _SENTENCE_SPLIT_RE.split(text or "") if sentence.strip()]


# Bare "no" is excluded: in tabular policy text it is a column value
# ("Carry Forward: No"), not a negation of the shared subject.
_SCOPED_NEGATORS = frozenset(
    token for token in _NEGATIVE_POLARITY if token not in {"no", "none"}
)
# "except where prohibited", "unless otherwise approved" and similar clauses
# carve out an exception; they do not contradict the main statement.
_EXCEPTION_MARKERS = frozenset({"except", "unless", "where", "provided", "if", "save"})
# A workflow often branches between alternatives ("manager approves or
# rejects", "approve / reject"). The second branch is not a negation of the
# first; it describes the other outcome of the same stage.
_ALTERNATIVE_MARKERS = frozenset({"or", "either", "nor"})
# Stages/parties that make two statements part of one process rather than
# competing claims about the same fact.
_WORKFLOW_MARKERS = frozenset(
    {
        "submits", "submit", "submitted", "reviews", "review", "reviewed",
        "approves", "approve", "approved", "rejects", "reject", "rejected",
        "updates", "update", "updated", "notifies", "notify", "notified",
        "escalates", "escalate", "escalated", "routes", "route", "routed",
        "forwards", "forward", "forwarded", "logs", "log", "logged",
        "requests", "request", "requested", "workflow", "process", "stage",
        "step", "employee", "manager", "reporting", "hr", "system",
    }
)
# Clause boundaries: a negation only governs its own clause, so a later
# stage in the same sentence ("approves or rejects; HR updates ...") cannot
# turn the other source's statement into its opposite.
_CLAUSE_SPLIT_RE = re.compile(r"[;\n|•→↓]+|,(?=\s)")


def _clauses(text: str) -> list[str]:
    return [clause.strip() for clause in _CLAUSE_SPLIT_RE.split(text or "") if clause.strip()]


def _negation_scoped_to(sentence: str, shared: set[str]) -> bool:
    """A negation applies directly to one of the shared subject terms.

    The negation must sit in the same clause as the shared term and must not
    be one branch of an alternative ("approves or rejects"). Otherwise a
    workflow that lists several stages reads as a contradiction.
    """
    for clause in _clauses(sentence):
        tokens = re.findall(r"[a-z0-9']+", clause.lower())
        for index, token in enumerate(tokens):
            if token not in _SCOPED_NEGATORS:
                continue
            if index and tokens[index - 1] in _ALTERNATIVE_MARKERS:
                continue
            if _EXCEPTION_MARKERS & set(tokens[max(0, index - 4):index]):
                continue
            if set(tokens[index + 1:index + 5]) & shared:
                return True
    return False


def _disagreement_detail(text_a: str, text_b: str) -> dict[str, Any] | None:
    """The shared terms, signal and sentences behind a contradiction.

    Two independent signals are used:

    * **Numeric** — two otherwise equivalent sentences each state a single
      different value for a shared measurement unit (20 days vs 15 days).
      A table listing several leave categories is not evidence of a
      contradiction, and neither is a different category's value.
    * **Polarity** — one source negates the shared subject ("without a
      verified rollback plan") while the other affirms it. The negation must
      attach to the shared terms in its own clause, so a limitation note
      ("the source does not specify ...") or a workflow alternative
      ("approves or rejects") is not treated as a contradiction.
    """
    sentences_a = _sentences(text_a) or [text_a]
    sentences_b = _sentences(text_b) or [text_b]
    best: tuple[tuple[int, int], dict[str, Any]] | None = None

    for sentence_a in sentences_a:
        terms_a = _content_terms(sentence_a)
        for sentence_b in sentences_b:
            terms_b = _content_terms(sentence_b)
            shared = terms_a & terms_b
            if len(shared) < 2:
                continue
            union = terms_a | terms_b
            jaccard = len(shared) / (len(union) or 1)

            # A negation must apply to the shared subject itself ("without a
            # verified rollback plan"), not merely appear somewhere in a long
            # sentence, and the other source must affirm that subject.
            negated_a = _negation_scoped_to(sentence_a, shared)
            negated_b = _negation_scoped_to(sentence_b, shared)
            polarity_conflict = False
            if jaccard >= 0.2 and negated_a != negated_b:
                asserting = sentence_b if negated_a else sentence_a
                polarity_conflict = _polarity(asserting) == "positive"
            numeric = 0
            if jaccard >= 0.5:
                # Only otherwise-equivalent sentences can disagree on a
                # value; 24 annual-leave days do not contradict 12 sick-leave
                # days, and a table listing many categories is not a
                # contradiction either.
                values_a = _numeric_values(sentence_a)
                values_b = _numeric_values(sentence_b)
                for unit in set(values_a) & set(values_b):
                    if len(values_a[unit]) == 1 and len(values_b[unit]) == 1:
                        if values_a[unit] != values_b[unit]:
                            numeric += 1
            if not polarity_conflict and not numeric:
                continue
            signal = "numeric" if numeric else "polarity"
            score = (numeric, len(shared))
            detail = {
                "shared": sorted(shared),
                "signal": signal,
                "statements": [sentence_a, sentence_b],
            }
            if best is None or score > best[0]:
                best = (score, detail)

    return best[1] if best is not None else None


def _disagreement(text_a: str, text_b: str) -> set[str] | None:
    detail = _disagreement_detail(text_a, text_b)
    return set(detail["shared"]) if detail else None


def _is_workflow_statement(sentence: str) -> bool:
    return bool(_content_terms(sentence) & _WORKFLOW_MARKERS)


def _workflow_stages(sentence: str) -> set[str]:
    return _content_terms(sentence) & _WORKFLOW_MARKERS


def _has_mixed_polarity(sentence: str) -> bool:
    tokens = set(re.findall(r"[a-z0-9']+", (sentence or "").lower()))
    return bool(tokens & _NEGATIVE_POLARITY) and bool(tokens & _POSITIVE_POLARITY)


def classify_cross_source(
    sentence_a: str, sentence_b: str, signal: str | None
) -> str:
    """Classify two statements that share a subject.

    ``numeric`` and direct ``polarity`` disagreements are genuine
    contradictions. A polarity signal between two workflow statements that
    describe different stages is complementary, not contradictory. When both
    statements mix affirming and negating language without a scoped
    contradiction, the relationship is unresolved rather than assumed to be
    a conflict. Everything else is compatible.
    """
    if not signal:
        return CONFLICT_CLASS_COMPATIBLE
    if signal == "numeric":
        return CONFLICT_CLASS_GENUINE
    workflow_pair = _is_workflow_statement(sentence_a) and _is_workflow_statement(
        sentence_b
    )
    if workflow_pair and _workflow_stages(sentence_a) != _workflow_stages(sentence_b):
        return CONFLICT_CLASS_COMPLEMENTARY
    if _has_mixed_polarity(sentence_a) and _has_mixed_polarity(sentence_b):
        return CONFLICT_CLASS_UNRESOLVED
    return CONFLICT_CLASS_GENUINE


def classify_statements(text_a: str, text_b: str) -> str:
    """Relationship between two statements: compatible, complementary,
    genuinely conflicting, or unresolved."""
    detail = _disagreement_detail(text_a, text_b)
    if detail is not None:
        return classify_cross_source(
            detail["statements"][0], detail["statements"][1], detail["signal"]
        )
    if _is_workflow_statement(text_a) and _is_workflow_statement(text_b) and (
        _workflow_stages(text_a) != _workflow_stages(text_b)
    ):
        return CONFLICT_CLASS_COMPLEMENTARY
    if _has_mixed_polarity(text_a) and _has_mixed_polarity(text_b):
        return CONFLICT_CLASS_UNRESOLVED
    return CONFLICT_CLASS_COMPATIBLE


def _incompatible(text_a: str, text_b: str, shared: set[str]) -> bool:
    """Cheap, generic incompatibility signals between two statements.

    Only two signals are used so the detector stays deterministic and cheap
    (set operations — not a semantic engine):
      * opposite polarity on the shared topic (one positive, one negative), or
      * disagreement on a numeric value for a shared unit.
    Merely discussing the same topic, differing wording, complementary
    information, metadata, or scores are never signals.
    """
    return _disagreement(text_a, text_b) is not None


# ── Same-document section comparison ────────────────────────────────────────
#
# Two sections of one document can state different values for the same policy
# concept (for example an entitlement stated in a summary and a tenure table
# later in the same file). Comparing them needs more than a shared topic: the
# statements must be about the *same* concept and attribute, use the same unit,
# and apply to overlapping eligibility and populations. Otherwise "24 annual
# leave days" would appear to contradict "12 sick leave days".

_POLICY_CONCEPT_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "annual_leave",
        "annual leave",
        re.compile(
            r"\bannual\s*/\s*earned\s+leave\b|\bearned\s+leave\b|"
            r"\bannual\s+leave\b|\bpaid\s+time\s+off\b|\bPTO\b|\bvacation\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sick_leave",
        "sick leave",
        re.compile(r"\bsick\s+leave\b|\bsick\s+days?\b|\bsick\b", re.IGNORECASE),
    ),
    (
        "casual_leave",
        "casual leave",
        re.compile(r"\bcasual\s+leave\b|\bcasual\s+days?\b", re.IGNORECASE),
    ),
    (
        "personal_leave",
        "personal leave",
        re.compile(r"\bpersonal\s+(?:leave|days?)\b", re.IGNORECASE),
    ),
    (
        "bereavement_leave",
        "bereavement leave",
        re.compile(r"\bbereavement(?:\s+leave)?\b", re.IGNORECASE),
    ),
    (
        "parental_leave",
        "parental leave",
        re.compile(
            r"\bparental\s+leave\b|\bparental\b|\bmaternity\b|\bpaternity\b",
            re.IGNORECASE,
        ),
    ),
    ("unpaid_leave", "unpaid leave", re.compile(r"\bunpaid\s+leave\b", re.IGNORECASE)),
    (
        "public_holiday",
        "public holiday",
        re.compile(r"\bpublic\s+holidays?\b", re.IGNORECASE),
    ),
    ("sabbatical_leave", "sabbatical leave", re.compile(r"\bsabbatical\b", re.IGNORECASE)),
)

# Ordered by precedence. A sentence that says "a maximum of 5 unused PTO days
# may be carried forward" is a carry-forward limit first and a maximum second,
# so the carry rule runs before the cap rule. Notice and accrual values are
# recognised so they can be excluded from value comparison.
_POLICY_ATTRIBUTE_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "carry",
        "carry-forward limit",
        re.compile(
            r"\bcarry[\s-]?forward\b|\bcarried\s+(?:forward|over|into)\b|"
            r"\brollover\b|\bcarry\b",
            re.IGNORECASE,
        ),
    ),
    (
        "cap",
        "maximum accrual cap",
        re.compile(
            r"\bmaximum\s+(?:accrual\s+)?cap\b|\baccrual\s+cap\b|"
            r"\bmaximum\s+accrual\b|\bmaximum\s+balance\b",
            re.IGNORECASE,
        ),
    ),
    (
        "notice",
        "advance-notice requirement",
        re.compile(
            r"\badvance\s+notice\b|\bnotice\s+(?:period|rules?|requirements?|protocol)\b|"
            r"\brequired\s+advance\b|\bduration\s+of\s+requested\b",
            re.IGNORECASE,
        ),
    ),
    (
        "accrual",
        "accrual rate",
        re.compile(
            r"\baccru(?:e|es|al|als|ing)\b|\bbi-weekly\b|\bpro[-\s]?rata\b",
            re.IGNORECASE,
        ),
    ),
    (
        "entitlement",
        "entitlement",
        re.compile(
            r"\bentitlement\b|\ballocation\b|\ballotted\b|\ballotment\b|"
            r"\bentitled\b|\breceiv(?:e|es)\b|\bgrant(?:s|ed)?\b|"
            r"\b(?:per|each)\s+(?:calendar\s+)?year\b|\bannually\b|"
            r"\bdays?\s+of\s+[a-z /\-]*leave\b|"
            r"\bpaid\s+(?:sick|annual|casual|personal|bereavement|parental)\s+days?\b",
            re.IGNORECASE,
        ),
    ),
)

_ATTRIBUTE_LABELS = {key: label for key, label, _pattern in _POLICY_ATTRIBUTE_RULES}
_COMPARABLE_ATTRIBUTES = frozenset({"entitlement", "carry", "cap"})

# A value only means something with a time unit attached. Filler words are
# allowed between the number and unit ("10 Paid Sick Days", "16 Consecutive
# Weeks") but "0 - 3 Years" never becomes a value: tenure is eligibility, not
# an entitlement.
_POLICY_QUANTITY_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*"
    r"(?:[a-z][a-z\u2019'\-]*\s+){0,4}"
    r"(days?|hours?|weeks?)\b",
    re.IGNORECASE,
)

_SECTION_NUMBER_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)+\.?|\d{1,2}\.)\s+"
)
# A sub-pool ("two days of the annual sick leave pool may be designated")
# allocates part of a category; it is not the category's entitlement.
_SUBPOOL_RE = re.compile(r"\bpool\b", re.IGNORECASE)
_DESIGNATED_RE = re.compile(r"\b(?:designated|sub[-\s]?pool)\b", re.IGNORECASE)
# Guidance about how to assess a change ("when evaluating a hypothetical
# change such as ... compare the current and proposed rule") states no policy
# value. Treating its illustrative numbers as facts invents contradictions.
_ADVISORY_POLICY_RE = re.compile(
    r"\bhypothetical\b|\billustrative\b|\bfor\s+example\b|\be\.g\.\b|"
    r"^\s*(?:when|whenever|if|before|after|once|where)\b[\s\S]*?"
    r"\b(?:compar(?:e|ing)|consider|ensure|review|check|trace|identify|"
    r"evaluate|assess|document|verify|analyse|analyze)\b",
    re.IGNORECASE,
)

_TENURE_RANGE_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)\s*\+?\s*years?\b",
    re.IGNORECASE,
)
_TENURE_PLUS_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*\+\s*years?\b", re.IGNORECASE)
_TENURE_MIN_RE = re.compile(
    r"\b(?:after|at\s+least|more\s+than|over|minimum\s+of)\s+"
    r"(\d+(?:\.\d+)?)\s*years?\b",
    re.IGNORECASE,
)
_TENURE_MAX_RE = re.compile(
    r"\b(?:less\s+than|under|up\s+to)\s+(\d+(?:\.\d+)?)\s*years?\b",
    re.IGNORECASE,
)

_POLICY_POPULATION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("full-time", re.compile(r"\bfull[-\s]?time\b", re.IGNORECASE)),
    ("part-time", re.compile(r"\bpart[-\s]?time\b", re.IGNORECASE)),
    ("primary caregiver", re.compile(r"\bprimary\s+caregiver\b", re.IGNORECASE)),
    ("secondary caregiver", re.compile(r"\bsecondary\s+caregiver\b", re.IGNORECASE)),
)

_POPULATION_GROUP = {
    "full-time": "employment",
    "part-time": "employment",
    "primary caregiver": "caregiver",
    "secondary caregiver": "caregiver",
}


@dataclass
class _PolicyStatement:
    """One comparable policy value with the sentence/row that states it."""

    filename: str
    group_key: str
    chunk: "RetrievedChunk"
    page: int | None
    section: str | None
    sentence: str
    concept: str
    attribute: str
    values: dict[str, set]
    tenure: list[tuple[float, float]] = field(default_factory=list)
    populations: frozenset[str] = frozenset()


def _policy_concepts(text: str) -> list[str]:
    """Concept families named in a statement, in rule order."""
    return [
        key for key, _label, pattern in _POLICY_CONCEPT_RULES if pattern.search(text or "")
    ]


def _policy_concept_label(key: str) -> str:
    return next(
        (label for rule_key, label, _pattern in _POLICY_CONCEPT_RULES if rule_key == key),
        key.replace("_", " "),
    )


_CONFLICT_GENERIC_TERMS = frozenset(
    {"source", "sources", "statement", "statements", "document", "documents",
     "policy", "policies", "different", "value", "values"}
)


def conflict_subject_label(conflict: Any) -> str | None:
    """Short, readable subject for a conflict, derived only from its evidence.

    Same-document conflicts use the policy concept and attribute labels.
    Cross-source conflicts use the terms that actually triggered the
    disagreement, in the order they appear in the first source. The detector's
    sorted keyword ``topic`` is never returned as a display label.
    """
    concept = getattr(conflict, "concept", None)
    if concept:
        attribute = getattr(conflict, "attribute", None)
        parts = [_policy_concept_label(concept)]
        if attribute:
            parts.append(_ATTRIBUTE_LABELS.get(attribute, attribute.replace("_", " ")))
        label = " ".join(part for part in parts if part).strip()
        if label:
            return label

    statements = getattr(conflict, "statements", []) or []
    evidence = str(statements[0].get("evidence") or "") if statements else ""
    terms = set(getattr(conflict, "disagreement_terms", []) or [])
    if not terms and len(statements) >= 2:
        terms = _content_terms(evidence) & _content_terms(
            str(statements[1].get("evidence") or "")
        )
    ordered: list[str] = []
    for token in re.findall(r"[a-z0-9]+", evidence.lower()):
        if token in terms and token not in ordered and token not in _CONFLICT_GENERIC_TERMS:
            ordered.append(token)
        if len(ordered) >= 5:
            break
    if ordered:
        return " ".join(ordered).capitalize()
    return None


def _unit_label(unit: str, value: Any) -> str:
    try:
        return unit if float(value) == 1 else f"{unit}s"
    except (TypeError, ValueError):
        return unit


def _display_sentence(sentence: str, concept: str) -> str:
    """Drop a section-style heading merged in front of the sentence.

    A PDF heading such as "Annual / Earned Leave" often runs straight into the
    next sentence ("... Employees receive 24 days ..."). The heading is kept in
    the document structure but removed from the displayed excerpt so the
    complete sentence reads as a sentence.
    """
    pattern = next(
        (rule for key, _label, rule in _POLICY_CONCEPT_RULES if key == concept),
        None,
    )
    match = pattern.match(sentence) if pattern else None
    if match:
        remainder = sentence[match.end():].strip()
        if remainder[:1].isupper():
            return remainder
    return sentence


def _policy_attribute(text: str) -> str | None:
    for key, _label, pattern in _POLICY_ATTRIBUTE_RULES:
        if pattern.search(text or ""):
            return key
    return None


def _policy_values(text: str) -> dict[str, set]:
    values: dict[str, set] = {}
    for value, unit in _POLICY_QUANTITY_RE.findall(text or ""):
        unit = unit.lower()
        if unit.endswith("s"):
            unit = unit[:-1]
        number = float(value) if "." in value else int(value)
        values.setdefault(unit, set()).add(number)
    # A statement carrying two different numbers in one unit ("2 to 4 days")
    # is a range or a list, not one value; it cannot be compared as a fact.
    return {unit: found for unit, found in values.items() if len(found) == 1}


def _policy_tenure(text: str) -> list[tuple[float, float]]:
    ranges: list[tuple[float, float]] = []
    for low, high in _TENURE_RANGE_RE.findall(text or ""):
        low_value, high_value = float(low), float(high)
        if high_value > low_value:
            ranges.append((low_value, high_value))
    for value in _TENURE_PLUS_RE.findall(text or ""):
        range_floor = float(value)
        if not any(low <= range_floor < high for low, high in ranges):
            ranges.append((range_floor, float("inf")))
    for value in _TENURE_MIN_RE.findall(text or ""):
        range_floor = float(value)
        if not any(low <= range_floor < high for low, high in ranges):
            ranges.append((range_floor, float("inf")))
    for value in _TENURE_MAX_RE.findall(text or ""):
        range_ceiling = float(value)
        if not any(low <= range_ceiling <= high for low, high in ranges):
            ranges.append((0.0, range_ceiling))
    return ranges


def _policy_populations(text: str) -> set[str]:
    return {key for key, pattern in _POLICY_POPULATION_RULES if pattern.search(text or "")}


def _populations_consistent(tags: set[str]) -> bool:
    for group in set(_POPULATION_GROUP.values()):
        members = {tag for tag in tags if _POPULATION_GROUP.get(tag) == group}
        if len(members) > 1:
            return False
    return True


def _populations_compatible(first: set[str], second: set[str]) -> bool:
    if not first or not second:
        return True
    for tag_a in first:
        for tag_b in second:
            group = _POPULATION_GROUP.get(tag_a)
            if group and group == _POPULATION_GROUP.get(tag_b) and tag_a != tag_b:
                return False
    return True


def _tenure_overlap(
    first: list[tuple[float, float]], second: list[tuple[float, float]]
) -> bool:
    return any(
        max(low_a, low_b) < min(high_a, high_b)
        for low_a, high_a in first
        for low_b, high_b in second
    )


def _eligibility_compatible(first: _PolicyStatement, second: _PolicyStatement) -> bool:
    if not _populations_compatible(set(first.populations), set(second.populations)):
        return False
    # A tenure tier only contradicts another statement when their ranges
    # overlap. Two adjacent tiers (0-3 and 3-7 years) are deliberate
    # differentiation, not a contradiction.
    if first.tenure and second.tenure:
        return _tenure_overlap(first.tenure, second.tenure)
    return True


def _conflicting_units(first: _PolicyStatement, second: _PolicyStatement) -> list[str]:
    if first.concept != second.concept or first.attribute != second.attribute:
        return []
    if first.attribute not in _COMPARABLE_ATTRIBUTES:
        return []
    if not _eligibility_compatible(first, second):
        return []
    units: list[str] = []
    for unit in sorted(set(first.values) & set(second.values)):
        # A shared value is agreement. Only disjoint value sets in the same
        # unit (24 days vs 20/25/30 days) are a contradiction.
        if not (first.values[unit] & second.values[unit]):
            units.append(unit)
    return units


def _policy_lines(text: str) -> list[str]:
    """Split normalised page text into prose/table lines.

    PDF extraction collapses a page to one line, so table borders are turned
    back into line breaks and empty adjacent cells ("| |") become their own
    line. Nothing is re-written: row text stays byte-for-byte apart from
    whitespace at the edges.
    """
    prepared = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    prepared = re.sub(r"\|(?=\s*\|)", "|\n|", prepared)
    prepared = re.sub(r"\+[-=+ ]{3,}\+?", "\n", prepared)
    lines: list[str] = []
    for raw in prepared.split("\n"):
        line = re.sub(r"[ \t]+", " ", raw).strip()
        if not line or re.fullmatch(r"[+\-=| ]+", line):
            continue
        lines.append(line)
    return lines


def _table_cells(line: str) -> list[str] | None:
    if line.count("|") < 2:
        return None
    raw = line.strip()
    if raw.startswith("|"):
        raw = raw[1:]
    if raw.endswith("|"):
        raw = raw[:-1]
    cells = [re.sub(r"\s+", " ", cell).strip() for cell in raw.split("|")]
    cells = [cell for cell in cells if cell and not re.fullmatch(r"[+\-= ]+", cell)]
    return cells or None


def _is_table_header(cells: list[str]) -> bool:
    return not any(_policy_values(cell) for cell in cells)


def _locate_statement_chunk(sentence: str, chunks: list["RetrievedChunk"]) -> "RetrievedChunk":
    target = re.sub(r"\s+", " ", (sentence or "").lower()).strip()
    for chunk in chunks:
        haystack = re.sub(r"\s+", " ", (chunk.text or "").lower())
        if target and target in haystack:
            return chunk
    target_terms = _content_terms(sentence)
    best: tuple[int, "RetrievedChunk"] | None = None
    for chunk in chunks:
        overlap = len(target_terms & _content_terms(chunk.text or ""))
        if best is None or overlap > best[0]:
            best = (overlap, chunk)
    return best[1] if best is not None else chunks[0]


def _statement_location(chunk: "RetrievedChunk") -> tuple[int | None, str | None]:
    metadata = getattr(chunk, "metadata", None) or {}
    page = citation_page_number(chunk)
    section = getattr(chunk, "section", None) or metadata.get("section")
    return page, section


def _add_policy_statement(
    statements: list[_PolicyStatement],
    seen: set[tuple[str, str, str]],
    *,
    chunk: "RetrievedChunk",
    group_key: str,
    sentence: str,
    concept: str,
    attribute: str,
    values: dict[str, set],
    tenure: list[tuple[float, float]],
    populations: set[str],
) -> None:
    if attribute not in _COMPARABLE_ATTRIBUTES or not values:
        return
    if not _populations_consistent(populations):
        return
    page, section = _statement_location(chunk)
    key = (
        concept,
        attribute,
        re.sub(r"\s+", " ", sentence.lower()).strip(),
    )
    if key in seen:
        return
    seen.add(key)
    statements.append(
        _PolicyStatement(
            filename=chunk.filename or "",
            group_key=group_key,
            chunk=chunk,
            page=page,
            section=section,
            sentence=sentence,
            concept=concept,
            attribute=attribute,
            values=values,
            tenure=tenure,
            populations=frozenset(populations),
        )
    )


def _policy_statements(
    text: str,
    chunks: list["RetrievedChunk"],
    group_key: str,
) -> list[_PolicyStatement]:
    """Policy value statements in one section group of one document.

    Prose is parsed sentence by sentence; table rows are parsed cell by cell
    using the header's column attributes. A statement that names more than one
    leave concept is skipped because it cannot be assigned to a single family.
    """
    if not chunks:
        return []
    statements: list[_PolicyStatement] = []
    seen: set[tuple[str, str, str]] = set()
    context_concept: str | None = None
    column_attributes: list[str | None] = []
    column_populations: list[set[str]] = []

    for line in _policy_lines(text):
        cells = _table_cells(line)
        if cells is not None:
            if _is_table_header(cells):
                column_attributes = [_policy_attribute(cell) for cell in cells]
                column_populations = [_policy_populations(cell) for cell in cells]
                line_concepts = _policy_concepts(line)
                if len(line_concepts) == 1:
                    context_concept = line_concepts[0]
                continue

            row_concepts = _policy_concepts(" ".join(cells))
            concept = row_concepts[0] if len(row_concepts) == 1 else context_concept
            if concept is None:
                continue
            tenure = _policy_tenure(line)
            row_label = cells[0] if len(cells) > 1 else ""
            row_populations = _policy_populations(line)
            row_attribute = _policy_attribute(row_label) if row_label else None
            for index, cell in enumerate(cells):
                values = _policy_values(cell)
                if not values:
                    continue
                attribute = (
                    column_attributes[index]
                    if index < len(column_attributes) and column_attributes[index]
                    else _policy_attribute(cell) or row_attribute or _policy_attribute(line)
                )
                if attribute is None:
                    continue
                populations = (
                    column_populations[index]
                    if index < len(column_populations) and column_populations[index]
                    else row_populations or _policy_populations(cell)
                )
                sentence = (
                    f"{row_label} | {cell}"
                    if row_label and index > 0
                    else cell
                )
                _add_policy_statement(
                    statements,
                    seen,
                    chunk=_locate_statement_chunk(cell, chunks),
                    group_key=group_key,
                    sentence=sentence,
                    concept=concept,
                    attribute=attribute,
                    values=values,
                    tenure=tenure,
                    populations=populations,
                )
            continue

        # Prose resets any table columns so a previous table's header cannot
        # leak its attributes or populations into later sentences.
        column_attributes = []
        column_populations = []
        for sentence in _sentences(line):
            sentence = _SECTION_NUMBER_RE.sub("", sentence)
            if _SUBPOOL_RE.search(sentence) and _DESIGNATED_RE.search(sentence):
                continue
            if _ADVISORY_POLICY_RE.search(sentence):
                continue
            concepts = _policy_concepts(sentence)
            if len(concepts) > 1:
                continue
            concept = concepts[0] if concepts else None
            if concept is not None:
                context_concept = concept
            if concept is None:
                continue
            attribute = _policy_attribute(sentence)
            if attribute is None:
                continue
            values = _policy_values(sentence)
            if not values:
                continue
            _add_policy_statement(
                statements,
                seen,
                chunk=_locate_statement_chunk(sentence, chunks),
                group_key=group_key,
                sentence=_display_sentence(sentence, concept),
                concept=concept,
                attribute=attribute,
                values=values,
                tenure=_policy_tenure(sentence),
                populations=_policy_populations(sentence),
            )
    return statements


def _same_document_conflicts(
    chunks: list["RetrievedChunk"],
) -> list[EvidenceConflict]:
    """Conflicts between separate section groups of the same document.

    Sections are grouped by page when the chunk carries one, otherwise by
    chunk. A document needs at least two groups, and a pair of statements must
    agree on concept, attribute, unit, eligibility, and population before a
    differing value is reported. The result is one conflict per
    ``(document, concept, attribute)`` with every participating excerpt and its
    exact value.
    """
    grouped: dict[str, dict[str, list["RetrievedChunk"]]] = {}
    for chunk in chunks:
        filename = getattr(chunk, "filename", None) or ""
        if not filename:
            continue
        page = citation_page_number(chunk)
        group_key = f"page:{page}" if page is not None else f"chunk:{chunk.id}"
        grouped.setdefault(filename, {}).setdefault(group_key, []).append(chunk)

    conflicts: list[EvidenceConflict] = []
    for filename in sorted(grouped):
        groups = grouped[filename]
        if len(groups) < 2:
            continue
        statements_by_group: dict[str, list[_PolicyStatement]] = {}
        for group_key in sorted(groups):
            ordered = sorted(
                groups[group_key],
                key=lambda item: (
                    item.chunk_index if item.chunk_index is not None else 0,
                    item.id,
                ),
            )
            # Each chunk is parsed on its own: joining overlapping chunks can
            # glue a truncated table cell to the next chunk's row and invent a
            # row label. Overlap means a complete statement still appears in
            # at least one chunk, so nothing is lost.
            merged: list[_PolicyStatement] = []
            seen_statements: set[tuple[str, str, str]] = set()
            for chunk in ordered:
                for statement in _policy_statements(
                    chunk.text or "", [chunk], group_key
                ):
                    key = (
                        statement.concept,
                        statement.attribute,
                        re.sub(r"\s+", " ", statement.sentence.lower()).strip(),
                    )
                    if key in seen_statements:
                        continue
                    seen_statements.add(key)
                    merged.append(statement)
            statements_by_group[group_key] = merged

        buckets: dict[
            tuple[str, str],
            dict[str, Any],
        ] = {}
        group_keys = sorted(statements_by_group)
        for first_key, second_key in combinations(group_keys, 2):
            for first in statements_by_group[first_key]:
                for second in statements_by_group[second_key]:
                    units = _conflicting_units(first, second)
                    if not units:
                        continue
                    bucket = buckets.setdefault(
                        (first.concept, first.attribute),
                        {"units": set(), "statements": []},
                    )
                    bucket["units"].update(units)
                    for statement in (first, second):
                        marker = (
                            statement.group_key,
                            re.sub(r"\s+", " ", statement.sentence.lower()).strip(),
                        )
                        if not any(
                            existing[0] == marker
                            for existing in bucket["statements"]
                        ):
                            bucket["statements"].append((marker, statement))

        for (concept, attribute) in sorted(buckets):
            bucket = buckets[(concept, attribute)]
            units = bucket["units"]
            participants: list[dict[str, Any]] = []
            values: list[dict[str, Any]] = []
            seen_values: set[tuple[str, Any, str, int | None, str]] = set()
            for _marker, statement in bucket["statements"]:
                participant = conflict_participant(statement.chunk)
                statement_values = [
                    {
                        "unit": unit,
                        "unit_label": _unit_label(unit, value),
                        "value": value,
                        "page_number": statement.page,
                        "section": statement.section,
                        "excerpt": statement.sentence,
                    }
                    for unit in sorted(units)
                    for value in sorted(statement.values.get(unit, set()))
                ]
                participant.update(
                    {
                        "conflict_kind": "same_document",
                        "concept": concept,
                        "concept_label": _policy_concept_label(concept),
                        "attribute": attribute,
                        "attribute_label": _ATTRIBUTE_LABELS.get(attribute, attribute),
                        "section": statement.section,
                        "conflict_sentence": statement.sentence,
                        "excerpts": [statement.sentence],
                        "conflicting_values": statement_values,
                        "eligibility": {
                            "tenure": [
                                [low, None if high == float("inf") else high]
                                for low, high in statement.tenure
                            ],
                            "populations": sorted(statement.populations),
                        },
                    }
                )
                participants.append(participant)
                for item in statement_values:
                    value_key = (
                        item["unit"],
                        item["value"],
                        filename,
                        item["page_number"],
                        re.sub(r"\s+", " ", item["excerpt"].lower()).strip(),
                    )
                    if value_key in seen_values:
                        continue
                    seen_values.add(value_key)
                    location = participant.get("location")
                    values.append(
                        {
                            "unit": item["unit"],
                            "unit_label": item["unit_label"],
                            "value": item["value"],
                            "source_file": filename,
                            "location": location,
                            "page_number": item["page_number"],
                            "section": item["section"],
                            "excerpt": item["excerpt"],
                        }
                    )

            if len({p.get("page_number") for p in participants}) < 2 and len(
                {p.get("chunk_id") for p in participants}
            ) < 2:
                continue

            value_parts: list[str] = []
            for unit in sorted(units):
                numbers = sorted(
                    {
                        item["value"]
                        for item in values
                        if item["unit"] == unit
                    }
                )
                if len(numbers) < 2:
                    continue
                value_parts.append(
                    " vs ".join(
                        f"{number:g} {_unit_label(unit, number)}" for number in numbers
                    )
                )
            if not value_parts:
                continue
            concept_label = _policy_concept_label(concept)
            attribute_label = _ATTRIBUTE_LABELS.get(attribute, attribute)
            topic = (
                f"{concept_label} {attribute_label} mismatch: "
                + "; ".join(value_parts)
            )[:120]
            conflicts.append(
                EvidenceConflict(
                    conflict_id=make_conflict_id(filename, concept, attribute, topic),
                    topic=topic,
                    statements=participants,
                    resolution_status=CONFLICT_UNRESOLVED,
                    conflict_kind="same_document",
                    concept=concept,
                    attribute=attribute,
                    conflicting_values=values,
                )
            )
    return conflicts


def detect_conflicts(chunks: list["RetrievedChunk"]) -> list[EvidenceConflict]:
    """Detect genuine conflicts in already-retrieved evidence.

    Operates only on the final retrieved chunks (never re-runs retrieval).
    Cross-source conflicts compare evidence from different documents; when a
    document is retrieved as several sections, those sections are also
    compared with each other on equivalent policy concepts. A conflict
    requires a shared topic *and* an incompatibility signal; near-identical
    statements are treated as agreement. No single source can produce a
    cross-source conflict, and nothing is ever preferred here (authority
    resolution belongs to a later step).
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
            detail = _disagreement_detail(a.text, b.text)
            if detail is None:
                continue
            conflict_class = classify_cross_source(
                detail["statements"][0], detail["statements"][1], detail["signal"]
            )
            # Compatible/complementary/unresolved relationships are not
            # contradictions, so they never enter the reported conflict list.
            if conflict_class != CONFLICT_CLASS_GENUINE:
                continue
            pair = tuple(sorted([filename_a, filename_b]))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            disagreement = set(detail["shared"])
            topic = " ".join(sorted(disagreement or shared))[:80]
            conflicts.append(
                EvidenceConflict.from_chunks(
                    topic,
                    [a, b],
                    conflict_class=conflict_class,
                    disagreement_terms=detail["shared"],
                )
            )
    conflicts.extend(_same_document_conflicts(chunks))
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
    genuine = any(
        getattr(conflict, "conflict_class", CONFLICT_CLASS_GENUINE)
        == CONFLICT_CLASS_GENUINE
        for conflict in detected
    )
    return "conflict" if genuine else "compatible"
