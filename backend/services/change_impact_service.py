"""Enterprise Change Impact & Risk Analyzer.

Advisory-only analysis of proposed changes and hypothetical scenarios against
the existing knowledge base. The service is read-only: it retrieves evidence
through the standard hybrid search stack (semantic + BM25 + RRF + rerank),
derives impacts from that evidence, and never mutates policies, records,
documents, permissions, or systems.

Every impact is traceable to the chunk that supports it and is classified as:

* ``confirmed``    — a scenario-named item is supported by relevant evidence
  in the same sentence or by a matching source title and relevant body content.
* ``inferred``     — retrieved evidence names the affected item but does not
  connect it to the change content.
* ``hypothetical`` — no evidence was retrieved for the affected item; the entry
  exists only because the scenario mentions it.
* ``unresolved``   — evidence is missing, ambiguous, or conflicting.

Risk scoring is a documented deterministic heuristic, not a probability model:

    contribution(i) = SEVERITY[impact_type]
                      * STATUS_WEIGHT[status]
                      * CONFIDENCE_WEIGHT[confidence]
    operational_risk_score = sum(contributions for unique confirmed or inferred
                                 business-entity relationships)

Evidence uncertainty is reported separately and never counted as operational
damage. Retrieved source documents are excluded from the business impact score.

The formula and every weight are echoed in each response so scores stay
explainable. Scores rank relative risk; they are not calibrated probabilities
and do not predict outcomes.
"""

from __future__ import annotations

import difflib
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from backend.config import settings
from backend.services import llm_service
from backend.services.retrieval_models import (
    RetrievalResult,
    RetrievedChunk,
    detect_conflicts,
    detail_from_chunk,
    evidence_situation,
    is_record_engine_chunk,
)

logger = logging.getLogger(__name__)

# ── Documented risk weights (echoed into every response) ────────────────────

SEVERITY: dict[str, float] = {
    "policy": 3.0,
    "system": 3.0,
    "integration": 2.5,
    "project": 2.5,
    "procedure": 2.0,
    "team": 1.5,
    "document": 1.0,
}
DEFAULT_SEVERITY = 2.0

STATUS_WEIGHT: dict[str, float] = {
    "confirmed": 1.0,
    "inferred": 0.6,
    # Hypothetical and unresolved findings describe uncertainty, not confirmed
    # operational damage. They are surfaced in evidence_confidence instead.
    "hypothetical": 0.0,
    "unresolved": 0.0,
}

CONFIDENCE_WEIGHT: dict[str, float] = {
    "high": 1.0,
    "medium": 0.75,
    "low": 0.5,
}

CONFLICT_PENALTY = 0.5
ASSUMPTION_BONUS = 0.25
MAX_ASSUMPTION_BONUS_COUNT = 8
SCOPE_BONUS = 1.0

_BROAD_SCOPE_RE = re.compile(
    r"\b(all|every|entire|company[- ]wide|organization[- ]wide|organisation[- ]wide|global|across all)\b",
    re.IGNORECASE,
)

RISK_LEVEL_BANDS: tuple[tuple[float, str], ...] = (
    (2.0, "low"),
    (5.0, "moderate"),
    (9.0, "high"),
)


def risk_level_for_score(score: float) -> str:
    level = "critical"
    for threshold, name in RISK_LEVEL_BANDS:
        if score < threshold:
            level = name
            break
    return level


RISK_FORMULA = (
    "contribution(i) = SEVERITY[impact_type] * STATUS_WEIGHT[status] * "
    "CONFIDENCE_WEIGHT[confidence]; operational_risk_score = sum(contributions) "
    "for unique business impacts classified confirmed or inferred. Conflicts, "
    "hypotheticals, unresolved evidence, assumptions, and broad scope are "
    "reported as evidence uncertainty and do not add operational damage; "
    "levels: <2 low, <5 moderate, <9 high, >=9 critical. "
    "Deterministic ranking heuristic — not a calibrated probability."
)

# ── Extraction constants ────────────────────────────────────────────────────

MAX_QUERIES = 6
MAX_ENTITIES = 12
MAX_CHANGES = 10
MAX_ACTIONS = 12
EVIDENCE_SNIPPET_CHARS = 320

_CHANGE_VERBS = (
    "change", "replace", "remove", "delete", "add", "introduce", "increase",
    "decrease", "reduce", "expand", "migrate", "deprecate", "retire", "update",
    "upgrade", "downgrade", "rename", "merge", "split", "extend", "revoke",
    "modify", "revise", "switch", "disable", "enable", "reassign", "relocate",
    "scale", "cut", "raise", "transfer", "terminate", "decommission",
    "suspend", "promote", "renew", "offboard", "deploy", "launch", "roll out",
)

_ASSUMPTION_MARKERS = (
    "assume", "assuming", "assumption", "suppose", "presume", "hypothetically",
    "hypothetical", "what if", "if we", "if the", "if this", "if it",
)

_CONSTRAINT_MARKERS = (
    "must", "cannot", "can't", "constraint", "required to", "no later than",
    "deadline", "within ", "should not", "must not", "is required", "are required",
    "policy requires", "compliance", "regulation", "mandat",
)

_STOPWORD_TERMS = frozenset(
    {
        "the", "and", "for", "with", "from", "that", "this", "will", "would",
        "shall", "should", "must", "have", "has", "had", "are", "were", "been",
        "being", "into", "onto", "under", "over", "their", "them", "they",
        "our", "your", "you", "its", "all", "any", "each", "per", "not", "but",
        "also", "than", "then", "when", "what", "which", "who", "whom", "how",
        "why", "where", "while", "after", "before", "during", "between", "both",
        "new", "old", "current", "proposed", "scenario", "change", "changes",
        "suppose", "assume", "assuming", "consider", "please", "let", "make",
    }
)

_PROPER_STOPWORDS = frozenset(
    {
        "The", "This", "That", "These", "Those", "If", "We", "Our", "When",
        "What", "Should", "Would", "Could", "Please", "Suppose", "Consider",
        "Assume", "Assuming", "Currently", "Proposed", "Scenario", "Change",
        "Note", "Also", "However", "There", "Their", "It", "Its", "As", "At",
        "In", "On", "For", "To", "With", "From", "And", "But", "Or", "So",
        "All", "Any", "Some", "Both", "Each", "Every", "No", "Not", "Do",
        "Does", "Did", "Will", "Shall", "May", "Can", "Must", "Has", "Have",
        "Had", "Is", "Are", "Was", "Were", "Be", "Been", "Being", "A", "An",
        "Which", "Who", "Whom", "Where", "Why", "How",
    }
)

# Impact-type signals, most specific first. Tuples of (impact_type, patterns)
# matched against document titles, filenames, and evidence text. These are
# generic domain signals, not scenario-specific answers.
_TYPE_SIGNALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("policy", ("policy", "policies", "guideline", "handbook", "compliance", "regulation")),
    ("integration", ("integration", "api", "webhook", "interface", "connector", "sync")),
    ("system", ("system", "platform", "infrastructure", "server", "database", "cluster", "service")),
    ("procedure", ("procedure", "process", "sop", "workflow", "runbook", "playbook", "checklist")),
    ("team", ("team", "department", "division", "directory", "employee", "staff", "roster", "org ")),
    ("project", ("project", "program", "portfolio", "milestone")),
    ("document", ()),
)

_OWNER_FIELD_RE = re.compile(
    r"^\s*(assigned team|owner|owner role|responsible team|reporting manager|manager|department|team)"
    r"\s*[:\-]\s*(.+?)\s*$",
    re.IGNORECASE,
)

_CODE_ENTITY_RE = re.compile(r"\b[A-Z]{2,6}-?\d{1,6}[A-Za-z]?\b")
_PROPER_PHRASE_RE = re.compile(
    r"\b(?:[A-Z][A-Za-z0-9&/]*)(?:[\s-]+(?:of|the|and|for|&|de)?[\s-]*[A-Z][A-Za-z0-9&/]*)*\b"
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+|\n+")
_WORD_RE = re.compile(r"[A-Za-z0-9]+")

_EXTRACTION_PROMPT = """You are analyzing a proposed change in an enterprise setting.
Extract structured elements from the scenario. Respond with ONLY a JSON object with exactly these keys:
{{
  "changes": ["explicit change statements"],
  "assumptions": ["assumptions stated or implied by the scenario"],
  "affected_entities": ["names of specific policies, teams, projects, systems, procedures, integrations or documents that could be affected"],
  "constraints": ["constraints the change must respect"],
  "search_queries": ["2-4 concise knowledge-base search queries to find evidence about the affected entities"]
}}

Scenario:
{scenario}

Rules: only extract what the scenario text supports; never invent entity names that do not appear in it; keep every list entry a single sentence."""


# ── Data structures ──────────────────────────────────────────────────────────


@dataclass
class ChangeElements:
    changes: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    search_queries: list[str] = field(default_factory=list)
    source: str = "heuristic"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clip(text: str, limit: int = EVIDENCE_SNIPPET_CHARS) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _stem(token: str) -> str:
    """Crude suffix strip so inflections compare equal ("transfers" ~ "transfer",
    "deployment" ~ "deploy", "terminating" ~ "termination"). Both sides of every
    term comparison are stemmed identically, so this only widens recall of
    exact-word matching; it cannot make unrelated words collide unless they
    share the >=4-char stem."""
    token = token.lower()
    if len(token) <= 3:
        return token
    for suffix in ("ations", "ation", "tions", "tion", "ments", "ment",
                   "ings", "ing", "ies", "ers", "er", "ed", "es", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            token = token[: len(token) - len(suffix)]
            break
    if len(token) > 5 and token.endswith("e"):
        token = token[:-1]
    if len(token) > 4 and token.endswith("at"):
        # "-ating"/"-ation" both reduce to the same stem ("terminating" ~
        # "termination" -> "termin").
        token = token[:-2]
    return token


def _content_terms(texts: list[str]) -> set[str]:
    tokens: set[str] = set()
    for text in texts:
        for token in _WORD_RE.findall((text or "").lower()):
            if len(token) > 2 and token not in _STOPWORD_TERMS:
                tokens.add(_stem(token))
    return tokens


# ── Scenario extraction ──────────────────────────────────────────────────────


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(text or "") if s.strip()]


def _heuristic_entities(text: str) -> list[str]:
    entities: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        candidate = re.sub(r"\s+", " ", candidate).strip(" .,:;-*?")
        # Sentence openings, change verbs, and connectors ride along with greedy phrase
        # matches ("Terminate the CNT001", "Assume the Cyber Security"); strip leading
        # stopword/verb tokens so the phrase is the entity itself.
        tokens = candidate.split()
        while tokens and (
            tokens[0].lower() in {"of", "the", "and", "for", "&", "de", "a", "an"}
            or tokens[0] in _PROPER_STOPWORDS
            or tokens[0].lower() in _CHANGE_VERBS
        ):
            tokens = tokens[1:]
        while tokens and (
            tokens[-1].lower() in {"which", "what", "who", "where", "when", "how", "why", "and", "or", "the", "of"}
            or tokens[-1] in _PROPER_STOPWORDS
        ):
            tokens = tokens[:-1]
        candidate = " ".join(tokens)
        if not candidate or len(candidate) < 2:
            return
        key = candidate.lower()
        if key in seen or key in _STOPWORD_TERMS:
            return
        if len(candidate.split()) > 5:
            return
        pattern = re.compile(rf"\b{re.escape(key)}\b")
        # Drop a candidate contained in an already-found entity (or containing
        # one): "Cyber" must not duplicate "Cyber Security".
        if any(pattern.search(existing.lower()) for existing in entities):
            return
        contained = [
            existing for existing in entities
            if re.search(rf"\b{re.escape(existing.lower())}\b", key)
            and not _CODE_ENTITY_RE.fullmatch(existing)
        ]
        if contained:
            for existing in contained:
                seen.discard(existing.lower())
                entities.remove(existing)
        seen.add(key)
        entities.append(candidate)

    for sentence in _sentences(text):
        for match in _CODE_ENTITY_RE.findall(sentence):
            _add(match)
        for match in _PROPER_PHRASE_RE.findall(sentence):
            tokens = match.split()
            if len(tokens) == 1:
                # Single capitalized tokens are handled by the mid-sentence scan
                # below so sentence openings do not become entities.
                continue
            if all(token in _PROPER_STOPWORDS for token in tokens):
                continue
            _add(match)
        # Mid-sentence single proper tokens: preceded by a lowercase word/comma.
        for match in re.finditer(r"(?<=[a-z,;])\s+([A-Z][a-z]{2,})\b", sentence):
            token = match.group(1)
            if token not in _PROPER_STOPWORDS:
                _add(token)
    return entities[:MAX_ENTITIES]


def _heuristic_extraction(scenario: str, diff_changes: list[str]) -> ChangeElements:
    sentences = _sentences(scenario)
    changes: list[str] = []
    assumptions: list[str] = []
    constraints: list[str] = []
    for sentence in sentences:
        lowered = sentence.lower()
        if any(verb.rstrip("e") in lowered for verb in _CHANGE_VERBS):
            changes.append(sentence)
        if any(marker in lowered for marker in _ASSUMPTION_MARKERS):
            assumptions.append(sentence)
        if any(marker in lowered for marker in _CONSTRAINT_MARKERS):
            constraints.append(sentence)
    elements = ChangeElements(
        changes=(diff_changes + changes)[:MAX_CHANGES],
        assumptions=assumptions[:MAX_CHANGES],
        entities=_heuristic_entities(scenario),
        constraints=constraints[:MAX_CHANGES],
        source="heuristic",
    )
    return elements


def _llm_extraction(scenario: str) -> ChangeElements | None:
    if not settings.change_impact_use_llm:
        return None
    try:
        raw = llm_service.generate_text(_EXTRACTION_PROMPT.format(scenario=scenario[:4000]))
    except Exception as exc:
        logger.warning("change_impact_llm_extraction_failed", extra={"error": str(exc)})
        return None
    parsed = llm_service.parse_json_response(raw)
    if not parsed:
        return None

    def _strings(key: str, limit: int) -> list[str]:
        values = parsed.get(key)
        if not isinstance(values, list):
            return []
        return [str(value).strip() for value in values if str(value).strip()][:limit]

    changes = _strings("changes", MAX_CHANGES)
    entities = _strings("affected_entities", MAX_ENTITIES)
    if not changes and not entities:
        return None
    return ChangeElements(
        changes=changes,
        assumptions=_strings("assumptions", MAX_CHANGES),
        entities=entities,
        constraints=_strings("constraints", MAX_CHANGES),
        search_queries=_strings("search_queries", 4),
        source="llm",
    )


def extract_change_elements(
    scenario: str,
    diff_changes: list[str] | None = None,
) -> ChangeElements:
    """LLM extraction with a deterministic heuristic fallback."""
    diff_changes = diff_changes or []
    extracted = _llm_extraction(scenario)
    if extracted is None:
        return _heuristic_extraction(scenario, diff_changes)
    if diff_changes:
        for change in reversed(diff_changes):
            if change not in extracted.changes:
                extracted.changes.insert(0, change)
        extracted.changes = extracted.changes[:MAX_CHANGES]
    return extracted


def diff_documents(current_text: str, proposed_text: str) -> list[str]:
    """Explicit change statements from old-vs-new document versions."""
    if not current_text or not proposed_text:
        return []
    old_words = _WORD_RE.findall(current_text)
    new_words = _WORD_RE.findall(proposed_text)
    matcher = difflib.SequenceMatcher(a=old_words, b=new_words, autojunk=False)
    changes: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        removed = " ".join(old_words[i1:i2])
        added = " ".join(new_words[j1:j2])
        if tag == "insert" and added:
            changes.append(f"Added: {added}")
        elif tag == "delete" and removed:
            changes.append(f"Removed: {removed}")
        elif removed and added:
            changes.append(f"Changed from '{removed}' to '{added}'")
    return changes[:MAX_CHANGES]


# ── Evidence retrieval ───────────────────────────────────────────────────────


def _build_queries(scenario: str, elements: ChangeElements) -> list[str]:
    queries: list[str] = []
    scenario_query = _clip(scenario, 512)
    if scenario_query:
        queries.append(scenario_query)
    for change in elements.changes[:3]:
        if change and change not in queries:
            queries.append(_clip(change, 256))
    # The scenario sentence dilutes a code-like entity ("CNT001") among generic
    # words, so register sections that name only the entity never rank. A
    # query of the entity name — and of the bare code itself, because LLM
    # extractors often wrap codes in compounds ("Vendor contract CNT001") —
    # retrieves every section that documents it. Not scenario-specific: the
    # queries are the extractor's own entities.
    for entity in elements.entities[:2]:
        if entity and entity.lower() not in {q.lower() for q in queries}:
            queries.append(_clip(entity, 128))
        for token in _CODE_ENTITY_RE.findall(entity):
            if token.lower() not in {q.lower() for q in queries}:
                queries.append(_clip(token, 128))
    for query in elements.search_queries:
        if query and query not in queries:
            queries.append(_clip(query, 256))
    # A second retrieval angle for staffing/resource decisions probes source
    # records beyond the named entities; it still goes through the same hybrid
    # retriever and does not select a person or assert that capacity exists.
    if _PERSON_CHANGE_RE.search(scenario) and _PERSON_ACTION_RE.search(scenario):
        resource_query = "employee allocation role skills project requirements milestones deadlines backup availability"
        if resource_query.lower() not in {query.lower() for query in queries}:
            queries.insert(1 if queries else 0, resource_query)
    # Heuristic fallback: when extraction produced no extra queries (no
    # entities, the change restates the scenario), retrieval runs on one
    # query only and the evidence pool narrows enough to miss related
    # documents. A keyword query of the change's own content words keeps the
    # pool broad without inventing terms.
    if len(queries) < 3 and elements.changes:
        counts: dict[str, int] = {}
        for change in elements.changes:
            for token in _WORD_RE.findall((change or "").lower()):
                if len(token) > 3 and token not in _STOPWORD_TERMS:
                    counts[token] = counts.get(token, 0) + 1
        keywords = [
            token
            for token, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        ][:8]
        keyword_query = " ".join(keywords)
        if keyword_query and keyword_query.lower() not in {q.lower() for q in queries}:
            queries.append(_clip(keyword_query, 256))
    return queries[:MAX_QUERIES]


def _retrieve_evidence(queries: list[str], collection_id: str) -> tuple[list[RetrievedChunk], list[str], str | None]:
    from backend.services.hybrid_search import hybrid_search_service

    use_semantic = settings.change_impact_use_semantic
    chunks_by_id: dict[str, RetrievedChunk] = {}
    errors: list[str] = []
    for query in queries:
        try:
            result: RetrievalResult = hybrid_search_service.retrieve(
                query,
                collection_id=collection_id,
                use_semantic=use_semantic,
            )
        except Exception as exc:
            logger.warning("change_impact_retrieval_failed", extra={"error": str(exc)})
            errors.append(str(exc))
            continue
        for chunk in result.chunks:
            if chunk.id not in chunks_by_id:
                chunks_by_id[chunk.id] = chunk
    if errors and not chunks_by_id:
        return [], queries, errors[0]

    def _rank(chunk: RetrievedChunk) -> float:
        return max(
            0.0,
            chunk.rerank_score or 0.0,
            (chunk.rrf_score or 0.0),
        )

    ordered = sorted(chunks_by_id.values(), key=_rank, reverse=True)
    return ordered, queries, None


# ── Impact derivation ────────────────────────────────────────────────────────


def _classify_impact_type(title: str, text: str) -> str:
    """Generic domain classification from document title first, content second."""
    title = (title or "").lower()
    text = (text or "").lower()
    for impact_type, patterns in _TYPE_SIGNALS:
        for pattern in patterns:
            if pattern in title:
                return impact_type
    for impact_type, patterns in _TYPE_SIGNALS:
        for pattern in patterns:
            if pattern in text:
                return impact_type
    return "document"


def _classify_chunk(chunk: RetrievedChunk) -> str:
    metadata = chunk.metadata or {}
    title = str(
        metadata.get("document_title") or metadata.get("title") or chunk.filename or ""
    )
    return _classify_impact_type(title, chunk.text or "")


def _chunk_terms(chunk: RetrievedChunk) -> set[str]:
    return _content_terms([chunk.text or ""])


def _citation_for(chunk: RetrievedChunk) -> dict:
    detail = detail_from_chunk(chunk)
    return {
        "id": chunk.id,
        "documentName": detail["documentName"],
        "filename": detail["filename"],
        # The CIA preview route accepts the registry filename, not a client
        # supplied disk path. Keep internal storage paths out of this API.
        "path": _source_basename(detail["filename"]),
        "location": detail["location"],
        "pageNumber": detail["pageNumber"],
        "source_type": detail["source_type"],
        "chunk_id": detail["chunk_id"],
    }


def _owner_from_evidence(chunk: RetrievedChunk) -> tuple[str | None, str | None]:
    field_names = r"assigned team|owner role|responsible team|owner|reporting manager|manager|department|team"
    next_field = r"employee\s*id|project\s*(?:id|name)|role|allocation|status|email"
    match = re.search(
        rf"\b({field_names})\s*[:\-]\s*(.+?)(?=\s+(?:{next_field})\s*[:=]|\s*\n|$)",
        chunk.text or "",
        re.IGNORECASE,
    )
    if match:
        value = match.group(2).strip().strip(".")
        if value:
            field_name = match.group(1).strip().title()
            return value, f"{field_name} field in {chunk.filename}"
    return None, None


def _team_from_evidence(chunk: RetrievedChunk) -> tuple[str | None, str | None]:
    """Return only an explicitly assigned organizational team from a person row.

    A person's name or manager field must not become an action owner, while a
    clearly labeled team association can still be surfaced with its source.
    """
    match = re.search(
        r"\bassigned team\s*[:\-]\s*(.+?)(?=\s+(?:employee\s*id|project\s*(?:id|name)|role|allocation|status|email)\s*[:=]|\s*\n|$)",
        chunk.text or "",
        re.IGNORECASE,
    )
    if match and match.group(1).strip():
        return match.group(1).strip().strip("."), f"Assigned Team field in {chunk.filename}"
    return None, None


def _source_basename(filename: str) -> str:
    return re.split(r"[/\\]", filename or "Unknown")[-1]


def _impact_entry(
    impact_id: str,
    affected_item: str,
    impact_type: str,
    status: str,
    confidence: str,
    confidence_reason: str,
    reason: str,
    chunk: RetrievedChunk | None,
    link_terms: set[str],
    conflict_sources: set[str],
    evidence_text: str | None = None,
    text_override: str | None = None,
    item_kind: str = "business_entity",
    related_to: str | None = None,
) -> dict:
    if evidence_text is not None:
        evidence = _clip(evidence_text)
    elif chunk is not None:
        evidence = _evidence_snippet(chunk, link_terms, text_override=text_override)
    else:
        evidence = None
    entry = {
        "id": impact_id,
        "affected_item": affected_item,
        "item_kind": item_kind,
        "related_to": related_to,
        "impact_type": impact_type,
        "status": status,
        "confidence": confidence,
        "confidence_reason": confidence_reason,
        "reason": reason,
        "evidence": evidence,
        "chunk_id": chunk.id if chunk is not None else None,
        "citation": _citation_for(chunk) if chunk is not None else None,
        "matched_change_terms": sorted(link_terms)[:8],
        "conflict": bool(
            chunk is not None
            and _source_basename(chunk.filename or "") in conflict_sources
        ),
        "unresolved_assumptions": [],
    }
    return entry


def _link_change_terms(
    chunks: list[RetrievedChunk],
    change_terms: set[str],
) -> dict[str, set[str]]:
    """Change terms each chunk's text shares, for confirmed-link decisions."""
    links: dict[str, set[str]] = {}
    for chunk in chunks:
        links[chunk.id] = change_terms & _chunk_terms(chunk)
    return links


def _max_sentence_links(chunk: RetrievedChunk, link_terms: set[str]) -> int:
    """Largest number of the change's own terms that co-occur in a single
    sentence of the chunk. Terms that only appear in unrelated sentences
    ("backup approver" + leave "days") do not evidence a document about the
    change; terms the document discusses together do."""
    best = 0
    for sentence in _sentences(chunk.text or ""):
        overlap = len(link_terms & _content_terms([sentence]))
        if overlap > best:
            best = overlap
            if best >= 3:
                break
    return best


def _entity_change_directly_supported(
    chunk: RetrievedChunk,
    entity: str,
    scenario_lower: str,
    change_terms: set[str],
) -> bool:
    """Require the scenario-named entity and change-specific evidence together.

    This prevents generic co-occurrence (for example, a policy row that merely
    mentions the word "days") from upgrading an entity to confirmed. A matching
    document title can identify the subject while a relevant body sentence
    supplies the documented value or requirement.
    """
    entity_pattern = re.compile(re.escape(entity.lower()), re.IGNORECASE)
    if not entity_pattern.search(scenario_lower):
        return False
    entity_terms = _content_terms([entity])
    change_specific_terms = change_terms - entity_terms
    if not change_specific_terms:
        return False
    sentences = _sentences(chunk.text or "")
    if any(
        entity_pattern.search(sentence)
        and bool(change_specific_terms & _content_terms([sentence]))
        for sentence in sentences
    ):
        return True
    metadata = chunk.metadata or {}
    title = str(metadata.get("document_title") or metadata.get("title") or chunk.document_title or "")
    return bool(
        title
        and entity_pattern.search(title)
        and any(change_specific_terms & _content_terms([sentence]) for sentence in sentences)
    )


# Name lines tolerate OCR/markdown/JSON wrapping ("**Name:** Ananya Rao",
# '"name": "Navya Sharma",') as well as plain "Employee Name: Diya Nair".
_PERSON_NAME_LINE_RE = re.compile(
    r"(?:^|\s)[*_>\"'\-]*(?:employee\s+name|full\s+name|name)[*_>\"'\s]*:"
    r"\s*[*_\"'\s]*(.+?)(?=\s+(?:employee\s*id|official\s*email|email|department|"
    r"reporting\s*manager|manager|role|assigned\s*team)\s*[:=]|\s*\n|$)",
    re.IGNORECASE | re.MULTILINE,
)
_PERSON_FIELD_RE = re.compile(
    r"(?:^|\s)[*_>\"'\-]*(?:employee\s*id|official\s*email|email|department"
    r"|reporting\s*manager|manager|role|assigned\s*team)[*_>\"'\s]*:",
    re.IGNORECASE | re.MULTILINE,
)


def _is_person_record(chunk: RetrievedChunk) -> bool:
    """A structured row about one identified person (directory/allocation row,
    including OCR'd ID cards and JSON employee records).

    Such a record is evidence that the org structure exists — never evidence
    that the person in it is the subject of a hypothetical scenario. The name
    line alone is not enough: a second identifying field must be present."""
    text = chunk.text or ""
    return bool(_PERSON_NAME_LINE_RE.search(text) and _PERSON_FIELD_RE.search(text))


def _is_incident_record(chunk: RetrievedChunk) -> bool:
    """A structured row from an incident log or incident tracking system.

    Such a record is evidence of a historical incident — never evidence that
    a hypothetical scenario describes that same incident unless the scenario
    explicitly names the incident ID."""
    text = chunk.text or ""
    metadata = chunk.metadata or {}
    # Check for incident ID field and typical incident fields
    has_incident_id = bool(re.search(r"Incident ID:\s*INC\d", text, re.IGNORECASE))
    has_incident_fields = any(
        marker in text.lower()
        for marker in ("incident id:", "type:", "severity:", "status:", "date:")
    )
    # Check filename or document title for incident keywords
    filename = (chunk.filename or "").lower()
    title = str(metadata.get("document_title") or "").lower()
    is_incident_doc = "incident" in filename or "incident" in title
    return has_incident_id or (has_incident_fields and is_incident_doc)


def _person_names_in_evidence(chunks: list[RetrievedChunk]) -> set[str]:
    names: set[str] = set()
    for chunk in chunks:
        for match in _PERSON_NAME_LINE_RE.finditer(chunk.text or ""):
            name = match.group(1).strip().strip(" .\"',")
            if 2 <= len(name) <= 60:
                names.add(name.lower())
    return names


_PERSON_FILTER_FIELD_RE = re.compile(
    r"(?:employee\s*name|full\s*name|\bname|employee\s*id|\bid|official\s*email|email|reporting\s*manager|manager)\s*:",
    re.IGNORECASE,
)


def _filter_person_text(text: str, allowed_names: set[str], allowed_ids: set[str]) -> str:
    """Filter out person-identifying lines (names, IDs, emails, managers) from
    person records when the scenario does not explicitly name that person."""
    lines = (text or "").splitlines()
    filtered_lines = []
    for line in lines:
        if " - " in line:
            parts = line.split(" - ")
            kept_parts = []
            for part in parts:
                if _PERSON_FILTER_FIELD_RE.search(part):
                    part_lower = part.lower()
                    if any(name in part_lower for name in allowed_names) or any(id_ in part_lower for id_ in allowed_ids):
                        kept_parts.append(part)
                else:
                    kept_parts.append(part)
            if kept_parts:
                filtered_lines.append(" - ".join(kept_parts))
        else:
            if _PERSON_FILTER_FIELD_RE.search(line):
                line_lower = line.lower()
                if any(name in line_lower for name in allowed_names) or any(id_ in line_lower for id_ in allowed_ids):
                    filtered_lines.append(line)
            else:
                filtered_lines.append(line)
    return "\n".join(filtered_lines)


_PERSON_CHANGE_RE = re.compile(
    r"\b(?:employee|staff\s*member|worker|person|individual|contractor)\b",
    re.IGNORECASE,
)
_PERSON_ACTION_RE = re.compile(
    r"\b(?:transfer|reassign|terminat|promot|demot|offboard|onboard|resign|relocat)\w*",
    re.IGNORECASE,
)
_RESOURCE_SCENARIO_RE = re.compile(
    r"\b(?:employee|staff|resource|allocation|reassign|transfer|workload|capacity)\w*\b",
    re.IGNORECASE,
)
_EMPLOYEE_ID_RE = re.compile(r"\bEMP[- ]?\d{2,8}\b", re.IGNORECASE)
_ALLOCATION_FIELD_RE = re.compile(
    r"\b(?:allocation(?:\s+percentage)?|allocated)\s*[:=]\s*(\d{1,3}(?:\.\d+)?)\s*%?",
    re.IGNORECASE,
)
_STATUS_FIELD_RE = re.compile(r"^\s*(?:assignment\s+)?status\s*[:=]\s*([^\r\n]+)", re.IGNORECASE | re.MULTILINE)
_INCIDENT_ID_RE = re.compile(r"\bINC\d{1,6}\b", re.IGNORECASE)
_HISTORICAL_MARKERS = re.compile(
    r"\b(?:historical|previous|past|earlier|former|old|prior|existing|recorded|logged|resolved)\b",
    re.IGNORECASE,
)


def _resource_conflict_analysis(scenario: str, chunks: list[RetrievedChunk]) -> dict:
    """Assess only allocation facts explicitly tied to a scenario-named person.

    Missing identity or incomplete status is reported as unable to determine;
    unused percentage is never interpreted as available capacity.
    """
    if not _RESOURCE_SCENARIO_RE.search(scenario or ""):
        return {"status": "NOT APPLICABLE", "records": [], "missing_information": []}

    scenario_lower = (scenario or "").lower()
    mentioned_ids = {value.lower().replace(" ", "-") for value in _EMPLOYEE_ID_RE.findall(scenario or "")}
    targeted_records = []
    for chunk in chunks:
        if not _is_person_record(chunk):
            continue
        text = chunk.text or ""
        id_match = re.search(r"\bEmployee\s*ID\s*:\s*(EMP[- ]?\d{2,8})\b", text, re.IGNORECASE)
        name_match = _PERSON_NAME_LINE_RE.search(text)
        record_id = id_match.group(1).lower().replace(" ", "-") if id_match else None
        name = name_match.group(1).strip() if name_match else None
        # Directory names are eligible only when the user explicitly named them.
        explicitly_named = bool(
            (record_id and record_id in mentioned_ids)
            or (name and name.lower() in scenario_lower)
        )
        if not explicitly_named:
            continue
        allocation_match = _ALLOCATION_FIELD_RE.search(text)
        status_match = _STATUS_FIELD_RE.search(text)
        record_status = status_match.group(1).strip() if status_match else None
        active = bool(record_status and re.search(r"\bactive\b", record_status, re.IGNORECASE))
        project_match = re.search(r"^\s*(?:project(?:\s+name)?|assigned\s+project)\s*[:=]\s*([^\r\n]+)", text, re.IGNORECASE | re.MULTILINE)
        targeted_records.append({
            "employee_id": record_id,
            "employee_name": name,
            "project": project_match.group(1).strip() if project_match else None,
            "allocation_percent": float(allocation_match.group(1)) if allocation_match else None,
            "record_status": record_status,
            "active_status_verified": active,
            "citation": _citation_for(chunk),
            "evidence": _evidence_snippet(chunk, set()),
        })

    if not mentioned_ids and not targeted_records:
        return {
            "status": "UNABLE TO DETERMINE",
            "records": [],
            "missing_information": ["The employee subject has not been identified in the scenario."],
            "explanation": "No employee is selected from unrelated directory or allocation rows.",
        }
    if not targeted_records:
        return {
            "status": "UNABLE TO DETERMINE",
            "records": [],
            "missing_information": ["A matching allocation record was not retrieved for the named employee."],
            "explanation": "No capacity or conflict conclusion can be drawn without a matching record.",
        }

    verified_active = [record for record in targeted_records if record["active_status_verified"]]
    with_allocation = [record for record in verified_active if record["allocation_percent"] is not None]
    if with_allocation and any(record["allocation_percent"] > 0 for record in with_allocation):
        status = "POTENTIAL CONFLICT"
        explanation = (
            "The retrieved record shows an active allocation. This is a potential conflict only; "
            "retrieved rows may be incomplete, and the record does not prove reassignment is "
            "impossible or that any unallocated percentage is available."
        )
        missing = []
    else:
        status = "UNABLE TO DETERMINE"
        explanation = "The retrieved allocation evidence does not establish current active capacity."
        missing = ["Current allocation percentage and verified active assignment status."]
    return {
        "status": status,
        "records": targeted_records,
        "missing_information": missing,
        "explanation": explanation,
    }

# Relationship wording that introduces the object(s) of a documented dependency.
# Candidates are only read from the span after such a phrase, so co-mentions in
# the same sentence that carry no relationship ("also reviewed X") spawn nothing.
_RELATION_PHRASE_RE = re.compile(
    r"(?:supports|supported\s+by|depends\s+on|dependent\s+on|requires|integrates\s+with"
    r"|connected\s+to|linked\s+to|assigned\s+to|owned\s+by|used\s+by|used\s+for"
    r"|applies\s+to|applicable\s+projects?|relates\s+to|relevant\s+projects?)"
    r"\s*[:-]?\s+",
    re.IGNORECASE,
)


def _related_items_in_sentence(sentence: str, entity: str) -> list[str]:
    """Items the evidence documents as related to `entity` via relationship
    wording ("CNT001 supports PRJ001 Project Alpha and PRJ002 Project Orion")."""
    entity_key = entity.lower()
    entity_pattern = re.compile(rf"\b{re.escape(entity_key)}\b")
    items: list[str] = []
    item_keys: set[str] = set()
    for match in _RELATION_PHRASE_RE.finditer(sentence):
        span = sentence[match.end():]
        for candidate in _candidate_items(span):
            candidate_key = candidate.lower()
            if entity_pattern.fullmatch(candidate_key):
                continue
            if candidate_key in entity_key or entity_key in candidate_key:
                continue
            if candidate_key not in item_keys:
                item_keys.add(candidate_key)
                items.append(candidate)
    return items[:4]


def _candidate_items(text: str) -> list[str]:
    """Proper-name/code candidates in `text`, containment-deduplicated. Phrases
    are collected before bare codes so "PRJ001 Project Alpha" survives instead
    of collapsing to "PRJ001", and connector-joined lists ("A and B") split
    into their items."""
    candidates: list[str] = []
    for match in _PROPER_PHRASE_RE.findall(text):
        if len(match.split()) >= 2:
            for part in re.split(r"\s+(?:and|or)\s+", match.strip(" .,:;-*")):
                if len(part.split()) >= 2:
                    _add_candidate(candidates, part)
    for match in _CODE_ENTITY_RE.findall(text):
        _add_candidate(candidates, match)
    return candidates


def _add_candidate(candidates: list[str], candidate: str) -> None:
    candidate = re.sub(r"\s+", " ", candidate).strip(" .,:;-*&")
    if not candidate or len(candidate) < 2:
        return
    key = candidate.lower()
    pattern = re.compile(rf"\b{re.escape(key)}\b")
    if any(pattern.search(existing.lower()) for existing in candidates):
        return
    contained = [
        existing for existing in candidates
        if re.search(rf"\b{re.escape(existing.lower())}\b", key)
    ]
    for existing in contained:
        candidates.remove(existing)
    candidates.append(candidate)


_RUNNING_HEADER_RE = re.compile(r"page \d+ of \d+|synthetic working|internal review copy", re.IGNORECASE)


def _is_running_header(sentence: str) -> bool:
    """PDF running-header/boilerplate sentences ("Page 2 of 5 ... Document ID ...")
    carry document-title words that collide with change terms but say nothing
    about the change; they are considered only when nothing else matches."""
    return bool(_RUNNING_HEADER_RE.search(sentence or ""))


def _evidence_snippet(
    chunk: RetrievedChunk,
    link_terms: set[str],
    text_override: str | None = None,
) -> str:
    """The sentences of the chunk that carry the change's own terms, so the
    cited evidence shows the documented content (the retention control, the
    dependency sentence) rather than the document header. When the matching
    text is longer than the snippet budget, the window is the one containing
    the most distinct change terms so a header word ("Plan") cannot pull the
    clip away from the operative sentence."""
    raw_text = text_override if text_override is not None else (chunk.text or "")
    text = re.sub(r"\s+", " ", raw_text).strip()
    if not text:
        return ""
    sentences = _sentences(text)
    if link_terms and sentences:

        def _rank_key(item: tuple[int, str]) -> tuple[int, int]:
            index, sentence = item
            return (-len(link_terms & _content_terms([sentence])), index)

        ranked = sorted(
            [item for item in enumerate(sentences)
             if link_terms & _content_terms([item[1]]) and not _is_running_header(item[1])],
            key=_rank_key,
        )
        if not ranked:
            ranked = sorted(
                [item for item in enumerate(sentences)
                 if link_terms & _content_terms([item[1]])],
                key=_rank_key,
            )
        if ranked:
            chosen = sorted(ranked[:2])
            joined = " ".join(sentence for _, sentence in chosen)
            if len(joined) > EVIDENCE_SNIPPET_CHARS:
                lowered = joined.lower()
                best_start = 0
                best_key = (-1, 0)
                for pos in sorted({
                    lowered.find(term) for term in link_terms
                    if lowered.find(term) >= 0
                }):
                    start = max(0, pos - 60)
                    window = joined[start:start + EVIDENCE_SNIPPET_CHARS]
                    window_terms = _content_terms([window])
                    present = link_terms & window_terms
                    frequency = sum(lowered.count(term) for term in present)
                    key = (len(present), frequency)
                    if key > best_key:
                        best_key, best_start = key, start
                return _clip(joined[best_start:best_start + EVIDENCE_SNIPPET_CHARS])
            return _clip(joined)
    return _clip(text)


def _confidence_for(status: str, link_count: int, chunk: RetrievedChunk | None) -> tuple[str, str]:
    if status == "confirmed":
        if link_count >= 2:
            return "high", "evidence names the item and shares multiple change terms"
        if chunk is not None and is_record_engine_chunk(chunk):
            return "high", "structured record evidence links the item to the change"
        return "medium", "evidence names the item and one change term"
    if status == "inferred":
        if chunk is not None and is_record_engine_chunk(chunk):
            return "medium", "structured record names the item without linking it to the change"
        return "low", "evidence names the item but never connects it to the change content"
    if status == "unresolved":
        return "low", "evidence is missing, ambiguous, or contradictory"
    if status == "hypothetical":
        return "low", "possible consequence only; source evidence does not establish it"
    return "low", "evidence is missing, ambiguous, or contradictory"


def build_impact_map(
    elements: ChangeElements,
    chunks: list[RetrievedChunk],
    conflicts: list | None = None,
    scenario: str = "",
) -> tuple[list[dict], list[dict]]:
    """Derive the traceable impact map from extracted elements and evidence.

    Returns ``(impacts, conflicts)`` where conflicts is the compact conflict
    topic list. Items the scenario mentions without any retrieved evidence
    become ``hypothetical`` entries inside the map — they are never marked
    confirmed and carry no citation. Pass precomputed conflicts to keep the
    scoping decision (which chunks are relevant) in one place.
    """
    change_terms = _content_terms(elements.changes)
    links = _link_change_terms(chunks, change_terms)
    if conflicts is None:
        conflicts = detect_conflicts(chunks)
    # Impacts drawing on a source that participates in a conflict inherit the
    # conflict: their evidence cannot be trusted until the sources agree.
    conflict_sources = {
        statement["source"]
        for conflict in conflicts
        for statement in conflict.statements
    }
    conflict_topics = [
        {
            "topic": conflict.topic,
            "sources": sorted({statement["source"] for statement in conflict.statements}),
        }
        for conflict in conflicts
    ]

    scenario_text = scenario or " ".join(elements.changes)
    scenario_lower = scenario_text.lower()
    evidence_names = _person_names_in_evidence(chunks)
    allowed_names = {name for name in evidence_names if name in scenario_lower}
    for entity in elements.entities:
        if entity.lower() in evidence_names:
            allowed_names.add(entity.lower())
    allowed_ids = {token.lower() for token in _CODE_ENTITY_RE.findall(scenario_text)}
    for entity in elements.entities:
        for token in _CODE_ENTITY_RE.findall(entity):
            allowed_ids.add(token.lower())

    impacts: list[dict] = []
    seen_items: dict[tuple[str, str, str], dict] = {}
    counter = 0

    def _register(entry: dict) -> None:
        nonlocal counter
        key = (entry["affected_item"].lower(), entry["impact_type"], entry.get("item_kind", "business_entity"))
        existing = seen_items.get(key)
        if existing is not None:
            # If any duplicate source is contradictory, preserve that uncertainty
            # rather than letting whichever chunk happened to rank first win.
            if entry.get("conflict"):
                existing["status"] = "unresolved"
                existing["confidence"] = "low"
                existing["confidence_reason"] = "conflicting source records need reconciliation"
                existing["conflict"] = True
                existing["reason"] = "conflicting retrieved evidence prevents a supported conclusion"
            return
        seen_items[key] = entry
        counter += 1
        entry["id"] = f"IMP-{counter:03d}"
        impacts.append(entry)

    registered_keys: set[str] = set()

    for entity in elements.entities:
        entity_pattern = re.compile(re.escape(entity.lower()), re.IGNORECASE)
        matches = [chunk for chunk in chunks if entity_pattern.search(chunk.text or "")]
        matched_by = "phrase"
        if not matches:
            # Compound scenario entities ("Vendor contract CNT001") rarely occur
            # verbatim in evidence. Fall back to chunks containing every
            # significant token of the entity before calling it unevidenced.
            # Tokens must be >=5 characters: short generic tokens ("data",
            # "team") collide across unrelated documents and would promote
            # word-overlap to a false "named in evidence" match.
            entity_tokens = [
                _stem(token)
                for token in _WORD_RE.findall(entity.lower())
                if len(token) >= 5 and token not in _STOPWORD_TERMS
            ]
            if len(entity_tokens) >= 2:
                matches = [
                    chunk for chunk in chunks
                    if all(token in _chunk_terms(chunk) for token in entity_tokens)
                ]
                matched_by = "tokens"
        if not matches:
            confidence, confidence_reason = _confidence_for("unresolved", 0, None)
            _register(
                _impact_entry(
                    "", entity, _classify_impact_type(entity, entity),
                    "unresolved",
                    confidence,
                    confidence_reason,
                    "mentioned in the scenario, but no retrieved evidence verifies the entity or its relationship",
                    None,
                    set(),
                    set(),
                )
            )
            registered_keys.add(entity.lower())
            continue
        best = max(
            matches,
            key=lambda chunk: (
                len(links.get(chunk.id, set())),
                max(chunk.rerank_score or 0.0, chunk.rrf_score or 0.0),
            ),
        )
        linked = links.get(best.id, set())
        explicitly_named = bool(re.search(rf"\b{re.escape(entity.lower())}\b", scenario_lower))
        direct_support = _entity_change_directly_supported(
            best, entity, scenario_lower, change_terms
        )
        # Lexical overlap can support discovery, but confirmation requires the
        # explicit scenario entity plus change-specific evidence in a matching
        # sentence or a matching document title and relevant body evidence.
        status = "confirmed" if linked and direct_support else "inferred"
        confidence, confidence_reason = _confidence_for(status, len(linked), best)
        person_record = _is_person_record(best)
        incident_record = _is_incident_record(best)
        text_override = None
        is_explicit_incident_ref = _INCIDENT_ID_RE.search(scenario_lower) and entity.lower() in scenario_lower

        if person_record:
            text_override = _filter_person_text(best.text or "", allowed_names, allowed_ids)
            # A directory row proves the org entry exists — never that the
            # person in the row is the subject of this scenario.
            reason = (
                f"evidence names {entity} in a structured person record "
                f"({'token' if matched_by == 'tokens' else 'phrase'} match); the record "
                "does not identify anyone as the subject of this scenario"
            )
            if confidence == "high":
                confidence, confidence_reason = (
                    "medium",
                    "evidence is a person record; it supports the organizational "
                    "entry, not an affected individual",
                )
        elif incident_record and not is_explicit_incident_ref:
            # Historical incident record, but scenario doesn't explicitly reference it
            # Label it as historical to prevent conflation with hypothetical scenario
            text_override = None  # Don't filter incident record text
            reason = (
                f"evidence names {entity} in a historical incident record "
                f"({'token' if matched_by == 'tokens' else 'phrase'} match); this is a "
                "historical incident and is not the hypothetical scenario described"
            )
            # Downgrade status to inferred since it's not directly linked to the hypothetical change
            if status == "confirmed":
                status = "inferred"
                confidence, confidence_reason = (
                    "low",
                    "evidence is a historical incident record; it provides context "
                    "but is not the hypothetical scenario",
                )
        elif linked and direct_support:
            reason = (
                f"evidence links {entity} to the change via: {', '.join(sorted(linked)[:5])}"
            )
        elif linked and not explicitly_named:
            reason = (
                f"evidence shares change terms with {entity}, but the entity was not explicitly "
                "named in the scenario; treat the relationship as inferred"
            )
        else:
            reason = f"evidence names {entity} but does not connect it to the change content"
        if _source_basename(best.filename or "") in conflict_sources:
            status = "unresolved"
            confidence = "low"
            confidence_reason = "the supporting source participates in a detected evidence conflict"
            reason = "conflicting evidence prevents confirming this relationship until the sources are reconciled"
        _register(
            _impact_entry(
                "", entity, _classify_chunk(best), status, confidence,
                confidence_reason, reason, best, linked, conflict_sources,
                text_override=text_override,
            )
        )
        registered_keys.add(entity.lower())

        # Documented dependency discovery: evidence that states a relationship
        # ("CNT001 supports PRJ001 Project Alpha and PRJ002 Project Orion")
        # surfaces the related items so the register's own pointers are used
        # instead of unrelated rows. Every retrieved chunk naming the entity is
        # scanned — compound entities ("Vendor contract CNT001") also match via
        # their code token, because register sections refer to the bare code.
        # Co-mention without relationship wording spawns nothing, and
        # dependence stays inferred — the register itself says these pointers
        # indicate where to investigate, not proof.
        if linked:
            discovery_patterns = [entity_pattern] + [
                re.compile(rf"\b{re.escape(token)}\b", re.IGNORECASE)
                for token in _CODE_ENTITY_RE.findall(entity)
            ]
            related: list[tuple[str, RetrievedChunk, str]] = []
            discovery_chunks = [
                chunk for chunk in chunks
                if any(pattern.search(chunk.text or "") for pattern in discovery_patterns)
            ][:6]
            for evidence_chunk in discovery_chunks:
                if _is_person_record(evidence_chunk):
                    continue
                if _is_incident_record(evidence_chunk):
                    # Skip historical incident records for dependency discovery
                    # to prevent them from spawning related items in hypothetical scenarios
                    continue
                for sentence in _sentences(evidence_chunk.text or ""):
                    if not any(pattern.search(sentence) for pattern in discovery_patterns):
                        continue
                    for item in _related_items_in_sentence(sentence, entity):
                        if item.lower() not in registered_keys:
                            related.append((item, evidence_chunk, sentence))
                            registered_keys.add(item.lower())
            for item, evidence_chunk, rel_sentence in related[:4]:
                item_confidence, item_reason_text = _confidence_for("inferred", 0, evidence_chunk)
                _register(
                    _impact_entry(
                        "", item, _classify_impact_type(item, item), "inferred",
                        item_confidence, item_reason_text,
                        f"named in a documented relationship with {entity} in "
                        f"{evidence_chunk.filename}; the relationship indicates where to "
                        "investigate and is not proof of operational dependence",
                        evidence_chunk, set(), conflict_sources,
                        evidence_text=rel_sentence,
                        related_to=entity,
                    )
                )

    # Supporting documents remain represented as sources, not affected
    # business entities. The caller separates these entries before scoring and
    # presenting the business impact map.
    docs_with_change: dict[str, RetrievedChunk] = {}
    for chunk in chunks:
        linked = links.get(chunk.id) or set()
        if (
            len(linked) >= 2
            and _max_sentence_links(chunk, linked) >= 2
            and (chunk.filename or "") not in docs_with_change
        ):
            docs_with_change[chunk.filename or "Unknown"] = chunk
    for filename, chunk in docs_with_change.items():
        linked = links.get(chunk.id, set())
        source_conflicted = _source_basename(chunk.filename or "") in conflict_sources
        source_status = "unresolved" if source_conflicted else "confirmed"
        confidence, confidence_reason = _confidence_for(source_status, len(linked), chunk)
        text_override = None
        if _is_person_record(chunk):
            text_override = _filter_person_text(chunk.text or "", allowed_names, allowed_ids)
        # Note: incident records are NOT filtered here because they may contain
        # relevant incident response procedures and policies that apply to hypothetical scenarios
        _register(
            _impact_entry(
                "", filename, _classify_chunk(chunk), source_status, confidence, confidence_reason,
                f"document content intersects the change via: {', '.join(sorted(linked)[:5])}",
                chunk, linked, conflict_sources,
                text_override=text_override,
                item_kind="evidence_source",
            )
        )

    return impacts, conflict_topics


# ── Risk scoring ─────────────────────────────────────────────────────────────


def score_risk(
    impacts: list[dict],
    conflicts: list[dict],
    assumptions: list[str],
    scenario_text: str = "",
) -> dict:
    contributions = []
    total = 0.0
    uncertainty_items: list[str] = []
    seen_relationships: set[tuple[str, str, str]] = set()
    for impact in impacts:
        if impact.get("item_kind", "business_entity") == "evidence_source":
            continue
        relationship_key = (
            str(impact.get("affected_item", "")).strip().lower(),
            str(impact.get("impact_type", "document")).strip().lower(),
            str(impact.get("related_to", "")).strip().lower(),
        )
        if relationship_key in seen_relationships:
            continue
        seen_relationships.add(relationship_key)
        if impact.get("status") not in {"confirmed", "inferred"}:
            if impact.get("affected_item"):
                uncertainty_items.append(impact["affected_item"])
            continue
        severity = SEVERITY.get(impact["impact_type"], DEFAULT_SEVERITY)
        status_weight = STATUS_WEIGHT.get(impact["status"], 0.0)
        confidence_weight = CONFIDENCE_WEIGHT.get(impact["confidence"], 0.5)
        contribution = round(severity * status_weight * confidence_weight, 4)
        total += contribution
        contributions.append(
            {
                "impact_id": impact["id"],
                "affected_item": impact["affected_item"],
                "severity": severity,
                "status_weight": status_weight,
                "confidence_weight": confidence_weight,
                "status": impact["status"],
                "citation": impact.get("citation"),
                "evidence": impact.get("evidence"),
                "conflict_penalty": 0.0,
                "contribution": round(contribution, 4),
            }
        )
    # Assumptions and broad scope are disclosed separately; neither is evidence
    # of operational damage and therefore neither increases this score.
    assumption_bonus = 0.0
    scope_bonus = 0.0
    risk_score = round(total, 4)
    if conflicts:
        evidence_confidence = "conflicting"
    elif uncertainty_items or assumptions:
        evidence_confidence = "partial" if total else "limited"
    elif contributions:
        evidence_confidence = "strong"
    else:
        evidence_confidence = "insufficient"
    status_counts = {status: 0 for status in ("confirmed", "inferred", "hypothetical", "unresolved")}
    counted_relationships: set[tuple[str, str, str]] = set()
    for impact in impacts:
        if impact.get("item_kind", "business_entity") == "evidence_source":
            continue
        status = impact.get("status")
        key = (
            str(impact.get("affected_item", "")).strip().lower(),
            str(impact.get("impact_type", "document")).strip().lower(),
            str(impact.get("related_to", "")).strip().lower(),
        )
        if status in status_counts and key not in counted_relationships:
            status_counts[status] += 1
            counted_relationships.add(key)
    return {
        "score": risk_score,
        "operational_risk_score": risk_score,
        "level": risk_level_for_score(risk_score),
        "formula": RISK_FORMULA,
        "weights": {
            "severity": SEVERITY,
            "status": STATUS_WEIGHT,
            "confidence": CONFIDENCE_WEIGHT,
            "conflict_penalty": 0.0,
            "assumption_bonus": 0.0,
            "max_assumption_bonus_count": 0,
            "scope_bonus": 0.0,
        },
        "contributions": contributions,
        "status_counts": status_counts,
        "conflict_penalty_total": 0.0,
        "assumption_bonus": assumption_bonus,
        "scope_bonus": scope_bonus,
        "conflicts_detected": len(conflicts),
        "evidence_confidence": evidence_confidence,
        "evidence_uncertainty": {
            "unresolved_or_hypothetical_items": list(dict.fromkeys(uncertainty_items)),
            "unresolved_assumption_count": len(assumptions),
            "conflict_count": len(conflicts),
            "note": "Evidence uncertainty is reported separately and does not increase operational risk.",
        },
        "note": (
            "Deterministic heuristic over unique, evidence-supported business impacts. "
            "Scores rank relative operational risk; missing evidence and assumptions "
            "are reported separately and are not calibrated probabilities or outcome predictions."
        ),
    }


# ── Action checklist ─────────────────────────────────────────────────────────


def build_actions(
    impacts: list[dict],
    conflicts: list[dict],
    assumptions: list[str],
    contribution_by_item: dict[str, float],
    chunks: list[RetrievedChunk],
) -> list[dict]:
    actions: list[dict] = []
    chunks_by_id = {chunk.id: chunk for chunk in chunks}

    def _add(action: str, rationale: str, owner: str | None, owner_evidence: str | None,
             impact_ids: list[str], kind: str) -> None:
        actions.append(
            {
                "id": f"ACT-{len(actions) + 1:03d}",
                "action": action,
                "rationale": rationale,
                "owner": owner or "Owner not identified",
                "owner_evidence": owner_evidence,
                "impact_ids": impact_ids,
                "kind": kind,
                "status": "proposed",
            }
        )

    ranked = sorted(
        impacts,
        key=lambda impact: contribution_by_item.get(impact["id"], 0.0),
        reverse=True,
    )
    for impact in ranked[:MAX_ACTIONS - 2]:
        owner, owner_evidence = None, None
        chunk = chunks_by_id.get(impact.get("chunk_id"))
        # A person record describes the person in it; it must never supply the
        # owner for an action (that would present a directory individual as
        # responsible for the change).
        if chunk is not None:
            owner, owner_evidence = (
                _team_from_evidence(chunk) if _is_person_record(chunk)
                else _owner_from_evidence(chunk)
            )
        # Entity evidence and explicit responsibility fields may live in
        # different retrieved records (for example, a project charter and its
        # roster). Reuse a named owner only when the record itself explicitly
        # names the impacted entity; never infer an owner from a title alone.
        if owner is None:
            entity_terms = [
                term for term in _WORD_RE.findall(impact.get("affected_item", "").lower())
                if len(term) >= 4 and term not in _STOPWORD_TERMS
            ]
            for candidate in chunks:
                candidate_text = (candidate.text or "").lower()
                names_entity = bool(
                    impact.get("affected_item", "").lower() in candidate_text
                    or (entity_terms and all(term in _chunk_terms(candidate) for term in entity_terms))
                )
                if not names_entity:
                    continue
                owner, owner_evidence = (
                    _team_from_evidence(candidate) if _is_person_record(candidate)
                    else _owner_from_evidence(candidate)
                )
                if owner:
                    break
        if impact["status"] == "confirmed":
            _add(
                f"Review and align '{impact['affected_item']}' with the proposed change",
                f"Confirmed impact: {impact['reason']}",
                owner,
                owner_evidence,
                [impact["id"]],
                "confirmed_impact",
            )
        elif impact["status"] == "inferred":
            _add(
                f"Verify whether '{impact['affected_item']}' is affected by the change",
                f"Inferred impact: {impact['reason']}",
                owner,
                owner_evidence,
                [impact["id"]],
                "verification",
            )
        elif impact["status"] == "unresolved":
            _add(
                f"Resolve the evidence gap for '{impact['affected_item']}'",
                f"The retrieved evidence is missing, ambiguous, or conflicting: {impact['reason']}",
                None,
                None,
                [impact["id"]],
                "evidence_gap",
            )
        else:
            _add(
                f"Locate an authoritative source for '{impact['affected_item']}'",
                "No retrieved evidence names this item; act only after evidence exists",
                None,
                None,
                [impact["id"]],
                "evidence_gap",
            )
    for conflict in conflicts[:3]:
        _add(
            f"Resolve conflicting evidence between {' and '.join(conflict['sources'])}",
            f"Sources disagree on: {conflict['topic']}",
            None,
            None,
            [],
            "conflict_resolution",
        )
    if assumptions:
        _add(
            "Validate each unresolved assumption with the scenario owner",
            "Unresolved assumptions inflate risk and may invalidate impact conclusions",
            None,
            None,
            [],
            "assumption_validation",
        )
    _add(
        "Obtain human approval before any policy, record, document, permission, "
        "or system change is made from this analysis",
        "This analyzer is advisory-only; consequential external actions require a human approver",
        None,
        None,
        [],
        "approval_gate",
    )
    return actions[:MAX_ACTIONS]


# ── Analysis assembly ────────────────────────────────────────────────────────


def _limitations(
    elements: ChangeElements,
    impacts: list[dict],
    conflicts: list[dict],
    situation: str,
    retrieval_error: str | None,
    queries: list[str],
    chunks: list[RetrievedChunk] | None = None,
    scenario: str = "",
    person_subject_unknown: bool = False,
) -> list[str]:
    limitations = [
        "This analysis is advisory only; nothing was modified and no external "
        "actions were taken.",
        "Risk scores are deterministic heuristics over retrieved evidence; they "
        "are not calibrated probabilities and do not predict outcomes.",
    ]
    if person_subject_unknown:
        limitations.append(
            "The scenario describes a change affecting a person without naming "
            "one: the affected employee is unknown. Retrieved directory records "
            "are evidence of organizational structure only, and no individual "
            "is claimed to be affected unless a source establishes it."
        )

    # Check if historical incident records were retrieved for a hypothetical scenario
    scenario_lower = (scenario or "").lower()
    is_hypothetical_incident = (
        any(word in scenario_lower for word in ("incident", "breach", "security", "unauthorized"))
        and not _INCIDENT_ID_RE.search(scenario_lower)
    )
    if is_hypothetical_incident and chunks:
        has_historical_incidents = any(
            _is_incident_record(chunk) for chunk in chunks
        )
        if has_historical_incidents:
            limitations.append(
                "Historical incident records were retrieved as context; these are "
                "not the hypothetical scenario described and should not be conflated "
                "with it."
            )
    hypothetical = [impact["affected_item"] for impact in impacts if impact["status"] == "hypothetical"]
    unresolved = [impact["affected_item"] for impact in impacts if impact["status"] == "unresolved"]
    if hypothetical or unresolved:
        missing_items = hypothetical + unresolved
        limitations.append(
            "Evidence does not establish: " + ", ".join(missing_items[:8])
            + ("; these are unresolved possibilities, not confirmed impacts" if len(missing_items) > 1 else "; this is not a confirmed impact")
            + "."
        )
    if situation == "missing":
        limitations.append(
            "No supporting evidence was retrieved for this scenario; business "
            "impact and feasibility remain undetermined."
        )
    if retrieval_error:
        limitations.append(f"Retrieval failed and ran with no evidence: {retrieval_error}")
    if conflicts:
        sources = sorted({source for conflict in conflicts for source in conflict["sources"]})
        limitations.append(
            "Conflicting evidence was found between " + " and ".join(sources[:4])
            + "; affected items drawing on those sources are unverified until resolved."
        )
    if elements.assumptions:
        limitations.append(
            "Unresolved assumptions stated or inferred by the scenario — these "
            "are claims to validate, NOT facts retrieved from the knowledge "
            "base: "
            + " | ".join(_clip(assumption, 140) for assumption in elements.assumptions[:5])
        )
    if elements.source == "heuristic":
        limitations.append(
            "LLM extraction was unavailable or disabled; scenario elements were "
            "extracted with the deterministic heuristic parser."
        )
    limitations.append(
        "Evidence is limited to the top-ranked results per query ("
        + "; ".join(_clip(query, 80) for query in queries[:3])
        + "); relevant documents outside retrieval range may exist."
    )
    return limitations


def _decision_assessment(
    impacts: list[dict],
    conflicts: list[dict],
    assumptions: list[str],
    situation: str,
) -> dict:
    """Summarize evidence readiness without inferring business feasibility.

    Readiness is based on impact evidence labels and detected conflicts, not
    retrieval similarity or an arbitrary confidence percentage. Even a strong
    result is only support for authorized human review.
    """
    confirmed = [item for item in impacts if item.get("status") == "confirmed"]
    inferred = [item for item in impacts if item.get("status") == "inferred"]
    hypothetical = [item for item in impacts if item.get("status") == "hypothetical"]
    unresolved = [item for item in impacts if item.get("status") == "unresolved"]
    gaps = [
        {"item": item.get("affected_item"), "status": item.get("status"),
         "reason": item.get("reason"), "citation": item.get("citation")}
        for item in (inferred + hypothetical + unresolved)
    ]

    if conflicts:
        sufficiency = "conflicting"
        outcome = "conflicting_evidence"
        recommendation = (
            "Reconcile the conflicting sources before selecting an option; the "
            "current evidence does not support resolving the disagreement."
        )
    elif situation == "missing" or not confirmed:
        sufficiency = "insufficient"
        outcome = "insufficient_evidence"
        recommendation = (
            "Defer a substantive decision until relevant evidence is available "
            "and the listed evidence gaps are checked."
        )
    elif inferred or hypothetical or unresolved or assumptions:
        sufficiency = "partial"
        outcome = "requires_verification"
        recommendation = (
            "Treat this analysis as provisional. Verify the inferred or "
            "hypothetical impacts and scenario assumptions before choosing an option."
        )
    else:
        sufficiency = "strong"
        outcome = "supported_for_review"
        recommendation = (
            "The retrieved evidence supports the listed impacts for authorized "
            "human review; it does not by itself establish feasibility or approval."
        )

    return {
        "evidence_sufficiency": sufficiency,
        "outcome": outcome,
        "recommendation": recommendation,
        "recommendation_code": (
            "INSUFFICIENT EVIDENCE" if situation == "missing" or not confirmed
            else "DEFER PENDING VALIDATION" if conflicts or inferred or hypothetical or unresolved or assumptions
            else "PROCEED WITH MITIGATION"
        ),
        "verified_findings": [
            {"item": item.get("affected_item"), "reason": item.get("reason"),
             "evidence": item.get("evidence"), "citation": item.get("citation")}
            for item in confirmed
        ],
        "evidence_gaps": gaps,
        "scenario_assumptions_to_validate": [_clip(value, 240) for value in assumptions],
        "conflicts": [
            {"topic": conflict.get("topic"), "sources": conflict.get("sources", [])}
            for conflict in conflicts
        ],
        "human_review_required": True,
        "feasibility_established": False,
    }


def _impact_visuals(scenario: str, impacts: list[dict]) -> tuple[dict, dict]:
    """Create graph and tree views from the exact same verified impact records."""
    root_id = "change:proposed"
    nodes = [{"id": root_id, "label": _clip(scenario, 100), "kind": "proposed_change", "status": "scenario"}]
    edges = []
    by_name = {item["affected_item"].lower(): item for item in impacts}
    for item in impacts:
        nodes.append({
            "id": item["id"],
            "label": item["affected_item"],
            "kind": item.get("impact_type", "document"),
            "status": item.get("status", "unresolved"),
            "related_to": item.get("related_to"),
            "reason": item.get("reason"),
            "evidence": item.get("evidence"),
            "citation": item.get("citation"),
        })
        parent = by_name.get((item.get("related_to") or "").lower())
        edges.append({
            "id": f"EDGE-{item['id']}",
            "source": parent["id"] if parent else root_id,
            "target": item["id"],
            "status": item.get("status", "unresolved"),
            "relationship": "documented_dependency" if parent else "scenario_target",
            "citation": item.get("citation"),
            "explanation": item.get("reason"),
        })

    direct = [item for item in impacts if not item.get("related_to")]
    secondary = [item for item in impacts if item.get("related_to")]
    tree = {
        "root": {"id": root_id, "label": _clip(scenario, 100)},
        "direct_impacts": direct,
        "secondary_impacts": secondary,
        "potential_downstream_impacts": [
            item for item in impacts if item.get("status") in {"hypothetical", "unresolved"}
        ],
        "note": "Each branch is drawn from the impact map; no additional relationship is inferred for display.",
    }
    return {"nodes": nodes, "edges": edges}, tree


def analyze_change_impact(
    scenario: str,
    *,
    current_document: str | None = None,
    proposed_document: str | None = None,
    collection_id: str = "enterprise",
) -> dict:
    """Run the full advisory analysis pipeline. Read-only."""
    started = time.perf_counter()
    scenario = (scenario or "").strip()
    if not scenario and not (current_document and proposed_document):
        raise ValueError("A scenario description or document versions are required.")

    t_extract = time.perf_counter()
    diff_changes = diff_documents(current_document or "", proposed_document or "")
    elements = extract_change_elements(scenario, diff_changes)
    extraction_ms = (time.perf_counter() - t_extract) * 1000.0

    t_retrieval = time.perf_counter()
    queries = _build_queries(scenario or " ".join(elements.changes), elements)
    chunks, executed_queries, retrieval_error = _retrieve_evidence(queries, collection_id)
    retrieval_ms = (time.perf_counter() - t_retrieval) * 1000.0

    # Conflicts and the evidence situation are scoped to the chunks that are
    # actually relevant to this change — a disagreement between two unrelated
    # documents elsewhere in the corpus must not poison this analysis.
    change_terms = _content_terms(elements.changes)
    entity_pattern = (
        re.compile(
            "|".join(re.escape(entity.lower()) for entity in elements.entities),
            re.IGNORECASE,
        )
        if elements.entities
        else None
    )
    relevant_chunks = [
        chunk
        for chunk in chunks
        # Same threshold as the confirmed-impact link rule: one shared token
        # (a "2" in a diff, a "crm" in an unrelated doc) must not pull
        # irrelevant documents into the conflict/situation scope.
        if len(change_terms & _chunk_terms(chunk)) >= 2
        or (entity_pattern is not None and entity_pattern.search(chunk.text or ""))
    ]
    conflicts = detect_conflicts(relevant_chunks)
    if not relevant_chunks:
        situation = "missing"
    else:
        situation = evidence_situation(relevant_chunks, conflicts)
    impacts, conflict_topics = build_impact_map(elements, chunks, conflicts=conflicts, scenario=scenario)
    business_impacts = [impact for impact in impacts if impact.get("item_kind") != "evidence_source"]
    evidence_sources = [impact for impact in impacts if impact.get("item_kind") == "evidence_source"]
    resource_conflicts = _resource_conflict_analysis(scenario, chunks)
    risk = score_risk(impacts, conflict_topics, elements.assumptions, scenario_text=scenario)
    contribution_by_item = {
        entry["impact_id"]: entry["contribution"] for entry in risk["contributions"]
    }
    actions = build_actions(business_impacts, conflict_topics, elements.assumptions, contribution_by_item, chunks)

    # Attach the assumptions each impact actually relies on: hypothetical
    # impacts inherit them all (no evidence settles anything), evidence-backed
    # impacts inherit only assumptions sharing terms with their evidence.
    assumption_terms = _content_terms(elements.assumptions)
    for impact in business_impacts:
        if impact["status"] in {"hypothetical", "unresolved"}:
            impact["unresolved_assumptions"] = [
                _clip(assumption, 160) for assumption in elements.assumptions
            ][:3]
            continue
        impact_terms = set(impact["matched_change_terms"])
        if impact.get("evidence"):
            impact_terms |= _content_terms([impact["evidence"]])
        impact["unresolved_assumptions"] = [
            _clip(assumption, 160)
            for assumption in elements.assumptions
            if assumption_terms & impact_terms
        ][:3]

    person_names = _person_names_in_evidence(chunks)
    limitations = _limitations(
        elements, business_impacts, conflict_topics, situation, retrieval_error, executed_queries,
        chunks=chunks,
        scenario=scenario,
        person_subject_unknown=(
            bool(_PERSON_CHANGE_RE.search(scenario) and _PERSON_ACTION_RE.search(scenario))
            and not any(entity.lower() in person_names for entity in elements.entities)
        ),
    )
    decision_assessment = _decision_assessment(
        business_impacts, conflict_topics, elements.assumptions, situation
    )
    if resource_conflicts.get("status") in {"POTENTIAL CONFLICT", "UNABLE TO DETERMINE"}:
        if risk["evidence_confidence"] == "strong":
            risk["evidence_confidence"] = "partial" if resource_conflicts.get("records") else "limited"
        if decision_assessment["recommendation_code"] == "PROCEED WITH MITIGATION":
            decision_assessment["recommendation_code"] = "DEFER PENDING VALIDATION"
        if decision_assessment["evidence_sufficiency"] == "strong":
            decision_assessment["evidence_sufficiency"] = "partial"
            decision_assessment["outcome"] = "requires_verification"
        decision_assessment["recommendation"] += " Resource capacity must also be verified from complete allocation records."
        for missing in resource_conflicts.get("missing_information", []):
            decision_assessment["evidence_gaps"].append({
                "item": "resource capacity",
                "status": "unresolved",
                "reason": missing,
                "citation": None,
            })

    citation_details = []
    for chunk in chunks:
        detail = detail_from_chunk(chunk)
        detail["path"] = _source_basename(str(detail.get("filename") or ""))
        citation_details.append(detail)
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    impact_table = [
        {
            "id": impact["id"],
            "affected_item": impact["affected_item"],
            "reason": impact["reason"],
            "evidence": impact["evidence"],
            "source_citation": impact["citation"],
            "impact_type": impact["impact_type"],
            "status": impact["status"],
            "confidence": impact["confidence"],
            "unresolved_assumptions": impact["unresolved_assumptions"],
        }
        for impact in business_impacts
    ]
    dependency_graph, impact_propagation_tree = _impact_visuals(scenario, business_impacts)

    return {
        "analysis_id": f"CIA-{uuid.uuid4().hex[:10]}",
        "created_at": _now_iso(),
        "scenario": scenario,
        "inputs": {
            "document_diff_provided": bool(current_document and proposed_document),
            "explicit_changes_from_diff": diff_changes,
        },
        "extracted": {
            "changes": elements.changes,
            "assumptions": elements.assumptions,
            "affected_entities": elements.entities,
            "constraints": elements.constraints,
            "source": elements.source,
        },
        "evidence": {
            "situation": situation,
            "queries": executed_queries,
            "retrieved_chunk_count": len(chunks),
            "conflicts": [
                {
                    "topic": conflict["topic"],
                    "sources": conflict["sources"],
                }
                for conflict in conflict_topics
            ],
        },
        "impact_map": impacts,
        "business_impacts": business_impacts,
        "evidence_sources": evidence_sources,
        "impact_table": impact_table,
        "resource_conflicts": resource_conflicts,
        "missing_information": list(dict.fromkeys(
            resource_conflicts.get("missing_information", [])
            + [gap["reason"] for gap in decision_assessment.get("evidence_gaps", []) if gap.get("reason")]
        )),
        "dependency_graph": dependency_graph,
        "impact_propagation_tree": impact_propagation_tree,
        "risk_assessment": risk,
        "action_checklist": actions,
        "decision_assessment": decision_assessment,
        "limitations": limitations,
        "citations": citation_details,
        "governance": {
            "human_approval_required": True,
            "external_actions": [],
            "advisory_only": True,
            "statement": (
                "Read-only analysis. No policy, project record, source document, "
                "permission, or system was modified. Consequential external actions "
                "require explicit human approval."
            ),
        },
        "latency_ms": {
            "extraction": round(extraction_ms, 1),
            "retrieval": round(retrieval_ms, 1),
            "total": round(elapsed_ms, 1),
        },
    }


# ── Scenario comparison ──────────────────────────────────────────────────────


def _scenario_summary(analysis: dict) -> dict:
    impacts = analysis.get("business_impacts", analysis["impact_map"])
    return {
        "risk_score": analysis["risk_assessment"]["score"],
        "risk_level": analysis["risk_assessment"]["level"],
        "impact_count": len(impacts),
        "status_counts": {
            status: sum(1 for impact in impacts if impact["status"] == status)
            for status in ("confirmed", "inferred", "hypothetical", "unresolved")
        },
        "top_items": [impact["affected_item"] for impact in impacts[:5]],
        "affected_items": {impact["affected_item"].lower() for impact in impacts},
        "limitations_count": len(analysis["limitations"]),
        "evidence_sufficiency": analysis.get("decision_assessment", {}).get(
            "evidence_sufficiency", "unavailable"
        ),
        "decision_outcome": analysis.get("decision_assessment", {}).get(
            "outcome", "unavailable"
        ),
    }


def compare_change_scenarios(
    current_scenario: str,
    alternatives: list[str],
    *,
    current_document: str | None = None,
    proposed_documents: list[str] | None = None,
    collection_id: str = "enterprise",
) -> dict:
    """Analyze the current state and each alternative, then rank and diff them."""
    if len(alternatives) < 2:
        raise ValueError("Scenario comparison requires at least two alternatives.")
    started = time.perf_counter()

    scenarios: list[dict] = []
    base_analysis = analyze_change_impact(
        current_scenario,
        current_document=current_document,
        proposed_document=proposed_documents[0] if proposed_documents else None,
        collection_id=collection_id,
    )
    scenarios.append(
        {"label": "current", "scenario": current_scenario, "summary": _scenario_summary(base_analysis)}
    )
    analyses = [base_analysis]
    for index, alternative in enumerate(alternatives, start=1):
        analysis = analyze_change_impact(
            alternative,
            current_document=current_document,
            proposed_document=proposed_documents[index] if proposed_documents and index < len(proposed_documents) else None,
            collection_id=collection_id,
        )
        analyses.append(analysis)
        scenarios.append(
            {
                "label": f"alternative_{index}",
                "scenario": alternative,
                "summary": _scenario_summary(analysis),
            }
        )

    current_items = scenarios[0]["summary"]["affected_items"]
    deltas = []
    for scenario in scenarios[1:]:
        items = scenario["summary"]["affected_items"]
        deltas.append(
            {
                "label": scenario["label"],
                "risk_score_delta": round(
                    scenario["summary"]["risk_score"] - scenarios[0]["summary"]["risk_score"], 4
                ),
                "new_impacts": sorted(items - current_items),
                "resolved_impacts": sorted(current_items - items),
                "confirmed_count_delta": (
                    scenario["summary"]["status_counts"]["confirmed"]
                    - scenarios[0]["summary"]["status_counts"]["confirmed"]
                ),
            }
        )

    ranking = sorted(
        scenarios,
        key=lambda scenario: scenario["summary"]["risk_score"],
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return {
        "comparison_id": f"CIC-{uuid.uuid4().hex[:10]}",
        "created_at": _now_iso(),
        "scenarios": scenarios,
        "ranking": [scenario["label"] for scenario in ranking],
        "ranking_note": "Ordered by risk score ascending; scores are heuristic, not probabilities.",
        "deltas": deltas,
        "analyses": {
            scenario["label"]: analysis
            for scenario, analysis in zip(scenarios, analyses)
        },
        "limitations": [
            "Comparison uses the same deterministic risk heuristic as single "
            "analyses; deltas rank relative risk and are not outcome predictions.",
            "Each scenario is analyzed independently; shared evidence is not "
            "deduplicated across scenarios.",
        ],
        "governance": {
            "human_approval_required": True,
            "external_actions": [],
            "advisory_only": True,
        },
        "latency_ms": {"total": round(elapsed_ms, 1)},
    }
