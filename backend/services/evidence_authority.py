"""Explicit evidence-authority extraction, ranking, and conflict assessment.

Authority is read only from metadata that actually exists: indexed metadata
fields, PDF document properties, or a document's own status/approval/version/
effective/revision/owner statements. File names, retrieval scores, and
publication order are never treated as authority, and a newer document is not
preferred unless approval and version metadata support that conclusion.

The module is pure: it does not retrieve, mutate chunks, or change conflict
objects. It returns plain dicts that the change-impact service can attach to
its existing response without altering the API contract.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime
from typing import Any

from backend.services.retrieval_models import RetrievedChunk, citation_location

APPROVED = "approved"
DRAFT = "draft"
OBSOLETE = "obsolete"
UNKNOWN = "unknown"
CONFLICTING = "conflicting"

AUTHORITY_WEIGHT = {APPROVED: 3, UNKNOWN: 2, DRAFT: 1, OBSOLETE: 0}

_APPROVED_STATUS_WORDS = frozenset(
    {"approved", "final", "effective", "active", "signed", "ratified", "adopted"}
)
_DRAFT_STATUS_WORDS = frozenset(
    {
        "draft", "in review", "under review", "proposed", "pending approval",
        "for review", "working draft", "working revision", "not approved",
        "unapproved", "preliminary",
    }
)
_OBSOLETE_STATUS_WORDS = frozenset(
    {"obsolete", "superseded", "withdrawn", "archived", "retired", "rescinded", "replaced"}
)

_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_DATE_TEXT = (
    rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|"
    rf"\d{{1,2}}[/-]\d{{1,2}}[/-]\d{{2,4}}|"
    rf"{_MONTH}\s+\d{{1,2}},?\s+\d{{4}}|"
    rf"\d{{1,2}}\s+{_MONTH}\s+\d{{4}})"
)
_DATE_RE = re.compile(_DATE_TEXT, re.IGNORECASE)

_VERSION_RE = re.compile(
    r"\b(?:document\s+version|version|ver\.?|revision|rev\.?)\s*[:=\-–]?\s*"
    r"v?(\d+(?:\.\d+){0,2})(?![\d/-])",
    re.IGNORECASE,
)
_EFFECTIVE_RE = re.compile(
    r"\beffective\s+(?:date|from|on)\s*[:=\-–]?\s*(" + _DATE_TEXT + r")",
    re.IGNORECASE,
)
_REVISION_RE = re.compile(
    r"\b(?:last\s+)?(?:revised|revision\s+date|updated)\s*(?:on|date)?\s*[:=\-–]\s*("
    + _DATE_TEXT
    + r")",
    re.IGNORECASE,
)
# Extracted PDF text collapses line breaks, so a value capture must stop at the
# next field label or numbered heading instead of relying on the newline.
_FIELD_LABEL_BOUNDARY = (
    r"(?=\s+(?:\d+\.\s|(?:review\s+cycle|version|ver\.|effective\s+(?:date|from|on)|"
    r"approval|approved|supersedes|policy\s+id|document\s+id|document\s+title|"
    r"classification|status|owner|next\s+review|revision|last\s+revised)\b)|[.;|]|$)"
)
_OWNER_RE = re.compile(
    r"\b(?:document|policy|process|business|system|content)\s+owner\s*[:=\-–]\s*"
    r"([A-Za-z][^\n|;]{1,60}?)" + _FIELD_LABEL_BOUNDARY,
    re.IGNORECASE,
)
_APPROVED_BY_RE = re.compile(
    r"\bapproved\s+by\s*[:=\-–]\s*([A-Za-z][^\n|;]{1,50}?)" + _FIELD_LABEL_BOUNDARY,
    re.IGNORECASE,
)
_APPROVED_ON_RE = re.compile(
    r"\bapproved\s+on\s*[:=\-–]?\s*(" + _DATE_TEXT + r")",
    re.IGNORECASE,
)
_SUPERSEDES_RE = re.compile(
    r"\bsupersedes\s*[:=\-–]?\s*([^\n|;]{2,80})",
    re.IGNORECASE,
)

_QUALIFIED_STATUS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        OBSOLETE,
        re.compile(
            r"\b(?:document|policy|approval|review)\s+status\s*[:=\-–]\s*"
            r"(?:obsolete|superseded|withdrawn|archived|retired|rescinded)\b",
            re.IGNORECASE,
        ),
    ),
    (
        DRAFT,
        re.compile(
            r"\b(?:document|policy|approval|review)\s+status\s*[:=\-–]\s*"
            r"(?:draft|in\s+review|under\s+review|proposed|pending\s+approval|for\s+review)\b",
            re.IGNORECASE,
        ),
    ),
    (
        APPROVED,
        re.compile(
            r"\b(?:document|policy|approval|review)\s+status\s*[:=\-–]\s*"
            r"(?:approved|final|effective|active|signed|adopted)\b",
            re.IGNORECASE,
        ),
    ),
    (DRAFT, re.compile(r"\bnot\s+(?:yet\s+)?approved\b", re.IGNORECASE)),
    (DRAFT, re.compile(r"\bworking\s+(?:draft|revision)\b", re.IGNORECASE)),
    (
        APPROVED,
        re.compile(
            r"\bthis\s+(?:document|policy|revision)\s+(?:has\s+been|is)\s+"
            r"(?:approved|adopted|ratified)\b",
            re.IGNORECASE,
        ),
    ),
)

_MODAL_BEFORE_APPROVAL_RE = re.compile(
    r"\b(?:must|should|shall|will|requires?|required|needs?|may|to\s+be|pending)\b",
    re.IGNORECASE,
)

_RECORD_EXCERPT_RE = re.compile(
    r"\bemployee\s*id\b|\bproject\s*(?:id|name|role)\b|allocation\s*\(%\)|"
    r"\bsheet\s*:|start\s*date|end\s*date|\|",
    re.IGNORECASE,
)


def _basename(name: str | None) -> str:
    return re.split(r"[/\\]", name or "")[-1]


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip().strip(". ")
    return text or None


def _metadata_lookup(metadata: dict[str, Any] | None, aliases: tuple[str, ...]) -> Any:
    lowered = {str(key).lower(): value for key, value in (metadata or {}).items()}
    for alias in aliases:
        value = lowered.get(alias)
        if value not in (None, "", [], {}):
            return value
    return None


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = _clean(value)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in {"true", "yes", "y", "1", "approved"}:
        return True
    if lowered in {"false", "no", "n", "0", "not approved", "unapproved"}:
        return False
    return None


def _parse_date(value: Any) -> date | None:
    text = _clean(value)
    if not text:
        return None
    match = re.match(r"^D:(\d{4})(\d{2})(\d{2})", text)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
    match = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
    for fmt in (
        "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y",
        "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d",
    ):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    embedded = _DATE_RE.search(text)
    if embedded and embedded.group(0) != text:
        return _parse_date(embedded.group(0))
    return None


def _date_output(value: Any) -> str | None:
    parsed = _parse_date(value)
    if parsed:
        return parsed.isoformat()
    return _clean(value)


def _version_parts(value: Any) -> tuple[int, ...]:
    text = _clean(value)
    if not text:
        return ()
    match = re.search(r"\d+(?:\.\d+){0,3}", text)
    if not match:
        return ()
    return tuple(int(part) for part in match.group(0).split("."))


def _status_from_words(value: Any) -> str | None:
    text = _clean(value)
    if text is None:
        return None
    lowered = text.lower()
    if any(word in lowered for word in _OBSOLETE_STATUS_WORDS):
        return OBSOLETE
    if any(word in lowered for word in _DRAFT_STATUS_WORDS):
        return DRAFT
    if any(word in lowered for word in _APPROVED_STATUS_WORDS):
        return APPROVED
    return None


def _earliest_status_match(text: str) -> tuple[str | None, int | None, bool]:
    """Earliest qualified status statement, plus whether statuses disagree."""
    matches: list[tuple[int, str]] = []
    for classification, pattern in _QUALIFIED_STATUS_PATTERNS:
        match = pattern.search(text or "")
        if match:
            matches.append((match.start(), classification))
    approved_by = _APPROVED_BY_RE.search(text or "")
    if approved_by:
        prefix = (text or "")[max(0, approved_by.start() - 40):approved_by.start()]
        if not _MODAL_BEFORE_APPROVAL_RE.search(prefix):
            matches.append((approved_by.start(), APPROVED))
    approved_on = _APPROVED_ON_RE.search(text or "")
    if approved_on:
        prefix = (text or "")[max(0, approved_on.start() - 40):approved_on.start()]
        if not _MODAL_BEFORE_APPROVAL_RE.search(prefix):
            matches.append((approved_on.start(), APPROVED))
    if not matches:
        return None, None, False
    matches.sort()
    classifications = {item[1] for item in matches}
    return matches[0][1], matches[0][0], len(classifications) > 1


def _owner_value(value: Any) -> str | None:
    text = _clean(value)
    if not text:
        return None
    if len(text) > 80 or _DATE_RE.search(text) or _RECORD_EXCERPT_RE.search(text):
        return None
    if ":" in text or re.search(r"\b\d+\.\s+[A-Z]", text):
        return None
    if text.lower() in {
        "not identified", "not specified", "unknown", "n/a", "none", "tbd",
        "the owner", "owner", "document owner", "policy owner",
    }:
        return None
    return text


def _field_entry(value: Any, origin: str, chunk: RetrievedChunk | None) -> dict[str, Any]:
    entry: dict[str, Any] = {"value": value, "origin": origin}
    if chunk is not None:
        entry["location"] = citation_location(chunk)
        entry["page_number"] = chunk.page
        entry["section"] = chunk.section
        entry["chunk_id"] = chunk.chunk_id or chunk.id
    return entry


def _document_like(chunk: RetrievedChunk) -> bool:
    metadata = getattr(chunk, "metadata", None) or {}
    source_type = str(metadata.get("source_type") or metadata.get("content_type") or "")
    if source_type in {"data", "image"}:
        return False
    text = getattr(chunk, "text", "") or ""
    return not bool(_RECORD_EXCERPT_RE.search(text)) or source_type == "document"


def _text_fields(chunks: list[RetrievedChunk]) -> tuple[dict[str, Any], dict[str, RetrievedChunk]]:
    fields: dict[str, Any] = {}
    sources: dict[str, RetrievedChunk] = {}
    text = "\n".join(
        (chunk.text or "")
        for chunk in chunks
        if getattr(chunk, "text", None)
    )
    if not text.strip():
        return fields, sources
    classification, _position, statuses_disagree = _earliest_status_match(text)
    if classification:
        fields["document_status"] = classification
        fields["_statuses_disagree"] = statuses_disagree
        match = re.search(r"\b(?:document|policy|approval|review)\s+status\s*[:=\-–]\s*([^\n|;]{2,40})", text, re.I)
        if match:
            fields["status_text"] = _clean(match.group(1))
        for chunk in chunks:
            if _earliest_status_match(chunk.text or "")[0] == classification:
                sources["document_status"] = chunk
                break
    version = _VERSION_RE.search(text)
    if version:
        fields["version"] = version.group(1)
        for chunk in chunks:
            if _VERSION_RE.search(chunk.text or ""):
                sources["version"] = chunk
                break
    effective = _EFFECTIVE_RE.search(text)
    if effective:
        fields["effective_date"] = effective.group(1)
        for chunk in chunks:
            if _EFFECTIVE_RE.search(chunk.text or ""):
                sources["effective_date"] = chunk
                break
    revision = _REVISION_RE.search(text)
    if revision:
        fields["revision_date"] = revision.group(1)
        for chunk in chunks:
            if _REVISION_RE.search(chunk.text or ""):
                sources["revision_date"] = chunk
                break
    approved_by = _APPROVED_BY_RE.search(text)
    if approved_by:
        prefix = text[max(0, approved_by.start() - 40):approved_by.start()]
        if not _MODAL_BEFORE_APPROVAL_RE.search(prefix):
            fields["approved_by"] = _owner_value(approved_by.group(1))
            for chunk in chunks:
                if _APPROVED_BY_RE.search(chunk.text or ""):
                    sources["approved_by"] = chunk
                    break
    approved_on = _APPROVED_ON_RE.search(text)
    if approved_on:
        fields["approval_date"] = approved_on.group(1)
        for chunk in chunks:
            if _APPROVED_ON_RE.search(chunk.text or ""):
                sources["approval_date"] = chunk
                break
    owner = _OWNER_RE.search(text)
    if owner:
        owner_value = _owner_value(owner.group(1))
        if owner_value:
            fields["owner"] = owner_value
            for chunk in chunks:
                if _OWNER_RE.search(chunk.text or ""):
                    sources["owner"] = chunk
                    break
    supersedes = _SUPERSEDES_RE.search(text)
    if supersedes:
        fields["supersedes"] = _clean(supersedes.group(1))
        for chunk in chunks:
            if _SUPERSEDES_RE.search(chunk.text or ""):
                sources["supersedes"] = chunk
                break
    return fields, sources


def authority_for_chunks(
    chunks: list[RetrievedChunk],
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Authority record for one source document from all its retrieved chunks."""
    today = today or date.today()
    document_like = any(_document_like(chunk) for chunk in chunks)
    ordered = sorted(
        chunks,
        key=lambda chunk: (
            chunk.page if isinstance(chunk.page, int) else 10**6,
            chunk.chunk_index if chunk.chunk_index is not None else 10**6,
            chunk.id,
        ),
    )
    primary = ordered[0] if ordered else None
    metadata = dict(getattr(primary, "metadata", None) or {}) if primary else {}
    filename = _basename(
        getattr(primary, "filename", None) or metadata.get("source_file") or metadata.get("filename")
    )
    pdf_metadata = dict(metadata.get("pdf_metadata") or {}) if isinstance(metadata.get("pdf_metadata"), dict) else {}

    field_entries: dict[str, dict[str, Any]] = {}
    reasons: list[str] = []

    def _record(field: str, value: Any, origin: str, chunk: RetrievedChunk | None) -> None:
        cleaned = value if isinstance(value, bool) else _clean(value)
        if cleaned is None:
            return
        field_entries[field] = _field_entry(cleaned, origin, chunk)

    if document_like:
        raw_status = _metadata_lookup(
            metadata,
            (
                "document_status", "policy_status", "approval_status",
                "review_status", "doc_status", "status",
            ),
        )
        if raw_status is not None:
            _record("document_status", raw_status, "metadata", primary)
        approved = _as_bool(
            _metadata_lookup(metadata, ("approved", "is_approved", "approval_signoff"))
        )
        if approved is not None:
            _record("approved", approved, "metadata", primary)
        approved_by = _metadata_lookup(metadata, ("approved_by", "approver", "signoff_by"))
        if approved_by is not None:
            _record("approved_by", approved_by, "metadata", primary)
        approval_date = _metadata_lookup(metadata, ("approval_date", "approved_on", "signoff_date"))
        if approval_date is not None:
            _record("approval_date", approval_date, "metadata", primary)
        version = _metadata_lookup(
            metadata, ("document_version", "version", "revision_number", "revision")
        )
        if version is not None:
            _record("version", version, "metadata", primary)
        effective = _metadata_lookup(
            metadata, ("effective_date", "effective_from", "effective_on", "effective")
        )
        if effective is not None:
            _record("effective_date", effective, "metadata", primary)
        revision = _metadata_lookup(
            metadata,
            (
                "revision_date", "last_revised", "revised_on", "last_updated",
                "updated_at", "source_modified_at", "modified_at",
            ),
        )
        if revision is not None:
            _record("revision_date", revision, "metadata", primary)
        owner = _metadata_lookup(
            metadata,
            ("document_owner", "policy_owner", "process_owner", "owner", "maintained_by"),
        )
        owner_value = _owner_value(owner)
        if owner_value:
            _record("owner", owner_value, "metadata", primary)

    if pdf_metadata:
        author = _clean(pdf_metadata.get("author"))
        if author:
            field_entries["author"] = _field_entry(author, "pdf_metadata", primary)
        revision = _parse_date(pdf_metadata.get("modDate"))
        if revision and "revision_date" not in field_entries:
            field_entries["revision_date"] = _field_entry(revision.isoformat(), "pdf_metadata", primary)
        created = _parse_date(pdf_metadata.get("creationDate"))
        if created:
            field_entries["created_date"] = _field_entry(created.isoformat(), "pdf_metadata", primary)

    text_statuses_disagree = False
    if document_like:
        text_fields, text_sources = _text_fields(ordered)
        text_statuses_disagree = bool(text_fields.get("_statuses_disagree"))
        for field, value in text_fields.items():
            if field.startswith("_"):
                continue
            if field not in field_entries:
                field_entries[field] = _field_entry(value, "text", text_sources.get(field))
        if text_statuses_disagree:
            reasons.append(
                "The document states more than one document status; its authority classification is ambiguous."
            )

    status_value = None
    if "document_status" in field_entries:
        status_value = field_entries["document_status"]["value"]
    classification = _status_from_words(status_value)
    if classification is None and field_entries.get("approved", {}).get("value") is True:
        classification = APPROVED
    if classification is None and (
        field_entries.get("approved_by") or field_entries.get("approval_date")
    ):
        classification = APPROVED
    if classification is None and field_entries.get("approved", {}).get("value") is False:
        classification = DRAFT
    ambiguous = bool(
        document_like
        and (text_statuses_disagree or _statuses_disagree(field_entries))
    )
    if ambiguous:
        classification = UNKNOWN
        reasons.append(
            "Conflicting status statements prevent a single authority classification."
        )
    if classification is None:
        classification = UNKNOWN
        reasons.append(
            "No explicit document status or approval metadata was found."
        )
    elif classification == APPROVED:
        reasons.append("Explicit status or approval metadata marks the document as approved.")
    elif classification == DRAFT:
        reasons.append("Explicit status metadata marks the document as draft or not approved.")
    elif classification == OBSOLETE:
        reasons.append("Explicit status metadata marks the document as obsolete or superseded.")

    version_value = field_entries.get("version", {}).get("value")
    effective_value = field_entries.get("effective_date", {}).get("value")
    effective_date = _parse_date(effective_value)
    if classification == OBSOLETE:
        effective_state = "obsolete"
    elif effective_date is None:
        effective_state = "unknown"
    else:
        effective_state = "effective" if effective_date <= today else "not_yet_effective"

    if version_value:
        reasons.append(f"Explicit version metadata is {version_value}.")
    if effective_value:
        reasons.append(f"Explicit effective date is {_date_output(effective_value)} ({effective_state}).")
    if effective_value and not version_value:
        reasons.append(
            "An effective date alone does not establish authority; approval and version metadata are also required."
        )

    return {
        "source": filename or "Unknown",
        "document_title": metadata.get("document_title") or (primary.document_title if primary else None),
        "classification": classification,
        "authority_rank": AUTHORITY_WEIGHT.get(classification, AUTHORITY_WEIGHT[UNKNOWN]),
        "document_status": status_value,
        "approval_status": (
            field_entries.get("document_status", {}).get("value")
            if classification == APPROVED or classification == DRAFT
            else None
        ),
        "approved": field_entries.get("approved", {}).get("value"),
        "approved_by": field_entries.get("approved_by", {}).get("value"),
        "approval_date": _date_output(field_entries.get("approval_date", {}).get("value")),
        "version": version_value,
        "effective_date": _date_output(effective_value),
        "effective_state": effective_state,
        "revision_date": _date_output(field_entries.get("revision_date", {}).get("value")),
        "created_date": field_entries.get("created_date", {}).get("value"),
        "owner": field_entries.get("owner", {}).get("value"),
        "author": field_entries.get("author", {}).get("value"),
        "supersedes": field_entries.get("supersedes", {}).get("value"),
        "fields": field_entries,
        "reasons": list(dict.fromkeys(reasons)),
        "document_like": document_like,
    }


def _statuses_disagree(field_entries: dict[str, dict[str, Any]]) -> bool:
    status = field_entries.get("document_status", {}).get("value")
    approved = field_entries.get("approved", {}).get("value")
    status_class = _status_from_words(status) if status else None
    if approved is True and status_class == DRAFT:
        return True
    if approved is False and status_class == APPROVED:
        return True
    return False


def _group_documents(
    chunks: list[RetrievedChunk],
) -> dict[str, list[RetrievedChunk]]:
    grouped: dict[str, list[RetrievedChunk]] = {}
    order: list[str] = []
    for chunk in chunks:
        source = _basename(getattr(chunk, "filename", None) or "")
        if not source:
            continue
        if source not in grouped:
            grouped[source] = []
            order.append(source)
        grouped[source].append(chunk)
    return {source: grouped[source] for source in order}


def authority_by_source(
    chunks: list[RetrievedChunk],
    *,
    today: date | None = None,
) -> dict[str, dict[str, Any]]:
    return {
        source: authority_for_chunks(doc_chunks, today=today)
        for source, doc_chunks in _group_documents(chunks).items()
    }


def _rank_sort_key(record: dict[str, Any]) -> tuple:
    classification = record.get("classification", UNKNOWN)
    base = -AUTHORITY_WEIGHT.get(classification, AUTHORITY_WEIGHT[UNKNOWN])
    if classification == APPROVED:
        version_key = _version_parts(record.get("version"))
        if not version_key:
            # Two approved sources without explicit versions keep retrieval
            # order: an effective or revision date alone never rank-orders them.
            return (base, ())
        effective_key = _parse_date(record.get("effective_date")) or date.min
        return (base, tuple(-part for part in version_key), -effective_key.toordinal())
    return (base,)


def rank_evidence(
    chunks: list[RetrievedChunk],
    *,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Rank sources by explicit authority metadata only.

    Ties keep retrieval order. Unknown-authority sources are never promoted over
    approved ones, and a newer revision is preferred only between approved
    documents whose version metadata is explicit and different.
    """
    records: list[dict[str, Any]] = []
    for index, (source, doc_chunks) in enumerate(_group_documents(chunks).items()):
        record = authority_for_chunks(doc_chunks, today=today)
        record["retrieval_order"] = index
        record["chunk_count"] = len(doc_chunks)
        records.append(record)
    records.sort(key=_rank_sort_key)
    for position, record in enumerate(records, start=1):
        record["authority_rank_position"] = position
    return records


def statement_authority(
    statement: dict[str, Any],
    authority_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    source = _basename(
        statement.get("source_file") or statement.get("source") or ""
    )
    record = (authority_map or {}).get(source)
    if record is None:
        metadata = dict(statement.get("metadata") or {})
        if not metadata:
            metadata = dict((statement.get("citation") or {}).get("metadata") or {})
        record = authority_for_chunks(
            [
                RetrievedChunk(
                    id=str(statement.get("chunk_id") or source or "unknown"),
                    text=str(statement.get("evidence") or ""),
                    filename=source or "Unknown",
                    path=source or "Unknown",
                    metadata=metadata,
                )
            ]
        )
    return {
        "source": record.get("source") or source,
        "classification": record.get("classification", UNKNOWN),
        "authority_rank": record.get("authority_rank", AUTHORITY_WEIGHT[UNKNOWN]),
        "document_status": record.get("document_status"),
        "approval_status": record.get("approval_status"),
        "version": record.get("version"),
        "effective_date": record.get("effective_date"),
        "effective_state": record.get("effective_state"),
        "revision_date": record.get("revision_date"),
        "owner": record.get("owner"),
        "owner_location": (record.get("fields") or {}).get("owner", {}).get("location"),
        "owner_page_number": (record.get("fields") or {}).get("owner", {}).get("page_number"),
        "approved_by": record.get("approved_by"),
        "reasons": list(record.get("reasons") or []),
        "citation": statement.get("citation"),
    }


def _participant(
    statement: dict[str, Any],
    authority_map: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    summary = statement_authority(statement, authority_map)
    return {
        "source": summary["source"],
        "location": statement.get("location"),
        "page_number": statement.get("page_number"),
        "section": statement.get("section") or (statement.get("metadata") or {}).get("section"),
        "excerpt": statement.get("conflict_sentence") or (statement.get("excerpts") or [""])[0],
        "values": statement.get("conflicting_values") or [],
        "classification": summary["classification"],
        "authority_rank": summary["authority_rank"],
        "document_status": summary["document_status"],
        "version": summary["version"],
        "effective_date": summary["effective_date"],
        "effective_state": summary["effective_state"],
        "revision_date": summary["revision_date"],
        "owner": summary["owner"],
        "owner_location": summary.get("owner_location"),
        "owner_page_number": summary.get("owner_page_number"),
        "approved_by": summary["approved_by"],
        "reasons": summary["reasons"],
        "citation": statement.get("citation"),
    }


def _topic_key(conflict: Any) -> str:
    concept = getattr(conflict, "concept", None)
    attribute = getattr(conflict, "attribute", None)
    if concept and attribute:
        return f"{concept}:{attribute}"
    topic = str(getattr(conflict, "topic", "") or "")
    slug = re.sub(r"[^a-z0-9]+", "_", topic.lower()).strip("_")
    return slug[:80] or "unclassified_conflict"


def _topic_label(conflict: Any) -> str:
    concept = getattr(conflict, "concept", None)
    attribute = getattr(conflict, "attribute", None)
    if concept and attribute:
        return f"{concept.replace('_', ' ').title()} — {attribute.replace('_', ' ')}"
    return str(getattr(conflict, "topic", "") or "Unclassified conflict")


def assess_conflict(
    conflict: Any,
    authority_map: dict[str, dict[str, Any]],
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Assess one conflict against explicit document authority metadata.

    A conflict is ``resolved_by_authority`` only when explicit approval and
    version metadata identify a single preferred source. Same-document
    contradictions are never resolved by the document's own status, and any
    unknown-authority participant keeps the conflict unresolved for human
    verification.
    """
    today = today or date.today()
    participants = [
        _participant(statement, authority_map) if isinstance(statement, dict) else {}
        for statement in (getattr(conflict, "statements", None) or [])
    ]
    participants = [item for item in participants if item]
    classifications = {item["classification"] for item in participants}
    topic_key = _topic_key(conflict)
    topic_label = _topic_label(conflict)
    conflict_kind = getattr(conflict, "conflict_kind", "cross_source")

    preferred: dict[str, Any] | None = None
    resolution_status = "unresolved"
    reason = ""

    if conflict_kind == "same_document":
        reason = (
            "Both statements come from the same document, so its approval or version "
            "metadata cannot resolve an internal contradiction. The conflict remains "
            "unresolved and requires human verification."
        )
    elif not participants:
        reason = "No conflict participants could be attributed to a source."
    elif UNKNOWN in classifications:
        unknown_sources = sorted(
            {item["source"] for item in participants if item["classification"] == UNKNOWN}
        )
        reason = (
            "Document authority cannot be established for "
            + ", ".join(unknown_sources[:4])
            + "; the conflict remains unresolved and requires human verification."
        )
    else:
        approved = [item for item in participants if item["classification"] == APPROVED]
        non_approved = [
            item for item in participants if item["classification"] in {DRAFT, OBSOLETE}
        ]
        approved_sources = {item["source"] for item in approved}
        if approved and non_approved and len(approved_sources) == 1:
            preferred = approved[0]
            resolution_status = "resolved_by_authority"
            losing = sorted({item["source"] for item in non_approved})
            reason = (
                f"{preferred['source']} is explicitly approved"
                + (f" (version {preferred['version']})" if preferred.get("version") else "")
                + ", while "
                + ", ".join(losing[:4])
                + " is "
                + ", ".join(sorted({item['classification'] for item in non_approved}))
                + ". The approved source governs the evidence comparison."
            )
        elif approved and not non_approved:
            versions = {item["source"]: _version_parts(item.get("version")) for item in approved}
            explicit_versions = [parts for parts in versions.values() if parts]
            if len(approved_sources) > 1 and len(explicit_versions) == len(approved) and len(set(explicit_versions)) > 1:
                preferred = max(approved, key=lambda item: _version_parts(item.get("version")))
                resolution_status = "resolved_by_authority"
                reason = (
                    "All conflicting sources are approved; explicit version metadata ranks "
                    f"{preferred['source']} (version {preferred['version']}) above the other "
                    "approved source(s)."
                )
            else:
                reason = (
                    "The conflicting sources are all approved and their version metadata does "
                    "not establish precedence; the conflict remains unresolved."
                )
        else:
            reason = (
                "The conflicting sources disagree without an approved source or a decisive "
                "version comparison; the conflict remains unresolved."
            )

    if preferred is None:
        preferred_version = None
        preferred_source = None
    else:
        preferred_source = preferred["source"]
        preferred_version = preferred.get("version")

    supporting_locations = [
        {
            "source": item["source"],
            "location": item.get("location"),
            "page_number": item.get("page_number"),
            "section": item.get("section"),
            "excerpt": _clean(item.get("excerpt")),
            "values": item.get("values") or [],
            "classification": item["classification"],
            "version": item.get("version"),
            "effective_date": item.get("effective_date"),
            "owner": item.get("owner"),
            "citation": item.get("citation"),
        }
        for item in participants
    ]

    if resolution_status == "resolved_by_authority":
        reason += " Confirm the approved version with the document owner before executing the change."

    return {
        "conflict_id": getattr(conflict, "conflict_id", None),
        "topic": getattr(conflict, "topic", None),
        "topic_key": topic_key,
        "topic_label": topic_label,
        "conflict_kind": conflict_kind,
        "resolution_status": resolution_status,
        "human_verification_required": resolution_status != "resolved_by_authority",
        "preferred_source": preferred_source,
        "preferred_version": preferred_version,
        "reason": reason,
        "authority_classes": sorted(classifications),
        "authority_established": bool(participants) and UNKNOWN not in classifications,
        "participants": participants,
        "supporting_locations": supporting_locations,
    }


def assess_conflicts(
    conflicts: list[Any],
    chunks: list[RetrievedChunk],
    *,
    today: date | None = None,
) -> dict[str, dict[str, Any]]:
    authority_map = authority_by_source(chunks, today=today)
    assessments: dict[str, dict[str, Any]] = {}
    for index, conflict in enumerate(conflicts or []):
        key = getattr(conflict, "conflict_id", None) or f"conflict-{index}"
        assessments[key] = assess_conflict(conflict, authority_map, today=today)
    return assessments


def group_conflicts(
    conflicts: list[Any],
    assessments: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Group conflict topics by policy concept/attribute with every location."""
    groups: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for index, conflict in enumerate(conflicts or []):
        key = getattr(conflict, "conflict_id", None) or f"conflict-{index}"
        assessment = assessments.get(key) or {}
        topic_key = assessment.get("topic_key") or f"conflict-{index}"
        group = groups.get(topic_key)
        if group is None:
            group = {
                "topic_key": topic_key,
                "topic_label": assessment.get("topic_label") or topic_key,
                "conflict_ids": [],
                "topics": [],
                "sources": set(),
                "supporting_locations": [],
                "resolution_statuses": set(),
                "authority_classes": set(),
            }
            groups[topic_key] = group
            order.append(topic_key)
        group["conflict_ids"].append(key)
        if assessment.get("topic"):
            group["topics"].append(assessment["topic"])
        for location in assessment.get("supporting_locations") or []:
            marker = (
                location.get("source"),
                location.get("location"),
                location.get("excerpt"),
                tuple(
                    (value.get("value"), value.get("unit"))
                    for value in location.get("values") or []
                ),
            )
            if not any(
                (
                    existing.get("source"),
                    existing.get("location"),
                    existing.get("excerpt"),
                    tuple(
                        (value.get("value"), value.get("unit"))
                        for value in existing.get("values") or []
                    ),
                ) == marker
                for existing in group["supporting_locations"]
            ):
                group["supporting_locations"].append(location)
                if location.get("source"):
                    group["sources"].add(location["source"])
        group["resolution_statuses"].add(assessment.get("resolution_status", "unresolved"))
        group["authority_classes"].update(assessment.get("authority_classes") or [])

    result: list[dict[str, Any]] = []
    for key in order:
        group = groups[key]
        statuses = group.pop("resolution_statuses")
        classes = group.pop("authority_classes")
        result.append(
            {
                **group,
                "sources": sorted(group["sources"]),
                "resolution_status": (
                    "resolved_by_authority"
                    if statuses and statuses == {"resolved_by_authority"}
                    else "unresolved"
                ),
                "human_verification_required": "unresolved" in statuses or not statuses,
                "authority_classes": sorted(classes),
            }
        )
    return result


def build_authority_summary(
    chunks: list[RetrievedChunk],
    conflicts: list[Any],
    assessments: dict[str, dict[str, Any]] | None = None,
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Authority contract attached to the CIA report."""
    today = today or date.today()
    assessments = assessments if assessments is not None else assess_conflicts(
        conflicts, chunks, today=today
    )
    records = rank_evidence(chunks, today=today)
    counts = Counter(record["classification"] for record in records)
    unresolved = [
        assessment for assessment in assessments.values()
        if assessment.get("resolution_status") != "resolved_by_authority"
    ]
    resolved = [
        assessment for assessment in assessments.values()
        if assessment.get("resolution_status") == "resolved_by_authority"
    ]
    conflicting_sources = sorted(
        {
            participant.get("source")
            for assessment in unresolved
            for participant in assessment.get("participants") or []
            if participant.get("source")
        }
    )
    return {
        "sources": records,
        "source_count": len(records),
        "authority_class_counts": {
            APPROVED: counts.get(APPROVED, 0),
            DRAFT: counts.get(DRAFT, 0),
            OBSOLETE: counts.get(OBSOLETE, 0),
            UNKNOWN: counts.get(UNKNOWN, 0),
            CONFLICTING: len(conflicting_sources),
        },
        "conflicting_sources": conflicting_sources,
        "conflict_topic_count": len(assessments),
        "resolved_conflict_count": len(resolved),
        "unresolved_conflict_count": len(unresolved),
        "human_verification_required": bool(unresolved),
        "authority_established": bool(assessments)
        and not unresolved
        and all(
            assessment.get("authority_established") for assessment in assessments.values()
        ),
        "topic_groups": group_conflicts(conflicts, assessments),
        "note": (
            "Authority is taken only from explicit status, approval, version, effective-date, "
            "revision-date, and owner metadata. Filenames, retrieval rank, and recency are never "
            "treated as authority. Unknown authority preserves the conflict and requires human "
            "verification; approved sources are never used to approve a policy change."
        ),
    }


def conflict_owner(topics: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    """A single document owner named by the conflicting evidence, if unambiguous."""
    owners: dict[str, dict[str, Any]] = {}
    for topic in topics or []:
        assessment = topic.get("authority_assessment") or {}
        for participant in assessment.get("participants") or []:
            owner = _owner_value(participant.get("owner"))
            if owner:
                owners.setdefault(owner, participant)
    if len(owners) != 1:
        return None, None
    owner, participant = next(iter(owners.items()))
    # Point at the owner field's own location, not the page where the value
    # conflict happened to be detected.
    location = participant.get("owner_location") or participant.get("location")
    source = participant.get("source") or "the source"
    evidence = f"Document owner field in {source}"
    if location:
        evidence += f" ({location})"
    return owner, evidence


def source_authority_for_citation(
    detail: dict[str, Any],
    authority_map: dict[str, dict[str, Any]] | None,
) -> dict[str, Any] | None:
    source = _basename(detail.get("filename") or detail.get("documentName") or "")
    return (authority_map or {}).get(source)
